"""Scenario 3: the same full firmware flow with the never-exercised settings."""
import cocotb
from e2e_lib import register, Cfg, run_flow

def _mk(name, **kw):
    async def t(dut):
        cfg = Cfg(name=name, **kw)
        res, rec = await run_flow(dut, cfg)
        assert not res.fail, f"{len(res.fail)} failures: " + " | ".join(res.fail[:6])
    register(globals(), name, t)

SEL_AMPS = {1: (8, 40, 7, 6), 2: (7, 8, 40, 6), 3: (6, 7, 8, 40)}
for sf, bw in ((7, 250), (7, 125), (9, 125)):
    b = f"sf{sf}_bw{bw}"
    _mk(f"var_scfilt_{b}", sf=sf, bw=bw, sc_filt=1)
    _mk(f"var_taccfilt_{b}", sf=sf, bw=bw, tacc_filt=1)
    for a in (1, 2, 3):
        _mk(f"var_antsel{a}_{b}", sf=sf, bw=bw, ant_sel=a, amps=SEL_AMPS[a])
    _mk(f"var_antsel2_allstrong_{b}", sf=sf, bw=bw, ant_sel=2)
    _mk(f"var_antsel2_all40_{b}", sf=sf, bw=bw, ant_sel=2, amps=(28, 34, 40, 22))
    _mk(f"var_antsel3_all40_{b}", sf=sf, bw=bw, ant_sel=3, amps=(28, 34, 22, 40))
    for m in (0x7, 0xA, 0x8, 0x3):
        _mk(f"var_mask{m:X}_{b}", sf=sf, bw=bw, mask=m)
    for tr in (1, 2, 3, 4):
        _mk(f"var_trim{tr}_{b}", sf=sf, bw=bw, trim=tr)
    for bd in (0, 2, 3):
        _mk(f"var_backdate{bd}_{b}", sf=sf, bw=bw, backdate=bd)
        _mk(f"var_backdate{bd}_gap4_{b}", sf=sf, bw=bw, backdate=bd, gap=4.0)
    _mk(f"var_cfo_p20k_{b}", sf=sf, bw=bw, cfo=20000)
    _mk(f"var_cfo_m20k_{b}", sf=sf, bw=bw, cfo=-20000)
    _mk(f"var_weak_{b}", sf=sf, bw=bw, amps=(24, 20, 14, 22), noise=10.0)
    _mk(f"var_combo_{b}", sf=sf, bw=bw, hits=3, sc_filt=1, tacc_filt=1, ant_sel=2, trim=2,
        backdate=2, mask=0xE, amps=(9, 30, 40, 24), cfo=12000)
_mk("var_combo_sf12_bw125", sf=12, bw=125, hits=3, sc_filt=1, tacc_filt=1, ant_sel=2, trim=2,
    backdate=2, mask=0xE, amps=(9, 30, 40, 24), cfo=12000)
_mk("var_scfilt_sf12_bw125", sf=12, bw=125, sc_filt=1)
_mk("var_taccfilt_sf12_bw250", sf=12, bw=250, tacc_filt=1)
