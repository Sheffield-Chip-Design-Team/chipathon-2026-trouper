"""Classification bench for mutant 1105 (TOPLEVEL=remod_golden wrapper: sd_remod)."""
import numpy as np
import cocotb
from cocotb.clock import Clock
import test_remod_golden as G
from sim.models.sd_remod import production_stream

@cocotb.test()
async def test_1105_clipped_high_input(dut):
    """int8 input clipped at +127/-128 for 64-sample half periods (a 3.9 kHz
    full-scale square: what a clipping MRC combiner with REMOD_BACKOFF_SHIFT=0
    produces). Interpolator even phase = 511 > feedback 508, so integrator 1
    creeps +3/clk to the +4095 clamp. Every output bit must match the model."""
    cocotb.start_soon(Clock(dut.clk, G.CLK_NS, unit="ns").start())
    x = np.tile(np.r_[np.full(64, 127), np.full(64, -128)], 4).astype(float)
    await G._run_and_diff(dut, "clipped square", *production_stream(x + 1j * x))

@cocotb.test()
async def test_1105_backoff1_and_bringup_levels_info(dut):
    """Same shape at +-64 (bring-up clamp / backoff>=1): must match on both."""
    cocotb.start_soon(Clock(dut.clk, G.CLK_NS, unit="ns").start())
    x = np.tile(np.r_[np.full(64, 64), np.full(64, -64)], 3).astype(float)
    await G._run_and_diff(dut, "square 64", *production_stream(x + 1j * x))
