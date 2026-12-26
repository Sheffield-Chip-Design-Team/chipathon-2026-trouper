"""classify/io: pin-driven tests for mutants 516 305 306 507 508 513 518 (psram_ops TB + extended pin-only PSRAM model)."""
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, FallingEdge, ReadOnly, Timer, Edge
from cocotb.utils import get_sim_time
from test_trouper_top import CLK_NS, SCK_HALF, spi_read, spi_write, _spi_byte

def I(s): return int(s.value)

async def boot(dut, psram=True):
    cocotb.start_soon(Clock(dut.IQ_CLK, CLK_NS, unit="ns").start())
    dut.HOST_CS.value = 1; dut.SPI_MOSI.value = 0; dut.SPI_SCK.value = 0
    dut.IQ_DATA_I.value = 0; dut.IQ_DATA_Q.value = 0; dut.RESETB.value = 0
    await Timer(4 * CLK_NS, unit="ns"); dut.RESETB.value = 1
    await Timer(8 * CLK_NS, unit="ns")
    if psram:
        await spi_write(dut, 0x70, 1)
        await Timer(6000, unit="ns")

async def dbg_wait(dut):
    for _ in range(200):
        if not (await spi_read(dut, 0x75)) & 0x80:
            return
    raise AssertionError("DBG_BUSY never cleared")

async def dbg_addr(dut, a):
    await spi_write(dut, 0x72, a & 0xFF); await spi_write(dut, 0x73, (a >> 8) & 0xFF); await spi_write(dut, 0x74, (a >> 16) & 0x7F)

async def dbg_write(dut, a, data):
    await dbg_addr(dut, a)
    for b in data: await spi_write(dut, 0x79, b)
    await dbg_wait(dut); await spi_write(dut, 0x75, 0x04); await dbg_wait(dut)

async def dbg_read(dut, a):
    await dbg_addr(dut, a)
    await dbg_wait(dut); await spi_write(dut, 0x75, 0x01); await dbg_wait(dut)
    return [await spi_read(dut, 0x76) for _ in range(8)]

PAT = [0x12, 0x34, 0x56, 0x78, 0x9A, 0xBC, 0xDE, 0xF1]
PAT2 = [0x0F, 0xED, 0xCB, 0xA9, 0x87, 0x65, 0x43, 0x21]

@cocotb.test()
async def t_init_roundtrip(dut):
    """507/508: after the chip's own init sequence the PSRAM must accept a debug write and return it.
    Model state at start is set by plusargs (COLD=1: datasheet s.7, reset required after power-up)."""
    await boot(dut)
    st = await spi_read(dut, 0x71)
    assert st & 0x08, f"INIT_DONE not set (0x71=0x{st:02X})"
    await dbg_write(dut, 0xC000, PAT)
    got = await dbg_read(dut, 0xC000)
    dut._log.info(f"IOLOG roundtrip got={[hex(x) for x in got]}")
    assert got == PAT, f"debug readback mismatch: {[hex(x) for x in got]}"

@cocotb.test()
async def t_write_burst_length(dut):
    """516: every burst the model sees while capture runs has exactly the right number of SCK pulses
    (24 for a write). An extra or missing pulse still leaves the data intact in the model, so count bursts."""
    await boot(dut)
    t0, w0 = I(dut.u_psram.ntrunc), I(dut.u_psram.nwr)
    await Timer(200_000, unit="ns")
    t1, w1 = I(dut.u_psram.ntrunc), I(dut.u_psram.nwr)
    assert w1 - w0 >= 50, f"only {w1 - w0} write bursts seen"
    assert t1 == t0, f"{t1 - t0} of {w1 - w0} bursts have the wrong number of SCK pulses"

@cocotb.test()
async def t_trim_dbg(dut):
    """513: PSRAM_RD_TRIM=n delays the debug-read capture by exactly n SCK cycles.
    Suite gap_psram_trim runs it with TRIM=1..4, default 3 (default here: n=0, no delay): a board round-trip delay of n cycles must be exactly compensated by trim=n."""
    n = int(cocotb.plusargs.get("TRIMN", 0))
    await boot(dut)
    await dbg_write(dut, 0xC000, PAT)
    await dbg_write(dut, 0xC008, PAT2)
    await spi_write(dut, 0x7A, n)
    got = await dbg_read(dut, 0xC000)
    dut._log.info(f"IOLOG trim={n} got={[hex(x) for x in got]}")
    assert got == PAT, f"trim={n} with {n}-cycle round trip: {[hex(x) for x in got]}"

@cocotb.test()
async def t_rst_midframe(dut):
    """305: RESETB pulsed while HOST_CS is low mid-frame must clear the SPI frame state:
    a complete write frame clocked after reset release (CS still low) is parsed from its first bit."""
    await boot(dut, psram=False)
    assert await spi_read(dut, 0x77) == 0xDC and await spi_read(dut, 0x78) == 0x05
    dut.HOST_CS.value = 0
    await Timer(SCK_HALF, unit="ns")
    await _spi_byte(dut, 0x77)                 # write command, addr 0x77
    for bit in (1, 0, 1, 0):                   # half a data byte
        dut.SPI_MOSI.value = bit
        await Timer(SCK_HALF, unit="ns"); dut.SPI_SCK.value = 1
        await Timer(SCK_HALF, unit="ns"); dut.SPI_SCK.value = 0
    await Timer(200, unit="ns")
    dut.RESETB.value = 0
    await Timer(8 * CLK_NS, unit="ns")
    dut.RESETB.value = 1
    await Timer(16 * CLK_NS, unit="ns")
    await _spi_byte(dut, 0x78)                 # fresh frame after reset, CS never toggled
    await _spi_byte(dut, 0x5A)
    await Timer(SCK_HALF, unit="ns")
    dut.HOST_CS.value = 1
    await Timer(1000, unit="ns")
    a = await spi_read(dut, 0x77); b = await spi_read(dut, 0x78)
    dut._log.info(f"IOLOG rst_midframe 0x77=0x{a:02X} 0x78=0x{b:02X}")
    assert a == 0xDC, f"0x77 corrupted after reset: 0x{a:02X}"
    assert b == 0x5A, f"post-reset frame not parsed from bit 0: 0x78=0x{b:02X}"

@cocotb.test()
async def t_sck_cs_high(dut):
    """306: SCK/MOSI traffic for another device (HOST_CS high) must not write or pop anything;
    also a frame aborted by CS rising right after the 15th edge."""
    await boot(dut, psram=False)
    for _ in range(3):
        await _spi_byte(dut, 0x77); await _spi_byte(dut, 0xA5); await _spi_byte(dut, 0x3C)
    await Timer(1000, unit="ns")
    # aborted frame: 15 edges then CS high, then one more SCK edge with CS high
    dut.HOST_CS.value = 0
    await Timer(SCK_HALF, unit="ns")
    await _spi_byte(dut, 0x78)
    for bit in (1, 1, 1, 1, 0, 0, 0):
        dut.SPI_MOSI.value = bit
        await Timer(SCK_HALF, unit="ns"); dut.SPI_SCK.value = 1
        await Timer(SCK_HALF, unit="ns"); dut.SPI_SCK.value = 0
    await Timer(2, unit="ns")
    dut.HOST_CS.value = 1
    await Timer(2, unit="ns")
    dut.SPI_MOSI.value = 1
    dut.SPI_SCK.value = 1
    await Timer(SCK_HALF, unit="ns"); dut.SPI_SCK.value = 0
    await Timer(1000, unit="ns")
    a = await spi_read(dut, 0x77); b = await spi_read(dut, 0x78)
    dut._log.info(f"IOLOG sck_cs_high 0x77=0x{a:02X} 0x78=0x{b:02X}")
    assert (a, b) == (0xDC, 0x05)

@cocotb.test()
async def t_owner_sck(dut):
    """518: QSPI_OWNER asked for at every phase of the 64-cycle capture period, with a debug read just started. A running
    transfer ends first. The last clock pulse of a transfer comes with CE# already high; it may fall on the very clock of
    the hand-over, at full width. After that PSRAM_SCK stays low until ownership is given back."""
    await boot(dut)
    p, bad, n = dut.u_dut.u_psram, [], {"handed": 0, "reads": 0, "last": 0}
    async def count(sig, name):
        while True:
            await RisingEdge(sig)
            n[name] += 1
            if name == "handed": n["at"] = get_sim_time("ps")
    async def mon():
        while True:
            await RisingEdge(dut.psram_sck)
            t = get_sim_time("ps")
            await ReadOnly()
            if I(p.qspi_owner_eff):
                late, ce = t - n["at"], I(dut.psram_ce_n)
                await FallingEdge(dut.psram_sck)
                n["last"] += 1
                if late or not ce or get_sim_time("ps") - t != CLK_NS * 500: bad.append((late, ce, get_sim_time("ps") - t))
    for c in (count(p.qspi_owner_eff, "handed"), count(p.dbg_rd_trig, "reads"), mon()): cocotb.start_soon(c)
    phases = range(0, 70, 3)
    for ph in phases:
        while not I(p.iq_valid): await RisingEdge(dut.IQ_CLK)
        await Timer(ph * CLK_NS + 3, unit="ns")
        read = cocotb.start_soon(spi_write(dut, 0x75, 0x01))
        await spi_write(dut, 0x70, 0x09)
        await read
        await Timer(70 * CLK_NS, unit="ns")
        await spi_write(dut, 0x70, 0x01)
        await Timer(140 * CLK_NS, unit="ns")
    dut._log.info(f"IOLOG owner_sck {n} bad={bad}")
    assert n["handed"] == n["reads"] == len(phases), f"the hand-over or the read did not happen: {n}"
    assert not bad, f"(ps after the hand-over, CE#, width): {bad[:8]}"
