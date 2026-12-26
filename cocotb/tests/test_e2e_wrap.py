"""Scenario 4: wr_ptr / rd_ptr / buf_base across the 8 MiB PSRAM wrap.
Full-size (23-bit) PSRAM model, no forcing: the delay line simply runs for
2^20 samples (2.1 s of simulated time) and a real packet is placed around the wrap."""
import cocotb
from cocotb.triggers import Timer
from e2e_lib import register, Cfg, run_flow, CLK_NS

WRAP = 1 << 20   # samples (8 bytes each) in 8 MiB

def _mk(name, before, **kw):
    async def t(dut):
        cfg = Cfg(name=name, **dict(dict(lead=1.5), **kw))
        async def hook(d, c):
            p = d.u_dut.u_psram
            target = WRAP - int((before + c.lead) * c.M)
            while True:
                cur = int(p.wr_ptr.value) >> 3
                rem = target - cur
                if rem <= 0:
                    break
                await Timer(max(1, int(rem * 0.98)) * 64 * CLK_NS, unit="ns")
            d._log.info(f"E2E-X {name}: recorders start at wr_ptr=0x{int(p.wr_ptr.value):06X}")
        res, rec = await run_flow(dut, cfg, start_hook=hook)
        i1 = res.info.get(f"{name}/pkt1", {})
        dut._log.info(f"E2E-X {name}: pkt1 wr_ptr@lock=0x{i1.get('wr_ptr_lock', 0):06X} buf_base=0x{i1.get('buf_base', 0):06X} "
                      f"first rd_ptr=0x{i1.get('rpl_first_rdptr', 0):06X} last rd_ptr=0x{i1.get('rpl_last_rdptr', 0):06X} "
                      f"rd_wrapped={i1.get('rd_wrapped')} wr_ptr@end=0x{i1.get('wr_ptr_end', 0):06X}")
        assert not res.fail, f"{len(res.fail)} failures: " + " | ".join(res.fail)
        assert i1.get('wr_ptr_end', 1 << 23) < i1.get('buf_base', 0) or i1.get('wr_ptr_lock') < i1.get('buf_base'), \
            "wrap did not happen inside packet 1 -- test placement wrong"
    register(globals(), name, t)

_mk("wrap_sf7_b12", 12)      # wr_ptr wraps before replay starts, rd_ptr wraps mid-replay
_mk("wrap_sf7_b2", 2)        # wr_ptr wraps between timing_ref and lock: buf_base arithmetic wraps
_mk("wrap_sf7_b5", 5)        # detector hit run straddles the wrap
_mk("wrap_sf7_b9p5", 9.5)    # wrap inside the REPLAY_DELAY wait
_mk("wrap_sf7_b16", 16)      # wr_ptr wraps during replay
_mk("wrap_sf9bw125_b12", 12, sf=9, bw=125, timeout=24)
_mk("wrap_sf7_b3_hits3_bd3", 3, hits=3, backdate=3, lead=2.5)    # recorded from before timing_ref-3M
_mk("wrap_sf7_b3_hits3_bd3_v2", 3, hits=3, backdate=3, lead=4.5, gap=4.0)
_mk("wrap_sf12bw125_b6", 6, sf=12, bw=125, timeout=16)
_mk("wrap_sf7_b0p7", 0.7)     # preamble starts just before the wrap; first hit window after it
