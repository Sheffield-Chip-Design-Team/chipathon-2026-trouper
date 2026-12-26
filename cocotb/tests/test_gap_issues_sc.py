"""Contract test for an open sc_detector issue (2026-12 gap review); TOPLEVEL=sc_detector.
known_issue: fails on the current RTL, see reports/verification-gap-review-2026-12.md."""
import cocotb
from cocotb.clock import Clock
from known_issue import known_issue
from test_gap_sc import _reset, _symbols, _noise_pair


@known_issue(r"^false hit/lock with SC_THR=0x1000: \[1, 1, 1, 1, 1, 1\]")
async def issue_sc_thr_upper_bits_not_ignored(dut):
    """SC_THR above 0x0FFF must not behave as a LOWER threshold. Current RTL uses only
    bits 11:0, so 0x1000 acts as threshold 0 and every symbol of uncorrelated noise hits."""
    cocotb.start_soon(Clock(dut.clk, 31.25, unit="ns").start())
    await _reset(dut, 7, 1, 0x1000)
    res = await _symbols(dut, 6, 256, _noise_pair(11))
    hits = [r["hit"] for r in res]
    dut._log.info(f"SC_THR=0x1000 on uncorrelated noise: hits per symbol {hits}, lock={res[-1]['lock']}")
    assert not any(hits) and res[-1]["lock"] == 0, f"false hit/lock with SC_THR=0x1000: {hits}"
