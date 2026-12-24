"""Characterisation of the timing-window mutants 109 / 110 / 133 (differences are logged, verdicts in the report)."""
import os
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import Timer, RisingEdge
from cocotb.utils import get_sim_time
from test_trouper_top import spi_read, spi_write, release_rx_hold, CLK_NS, SCK_HALF
from test_noise_trig import _noise_or_cw_driver, _StimMode
from gap_common import SYM_NS, n_acc

started = {}
async def begin(dut):
    cocotb.start_soon(Clock(dut.IQ_CLK, CLK_NS, unit="ns").start())
    cocotb.start_soon(_noise_or_cw_driver(dut, _StimMode()))
    dut.RESETB.value = 1
    await Timer(2, unit="ns")

async def rst(dut):
    dut.HOST_CS.value = 1; dut.SPI_MOSI.value = 0; dut.SPI_SCK.value = 0
    dut.ARRAY_ACQ_N_IN.value = 1
    await RisingEdge(dut.IQ_CLK)
    await Timer(3, unit="ns")
    dut.RESETB.value = 0
    await Timer(4 * CLK_NS, unit="ns")
    dut.RESETB.value = 1
    await Timer(8 * CLK_NS, unit="ns")
    await spi_read(dut, 0x00)
    await spi_write(dut, 0x09, 7)
    await spi_write(dut, 0x0A, 0)

async def fall_after(dut, clks):
    await Timer(clks * CLK_NS + 1, unit="ns")
    dut.ARRAY_ACQ_N_IN.value = 0

@cocotb.test()
async def t133_peer_edge_vs_rx_hold_release(dut):
    """ARRAY_ACQ_N falls k clk after the last SCK edge of the RX_HOLD-release write."""
    await begin(dut)
    locks = []
    for k in range(0, 14):
        await rst(dut)
        await spi_write(dut, 0x18, 0x01)                  # ARRAY_SYNC_EN
        await spi_write(dut, 0x03, 0xFF)
        dut.HOST_CS.value = 0
        await Timer(SCK_HALF, unit="ns")
        word = (0x1A << 8) | 0x00
        for bit in range(15, -1, -1):
            dut.SPI_MOSI.value = (word >> bit) & 1
            await Timer(SCK_HALF, unit="ns"); dut.SPI_SCK.value = 1
            if bit == 0: cocotb.start_soon(fall_after(dut, k))
            await Timer(SCK_HALF, unit="ns"); dut.SPI_SCK.value = 0
        await Timer(SCK_HALF, unit="ns"); dut.HOST_CS.value = 1
        await Timer(40 * CLK_NS, unit="ns")
        irq = await spi_read(dut, 0x02)
        locks.append(1 if irq & 1 else 0)
    dut._log.info(f"133: lock accepted for pad-fall offset k=0..13 clk after RX_HOLD-release write: {locks}")

async def noise_run(dut, psram):
    await rst(dut)
    if psram:
        await spi_write(dut, 0x0C, 0x7F)                  # high SC threshold: detector live, no hits
    await spi_write(dut, 0x18, 0x01)
    await release_rx_hold(dut)
    if psram:
        await spi_write(dut, 0x70, 0x01)
        for _ in range(500):
            await Timer(8 * CLK_NS, unit="ns")
            if (await spi_read(dut, 0x71)) & 0x08: break
        await Timer(3 * SYM_NS, unit="ns")
    await spi_write(dut, 0x03, 0xFF)
    await spi_write(dut, 0x1F, 0x01)

@cocotb.test()
async def t109_noise_ready_latency(dut):
    """clk cycles from training_done to the NOISE_READY set pulse, SC detector dead (PSRAM off) and live."""
    await begin(dut)
    u = dut.u_dut
    res = {}
    for psram in (0, 1):
        await noise_run(dut, psram)
        await RisingEdge(u.noise_window_draining)
        n = 0
        while int(u.sigma2_valid_r.value) == 0 and n < 40000:
            await RisingEdge(dut.IQ_CLK); n += 1
        was = int(u.noise_sc_was_active.value)
        await Timer(20 * CLK_NS, unit="ns")
        irq = await spi_read(dut, 0x02)
        res[psram] = (n, irq, await n_acc(dut))
    dut._log.info(f"109: (clk from drain start to verdict, IRQ_STATUS, N_ACC)  SC dead: {res[0]}  SC live: {res[1]}")
    assert res[0][1] & 0x10 and res[1][1] & 0x10

@cocotb.test()
async def t110_peer_lock_at_verdict(dut):
    """A peer lock (ARRAY_ACQ_N) arriving d clk after the noise drain starts: NOISE_READY vs what Z holds."""
    await begin(dut)
    u = dut.u_dut
    out = []
    for d in range(int(os.environ.get("D0", "64")), int(os.environ.get("D1", "73"))):
        await noise_run(dut, 0)
        await RisingEdge(u.noise_window_draining)
        for _ in range(d): await RisingEdge(dut.IQ_CLK)
        await Timer(1, unit="ns")
        dut.ARRAY_ACQ_N_IN.value = 0
        lock_at_verdict = None
        for _ in range(40):
            await RisingEdge(dut.IQ_CLK)
        await Timer(64 * 40 * CLK_NS, unit="ns")
        irq = await spi_read(dut, 0x02)
        na = await n_acc(dut)
        out.append((d, (irq >> 4) & 1, irq & 1, na))
    dut._log.info("110: (d, NOISE_READY, SC_LOCK, N_ACC read after)  " + " ".join(str(o) for o in out))
