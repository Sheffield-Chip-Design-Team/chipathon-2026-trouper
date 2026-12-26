"""The routed netlist against the RTL on every output pin, in the settings and error cases test_netlist_signature.py does
not reach: bypass, SF7-SF12 at both bandwidths, blind mode, noise windows, the array link and rejected writes.

Each test records one hash of all functional pins per 4096 clocks, plus every register it reads. GATES=0 WRITE=1
stores them in netlist_modes/golden/<test>.json; any other run compares. Stimulus: netlist_modes/sig_bench.v.
"""
import json
import os
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge, Timer

from test_trouper_top import CLK_NS, spi_burst_write, spi_read, spi_write

GOLDEN = Path(__file__).resolve().parents[1] / "netlist_modes" / "golden"
CHANNEL = ((31, 0), (24, 75), (16, 230), (28, 160))           # amplitude (codes), phase (degrees); all different
CHANNEL2 = ((26, 310), (31, 200), (29, 45), (18, 100))
WEIGHTS = (0x50, 0x12, 0x08, 0x34, 0x11, 0x56, 0xC8, 0x78, 0xE2, 0x9A, 0x1D, 0xBC, 0xBE, 0xDE, 0xE5, 0xF0)
WEIGHTS2 = (0x9C, 0x21, 0x3B, 0x47, 0x62, 0x05, 0xB1, 0x7E, 0x28, 0x93, 0x54, 0xCA, 0x0D, 0x6F, 0xE9, 0x18)


class Bench:
    """One recorded run: configure, drive, then compare with the golden file of the same name."""

    def __init__(self, dut, name):
        self.dut, self.name, self.regs, self.shift = dut, name, [], 8

    async def start(self, channel=CHANNEL):
        d = self.dut
        d.HOST_CS.value, d.SPI_MOSI.value, d.SPI_SCK.value = 1, 0, 0
        d.tb.ARRAY_ACQ_N_IN.value = 1
        d.dc.value = d.on.value = d.h.value = d.clocks.value = 0
        self.antennas(channel)
        d.RESETB.value = 1
        cocotb.start_soon(Clock(d.IQ_CLK, CLK_NS, unit="ns").start())
        await Timer(3, unit="ns")
        d.RESETB.value = 0
        m = d.tb.u_psram                                      # and a power cycle of the PSRAM
        m.qpi.value = m.ready.value = m.rsten.value = m.sio_in.value = 0
        for _ in range(6):
            await RisingEdge(d.IQ_CLK)
        await Timer(5, unit="ns")                             # off the clock edge, as in test_netlist_signature.py
        d.RESETB.value = 1
        for _ in range(8):
            await RisingEdge(d.IQ_CLK)
        await FallingEdge(d.IQ_CLK)
        self.base = self.psram()
        d.on.value = 1

    def psram(self):
        return [int(getattr(self.dut.tb.u_psram, n).value) for n in ("viol", "nrd", "nwr")]

    def antennas(self, channel):
        for k, (amp, phase) in enumerate(channel):
            getattr(self.dut, f"amp{k}").value = amp
            getattr(self.dut, f"ph{k}").value = phase

    async def wr(self, addr, value):
        await spi_write(self.dut, addr, value)

    async def rd(self, *addrs):
        values = [await spi_read(self.dut, a) for a in addrs]
        self.regs += [[a, v] for a, v in zip(addrs, values)]
        return values[-1]

    async def dump(self, z=True):
        """All registers. The Z bank is not reset, so it is read only after a training window."""
        await self.rd(*(a for a in range(0x80) if z or not 0x40 <= a < 0x70))

    async def symbols(self, n):
        await Timer(round(n * (1 << self.shift) * 64) * CLK_NS + 1, unit="ns")

    async def setup(self, sf=7, bw125=0, window=8, timeout=14, blind=0, tacc_filt=0, ant_sel=0, sc_filt=0, trim=0):
        """Configure under RX_HOLD and start the PSRAM. The model answers later by one clock per trim step."""
        self.shift = sf + 1 + bw125
        self.dut.tb.u_psram.DIN.value = CLK_NS * trim
        for addr, value in ((0x1A, 1), (0x09, sf), (0x0A, bw125), (0x0B, timeout), (0x1B, sc_filt << 2 | ant_sel),
                            (0x27, tacc_filt << 5 | blind << 4 | window), (0x7A, trim), (0x70, 1)):
            await self.wr(addr, value)
        await Timer(8, unit="us")
        await self.rd(0x71)

    async def irq(self, mask, symbols):
        for _ in range(symbols * 4):
            await self.symbols(0.25)
            if (await spi_read(self.dut, 0x02)) & mask:
                return
        raise AssertionError(f"IRQ 0x{mask:02X} never set")

    async def packet(self, weights=WEIGHTS, dump=False, during=None, late=None):
        """Lock, training, weights, replay, timeout."""
        await self.wr(0x03, 0xFF)
        await self.wr(0x1A, 0)
        await self.irq(0x01, 10)
        if during:
            await during()
        await self.irq(0x02, 18)
        if weights:
            await spi_burst_write(self.dut, 0x30, weights)
            await self.wr(0x1E, 1)
        await self.rd(0x02, 0x1C, 0x1D, 0x1E, 0x20, 0x26, 0x71)
        await self.symbols(4)
        await (self.dump() if dump else self.rd(0x1C, 0x1D, 0x1E, 0x71))
        if late:
            await late()
        await self.irq(0x08, 24)
        await self.rd(0x02, 0x1C, 0x1E, 0x71)
        await self.wr(0x1A, 1)

    def finish(self):
        d = self.dut
        viol, nrd, nwr = (a - b for a, b in zip(self.psram(), self.base))
        assert viol == 0, "PSRAM pin violations (PINVIOL lines above)"
        clocks = int(d.clocks.value)
        got = {"clocks": clocks, "psram": [nrd, nwr], "registers": self.regs,
               "hash": [int(d.chunk[i].value) for i in range(clocks // 4096)] + [int(d.h.value)]}
        path = GOLDEN / f"{self.name}.json"
        if os.environ.get("WRITE") == "1":
            path.parent.mkdir(exist_ok=True)
            path.write_text(json.dumps(got) + "\n")
            d._log.info(f"recorded {self.name}: {clocks} clocks")
            return
        want = json.loads(path.read_text())
        bad = [i for i, (a, b) in enumerate(zip(got["hash"], want["hash"])) if a != b]
        regs = [(hex(a[0]), hex(a[1]), hex(b[1])) for a, b in zip(got["registers"], want["registers"]) if a != b][:6]
        d._log.info(f"compared {self.name}: {clocks} clocks, {len(bad)} blocks differ; registers (address, got, RTL) {regs}")
        assert got["clocks"] == want["clocks"] and got["psram"] == want["psram"], f"length or PSRAM traffic differs; {regs}"
        assert not bad and not regs, f"{len(bad)} blocks differ, first at clock {bad[0] * 4096 if bad else None}; {regs}"


def scenario(func):
    async def test(dut):
        b = Bench(dut, func.__name__)
        await b.start()
        await func(b)
        b.finish()
    test.__name__ = test.__qualname__ = func.__name__
    test.__doc__ = func.__doc__
    return cocotb.test()(test)


# ---- bypass ----------------------------------------------------------------------------------------------------

@scenario
async def bypass(b):
    """Every antenna passed straight through, each with its own re-modulator backoff and gain shift."""
    for k in range(4):
        await b.setup()
        await b.wr(0x08, 0x10 << k | 1)
        await b.wr(0x0F, k << 4 | k)
        await b.packet(dump=k == 1)


@scenario
async def bypass_blind(b):
    """Blind combining wins over bypass."""
    await b.setup(blind=1)
    await b.wr(0x08, 0x41)
    await spi_burst_write(b.dut, 0x30, WEIGHTS)
    await b.wr(0x1E, 1)
    await b.wr(0x1A, 0)
    await b.symbols(20)
    await b.dump()


# ---- every spreading factor and bandwidth ----------------------------------------------------------------------

def rate(sf, bw125, **setup):
    async def run(b):
        b.antennas(CHANNEL2 if setup.get("ant_sel", bw125) in (1, 2) else CHANNEL)   # the detector's antenna is strong
        await b.setup(sf, bw125, **setup)
        await b.wr(0x7B, bw125 + 1)
        await b.packet(dump=True)
    run.__name__ = f"sf{sf}_bw{125 if bw125 else 250}"
    globals()[run.__name__] = scenario(run)


rate(7, 0, ant_sel=2, trim=2)
rate(7, 1, ant_sel=1, sc_filt=1, tacc_filt=1, trim=1, window=3)
rate(8, 0, ant_sel=3, window=9)
rate(8, 1, tacc_filt=1)
rate(9, 0, sc_filt=1)
rate(9, 1, ant_sel=1)
rate(10, 0)
rate(10, 1)
rate(11, 0)
rate(11, 1)
rate(12, 0)
rate(12, 1, window=15, timeout=20)


# ---- modes -----------------------------------------------------------------------------------------------------

@scenario
async def blind(b):
    """Continuous blocks; weights change while in use."""
    await b.setup(blind=1)
    await b.wr(0x1A, 0)
    for weights in (WEIGHTS, WEIGHTS2):
        await b.symbols(12)
        await spi_burst_write(b.dut, 0x30, weights)
        await b.wr(0x1E, 1)
        await b.symbols(6)
        await b.dump()


@scenario
async def noise(b):
    """A clean noise window, one refused because a signal is present, one cut short by a packet."""
    b.antennas(((0, 0),) * 4)
    await b.setup()
    await b.wr(0x1A, 0)
    await b.symbols(3)
    await b.wr(0x1F, 1)
    await b.irq(0x10, 16)
    await b.dump()
    await b.wr(0x03, 0xFF)
    b.antennas(CHANNEL)
    await b.symbols(0.5)
    await b.wr(0x1F, 1)
    await b.symbols(24)
    await b.rd(0x02, 0x1C, 0x1F, 0x20, 0x26)
    await b.wr(0x1A, 1)
    await b.wr(0x1F, 1)
    await b.symbols(14)
    await b.dump()


@scenario
async def array_link(b):
    """Peer requests: before the line was seen idle, valid, while locked, and with the link switched off."""
    d = b.dut
    b.antennas(((0, 0),) * 4)
    await b.setup()
    await b.wr(0x18, 1)
    d.tb.ARRAY_ACQ_N_IN.value = 0                             # stale request held through the start
    await b.wr(0x1A, 0)
    await b.symbols(2)
    await b.rd(0x02, 0x1C, 0x26)
    d.tb.ARRAY_ACQ_N_IN.value = 1
    await b.symbols(1)
    d.tb.ARRAY_ACQ_N_IN.value = 0                             # valid request
    await b.symbols(1)
    await b.rd(0x02, 0x1C, 0x26, *range(0x28, 0x30))
    d.tb.ARRAY_ACQ_N_IN.value = 1
    await b.irq(0x08, 30)
    b.antennas(CHANNEL)                                       # own lock drives the line; peer pulses are ignored
    await b.irq(0x01, 12)
    for _ in range(3):
        d.tb.ARRAY_ACQ_N_IN.value = 0
        await b.symbols(0.5)
        d.tb.ARRAY_ACQ_N_IN.value = 1
        await b.symbols(0.5)
    await b.wr(0x18, 0)                                       # refused: not held
    await b.rd(0x18, 0x1A, 0x1C)
    await b.wr(0x1A, 1)
    await b.wr(0x18, 0)
    await b.rd(0x18, 0x1A)
    await b.symbols(1)


@scenario
async def errors(b):
    """Writes the chip must refuse, flags it must raise and clear, commits at every wrong time."""
    d = b.dut

    async def refused():
        for addr, value in ((0x09, 9), (0x0A, 1), (0x0B, 99), (0x0E, 3), (0x18, 1), (0x1B, 3), (0x27, 15), (0x10, 7),
                            (0x04, 0xFF), (0x77, 1), (0x7A, 3), (0x7B, 3), (0x70, 0)):
            await b.wr(addr, value)
            await b.rd(addr, 0x1A)
            await b.wr(0x1A, 0)                               # does not clear the flag
            await b.rd(0x1A)
            await b.wr(0x1A, 2)
            await b.rd(0x1A)
        await b.wr(0x1F, 1)                                   # noise trigger during a packet
        await b.rd(0x1F, 0x20)
        await b.wr(0x1F, 2)
        await b.rd(0x1F)

    async def held():                                         # RX_HOLD set, but still in the packet
        await b.wr(0x1A, 1)
        await b.wr(0x09, 8)
        await b.wr(0x18, 1)
        await b.rd(0x09, 0x18, 0x1A)
        await b.wr(0x1A, 2)

    async def early_commit():
        await spi_burst_write(d, 0x30, WEIGHTS2)
        await b.wr(0x1E, 1)
        await b.rd(0x1C, 0x1E)

    await b.setup()
    await b.packet(during=refused, late=held)
    await b.packet(weights=None)                              # weights never arrive
    await b.packet(weights=None, during=early_commit)
    # force-lock in a packet, weights written after the commit
    await b.wr(0x03, 0xFF)
    await b.wr(0x1A, 0)
    await b.irq(0x02, 24)
    await b.wr(0x19, 1)
    await b.rd(0x19, 0x1A)
    await b.wr(0x1A, 2)
    await spi_burst_write(d, 0x30, WEIGHTS)
    await b.wr(0x1E, 1)
    await b.symbols(1)
    await b.wr(0x30, 0x77)                                    # refused: weights in use
    await b.rd(0x30, 0x1E)
    await b.wr(0x1E, 0x10)
    await b.rd(0x1E)
    await b.wr(0x1E, 0x20)
    await b.rd(0x1E)
    await b.irq(0x08, 40)
    await b.rd(0x1C, 0x1E, 0x71)
    await b.wr(0x1A, 1)
    # a late commit, then a new packet clears the flag
    await b.wr(0x03, 0xFF)
    await b.wr(0x1A, 0)
    await b.irq(0x02, 24)
    await b.symbols(7)
    await b.wr(0x1E, 1)
    await b.rd(0x1C, 0x1E)
    await b.irq(0x08, 40)
    await b.wr(0x1A, 1)
    await b.packet()


@scenario
async def late_commit(b):
    """Weights committed when the replay is already running: W_COMMIT_LATE is set, and cleared by the clear-error bit. Then
    two packets without RX_HOLD in between that are both combined and replayed."""
    await b.setup(timeout=20)
    await b.wr(0x03, 0xFF)
    await b.wr(0x1A, 0)
    await b.irq(0x02, 24)
    await spi_burst_write(b.dut, 0x30, WEIGHTS)
    await b.symbols(7)                                        # the replay begins 5.9 symbols after training
    await b.wr(0x1E, 1)
    assert await b.rd(0x1E) & 0x10, "W_COMMIT_LATE not set"
    assert await b.rd(0x71) & 0x10, "no replay"
    await b.irq(0x08, 40)
    await b.wr(0x70, 3)
    assert not await b.rd(0x1E) & 0x10, "W_COMMIT_LATE not cleared"
    for weights in (WEIGHTS, WEIGHTS2):
        await b.wr(0x03, 0xFF)
        await b.irq(0x02, 40)
        await spi_burst_write(b.dut, 0x30, weights)
        await b.wr(0x1E, 1)
        await b.symbols(7)
        assert await b.rd(0x71) & 0x30 == 0x10, "not replayed"
        assert await b.rd(0x1E) & 0x12 == 2, "weights not in use"
        await b.irq(0x08, 40)
    await b.wr(0x1A, 1)


@scenario
async def missed_replay(b):
    """The host owns the PSRAM bus, then a replay delay that ends after the packet; clear-error."""
    d = b.dut
    await b.setup(timeout=9)
    await b.wr(0x70, 9)
    await b.symbols(1)
    await b.rd(0x70, 0x71, 0x75)
    await b.wr(0x70, 1)
    await b.wr(0x78, 0x40)
    for _ in range(2):
        await b.wr(0x03, 0xFF)
        await b.wr(0x1A, 0)
        await b.irq(0x08, 60)
        await b.rd(0x02, 0x71)
        await b.wr(0x1A, 1)
        await b.wr(0x70, 3)                                   # clear errors; the next one must show again
        await b.rd(0x70, 0x71)


@scenario
async def force_lock(b):
    """SC_FORCE_LOCK with no signal: the timestamps, then training on whatever is there."""
    await b.setup()
    await b.wr(0x1A, 0)
    await b.symbols(2.3)
    await b.wr(0x19, 1)
    await b.rd(0x02, 0x1C, 0x26, *range(0x28, 0x30))
    await b.irq(0x08, 40)
    await b.dump()


@scenario
async def debug_window(b):
    """Burst writes to the data port, auto-increment reads, and bursts across the no-increment address."""
    d = b.dut
    await b.setup()
    for addr, value in ((0x72, 0x20), (0x73, 0x10), (0x74, 0x12)):
        await b.wr(addr, value)
    for line in range(3):
        await b.wr(0x72, 0x20 + 8 * line)
        await spi_burst_write(d, 0x79, [(17 * i + 29 * line + 3) & 255 for i in range(8)])
        await b.wr(0x75, 4)
        await Timer(8, unit="us")
    await b.wr(0x72, 0x20)
    await b.wr(0x75, 3)
    await Timer(8, unit="us")
    for _ in range(3):
        await b.rd(*[0x76] * 8)
        await Timer(8, unit="us")
    await b.wr(0x75, 0)
    await spi_burst_write(d, 0x77, [0x34, 0x02])              # two registers
    await b.rd(0x77, 0x78)
    await spi_burst_write(d, 0x78, [0x05, 0xAB, 0xCD])        # 0x78, then the data port
    await b.rd(0x78, 0x7A, 0x7B)


@scenario
async def spi_framing(b):
    """Clocks with chip select high, broken-off frames, and a reset in the middle of a frame."""
    d = b.dut

    async def bits(value, n):
        for i in range(n):
            d.SPI_MOSI.value = value >> (n - 1 - i) & 1
            await Timer(50, unit="ns")
            d.SPI_SCK.value = 1
            await Timer(50, unit="ns")
            d.SPI_SCK.value = 0
        await Timer(50, unit="ns")

    await bits(0x3055, 16)                                    # chip select high: nothing happens
    await b.rd(0x30)
    for n in (3, 8, 12, 15):                                  # frame ends early
        d.HOST_CS.value = 0
        await bits(0x31AA >> (16 - n), n)
        d.HOST_CS.value = 1
        await Timer(500, unit="ns")
        await b.rd(0x31)
    d.HOST_CS.value = 0
    await bits(0x32, 8)
    d.RESETB.value = 0                                        # reset with chip select still low
    await Timer(200, unit="ns")
    await RisingEdge(d.IQ_CLK)
    await Timer(5, unit="ns")
    d.RESETB.value = 1
    await Timer(200, unit="ns")
    await bits(0x33A5, 16)
    d.HOST_CS.value = 1
    await Timer(500, unit="ns")
    await b.rd(0x32, 0x33, 0x34)


@scenario
async def levels(b):
    """Full scale, DC of both signs, no signal, and gain shifts that clip the combiner."""
    d = b.dut
    await b.setup()
    await b.wr(0x0C, 0x08)                                    # detector threshold with bit 11 set
    b.antennas(((127, 0), (127, 45), (127, 180), (127, 225)))
    await b.wr(0x0F, 0x07)
    await b.packet(weights=(0x7F, 0xFF) * 8, dump=True)
    b.antennas(((0, 0),) * 4)
    await b.wr(0x1A, 0)
    await b.symbols(6)
    await b.rd(0x02, 0x26)
    d.dc.value = 1
    for phase in (0, 180, 45, 225):
        b.antennas(((127, phase),) * 4)
        await b.symbols(2)
        b.antennas(((127, phase + 180),) * 4)
        await b.symbols(0.3)
    d.dc.value = 0
    await b.wr(0x1A, 1)
    await b.dump()


@scenario
async def source_and_probes(b):
    """The built-in source with and without RX_HOLD, and every debug-pin selection."""
    await b.setup()
    for ampl in (0x40, 0x41, 0x7F, 0xC0, 0xBF, 0x80):
        await b.wr(0x11, ampl)
        for mode in (3, 5, 7):
            await b.wr(0x10, mode)
            await b.symbols(0.15)
    await b.wr(0x1A, 0)                                       # not held: the source must switch off
    await b.symbols(0.3)
    await b.wr(0x1A, 1)
    await b.wr(0x10, 0)
    for sel in range(0x80):
        await b.wr(0x04, 0x80 | sel)
        await b.wr(0x06, 0x80 | sel)
        await b.symbols(0.02)
        await b.rd(0x05)
    for sel0, sel1 in ((0xB0, 0xB1), (0xC1, 0xC2), (0xD1, 0xD6), (0xF5, 0xF1), (0xF2, 0xE1)):
        await b.wr(0x04, sel0)
        await b.wr(0x06, sel1)
        await b.packet()


@scenario
async def back_to_back(b):
    """Packets without RX_HOLD between them, with the weights only for some."""
    await b.setup(timeout=10)
    await b.wr(0x1A, 0)
    for weights in (WEIGHTS, None, WEIGHTS2):
        await b.wr(0x03, 0xFF)
        await b.irq(0x02, 40)
        if weights:
            await spi_burst_write(b.dut, 0x30, weights)
            await b.wr(0x1E, 1)
        await b.rd(0x02, 0x1C, 0x1E, 0x71)
        await b.irq(0x08, 40)
        await b.rd(0x1C, 0x1E, 0x71)


@scenario
async def other_settings(b):
    """Settings and addresses no other scenario uses: threshold, hits, backdate, long delays, high debug addresses."""
    d = b.dut
    await b.setup()
    for hi, lo in ((0xFF, 0xFF), (0x55, 0x55), (0xAA, 0xAA)):     # every bit of the wide settings both ways
        for addr in (0x0C, 0x77):
            await spi_burst_write(d, addr, [hi, lo] if addr == 0x0C else [lo, hi])
        await b.rd(0x0C, 0x0D, 0x77, 0x78)
    for addr in (0x555550, 0x2AAAA8, 0x7FFFF0):
        for reg, shift in ((0x72, 0), (0x73, 8), (0x74, 16)):
            await b.wr(reg, addr >> shift & 0xFF)
        await spi_burst_write(d, 0x79, [(addr >> 3) + 37 * i & 0xFF for i in range(8)])
        await b.wr(0x75, 4)
        await Timer(8, unit="us")
        await b.wr(0x75, 1)
        await Timer(8, unit="us")
        await b.rd(*[0x76] * 8)
    for thr, hits, backdate, delay, trim, timeout in ((0x0055, 3, 3, 0x0AAA, 1, 26), (0x00AA, 1, 2, 0x0555, 2, 21)):
        await b.setup(timeout=timeout, trim=trim)
        for addr, value in ((0x0C, thr >> 8), (0x0D, thr & 0xFF), (0x0E, hits), (0x7B, backdate), (0x77, delay & 0xFF), (0x78, delay >> 8)):
            await b.wr(addr, value)
        await b.packet(dump=True)
