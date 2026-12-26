"""Scenario 1 (false lock): noise only, reset SC threshold, shipping hit settings."""
import math
import cocotb
from cocotb.triggers import Timer, RisingEdge
from e2e_lib import register, Cfg, reset_and_configure, confirm_read, CLK_NS

def _mk(name, nsym, **kw):
    async def t(dut):
        cfg = Cfg(name=name, amps=(0, 0, 0, 0), **kw)
        # a fixed noise start, or the hit count depends on which tests ran before
        await reset_and_configure(dut, cfg, dut._log, restart_noise=True)
        u = dut.u_dut
        p = u.u_psram
        # measure the decimated noise level on each antenna (first 4000 samples)
        acc = [0.0] * 4
        ev = RisingEdge(u.dcr_valid)
        sig = (p.iq_i0, p.iq_q0, p.iq_i1, p.iq_q1, p.iq_i2, p.iq_q2, p.iq_i3, p.iq_q3)
        N = 4000
        for _ in range(N):
            await ev
            v = [s.value.to_signed() for s in sig]
            for k in range(4):
                acc[k] += v[2 * k] ** 2 + v[2 * k + 1] ** 2
        rms = [round(math.sqrt(a / N), 1) for a in acc]
        smax = 0
        ev0, hit0, lock0 = int(dut.mon_eval_cnt.value), int(dut.mon_hit_cnt.value), int(dut.mon_lock_cnt.value)
        for i in range(nsym):
            await Timer(int(cfg.sym_ns), unit="ns")
            smax = max(smax, int(u.sc_stat.value))
            if int(dut.IRQ_OUT.value):
                break
        ev_n, hit_n, lock_n = int(dut.mon_eval_cnt.value) - ev0, int(dut.mon_hit_cnt.value) - hit0, int(dut.mon_lock_cnt.value) - lock0
        st = await confirm_read(dut, 0x02)
        dut._log.info(f"E2E-NOISE {name}: complex rms/antenna={rms} evals={ev_n} hits={hit_n} locks={lock_n} "
                      f"IRQ_STATUS=0x{st:02X} max sc_stat sample={smax}")
        assert lock_n == 0 and st == 0 and not int(dut.IRQ_OUT.value), f"false lock on noise: locks={lock_n} irq=0x{st:02X}"
        assert ev_n > nsym * 0.9, f"detector not evaluating ({ev_n} evals in {nsym} symbols)"
        assert hit_n == 0, f"{hit_n} single-symbol hits on pure noise in {ev_n} evaluations"
    register(globals(), name, t)

_mk("noise_sf7_bw250_n40", 2500, sf=7, bw=250, noise=40.0)
_mk("noise_sf7_bw250_n80", 2500, sf=7, bw=250, noise=80.0)
_mk("noise_sf7_bw125_n40", 1500, sf=7, bw=125, noise=40.0)
_mk("noise_sf7_bw125_n40_scfilt", 1500, sf=7, bw=125, noise=40.0, sc_filt=1)
_mk("noise_sf7_bw250_n40_hits1", 2500, sf=7, bw=250, noise=40.0, hits=1)
_mk("noise_sf9_bw250_n40", 600, sf=9, bw=250, noise=40.0)

# near the detector's minimum-level guard (e_slice quantisation), rms ~ 19..27 codes
for lvl in (20, 22, 24, 27, 31):
    _mk(f"noise_guard_sf7_bw250_n{lvl}", 2500, sf=7, bw=250, noise=float(lvl))
    _mk(f"noise_guard_sf7_bw125_n{lvl}_scfilt", 1500, sf=7, bw=125, noise=float(lvl), sc_filt=1)
_mk("noise_sf7_bw250_n40_scfilt", 2500, sf=7, bw=250, noise=40.0, sc_filt=1)

_mk("noise_stat_sf7_bw250_n24_long", 12000, sf=7, bw=250, noise=24.0)
_mk("noise_stat_sf7_bw250_n23p5", 6000, sf=7, bw=250, noise=23.5)
_mk("noise_stat_sf7_bw250_n24_hits1", 12000, sf=7, bw=250, noise=24.0, hits=1, seed=5)
