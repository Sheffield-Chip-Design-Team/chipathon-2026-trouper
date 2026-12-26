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


@cocotb.test()
async def test_708_noise_abort_leaves_nothing_behind(dut):
    """A packet lock cancels a noise window at every clock phase of a sample. The sample still in the pipeline belongs to
    the cancelled window: the packet's Z must be exactly that of its own samples, and training must end once, on time.
    Phase 63 is left out: cancelling takes one clock more than a plain start, so a lock one clock before a sample misses
    that one sample (n_acc one short, harmless). TIMING_REF is the window's first sample."""
    cocotb.start_soon(Clock(dut.clk, 31.25, unit="ns").start())

    async def sample(level, clocks=64):
        for n in ("raw_i0", "raw_q0", "raw_i1", "raw_q1", "raw_i2", "raw_q2", "raw_i3", "raw_q3"):
            getattr(dut, n).value = level
        dut.iq_valid.value = 1
        await RisingEdge(dut.clk)
        dut.iq_valid.value = 0
        await ClockCycles(dut.clk, clocks - 1)

    bad, aborts = [], 0
    for phase in range(1, 63):
        dut.rst_n.value = 0
        for n in ("iq_valid", "sc_lock", "noise_trig", "timing_ref", "blk_mode", "filt_en"):
            getattr(dut, n).value = 0
        dut.sf.value = 3; dut.sample_shift.value = 0; dut.tacc_window_syms.value = 8   # 64 samples
        await ClockCycles(dut.clk, 5); dut.rst_n.value = 1; await ClockCycles(dut.clk, 3)
        dut.noise_trig.value = 1; await RisingEdge(dut.clk); dut.noise_trig.value = 0
        await ClockCycles(dut.clk, 3)
        for _ in range(5):
            await sample(90)
        await sample(90, phase)
        dut.timing_ref.value = 6           # the packet's window starts with the next sample
        dut.sc_lock.value = 1
        for _ in range(64 - phase):
            await RisingEdge(dut.clk)
            aborts += int(dut.noise_abort.value)
        for _ in range(64):
            await sample(10)
        await ClockCycles(dut.clk, 64)
        got = [int(getattr(dut, f"Zdiag_{k}").value) for k in range(4)] + [_s(getattr(dut, f"Zpair_i{k}")) for k in range(6)]
        if got != [64 * 200] * 10 or int(dut.n_acc.value) != 64 or not int(dut.training_done_pkt.value):
            bad.append((phase, got[0], int(dut.n_acc.value), int(dut.training_done_pkt.value)))
    dut._log.info(f"708: aborts seen={aborts} bad phases={bad}")
    assert aborts >= 60, "the noise window was not being cancelled"
    assert not bad
