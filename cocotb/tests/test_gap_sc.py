"""Classification benches for mutants 604 and 610 (TOPLEVEL=sc_detector)."""
import random
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, RisingEdge, ReadOnly

def _s(h):
    try: return h.value.to_signed()
    except AttributeError: return h.value.signed_integer

async def _reset(dut, sf, shift, thr, filt=0, hits=0):
    dut.rst_n.value = 0
    for n in ("iq_valid","delayed_valid","cur_i0","cur_q0","del_i0","del_q0","sc_clr","sc_lock_force","sc_lock_sync"):
        getattr(dut, n).value = 0
    dut.sf.value = sf; dut.sample_shift.value = shift; dut.filt_en.value = filt
    dut.sc_thr.value = thr; dut.sc_hits_req.value = hits
    await ClockCycles(dut.clk, 5); dut.rst_n.value = 1; await ClockCycles(dut.clk, 3)

async def _samp(dut, ci, cq, di, dq):
    dut.cur_i0.value = ci & 0xFF; dut.cur_q0.value = cq & 0xFF
    dut.del_i0.value = di & 0xFF; dut.del_q0.value = dq & 0xFF
    dut.iq_valid.value = 1; dut.delayed_valid.value = 1
    await RisingEdge(dut.clk)
    dut.iq_valid.value = 0; dut.delayed_valid.value = 0
    await ClockCycles(dut.clk, 44)

async def _symbols(dut, nsym, M, gen):
    """gen(k) -> (ci,cq,di,dq). Returns per-symbol (hit, eval snapshot)."""
    res = []
    for s in range(nsym):
        for k in range(M):
            await _samp(dut, *gen(s * M + k))
        await ClockCycles(dut.clk, 260)
        await ReadOnly()
        res.append(dict(hit=int(dut.sc_hit_hold.value), lock=int(dut.sc_lock.value),
                        E0cur=_s(dut.eval_E0cur), E0del=_s(dut.eval_E0del),
                        ci=_s(dut.eval_ci0), cq=_s(dut.eval_cq0)))
        await RisingEdge(dut.clk)
    return res

# ------------------------------------------------------------------ 604
def _noise_pair(seed, amp=60):
    r = random.Random(seed)
    def g(k):
        return (r.randint(-amp, amp), r.randint(-amp, amp), r.randint(-amp, amp), r.randint(-amp, amp))
    return g

def _partial(seed, amp=60, namp=0):
    """cur = s + n1, del = s + n2  (repeated preamble + independent noise)."""
    r = random.Random(seed)
    def g(k):
        si, sq = r.randint(-amp, amp), r.randint(-amp, amp)
        n = [r.randint(-namp, namp) for _ in range(4)]
        return (si + n[0], sq + n[1], si + n[2], sq + n[3])
    return g

@cocotb.test()
async def test_604_thr0800_rejects_uncorrelated(dut):
    """SC_THR=0x0800 (needs |C|^2/(Ecur*Edel) >= 0.5). Independent cur/del noise
    must never hit/lock. Mutant drops bit 11 -> threshold 0 -> every symbol hits."""
    cocotb.start_soon(Clock(dut.clk, 31.25, unit="ns").start())
    await _reset(dut, 7, 1, 0x0800)
    res = await _symbols(dut, 6, 256, _noise_pair(11))
    dut._log.info(f"604 noise thr=0x800: {res}")
    assert not any(r["hit"] for r in res) and res[-1]["lock"] == 0, f"false hit/lock on uncorrelated noise: {res}"

@cocotb.test()
async def test_604_thr0800_snr_selectivity(dut):
    """Same threshold: a clean repeated symbol locks; a 0 dB-SNR repetition
    (rho^2 ~ 0.25 < 0.5) must NOT hit. Shows 0x0800 is a usable, meaningful setting."""
    cocotb.start_soon(Clock(dut.clk, 31.25, unit="ns").start())
    await _reset(dut, 7, 1, 0x0800)
    res = await _symbols(dut, 3, 256, _partial(5, 60, 0))
    dut._log.info(f"604 clean thr=0x800: {res}")
    assert res[-1]["lock"] == 1, "clean preamble did not lock at SC_THR=0x0800"
    await _reset(dut, 7, 1, 0x0800)
    res = await _symbols(dut, 6, 256, _partial(6, 40, 40))
    dut._log.info(f"604 0dB thr=0x800: {res}")
    assert not any(r["hit"] for r in res), f"hit at ~0 dB SNR with SC_THR=0x0800: {res}"

@cocotb.test()
async def test_604_thr0fff_info(dut):
    """Informational: does a perfectly clean preamble still lock at 0x0FFF / 0x0C00?"""
    cocotb.start_soon(Clock(dut.clk, 31.25, unit="ns").start())
    out = {}
    for thr in (0x0C00, 0x0F00, 0x0FFF):
        await _reset(dut, 7, 1, thr)
        res = await _symbols(dut, 3, 256, _partial(5, 60, 0))
        out[hex(thr)] = res[-1]["lock"]
    dut._log.info(f"604 INFO clean-preamble lock vs thr: {out}")

# ------------------------------------------------------------------ 610
@cocotb.test()
async def test_610_overdrive_level_step(dut):
    """Reset SC_THR. Delayed symbol at (80,80) [E=3200], current symbol at
    (100,100) [E=5000 > 4095 -> sat13 clamps to 4095], perfectly correlated.
    Original: hit+lock. Mutant: eval_E0cur wraps to 5000-8192=-3192, E product
    negative -> hit suppressed."""
    cocotb.start_soon(Clock(dut.clk, 31.25, unit="ns").start())
    await _reset(dut, 7, 1, 0x0100)
    res = await _symbols(dut, 1, 256, lambda k: (100, 100, 80, 80))
    dut._log.info(f"610 step: {res}")
    assert res[0]["E0cur"] == 4095, f"eval_E0cur={res[0]['E0cur']} (expected clamp 4095)"
    assert res[0]["lock"] == 1, "no lock on a clean strong preamble whose level rose 2 dB"

@cocotb.test()
async def test_610_clamp_every_mode(dut):
    """Full-scale square (127,127) cur==del: the snapshot must clamp at +4095 for
    every SF 7..12 x BW x SC_FILT (short SFs simulated; M-independence of the
    shift makes the others identical by construction, SF10..12 covered at ss=1)."""
    cocotb.start_soon(Clock(dut.clk, 31.25, unit="ns").start())
    seen = {}
    for sf, ss, filt in [(7,1,0),(7,2,0),(7,1,1),(7,2,1),(8,2,1),(9,1,0),(10,1,0)]:
        await _reset(dut, sf, ss, 0x0100, filt=filt)
        res = await _symbols(dut, 1, 1 << (sf + ss), lambda k: (127, 127, 127, 127))
        seen[(sf, ss, filt)] = (res[0]["E0cur"], res[0]["E0del"], res[0]["ci"], res[0]["lock"])
    dut._log.info(f"610 modes: {seen}")
    bad = {k: v for k, v in seen.items() if v[:3] != (4095, 4095, 4095)}
    assert not bad, f"snapshot not clamped at +4095: {bad}"

@cocotb.test()
async def test_610_unsupported_sf0(dut):
    """SF_CFG is not clamped in reg_bank (0x09 <= wdata[3:0]). With sf=0 the
    detector uses M=128<<ss but shifts by only ss+2, so sat13 clamps at tiny
    levels: del=(6,6), cur=(10,10)."""
    cocotb.start_soon(Clock(dut.clk, 31.25, unit="ns").start())
    await _reset(dut, 0, 1, 0x0100)
    res = await _symbols(dut, 1, 256, lambda k: (10, 10, 6, 6))
    dut._log.info(f"610 sf0: {res}")
    assert res[0]["E0cur"] == 4095 and res[0]["lock"] == 1, f"{res}"
