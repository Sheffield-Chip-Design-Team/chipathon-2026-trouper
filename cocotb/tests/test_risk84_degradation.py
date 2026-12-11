"""Assessment-only RTL/model differential, via sc_timing_golden's Makefile.

make COCOTB_TEST_MODULES=test_risk84_degradation
No PSRAM RTL is changed: inject the clean/faulty pairs from its traced map.
"""
import cocotb
import numpy as np
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge, Timer

from sim.sims.risk84_degradation import waveforms, paired_hits, first_lock


async def run_pairs(dut, xi, xq, sf, shift, windows, fault):
    for name in ["iq_valid", "delayed_valid", "sc_clr", "sc_lock_force",
                 "sc_lock_sync", "cur_i0", "cur_q0", "del_i0", "del_q0"]:
        getattr(dut, name).value = 0
    dut.sf.value = sf
    dut.sample_shift.value = shift
    dut.sc_thr.value = 0x1CC
    dut.sc_hits_req.value = 2
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 5)
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1
    m = 1 << (sf + shift)
    for n in range(1, windows * m + 1):
        await FallingEdge(dut.clk)
        dut.iq_valid.value = 1
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")
        dut.iq_valid.value = 0
        await ClockCycles(dut.clk, 43)
        await Timer(1, unit="ns")
        cur = n + m + 1
        delayed = n + 1 - int(fault and n <= m)
        dut.cur_i0.value = int(xi[cur]) & 255
        dut.cur_q0.value = int(xq[cur]) & 255
        dut.del_i0.value = int(xi[delayed]) & 255
        dut.del_q0.value = int(xq[delayed]) & 255
        dut.delayed_valid.value = 1
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")
        dut.delayed_valid.value = 0
        await ClockCycles(dut.clk, 19)
        await Timer(1, unit="ns")
        if int(dut.sc_lock.value):
            return True, int(dut.timing_ref.value)
    await ClockCycles(dut.clk, 192)
    await Timer(1, unit="ns")
    return (True, int(dut.timing_ref.value)) if int(dut.sc_lock.value) else (False, None)


@cocotb.test()
async def test_paired_gap_decisions(dut):
    cocotb.start_soon(Clock(dut.clk, 31.25, unit="ns").start())
    cases = 0
    for shift in [1, 2]:
        for onset in [-4.75, -1, 0, .25]:
            for snr in [-2, 6]:
                sf = 7
                xi, xq, windows = waveforms(np.random.default_rng(8400 + cases),
                                            sf, shift, onset, snr, 1)
                paired = paired_hits(xi, xq, sf, shift, windows)
                for fault in [False, True]:
                    w = first_lock(paired[int(fault)])[0]
                    expected = (False, None) if w < 0 else (True, (int(w)+1-3)*(1 << (sf+shift))+1)
                    actual = await run_pairs(dut, xi[0], xq[0], sf, shift, windows, fault)
                    assert actual == expected, (shift, onset, snr, fault, expected, actual)
                    cases += 1
                dut._log.info("BW=%d onset=%s SNR=%s clean/fault decisions match RTL (%d cases)",
                              500//(1 << shift), onset, snr, cases)
