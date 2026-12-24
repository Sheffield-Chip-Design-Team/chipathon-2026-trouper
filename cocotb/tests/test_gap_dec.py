"""Classification bench for mutant 906 (TOPLEVEL=sd_decimator_poly)."""
import numpy as np
import cocotb
from cocotb.clock import Clock
import test_decimator_golden as G
from gap_chain_model import hb2_presat
from sim.models.decimator import _cic_r16_int8, _hb1

def _sq(n, half, phase=0):
    k = (np.arange(n) + phase) // half
    return (k % 2 == 0).astype(np.uint8)

@cocotb.test()
async def test_906_fullscale_square_waves(dut):
    """Full-scale 1-bit square waves (runs of ones / zeros, i.e. a hard-overloaded
    SX1257 modulator) at 125 / 62.5 / 25 / 2.5 kHz. HB2's pre-clip value reaches
    about -150, so the negative clip must fire; RTL must equal the bit-true model."""
    cocotb.start_soon(Clock(dut.clk_32m, G.CLK_NS, unit="ns").start())
    n_bits = G.N_OUT * G.R
    halves = (128, 256, 640, 6400)
    bits_i = [_sq(n_bits, h) for h in halves]
    bits_q = [_sq(n_bits, h, h // 2) for h in halves]
    rtl, _ = await G._run(dut, bits_i, bits_q)
    pres = []
    for b in bits_i + bits_q:
        pm = np.concatenate([np.ones(G.LEAD_BITS), 2.0 * b - 1.0])
        pres.append(min(hb2_presat(np.asarray(_hb1(_cic_r16_int8(pm))))[G.WARMUP:]))
    dut._log.info(f"906: model HB2 pre-clip minima per stream {pres}; rtl minima {[min(s[G.WARMUP:]) for s in rtl]} maxima {[max(s[G.WARMUP:]) for s in rtl]}")
    assert min(pres) < -128, "stimulus does not reach the negative clip"
    G._check_exact(rtl, bits_i + bits_q, "fullscale-square")
