"""Two connected chips whose lock, reset and hold fall on the same few clocks (test_array_sync.py takes them one at a time).

lock_skew      both chips hear the same signal, with chip B's reset (so its sample clock and evaluations) released some
               clocks later: from both locking on one clock to one starting the other
hold_skew      chip B's RX_HOLD released a fraction of a symbol to several symbols after chip A's with the signal on, so B is
               started by A with hits of its own counted, and its packet ends off its own symbol grid, in a signal
one_comes_back chip B's RX_HOLD released on a chosen clock around chip A's lock, or around the end of A's packet
one_drops_out  one chip is reset, or put in RX_HOLD, on a chosen clock around the lock, in the packet, or around its end

Rules checked, from planning/array-acquisition-sync.md: a chip starts once per packet, by itself or by its peer (or by both at once,
within two clocks: still one start);
only a chip that locked by itself pulls the line; a chip in reset or on hold neither pulls it nor starts; a line that is
already low when a chip comes back starts nothing; the other chip's packet is not cut short; the next packet starts both.
"""
import math

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge, Timer
from cocotb.utils import get_sim_time

from test_array_sync import CLK_NS, M, configure, spi_read, spi_write

SYM = M * 64                                              # clocks
TIMEOUT = 14                                              # symbols from timing_ref (without weights a packet lasts at least 13)


def now():
    return int(get_sim_time("ps")) // 31250


def tone():
    """512 clocks of a one-bit sigma-delta tone, one whole period, after it has settled."""
    acc, bits = [0, 0], [0, 0]
    for n in range(1024):
        a = 2 * math.pi * (n // 64) / 8
        for r, x in enumerate((31 * math.cos(a), 31 * math.sin(a))):
            one = acc[r] >= 0
            acc[r] += x + (-127 if one else 127)
            bits[r] |= (one and n >= 512) << (n % 512)
    return bits


class Chip:
    def __init__(self, dut, name):
        self.name, self.i = name, "AB".index(name)
        self.top = getattr(dut, f"u_{name.lower()}").u_dut
        self.link = self.top.u_array_acq_sync
        self.pin = getattr(dut, f"{name}_ARRAY_ACQ_N_OE")
        self.log = {}
        for key, edge in (("peer", RisingEdge(self.link.peer_lock_pulse)), ("oe", RisingEdge(self.pin)), ("free", FallingEdge(self.pin)),
                          ("lock", RisingEdge(self.top.sc_lock)), ("start", RisingEdge(self.top.packet_active)),
                          ("end", FallingEdge(self.top.packet_active)), ("hold", RisingEdge(self.top.rb_rx_hold))):
            self.log[key] = []
            cocotb.start_soon(self._watch(edge, self.log[key], key))

    async def _watch(self, edge, out, key):
        while True:
            await edge
            out.append(now())
            if key == "start":
                self.epoch = now() + 64 * (int(self.top.u_sc.timing_ref.value) - int(self.top.iq_samp_cnt.value))

    def clear(self):
        for v in self.log.values():
            v.clear()

    def __getattr__(self, key):
        return self.__dict__["log"][key]


async def setup(dut, chips, skew=0, hits=1, held=None):
    """Both chips from reset, B released `skew` clocks after A, same settings, RF off."""
    dut.rf_on.value = 0
    dut.chip_rst.value = 3
    await ClockCycles(dut.IQ_CLK, 8)
    first, last = (2, 0) if skew >= 0 else (1, 0)
    if skew:
        dut.chip_rst.value = first
        await ClockCycles(dut.IQ_CLK, abs(skew))
    dut.chip_rst.value = last
    await ClockCycles(dut.IQ_CLK, 8)
    await both(lambda c: ready(dut, c, hits, c is held), chips)
    for c in chips:
        c.clear()


async def ready(dut, chip, hits=1, held=False):
    await spi_write(dut, chip.name, 0x1A, 3)
    await configure(dut, chip.name, pkt_timeout_syms=TIMEOUT)
    await spi_write(dut, chip.name, 0x1A, 1)
    await spi_write(dut, chip.name, 0x0E, hits)              # two hits: the last-but-one evaluation tells when the lock comes
    await spi_write(dut, chip.name, 0x1A, int(held))
    assert await spi_read(dut, chip.name, 0x1A) == held, f"RX_HOLD of chip {chip.name}"


async def both(what, chips):
    for t in [cocotb.start_soon(what(c)) for c in chips]:
        await t


async def begin(dut):
    cocotb.start_soon(Clock(dut.IQ_CLK, CLK_NS, unit="ns").start())
    for c in "AB":
        for pin, v in (("HOST_CS", 1), ("SPI_SCK", 0), ("SPI_MOSI", 0), ("IQ_DATA_I", 0), ("IQ_DATA_Q", 0)):
            getattr(dut, f"{c}_{pin}").value = v
    dut.rf_i.value, dut.rf_q.value = tone()
    dut.rf_en.value = 1
    dut.RESETB.value = 0
    await ClockCycles(dut.IQ_CLK, 4)
    dut.RESETB.value = 1
    return Chip(dut, "A"), Chip(dut, "B")


async def one_packet(dut, chips, rf, what):
    """RF to the chips in `rf` until both have started; every rule for an undisturbed packet. Returns the lock difference."""
    for c in chips:
        c.clear()
    dut.rf_on.value = rf
    for _ in range(9 * 64):
        await ClockCycles(dut.IQ_CLK, SYM // 64)
        if all(c.start for c in chips):
            break
    dut.rf_on.value = 0
    assert all(c.start for c in chips), f"{what}: started A {chips[0].start} B {chips[1].start}"
    await ClockCycles(dut.IQ_CLK, (TIMEOUT + 3) * SYM)
    for c in chips:
        assert len(c.lock) == len(c.start) == len(c.end) == 1, f"{what}: chip {c.name}: {c.log}"
        assert len(c.peer) <= 1 and len(c.oe) <= 1 and (c.peer or c.oe), f"{what}: chip {c.name}: peer {c.peer}, itself {c.oe}"
        assert not (c.peer and c.oe) or abs(c.peer[0] - c.oe[0]) <= 2, f"{what}: chip {c.name}: peer {c.peer}, itself {c.oe}"
        length = c.end[0] - c.epoch
        assert abs(length - TIMEOUT * SYM) <= 3 * 64, f"{what}: chip {c.name}: packet of {length / 64} samples"
        assert not c.oe or 0 <= c.free[0] - c.end[0] <= 4, f"{what}: chip {c.name} let the line go at {c.free} after {c.end}"
    a, b = chips
    first, second = (a, b) if a.start[0] <= b.start[0] else (b, a)
    assert first.oe, f"{what}: the first to start did not pull the line"
    assert second.start[0] - first.start[0] <= 8, f"{what}: started {second.start[0] - first.start[0]} clocks apart"
    assert abs(a.epoch - b.epoch) < 64, f"{what}: timing references {abs(a.epoch - b.epoch) / 64:.2f} samples apart"
    assert int(dut.ARRAY_ACQ_N.value) == 1
    return b.start[0] - a.start[0], len(a.oe) + len(b.oe), len(a.peer) + len(b.peer), a.epoch - b.epoch


LAST_SEEN = 1
SKEWS = [*range(-10, 11), 31, 32, 33, 62, 63, 64, 65, 66, 1000, 64 * 100 + 5, SYM // 2, SYM - 3, SYM - 64, SYM + 2]


@cocotb.test()
@cocotb.parametrize(part=list(range(4)))
async def lock_skew(dut, part):
    chips, seen = await begin(dut), {}
    for skew in SKEWS[part::4]:
        await setup(dut, chips, skew)
        for n in range(2):
            seen[skew, n] = await one_packet(dut, chips, 3, f"skew {skew}, packet {n + 1}")
    dut._log.info(f"PAIR (skew, packet): (B after A, chips that locked by themselves, by their peer, clocks between timing references) = {seen}")
    kinds = {v[1:3] for v in seen.values()}
    assert {(1, 1), (2, 0)} <= kinds, f"premise: (by themselves, by their peer): {kinds}"


@cocotb.test()
@cocotb.parametrize(part=list(range(4)))
async def hold_skew(dut, part):
    chips, seen = await begin(dut), {}
    a, b = chips
    for later in [SYM // 8 * k + 7 * k for k in range(1, 25)][part::4]:   # clocks from A's release to B's
        what = f"hold released {later / SYM:.2f} symbols apart"
        await setup(dut, chips, hits=2, held=b)
        dut.rf_on.value = 3
        await spi_write(dut, "A", 0x1A, 1)
        await ClockCycles(dut.IQ_CLK, SYM)
        await spi_write(dut, "A", 0x1A, 0)
        await ClockCycles(dut.IQ_CLK, later)
        early = bool(a.start)                             # A's packet began before B was listening: B stays out of it
        await spi_write(dut, "B", 0x1A, 0)
        await until_started(dut, a, what)
        left = int(b.top.u_sc.hit_count.value)
        if not early:
            await ClockCycles(dut.IQ_CLK, 10)
            assert a.oe and not b.oe and b.peer and b.start, f"{what}: A {a.log}, B {b.log}"
            assert abs(b.start[0] - a.start[0]) <= 8 and abs(a.epoch - b.epoch) < 64, f"{what}: started {b.start[0] - a.start[0]} clocks apart"
            for c in chips:
                await until_ended(dut, c, what)
            ends = [c.end[0] for c in chips]
            for c in chips:                               # the signal is still there: three whole symbols to the next lock
                await until_started(dut, c, what + ", next packet", 2)
            gaps = [(c.start[1] - t) / SYM for c, t in zip(chips, ends)]
            assert all(3 <= g < 3.05 for g in gaps), f"{what}: next lock {gaps} symbols after the packet ends"
            assert abs(b.start[1] - a.start[1]) <= 8 and abs(a.epoch - b.epoch) < 64, f"{what}: next packets {b.start[1] - a.start[1]} clocks apart"
        dut.rf_on.value = 0
        await ClockCycles(dut.IQ_CLK, (TIMEOUT + 2) * SYM)
        seen[round(later / SYM, 2)] = "after A's lock" if early else left
        assert int(dut.ARRAY_ACQ_N.value) == 1
    dut._log.info(f"PAIR hold skew (symbols: hits B had counted when A started it) = {seen}")
    assert {1, 2} <= set(seen.values()), f"premise: B was never started with hits of its own: {seen}"


async def until_started(dut, chip, what, n=1):
    for _ in range(8 * 256):
        if len(chip.start) >= n:
            return
        await ClockCycles(dut.IQ_CLK, SYM // 256)
    raise AssertionError(f"{what}: chip {chip.name} did not start")


async def until_ended(dut, chip, what):
    for _ in range((TIMEOUT + 2) * 64):
        if chip.end:
            return
        await ClockCycles(dut.IQ_CLK, SYM // 64)
    raise AssertionError(f"{what}: chip {chip.name}'s packet did not end")


@cocotb.test()
@cocotb.parametrize(where=["lock", "end"], rf=[1, 3], skew=[0, 1])
async def one_comes_back(dut, where, rf, skew):
    """Chip B's hold ends on a chosen clock. It joins a packet only if it saw the line high before it fell."""
    chips, seen = await begin(dut), {}
    a, b = chips
    sc, back = a.top.u_sc, []

    async def watch():
        while True:
            await FallingEdge(b.top.rb_rx_hold)
            back.append(now())
    cocotb.start_soon(watch())

    async def locking():
        dut.rf_on.value = rf
        while True:
            await RisingEdge(sc.sc_eval_done_pulse)
            t = now()
            await ClockCycles(dut.IQ_CLK, 2)
            if int(sc.hit_count.value) == 1:
                return t
    await setup(dut, chips, skew, held=b)
    t = await locking()
    await until_started(dut, a, "first")
    dut.rf_on.value = 0
    await until_ended(dut, a, "first")
    assert a.oe and a.free, "premise: chip A did not pull the line"
    to_fall, to_free = a.oe[0] - t, a.free[0] - t
    await RisingEdge(dut.IQ_CLK)
    t = now()
    await spi_write(dut, "B", 0x1A, 0)
    spi = back[-1] - t
    for k in range(-6, 11, 2):                             # B takes a write every other clock: skew gives the others
        what = f"back at {where} {k:+d}, rf {rf}"
        await setup(dut, chips, skew, held=b)
        t = await locking()
        line = t + (to_fall if where == "lock" else to_free)
        cocotb.start_soon(rf_off_at(dut, t + to_fall + 200))
        await until(dut, line + k - spi)
        await spi_write(dut, "B", 0x1A, 0)
        await until_ended(dut, a, what)
        await ClockCycles(dut.IQ_CLK, SYM)
        at = back[-1] - line
        assert (a.oe[0] if where == "lock" else a.free[0]) == line, f"premise: {what}: the line moved at another clock"
        seen[at] = len(b.start)
        assert not b.oe and len(b.start) == len(b.peer) <= 1, f"{what}: chip B {b.log}"
        if b.start:
            assert b.start[0] - a.start[0] <= 8 and abs(a.epoch - b.epoch) < 64, f"{what}: started {b.start[0] - a.start[0]} clocks apart"
        assert len(a.start) == 1 and abs(a.end[0] - a.epoch - TIMEOUT * SYM) <= 3 * 64, f"{what}: chip A {a.log}"
        assert int(dut.ARRAY_ACQ_N.value) == 1 and not int(b.top.packet_active.value), what
        await one_packet(dut, chips, rf, what + ", next packet")
    dut._log.info(f"PAIR back at (clocks from the line's edge: packets of chip B) {where} rf {rf} = {seen}")
    assert {-2, 0, 2, 4} <= set(seen) or {-1, 1, 3, 5} <= set(seen), f"premise: hold ended at {sorted(seen)}"
    assert seen == {k: int(where == "lock" and k <= LAST_SEEN) for k in seen}, f"chip B's starts by return time: {seen}"


@cocotb.test()
@cocotb.parametrize(victim=["A", "B"], how=["reset", "hold"], rf=[1, 3], part=[0, 1, 2])
async def one_drops_out(dut, victim, how, rf, part):
    """rf=1: only chip A hears the signal and starts chip B. rf=3: both do, on the same clock."""
    chips = await begin(dut)
    a, b = chips
    out, other = (a, b) if victim == "A" else (b, a)
    sc = a.top.u_sc

    async def locking():
        """Clock of A's lock, known a symbol ahead."""
        dut.rf_on.value = rf
        while True:
            await RisingEdge(sc.sc_eval_done_pulse)
            t = now()
            await ClockCycles(dut.IQ_CLK, 2)
            if int(sc.hit_count.value) == 1:
                return t
    await setup(dut, chips)
    t = await locking()
    await ClockCycles(dut.IQ_CLK, SYM + 100)
    assert a.start and a.oe, "premise: chip A did not lock"
    to_lock = a.start[0] - t
    await ClockCycles(dut.IQ_CLK, 10)
    dut.rf_on.value = 0
    await ClockCycles(dut.IQ_CLK, (TIMEOUT + 1) * SYM)
    assert len(a.end) == 1, f"premise: chip A's packet ended {len(a.end)} times"
    to_end = a.end[0] - a.start[0]
    out.clear()
    await RisingEdge(dut.IQ_CLK)
    t = now()
    await spi_write(dut, victim, 0x1A, 1)
    spi = out.hold[0] - t

    cases = [("lock", k) for k in range(-8, 13)] + [("packet", SYM)] + [("end", k) for k in range(-6, 9, 2)]
    summary = {}
    for where, k in cases[part::3]:
        what = f"{victim} {how} at {where} {k:+d}, rf {rf}"
        await setup(dut, chips)
        lock = await locking() + to_lock
        at = lock + k + (to_end if where == "end" else 0)
        cocotb.start_soon(rf_off_at(dut, lock + 200))
        await until(dut, at if how == "reset" else at - spi)
        if how == "reset":
            dut.chip_rst.value = 1 << out.i
            await ClockCycles(dut.IQ_CLK, 1)
        else:
            cocotb.start_soon(spi_write(dut, victim, 0x1A, 1))
            await RisingEdge(out.top.rb_rx_hold)
            await ClockCycles(dut.IQ_CLK, 2)              # the line driver is a register behind it
        gone, starts = now(), len(out.start)
        assert not int(out.pin.value), f"{what}: still pulls the line"
        await ClockCycles(dut.IQ_CLK, 300)
        assert len(out.start) <= starts + (how == "hold" and bool(out.lock) and out.lock[-1] <= gone), f"{what}: started while out"
        assert not int(out.pin.value)
        # back again, usually with the other chip still in its packet
        pulls, low = len(out.oe), not int(dut.ARRAY_ACQ_N.value)
        if how == "reset":
            dut.chip_rst.value = 0
            await ClockCycles(dut.IQ_CLK, 8)
            await ready(dut, out)
        else:
            await spi_write(dut, victim, 0x1A, 0)
        starts = len(out.start)
        await ClockCycles(dut.IQ_CLK, (TIMEOUT + 2) * SYM)
        assert (len(out.start), len(out.oe)) == (starts, pulls), f"{what}: started by a line that was {'low' if low else 'high'} when it came back"
        assert len(other.start) == len(other.end) <= 1, f"{what}: chip {other.name}: {other.log}"
        if other.start:
            assert abs(other.end[0] - other.epoch - TIMEOUT * SYM) <= 3 * 64, f"{what}: chip {other.name}'s packet was cut"
        else:
            assert victim == "A" and rf == 1 and where == "lock" and k < 8, f"{what}: chip {other.name} never started"
        assert int(dut.ARRAY_ACQ_N.value) == 1 and not int(a.top.packet_active.value) and not int(b.top.packet_active.value)
        summary[where, k] = f"{len(other.start)}{'L' if low else '-'}"
        await one_packet(dut, chips, rf, what + ", next packet")
    dut._log.info(f"PAIR {victim} {how} rf {rf}: other chip's packets, line low on return: {summary}")
    if rf == 3 or victim == "B":
        assert any(v.endswith("L") for v in summary.values()), "premise: the line was never low when the chip came back"


async def until(dut, clock):
    assert clock > now() + 1, "too late"
    await Timer((clock - now() - 1) * 31250, unit="ps")
    await RisingEdge(dut.IQ_CLK)


async def rf_off_at(dut, clock):
    await until(dut, clock)
    dut.rf_on.value = 0
