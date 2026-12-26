"""Control events that meet each other, at chip level: what the single-block tests only show one at a time.

preamble_near_packet_end   a preamble starting anywhere from 20 symbols before a packet end to 20 after it
blind_round_trip           packet mode -> blind mode -> packet mode, entered and left at any phase
write_at_the_edges         every register the host may write, landing within a few clocks of lock and of packet end
sample_counter_wrap        the 32-bit sample counter wrapping at each symbol of a packet, from first hit to timeout

DUT internals are read, never written, except the three sample counters in sample_counter_wrap (2.4 hours otherwise).
"""
import cocotb
from cocotb.triggers import ClockCycles, FallingEdge, First, RisingEdge, Timer
from cocotb.utils import get_sim_time

from e2e_lib import (BAND, CLK_NS, Cfg, Rec, Result, confirm_read, internal_z, model_comb, model_z,
                     reset_and_configure, run_packet, w16_to_bytes, w8_from_bytes, weights_from_z)
from test_e2e_overlap import short_backdate
from test_trouper_top import spi_read, spi_write

W32 = 1 << 32


async def symbols(cfg, n):
    if n > 0:
        await Timer(round(n * cfg.sym_ns / CLK_NS) * CLK_NS, unit="ns")


async def quiet(dut, cfg, running=False):
    """Transmitter off and no packet, then the usual gap, in which nothing may lock."""
    assert running or not int(dut.u_dut.packet_active.value), "a packet that nobody sent"
    while int(dut.st_busy.value) or int(dut.u_dut.packet_active.value):
        assert running or not int(dut.u_dut.packet_active.value), "a packet that nobody sent"
        await symbols(cfg, 0.05)
    locks = int(dut.mon_lock_cnt.value)
    await symbols(cfg, cfg.gap)
    assert int(dut.mon_lock_cnt.value) == locks, "a lock with nothing on the air"


def onset(cfg, rec, t0):
    """Sample at which the preamble launched at sample t0 comes out of the filters, from its power."""
    power = lambda i: sum(v * v for v in rec.live.get(i % W32, (0, 0))[:2])
    plateau = sum(power(i) for i in range(t0 + 2 * cfg.M, t0 + 3 * cfg.M)) / cfg.M
    return next((i for i in range(t0 - 8, t0 + 200) if sum(power(j) for j in range(i, i + 8)) > 4 * plateau), None)


async def packet(dut, cfg, rec, what, *, launched=False, lost_at=None, late=1.25, held=lambda: {}, again=False, skip=False):
    """One packet with weights, checked by its data: where the lock is, against the transmitted preamble; training sums;
    first replayed sample, every replayed sample, length; the combiner's output and the input of the modulator; interrupt
    and weight flags; no second lock. Sample numbers are modulo 2^32.
    skip: a sample lost while listening may cost the detector one evaluation (two hits a symbol further apart).
    late: how many symbols after the start of the preamble timing_ref may be, None if it was not a preamble that locked.
    held: gives the settings, by register, that differ from the usual ones when the packet starts.
    lost_at: gives the sample near which one captured sample must be missing, with SAMPLE_SKIP set.
    again: another packet may follow at once."""
    u, p = dut.u_dut, dut.u_dut.u_psram
    locks, n0, y0 = int(dut.mon_lock_cnt.value), len(rec.rpl), len(rec.y)
    if not launched:
        dut.st_go.value = 1 - int(dut.st_go.value)
    if not int(u.packet_active.value):
        edge, limit = RisingEdge(u.packet_active), Timer(int((cfg.npre + 6) * cfg.sym_ns), unit="ns")
        assert await First(edge, limit) is edge, f"{what}: no lock"
    else:
        locks -= 1
    t0 = int(dut.st_start_samp.value)
    await ClockCycles(dut.IQ_CLK, 40)
    now = {0x7B: (1,), 0x77: (0xDC,), 0x78: (5,), 0x08: (0xF0,), **held()}
    tref, nbd = int(p.timing_ref.value), int(p.replay_backdate_syms.value)
    delay = int(u.u_rb.replay_delay_samples.value)
    assert nbd in now[0x7B], f"{what}: backdate {nbd}, expected {now[0x7B]}"
    assert delay & 255 in now[0x77] and delay >> 8 in now[0x78], f"{what}: replay delay {delay}"
    mask, mode = int(u.active_antenna_en.value), int(u.active_mode.value)
    assert mask << 4 | mode in now[0x08], f"{what}: antennas and mode 0x{mask << 4 | mode:02X}"
    base = (int(p.lat_wr_ptr_bb.value) - 8 * ((int(p.lat_iq_sample_cnt_bb.value) - tref) % W32 + nbd * cfg.M)) % (1 << 23)
    assert int(p.buf_base.value) == base, f"{what}: replay from 0x{int(p.buf_base.value):06X}, expected 0x{base:06X}"
    if late is not None:
        first, snap = int(u.sc_first_hit_dbg.value), int(u.sc_lock_snap_dbg.value)
        apart = (snap - first) % W32 - 2 * cfg.M
        assert (apart == 0 or skip and apart in (1, cfg.M + 1)) and (snap - tref) % W32 == 3 * cfg.M - 1, \
            f"{what}: first hit {first}, lock {snap}, timing_ref {tref}"
    edge, limit = RisingEdge(u.training_done_pkt), Timer(int((cfg.window + 3) * cfg.sym_ns), unit="ns")
    assert await First(edge, limit) is edge, f"{what}: training never finished"
    await ClockCycles(dut.IQ_CLK, 4)
    tdone, n, z = int(u.iq_samp_cnt.value), int(u.u_tacc.n_acc.value), internal_z(dut)
    assert (tdone - tref) % W32 == cfg.window * cfg.M, f"{what}: training ended {(tdone - tref) % W32} samples after timing_ref"
    if late is not None:
        on = onset(cfg, rec, t0)
        assert on is not None, f"{what}: no preamble in the captured samples"
        after = ((tref - on + W32 // 2) % W32 - W32 // 2) / cfg.M
        assert -0.02 <= after <= late, f"{what}: timing_ref {after:.2f} symbols after the start of the preamble"
    if late is not None:
        assert n == (cfg.window - 3) * cfg.M - 1, f"{what}: {n} samples accumulated, not {(cfg.window - 3) * cfg.M - 1}"
    end = tref + cfg.window * cfg.M - 1
    live = {i: rec.live[i % W32] for i in range(end - n - BAND, end + BAND + 1) if i % W32 in rec.live}
    fits = [o for o in range(-BAND, BAND + 1) if live.keys() >= {end + o - n + 1, end + o} and model_z(live, end + o - n + 1, end + o)[:3] == z]
    assert fits == [0], f"{what}: training sums of {n} samples match the captured ones at offsets {fits}"
    raw = w16_to_bytes(weights_from_z([(i >> 8, q >> 8) for i, q in zip(z[0], z[1])], [d >> 8 for d in z[2]], mask))
    for i, v in enumerate(raw):
        await spi_write(dut, 0x30 + i, v)
    await spi_write(dut, 0x1E, 1)
    status = await confirm_read(dut, 0x1E)
    assert status & 0x3A == 2, f"{what}: WGT_CTRL 0x{status:02X} after the commit"
    await FallingEdge(u.packet_active)
    length = (int(u.iq_samp_cnt.value) - tref) % W32
    await ClockCycles(dut.IQ_CLK, 200)
    locked, still = int(dut.mon_lock_cnt.value), int(u.packet_active.value)
    assert length == cfg.timeout * cfg.M + 1, f"{what}: packet of {length} samples, expected {cfg.timeout * cfg.M + 1}"
    assert locked == locks + 1 + still and (again or not still), f"{what}: {locked - locks} locks"
    got = rec.rpl[n0:]
    want = (cfg.timeout - cfg.window) * cfg.M - delay
    first = (got[0][0] - tdone) % W32 - delay
    dut._log.info(f"OBS {what}: count {len(got) - want}, first {first}")
    assert abs(len(got) - want) <= 2, f"{what}: {len(got)} samples replayed, expected {want}"
    assert first == 1, f"{what}: replay began {first} samples after the end of the replay delay, not 1"
    anchor, data = tref - nbd * cfg.M - 1, [r[1] for r in got]      # one sample early, always
    here = {i: rec.live.get(i % W32) for i in range(anchor - 4, anchor + len(data) + 5)}
    lost = lost_at() if lost_at else None
    fits = [o for o in (-2, -1, 0, 1, 2) if all(here.get(anchor + o + k) == data[k] for k in range(32))]
    if late is None and fits == [1]:                           # a forced lock comes at any clock of a sample period
        anchor += 1
    if lost is not None and fits == [-1]:                      # one sample fewer was stored between here and the lock
        anchor -= 1
    bad = [k for k, v in enumerate(data) if here.get(anchor + k) != v]
    if lost is not None:
        assert bad, f"{what}: SAMPLE_SKIP is set, but no sample is missing"
        gap = anchor + bad[0]
        here = {i - (i > gap): v for i, v in here.items() if i != gap}
        bad = [k for k, v in enumerate(data[:-1]) if here.get(anchor + k) != v]
        assert abs((gap - lost + 8) % W32 - 8) <= 2, f"{what}: sample {gap} missing, access at {lost}"
    assert not bad, f"{what}: {len(bad)}/{len(data)} replayed samples wrong, first {bad[:1]}, backdate {nbd}"
    # the output: W * x from the first replayed sample on, or the lowest enabled antenna in bypass mode
    w8, low, done = w8_from_bytes(raw), next(k for k in range(4) if mask >> k & 1), 0
    out = [y for y in rec.y[y0:] if y["pa"] and not y["sil"] and y["ra"]]
    for a, y in zip([None] + out, out):
        x = rec.rpl[y["nrpl"] - 1][1]
        shifts = {(v["pgs"], v["bo"]) for v in (a, y) if v}         # COMB_CFG may be written at any time
        good = [(x[2 * low], x[2 * low + 1])] * 2 if mode & 1 else None
        ok = (y["y"], y["rin"]) == tuple(good) if good else any(
            y["y"] == (e := model_comb(x, w8, g)) and y["rin"] in ((e[0] >> b, e[1] >> b) for _, b in shifts) for g, _ in shifts)
        assert ok and y["mrc"] == 1 - (mode & 1), f"{what}: output {done}: {y}, x {x}, weights {w8}"
        done += 1
    assert abs(done - len(got)) <= 2, f"{what}: {done} outputs for {len(got)} replayed samples"
    irq, flags = await confirm_read(dut, 0x02), await confirm_read(dut, 0x1E)
    if not again:
        assert irq & 0x0F | (late is None) == 0x0B and not flags & 0x3A, f"{what}: IRQ_STATUS 0x{irq:02X}, WGT_CTRL 0x{flags:02X} after the packet"
    await spi_write(dut, 0x03, 0x0F)
    status = await confirm_read(dut, 0x71)
    if lost is not None:
        assert status & 0x74 == 4, f"{what}: PSRAM_STATUS 0x{status:02X}, expected SAMPLE_SKIP alone"
        await spi_write(dut, 0x70, 3)
        status = await confirm_read(dut, 0x71)
    assert not status & 0x74 or again, f"{what}: PSRAM_STATUS 0x{status:02X} after the packet"


async def begin(dut, cfg):
    while int(dut.st_busy.value):                             # the stimulus runs on after a test that failed
        await symbols(cfg, 1)
    rec = Rec(dut)
    await reset_and_configure(dut, cfg, dut._log, restart_noise=True)
    rec.start()
    await symbols(cfg, cfg.lead)
    return rec


# ---------------------------------------------------------------------------------------------------------------------

@cocotb.test()
@cocotb.parametrize(start=list(range(-20, 21)))
async def preamble_near_packet_end(dut, start):
    """The second preamble starts `start` symbols (and a varying fraction) from the end of the first packet, with the host's
    backdate rule. It must be received whole, or not at all when too little of it is left; the third packet is normal."""
    start += (start * 7 % 16) / 16
    cfg = Cfg(sf=7, timeout=40, name=f"start{start}")
    cfg.npay, cfg.backdates = 2, (0, 1)
    cfg.host_delay = 0.1 + int(start * 5 // 1 % 8) / 3        # up to 2.4 symbols: the earliest lock comes after 3
    rec, res, u = await begin(dut, cfg), Result(), dut.u_dut
    cocotb.start_soon(short_backdate(dut, cfg))
    ends = []

    async def second():
        await RisingEdge(u.training_done_pkt)
        ends.append(int(u.u_psram.timing_ref.value) + cfg.timeout * cfg.M)
        while int(u.iq_samp_cnt.value) < ends[0] + round(start * cfg.M):
            await RisingEdge(u.dcr_valid)
        assert not int(dut.st_busy.value)
        dut.st_seed.value = 77
        dut.st_go.value = 1 - int(dut.st_go.value)
    task = cocotb.start_soon(second())
    await run_packet(dut, cfg, rec, res, "first")
    await task
    if start > -4.5:                                       # enough of the preamble is left: it must be received
        await run_packet(dut, cfg, rec, res, "second", launched=True, late_max=max(0, -start) + 2.3)
        locked = not res.fail
    else:                                                  # a lock is allowed; if there is one, the packet must be right
        edge = RisingEdge(u.packet_active)
        left = cfg.npre + 6.25 - max(0, (int(u.iq_samp_cnt.value) - ends[0]) / cfg.M - start)
        locked = int(u.packet_active.value) or left > 0 and await First(edge, Timer(int(left * cfg.sym_ns), unit="ns")) is edge
        if locked:
            await packet(dut, cfg, rec, "second", launched=True, late=-start + 2.3, held=lambda: {0x7B: (0, 1)})
            await spi_write(dut, 0x03, 0xFF)
    dut._log.info(f"COMBO start {start}: {'received' if locked else 'not received'}")
    assert not locked or start > -cfg.npre, "locked on something that is not a preamble"
    await quiet(dut, cfg)
    dut.st_seed.value = 5
    await run_packet(dut, cfg, rec, res, "third")
    assert not res.fail, " | ".join(res.fail)


# ---------------------------------------------------------------------------------------------------------------------

async def to_blind(dut, cfg, filt):
    """pi_blind_host.py: hold, let a packet drain, settings, then BLIND_EN alone."""
    await spi_write(dut, 0x1A, 3)
    while await confirm_read(dut, 0x71) & 0x90 or await confirm_read(dut, 0x1C) & 1:
        pass
    await spi_write(dut, 0x77, 2 * 9 * cfg.M // 64)
    await spi_write(dut, 0x78, 0)
    await spi_write(dut, 0x27, cfg.window | filt << 5)
    await spi_write(dut, 0x27, cfg.window | filt << 5 | 0x10)
    await spi_write(dut, 0x03, 0xFF)
    await spi_write(dut, 0x1A, 0)
    assert await spi_read(dut, 0x27) == cfg.window | filt << 5 | 0x10


async def to_packets(dut, cfg, filt, wait):
    await spi_write(dut, 0x1A, 1)
    if wait:
        await spi_write(dut, 0x27, cfg.window | filt << 5)
        await Timer(2, unit="us")
    await spi_write(dut, 0x27, cfg.window)
    if wait:
        while await confirm_read(dut, 0x71) & 0x90:
            pass
    await spi_write(dut, 0x77, 0xDC)
    await spi_write(dut, 0x78, 0x05)
    await spi_write(dut, 0x70, 0x03)
    await spi_write(dut, 0x03, 0xFF)
    await spi_write(dut, 0x1A, 0)
    assert await confirm_read(dut, 0x1A) == 0, "a setting was refused"


@cocotb.test()
@cocotb.parametrize(filt=[0, 1], wait=[1, 0], part=[0, 1, 2, 3])
async def blind_round_trip(dut, filt, wait, part):
    """Six round trips each: blind mode is entered at any point of a transmission (before, during, after the packet) and left
    at any phase of a block. The second block's sums and the next packet are checked in full. wait=0 leaves out the two
    waits of the documented exit."""
    cfg = Cfg(sf=7, name="trip")
    rec, res, t = await begin(dut, cfg), Result(), dut.u_dut.u_tacc
    D = 2 if filt else 1
    for i in range(part, 24, 4):
        enter, leave = (i * 7 % 24) * 32 / 24, i * 9 / 24                  # symbols after launch; symbols into a block
        dut.st_seed.value = 100 + i
        dut.st_go.value = 1 - int(dut.st_go.value)
        await symbols(cfg, enter)
        await to_blind(dut, cfg, filt)
        locks, last = int(dut.mon_lock_cnt.value), None
        for block in range(3):
            await RisingEdge(t.training_done)
            await ClockCycles(dut.IQ_CLK, 4)
            now = int(dut.u_dut.iq_samp_cnt.value)
            assert last is None or (now - last) % W32 == (cfg.window + 1) * cfg.M, f"trip {i}, block {block}: {(now - last) % W32} samples after the last"
            last = now
            n, z, a = int(t.n_acc.value), internal_z(dut), int(t.acc_start.value)
            assert n * D == cfg.window * cfg.M, f"trip {i}, block {block}: {n} samples"
            assert any(a + o in rec.live and model_z(rec.live, a + o, a + o + n * D - 1, D)[:3] == z for o in range(-BAND, BAND + 1)), \
                f"trip {i}, block {block}: sums differ from the samples"
            if block == 1:
                await spi_write(dut, 0x19, 1)             # a forced lock means nothing in blind mode
        await symbols(cfg, leave)
        assert int(dut.mon_lock_cnt.value) == locks, f"trip {i}: lock in blind mode"
        while int(dut.st_busy.value):
            await symbols(cfg, 0.05)
        await to_packets(dut, cfg, filt, wait)
        await symbols(cfg, i % 5 / 4)
        dut.st_seed.value = 200 + i
        await run_packet(dut, cfg, rec, res, f"trip {i} (in at {enter:.1f}, out at {leave:.1f})", single_z=False)
        assert not res.fail, " | ".join(res.fail)
        await quiet(dut, cfg)


# ---------------------------------------------------------------------------------------------------------------------

# register: (value during the sweep, value before it, kind). Kinds: open = accepted unless a packet is running;
# held = accepted only under RX_HOLD, so always refused here; free = always accepted.
EDGE_REGS = {0x04: (0x81, 0, "open"), 0x06: (0x81, 0, "open"), 0x77: (0x40, 0xDC, "open"), 0x78: (0x03, 0x05, "open"),
             0x7B: (2, 1, "open"), 0x7A: (1, 0, "open"), 0x19: (1, 0, "open"),
             0x09: (8, 7, "held"), 0x0A: (1, 0, "held"), 0x0B: (9, None, "held"), 0x0E: (0, 2, "held"), 0x10: (7, 0, "held"),
             0x11: (0x55, 0, "held"), 0x18: (1, 0, "held"), 0x1B: (7, 0, "held"), 0x27: (0x3F, 8, "held"),
             0x08: (0x31, 0xF0, "free"), 0x0C: (0x0F, 0x01, "free"), 0x0D: (0xFF, 0x00, "free"), 0x0F: (0x03, 0x10, "free"),
             0x1A: (1, 0, "free")}


class Edges:
    """Lands SPI writes on a chosen clock. Times are in clocks. `we` is the clock edge at which the register bank takes the
    write: it works on every other clock, two clocks after its write strobe rises. So the possible landings are two apart."""

    def __init__(self, dut, cfg):
        self.d, self.cfg, self.u = dut, cfg, dut.u_dut
        self.rise = self.fall = self.we = self.hit = None
        for sig, edge, name in ((self.u.packet_active, RisingEdge, "rise"), (self.u.packet_active, FallingEdge, "fall"),
                                (self.u.u_rb.we, RisingEdge, "we")):
            cocotb.start_soon(self._stamp(edge(sig), name))

    @staticmethod
    def now():
        return int(get_sim_time("ps")) // 31250

    async def _stamp(self, edge, name):
        while True:
            await edge
            setattr(self, name, self.now() + 2 * (name == 'we'))

    async def calibrate(self):
        await RisingEdge(self.d.IQ_CLK)
        start = self.now()
        await spi_write(self.d, 0x03, 0)
        self.spi = self.we - start

    async def learn(self, rec):
        """One ordinary packet: how far its lock and its end are from what can be seen in time to place a write."""
        await self.calibrate()

        async def watch():
            at = await self.before_lock()
            await RisingEdge(self.u.packet_active)
            await ClockCycles(self.d.IQ_CLK, 1)
            self.to_lock = self.rise - at
            await RisingEdge(self.u.training_done_pkt)
            at = await self.before_end() + 64 * int(self.u.u_pcfsm.pkt_cnt.value)
            await FallingEdge(self.u.packet_active)
            await ClockCycles(self.d.IQ_CLK, 1)
            self.to_end = self.fall - at
        task = cocotb.start_soon(watch())
        await packet(self.d, self.cfg, rec, "calibration", held=lambda: {0x7B: (0, 1)})
        await task

    async def write_at(self, clock, addr, value):
        start = clock - self.spi
        assert start > self.now(), "too late to place the write"
        await Timer((start - self.now() - 1) * 31250, unit="ps")
        await RisingEdge(self.d.IQ_CLK)
        await spi_write(self.d, addr, value)
        return self.we

    async def before_lock(self):
        """Clock of the evaluation before the one that locks. The next one is a symbol later to the clock."""
        sc = self.u.u_sc
        while True:
            await RisingEdge(sc.sc_eval_done_pulse)
            at = self.now()
            await ClockCycles(self.d.IQ_CLK, 2)
            if int(sc.hit_count.value) == int(self.u.u_rb.sc_hits_req.value):
                return at

    async def before_end(self):
        cnt = self.u.u_pcfsm.pkt_cnt
        await symbols(self.cfg, (int(cnt.value) - 40) / self.cfg.M)
        while int(cnt.value) > 8:
            await RisingEdge(self.u.dcr_valid)
            await ClockCycles(self.d.IQ_CLK, 3)
        return self.now()


@cocotb.test()
@cocotb.parametrize(addr=list(EDGE_REGS))
async def write_at_the_edges(dut, addr):
    """One register, written so that it lands just before to just after the lock and, in the next packet, from the packet end.
    It must be taken or refused as a whole (and a refusal reported), and every packet must be right for the settings held."""
    new, old, kind = EDGE_REGS[addr]
    cfg = Cfg(sf=7, timeout=24, name=f"edge{addr:02x}")
    old = cfg.timeout if old is None else old
    cfg.npay = 6
    rec, u = await begin(dut, cfg), dut.u_dut
    if addr == 0x19:
        await spi_write(dut, 0x7B, 0)                     # a packet right behind another: the lost-sample rule (#77)
    e = Edges(dut, cfg)
    offsets, usual = {"lock": set(), "end": set()}, {0x7B: (0,)} if addr == 0x19 else {}

    await e.learn(rec)

    async def verdict(accepted, where):
        """After the write: value and refusal flag."""
        value, flag = await spi_read(dut, addr), await confirm_read(dut, 0x1A) & 2
        if addr == 0x19:
            value = new if accepted else old              # reads 0; its effect is checked by the packets
        want = (new if accepted else old, 0 if accepted else 2)
        assert (value, flag) == want, f"{where}: register 0x{value:02X}, flag {flag}; expected 0x{want[0]:02X}, {want[1]}"
        if flag:
            await spi_write(dut, 0x1A, 2)
            assert await confirm_read(dut, 0x1A) == 0

    async def restore():
        await spi_write(dut, addr, old)
        assert addr == 0x19 or await spi_read(dut, addr) == old
        if addr == 0x7A or addr == 0x1A:
            await spi_write(dut, 0x70, 3)

    for k in (-1, 1, 3, 5):
        # ---- at the lock ----
        await quiet(dut, cfg)
        await spi_write(dut, 0x03, 0xFF)

        async def at_lock():
            lock = await e.before_lock() + e.to_lock
            await e.write_at(lock + k, addr, new)
            return e.we - lock

        def held():                                       # what the packet must have started with
            took = e.we is not None and e.we <= e.rise
            return {addr: (new,)} if took and kind == "open" and addr != 0x19 else {0x08: (new, old) if e.we <= e.rise + 1 else (old,)} if addr == 8 else usual
        locks, taken, e.rise = int(dut.mon_lock_cnt.value), e.rise, None
        where = f"0x{addr:02X} at lock {k:+d}"
        task = cocotb.start_soon(at_lock())
        if addr in (0x1A, 0x7A):                          # the packet itself may be stopped, or read with the wrong trim
            dut.st_go.value = 1 - int(dut.st_go.value)
            landed = await task
            await symbols(cfg, 0.5)
            offsets["lock"].add(landed)
            running = int(u.packet_active.value)
            if addr == 0x1A:
                # PACKET_ACTIVE follows the lock by a clock: at -1 the hold comes on the clock of the lock itself
                assert running == (landed >= -1) == (e.rise is not None), \
                    f"{where} (landed at {landed}): packet {'running' if running else 'stopped'}"
                await spi_write(dut, 0x09, 8)
                assert await spi_read(dut, 0x09) == (7 if running else 8), f"{where}: SF_CFG, packet running: {running}"
                assert (await confirm_read(dut, 0x1A) == 3) == bool(running), f"{where}: refusal flag"
                await spi_write(dut, 0x1A, 3)
                if not running:
                    await spi_write(dut, 0x09, 7)
            else:
                assert running
                await verdict(e.we <= e.rise, where)
            await quiet(dut, cfg, running=True)
            await spi_write(dut, 0x03, 0xFF)
        else:
            check = cocotb.start_soon(packet(dut, cfg, rec, where, held=held, late=None if addr == 0x19 else 1.25))
            landed = await task
            await symbols(cfg, 0.5)
            offsets["lock"].add(landed)
            if addr == 0x19:
                assert int(dut.mon_lock_cnt.value) == locks + 1, f"{where}: {int(dut.mon_lock_cnt.value) - locks} locks"
                await verdict(landed < 0, where)
            else:
                await verdict({"open": e.we <= e.rise, "held": False, "free": True}[kind], where)
            if addr == 0x08:
                got = int(u.active_antenna_en.value) << 4 | int(u.active_mode.value)
                assert got in (new, old) and (got == new or e.we >= e.rise - 1), f"{where}: ACTIVE_STATUS 0x{got:02X}"
            await check
        await quiet(dut, cfg)
        await restore()

        # ---- at the packet end ----
        await symbols(cfg, 0.1)
        extra = []

        async def at_end():
            await RisingEdge(u.training_done_pkt)
            t = await e.before_end()
            we = await e.write_at(t + 64 * int(u.u_pcfsm.pkt_cnt.value) + e.to_end + k, addr, new)
            await symbols(cfg, 0.1)
            if addr == 0x19 and int(u.packet_active.value):  # the forced lock started a packet at once
                extra.append(1)
            return we
        where = f"0x{addr:02X} at end {k:+d}"
        task = cocotb.start_soon(at_end())
        await packet(dut, cfg, rec, where, held=lambda: usual, again=addr == 0x19)
        landed = await task - e.fall
        offsets["end"].add(landed)
        accepted = {"open": landed > 0, "held": False, "free": True}[kind]
        if addr == 0x1A:
            assert await confirm_read(dut, 0x1A) == 1, where
        else:
            await verdict(accepted, where)
        if addr == 0x19:
            assert bool(extra) == accepted, f"{where}: forced lock {'lost' if accepted else 'accepted'}"
            if extra:
                await packet(dut, cfg, rec, where + ", forced packet", launched=True, late=None, held=lambda: usual)
        await quiet(dut, cfg)
        await restore()
    await quiet(dut, cfg)
    await packet(dut, cfg, rec, "last", held=lambda: usual)
    dut._log.info(f"COMBO 0x{addr:02X}: landed at {sorted(offsets['lock'])} clocks from lock, {sorted(offsets['end'])} from end")
    for where, got in offsets.items():
        assert {-1, 1} <= got and len(got) > 2, f"premise: writes landed at {sorted(got)} from the {where}"


@cocotb.test()
@cocotb.parametrize(write=[0, 1], part=[0, 1, 2, 3])
async def debug_access_at_the_edges(dut, write, part):
    """A debug read or write of the memory asked for within three samples of the lock or the packet end, so that it is
    waiting or running when the packet starts, or asked for as it ends. The access is done right or refused. One taken
    while listening costs exactly one captured sample, flagged by SAMPLE_SKIP (Open Risks #30); nothing else may change."""
    cfg = Cfg(sf=7, timeout=24, name="debug")
    cfg.npay = 6
    rec, u = await begin(dut, cfg), dut.u_dut
    p, e, done = u.u_psram, Edges(dut, cfg), []
    await e.learn(rec)
    for n, k in enumerate(range(-150 + 6 * part, 30, 24)):
        for where in ("lock", "end"):
            what = f"debug {'write' if write else 'read'} at {where} {k:+d}"
            # the memory keeps its contents from one test to the next, and the same round lands on the same line: each part
            # needs data of its own, or a refused write would look done
            data = [(part * 64 + n * 8 + i + 1) & 0xFF for i in range(8)]
            await quiet(dut, cfg)
            await spi_write(dut, 0x70, 3)                 # the accesses between packets cost samples too: clear the flag
            # an address the packet does not reach (written), or a line captured a little earlier (read)
            await RisingEdge(u.dcr_valid)
            await ClockCycles(dut.IQ_CLK, 60)             # this sample is stored, the next has not come
            line = (int(p.wr_ptr.value) + (0x400000 if write else -80)) & 0x7FFFF8
            stored = [v & 0xFF for v in rec.live[(int(p.iq_sample_cnt.value) - 10) % W32]]
            for i in range(3):
                await spi_write(dut, 0x72 + i, line >> 8 * i & 0xFF)
            for v in data if write else ():
                await spi_write(dut, 0x79, v)
            want = data if write else stored

            async def ask():
                if where == "lock":
                    at = await e.before_lock() + e.to_lock
                else:
                    await RisingEdge(u.training_done_pkt)
                    at = await e.before_end() + 64 * int(u.u_pcfsm.pkt_cnt.value) + e.to_end
                await e.write_at(at + k, 0x75, 4 if write else 1)
                asked[:] = [int(p.iq_sample_cnt.value), e.we]
            asked = []
            # one asked for within a sample of the lock may still be waiting when the packet starts; it then runs after it
            near = lambda: asked[0] if where == "lock" and int(p.sample_skip.value) else None
            task = cocotb.start_soon(ask())
            await packet(dut, cfg, rec, what, lost_at=near, skip=where == "lock", late=2.25)
            await task
            for _ in range(20):
                if not await spi_read(dut, 0x75) & 0x80:
                    break
            else:
                assert False, f"{what}: never finished"
            taken = asked[1] <= e.rise or asked[1] > e.fall
            if write:
                await spi_write(dut, 0x75, 1)
                await Timer(20, unit="us")
            if taken or write:
                got = [await spi_read(dut, 0x76) for _ in range(8)]
                if min(abs(asked[1] - e.rise), abs(asked[1] - e.fall)) <= 3:
                    taken = got == want                   # the request reaches the memory a few clocks later: either is right
                assert (got == want) == taken, f"{what}: {got}, wanted {want}, {'taken' if taken else 'refused'}"
            done.append((where, k, taken))
    dut._log.info(f"COMBO debug {'write' if write else 'read'}: (where, clocks, taken) {done}")


@cocotb.test()
@cocotb.parametrize(addr=[a for a, v in EDGE_REGS.items() if v[2] == "held"])
async def write_at_the_end_under_hold(dut, addr):
    """RX_HOLD set during a packet: the locked registers open exactly when that packet ends, and not a clock before."""
    new, old, _ = EDGE_REGS[addr]
    new = 0x2F if addr == 0x27 else new                   # not BLIND_EN: it would start replaying at once
    cfg = Cfg(sf=7, timeout=24, name=f"hold{addr:02x}")
    old = cfg.timeout if old is None else old
    cfg.npay = 6
    rec, u = await begin(dut, cfg), dut.u_dut
    e, landed, landing, to_end = Edges(dut, cfg), set(), [], 0
    await e.calibrate()

    async def hold_and_write(k):
        await RisingEdge(u.training_done_pkt)
        await symbols(cfg, 1)
        await spi_write(dut, 0x1A, 1)
        at = await e.before_end()
        at += 64 * int(u.u_pcfsm.pkt_cnt.value)
        if k is not None:
            landing[:] = [await e.write_at(at + to_end + k, addr, new)]
        await FallingEdge(u.packet_active) if int(u.packet_active.value) else None
        await ClockCycles(dut.IQ_CLK, 4)
        return e.fall - at
    for k in (None, -1, 1, 3, 5):
        where = f"0x{addr:02X} at end {k}, held"
        task = cocotb.start_soon(hold_and_write(k))
        await packet(dut, cfg, rec, where)
        got = await task
        if k is None:
            to_end = got
        else:
            taken = landing[0] > e.fall
            landed.add(landing[0] - e.fall)
            assert await spi_read(dut, addr) == (new if taken else old), f"{where}: {'refused' if taken else 'taken'}"
            assert await confirm_read(dut, 0x1A) == (1 if taken else 3), f"{where}: refusal flag"
        await spi_write(dut, addr, old)
        assert await spi_read(dut, addr) == old
        await spi_write(dut, 0x1A, 2)
        await quiet(dut, cfg)
    await packet(dut, cfg, rec, "last")
    dut._log.info(f"COMBO 0x{addr:02X} held: landed at {sorted(landed)} clocks from end")
    assert {-1, 1} <= landed, f"premise: writes landed at {sorted(landed)}"


# ---------------------------------------------------------------------------------------------------------------------

@cocotb.test()
@cocotb.parametrize(at=list(range(0, 30)))
async def sample_counter_wrap(dut, at):
    """The counter wraps `at` symbols after the preamble starts: hit run, training, weights, replay wait, replay and timeout
    each cross it. The next packet is checked too."""
    cfg = Cfg(sf=7, timeout=26, name=f"wrap{at}")
    rec, u = await begin(dut, cfg), dut.u_dut
    await RisingEdge(u.dcr_valid)
    await Timer(20 * CLK_NS + 1, unit="ns")
    jump = W32 - round((at + 0.3) * cfg.M) - int(u.iq_samp_cnt.value)
    for counter in (u.iq_samp_cnt, u.u_sc.sample_count, u.u_tacc.sample_count):
        counter.value = (int(counter.value) + jump) % W32
    rec.live = {(k + jump) % W32: v for k, v in rec.live.items()}
    await ClockCycles(dut.IQ_CLK, 2)
    for i in range(2):
        await packet(dut, cfg, rec, f"wrap at {at}, packet {i + 1}")
        await quiet(dut, cfg)
    assert int(u.iq_samp_cnt.value) < W32 // 2, "premise: the counter did not wrap"


# ---------------------------------------------------------------------------------------------------------------------

@cocotb.test()
@cocotb.parametrize(d=[*range(-260, 131, 13), *range(2240, 2500, 16), 1000, 3000, 5000, 7000, 9000, 11000, 13000, 15000])
async def forced_packet_ends_in_a_preamble(dut, d):
    """A packet whose end is not on the detector's own symbol grid, with a preamble on the air at that end.

    A detected packet ends one sample after a symbol of the detector, with no hits counted, so what the packet end clears
    in the detector is already clear. A forced lock, d clocks from the evaluation before the second hit, ends anywhere,
    with one or two hits left over. The next lock must be made of three evaluations that all began after the end."""
    cfg = Cfg(sf=7, timeout=14, npre=30, name=f"fend{d}")
    rec, u = await begin(dut, cfg), dut.u_dut
    sc, M, e = u.u_sc, cfg.M, Edges(dut, cfg)
    await spi_write(dut, 0x7B, 0)                             # the host's rule after a packet end: no backdate
    await e.calibrate()
    dut.st_go.value = 1 - int(dut.st_go.value)
    hit = 0
    while hit != 1:                                           # the evaluation that makes the first hit
        edge = RisingEdge(sc.sc_eval_done_pulse)
        assert await First(edge, Timer(int(6 * cfg.sym_ns), unit="ns")) is edge, "premise: no evaluation"
        at = e.now()
        await ClockCycles(dut.IQ_CLK, 2)
        hit = int(sc.hit_count.value)
    locks = int(dut.mon_lock_cnt.value)
    await e.write_at(at + 64 * M + d, 0x19, 1)
    await ClockCycles(dut.IQ_CLK, 6)
    left, forced = int(sc.hit_count.value), int(sc.timing_ref.value)
    assert int(u.packet_active.value) and int(dut.mon_lock_cnt.value) == locks + 1, "premise: forced lock"
    assert left in (1, 2), f"premise: {left} hits counted when forced"
    await FallingEdge(u.packet_active)
    end, evals = int(u.iq_samp_cnt.value), int(dut.mon_eval_cnt.value)
    assert abs((end - forced) % W32 - cfg.timeout * M) <= 3, f"forced packet of {(end - forced) % W32} samples"
    assert int(dut.st_busy.value), "premise: the preamble is over"
    await spi_write(dut, 0x03, 0x0F)                          # the forced packet had no weights
    edge = RisingEdge(u.packet_active)
    assert await First(edge, Timer(int(6 * cfg.sym_ns), unit="ns")) is edge, "no lock after the forced packet"
    await ClockCycles(dut.IQ_CLK, 8)
    n = int(dut.mon_eval_cnt.value) - evals
    first, tref = int(sc.sc_first_hit_dbg.value), int(sc.timing_ref.value)
    assert n == 3, f"lock after {n} evaluations from the packet end, not 3"
    assert M - 2 <= (first - end) % W32 <= M + 2, f"first hit {(first - end) % W32} samples after the packet end, expected {M}"
    assert (tref - end + 1) % W32 <= M, f"timing_ref {(end - tref) % W32} samples before the packet end"
    await packet(dut, cfg, rec, f"d {d}", launched=True, late=cfg.npre, held=lambda: {0x7B: (0,)})
