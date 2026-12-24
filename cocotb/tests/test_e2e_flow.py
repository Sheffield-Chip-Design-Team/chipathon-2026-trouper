"""Scenario 1+2: shipping detector setting + full firmware flow, 2 packets each."""
import cocotb
from e2e_lib import register, Cfg, run_flow

def _mk(name, **kw):
    async def t(dut):
        cfg = Cfg(name=name, **kw)
        res, rec = await run_flow(dut, cfg)
        assert not res.fail, f"{len(res.fail)} failures: " + " | ".join(res.fail[:6])
    t.__name__ = name
    t.__qualname__ = name
    return cocotb.test()(t)

for sf, bw in ((7, 250), (9, 250), (12, 250), (7, 125), (12, 125), (8, 250), (10, 125), (11, 250)):
    for hits in (None, 1, 3, 0):
        nm = f"flow_sf{sf}_bw{bw}_hits{'R' if hits is None else hits}"
        globals()[nm] = _mk(nm, sf=sf, bw=bw, hits=hits)
