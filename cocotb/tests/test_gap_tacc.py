"""Classification bench for mutant 710 (TOPLEVEL=training_acc)."""
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, RisingEdge
A = 90                       # documented ~90-count AGC operating point per rail
INT32_MIN = -(1 << 31)

def _s(h):
    try: return h.value.to_signed()
    except AttributeError: return h.value.signed_integer

@cocotb.test()
async def test_710_antiphase_pair_clamps_negative(dut):
    """SF12/BW125, TACC_WINDOW_SYMS=15, TACC_FILT=0. Antennas 0 and 1 carry the
    same signal in antiphase at (+-90,+-90): Z_01 += -16200 per sample and passes
    -2^31 at sample 132,563 of the 245,760-sample window. Must clamp at INT32_MIN
    and never turn positive."""
    cocotb.start_soon(Clock(dut.clk, 31.25, unit="ns").start())
    dut.rst_n.value = 0
    for n in ("iq_valid","sc_lock","noise_trig","timing_ref","blk_mode","filt_en"):
        getattr(dut, n).value = 0
    dut.sf.value = 12; dut.sample_shift.value = 2; dut.tacc_window_syms.value = 15
    dut.raw_i0.value = A; dut.raw_q0.value = A
    dut.raw_i1.value = (-A) & 0xFF; dut.raw_q1.value = (-A) & 0xFF
    for n in ("raw_i2","raw_q2","raw_i3","raw_q3"): getattr(dut, n).value = 0
    await ClockCycles(dut.clk, 5); dut.rst_n.value = 1; await ClockCycles(dut.clk, 3)
    dut.noise_trig.value = 1; await RisingEdge(dut.clk); dut.noise_trig.value = 0
    await ClockCycles(dut.clk, 3)
    N = 134_000
    worst = None
    for n in range(1, N + 1):
        dut.iq_valid.value = 1; await RisingEdge(dut.clk); dut.iq_valid.value = 0
        await ClockCycles(dut.clk, 63)
        if n % 64 == 0 or n > 132_400:
            v = _s(dut.Zpair_i0)
            if v > 0 and worst is None:
                worst = (n, v)
    final = _s(dut.Zpair_i0); nacc = int(dut.n_acc.value); zd = int(dut.Zdiag_0.value)
    dut._log.info(f"710: n_acc={nacc} Zpair_i0={final} Zdiag_0={zd} first_positive={worst} done={int(dut.training_done.value)}")
    assert nacc == N, f"bench dropped samples: n_acc={nacc}"
    assert worst is None, f"Zpair_i0 turned positive ({worst[1]}) at sample {worst[0]}: sign-inverted Z_01"
    assert final == INT32_MIN, f"Zpair_i0={final}, expected clamp at {INT32_MIN}"
