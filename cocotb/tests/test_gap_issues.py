"""Contract tests for open RTL issues found in the 2026-12 verification gap review.

Each test asserts the INTENDED behaviour and is marked known_issue: it fails on the
current RTL (that failure is the reproduction) and turns into an unexpected pass when
the issue is fixed, at which point drop the marker and move the test to gap_ctrl.
See reports/verification-gap-review-2026-12.md for the issue each one belongs to.
"""
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, Timer
from known_issue import known_issue
from test_trouper_top import CLK_NS, spi_read, spi_write, spi_burst_write
from test_bypass_e2e import _reset_and_lock
from gap_common import n_acc
import test_gap_latency as LAT

SYM_CLK = 256 * 64


async def _wait(dut, f, n, tag):
    for _ in range(n):
        await RisingEdge(dut.IQ_CLK)
        if f():
            return
    assert False, f"timeout waiting for {tag}"


@known_issue(r"^W_PENDING still 1 after an accepted W_COMMIT")
async def issue_w_pending_clears_after_commit(dut):
    """PACKET_STATUS.W_PENDING must drop once W_COMMIT is accepted, and read 0 in IDLE.
    Current RTL: stays 1 after the commit and after the packet ends."""
    t = dut.u_dut
    await _reset_and_lock(dut, mode=0, ant_mask=0xF, tag="wp", pkt_timeout_syms=20)
    await _wait(dut, lambda: int(t.training_done_pkt.value), 20 * SYM_CLK, "training_done")
    await spi_burst_write(dut, 0x30, [0x11] * 16)
    await spi_write(dut, 0x1E, 1)
    after_commit = await spi_read(dut, 0x1C)
    await _wait(dut, lambda: not int(t.packet_active.value), 40 * SYM_CLK, "packet end")
    idle = await spi_read(dut, 0x1C)
    dut._log.info(f"PACKET_STATUS after commit=0x{after_commit:02X} idle=0x{idle:02X}")
    assert after_commit & 0x40, "premise: commit accepted (W_VALID)"
    assert not after_commit & 0x20, "W_PENDING still 1 after an accepted W_COMMIT"
    assert not idle & 0x20, "W_PENDING still 1 in IDLE"


@known_issue(r"NOISE_READY=1 but N_ACC is not the noise window: \[\(69, \d+\), \(70, \d+\), \(71, \d+\), \(72, \d+\)\]")
async def issue_noise_ready_only_on_full_measurement(dut):
    """NOISE_READY must not be raised when the noise window was pre-empted by a lock.
    Current RTL: a peer lock 69-72 clocks after the drain starts leaves NOISE_READY=1
    while N_ACC holds 45 samples of the new packet instead of the 2048-sample noise sum."""
    await LAT.begin(dut)
    u = dut.u_dut
    bad = []
    for d in range(64, 73):
        await LAT.noise_run(dut, 0)
        await RisingEdge(u.noise_window_draining)
        for _ in range(d):
            await RisingEdge(dut.IQ_CLK)
        await Timer(1, unit="ns")
        dut.ARRAY_ACQ_N_IN.value = 0
        await Timer((40 + 64 * 40) * CLK_NS, unit="ns")
        irq = await spi_read(dut, 0x02)
        na = await n_acc(dut)
        if (irq & 0x10) and na != 2048:
            bad.append((d, na))
    dut._log.info(f"NOISE_READY set with a partial accumulator at (offset clk, N_ACC): {bad}")
    assert not bad, f"NOISE_READY=1 but N_ACC is not the noise window: {bad}"


@known_issue(r"^out-of-range SF_CFG accepted: \{0: 0, 6: 6, 13: 13, 15: 15\}")
async def issue_sf_cfg_out_of_range_rejected(dut):
    """SF_CFG outside 7..12 must be rejected or clamped. Current RTL stores 0..15 as written."""
    cocotb.start_soon(Clock(dut.IQ_CLK, CLK_NS, unit="ns").start())
    dut.HOST_CS.value = 1; dut.SPI_MOSI.value = 0; dut.SPI_SCK.value = 0
    dut.IQ_DATA_I.value = 0; dut.IQ_DATA_Q.value = 0; dut.ARRAY_ACQ_N_IN.value = 1
    dut.RESETB.value = 0
    await Timer(4 * CLK_NS, unit="ns"); dut.RESETB.value = 1
    await Timer(8 * CLK_NS, unit="ns")
    got = {}
    for v in (0, 6, 13, 15):
        await spi_write(dut, 0x09, v)
        got[v] = (await spi_read(dut, 0x09)) & 0x0F
    dut._log.info(f"SF_CFG write -> readback: {got}")
    assert all(7 <= r <= 12 for r in got.values()), f"out-of-range SF_CFG accepted: {got}"
