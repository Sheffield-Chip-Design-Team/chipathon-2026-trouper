"""Overlapping packets and the sample lost at a replayed packet end (#77, #80).

The write that is running when a packet ends is dropped, so one sample is missing from the PSRAM. The detector restarts its
symbol grid at that moment, so timing_ref is never earlier than the packet end. The replay therefore crosses the gap only
through REPLAY_BACKDATE, and only when the lock comes at the first possible evaluation (HITS+1 symbols after the end).
Workaround: write REPLAY_BACKDATE=0 when a packet ends and 1 again HITS+2 symbols later.
"""
import cocotb
from cocotb.triggers import FallingEdge, Timer
from e2e_lib import Cfg, register, run_flow
from test_trouper_top import spi_read, spi_write


async def short_backdate(d, cfg):
    """What the host does: no backdate for the first HITS+2 symbols after each packet end."""
    while True:
        await FallingEdge(d.u_dut.packet_active)
        await Timer(int(getattr(cfg, "host_delay", 0.3) * cfg.sym_ns), unit="ns")         # IRQ, status read
        await spi_write(d, 0x7B, 0)
        await Timer(int(((2 if cfg.hits is None else cfg.hits) + 1.9) * cfg.sym_ns), unit="ns")
        if not int(d.u_dut.packet_active.value):
            await spi_write(d, 0x7B, 1)
            if await spi_read(d, 0x1A) & 2:                   # a packet began just before: refused
                await spi_write(d, 0x1A, 2)


async def hook(d, cfg):
    cocotb.start_soon(short_backdate(d, cfg))


def make(name, overlap, fix, **kw):
    async def t(dut):
        cfg = Cfg(name=name, **kw)
        cfg.backdates = (0, 1) if fix else (1,)
        res, rec = await run_flow(dut, cfg, npkts=3, overlap=overlap, start_hook=hook if fix else None)
        assert not res.fail, f"{len(res.fail)} failures: " + " | ".join(res.fail)
    register(globals(), name, t)


# overlap in symbols; without the workaround the slip is a known issue (e2e_lib._KNOWN)
make("x_overlap1_plain", 1.0, 0)
for ov in (0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0):
    make(f"fixed_overlap{str(ov).replace('.', 'p')}", ov, 1)
for ov in (1.0, 3.0):
    make(f"fixed_overlap{str(ov).replace('.', 'p')}_sf9bw125", ov, 1, sf=9, bw=125)
