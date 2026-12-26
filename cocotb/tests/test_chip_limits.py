"""Known limits of the taped-out chip, each held to what it is today (docs/A40 Silicon Errata.md; the software works round them).

level_floor          the detector never locks on a signal below about 19 codes rms, however clean and at any threshold
noise_threshold      noise just above that level passes the detector's threshold more often than strong noise
carrier              an unmodulated carrier under the noise locks the detector again and again, unless it falls near DC
debug_in_blind_mode  a PSRAM debug read asked for in blind mode waits until blind mode ends
A failure means that the limit moved: the errata and the host programs' checks (a40_bringup.py) then need another look.
"""
import cmath
import math

import cocotb
from cocotb.triggers import RisingEdge, Timer

from e2e_lib import Cfg, confirm_read, reset_and_configure
from test_trouper_top import spi_write


async def symbols(cfg, n):
    await Timer(int(n * cfg.sym_ns), unit="ns")


async def start(dut, **kw):
    while int(dut.st_busy.value):                             # a transmission of an earlier test
        dut.st_npre.value = dut.st_npay.value = 0
        await Timer(100, unit="us")
    dut.st_cw.value = 0
    cfg = Cfg(sf=7, bw=250, name="limits", **kw)
    await reset_and_configure(dut, cfg, dut._log, restart_noise=True)
    return cfg


async def rms(dut, n):
    """Level of antenna 0 at the detector, in codes."""
    p, total = dut.u_dut.u_psram, 0
    for _ in range(n):
        await RisingEdge(dut.u_dut.dcr_valid)
        total += p.iq_i0.value.to_signed() ** 2 + p.iq_q0.value.to_signed() ** 2
    return math.sqrt(total / n)


async def tone(dut, hz, n):
    """Level of antenna 0 at one frequency, before DC removal, in codes."""
    u, total = dut.u_dut, 0
    for k in range(n):
        await RisingEdge(u.dcr_valid)
        i, q = u.dec_pack_i.value.to_unsigned() & 255, u.dec_pack_q.value.to_unsigned() & 255
        total += complex(i - (i >> 7 << 8), q - (q >> 7 << 8)) * cmath.exp(-2j * math.pi * hz * k / 500e3)
    return abs(total) / n


def counts(dut):
    return [int(s.value) for s in (dut.mon_eval_cnt, dut.mon_hit_cnt, dut.mon_lock_cnt)]


async def since(dut, before, cfg, n):
    await symbols(cfg, n)
    return [a - b for a, b in zip(counts(dut), before)]


@cocotb.test()
@cocotb.parametrize(amp=[12, 16, 18, 21, 30], thr=[None, 1])
async def level_floor(dut, amp, thr):
    """One clean packet. thr: SC_THR, None = as after reset; with 1, a single hit is enough for a lock."""
    cfg = await start(dut, amps=(amp,) * 4, noise=2.0, thr=thr, hits=None if thr is None else 0)
    await symbols(cfg, 3)
    before = counts(dut)
    dut.st_go.value = 1 - int(dut.st_go.value)
    await symbols(cfg, 1)
    level = await rms(dut, 1024)
    evals, hits, locks = await since(dut, before, cfg, cfg.npre + 6)
    dut._log.info(f"LIMIT level: chirp {amp}, SC_THR {thr}: {level:.1f} codes rms, {hits}/{evals} hits, {locks} locks")
    assert abs(level - amp) < 2, f"premise: {level:.1f} codes rms"
    assert bool(locks) == (amp > 19), f"{locks} locks at {level:.1f} codes rms"


@cocotb.test()
async def noise_threshold(dut):
    rate = {}
    for noise in (23.5, 45.0):
        cfg = await start(dut, amps=(0, 0, 0, 0), noise=noise, thr=82)
        evals, hits, locks = await since(dut, counts(dut), cfg, 1000)
        rate[noise] = hits / evals
        dut._log.info(f"LIMIT noise {noise}: {hits}/{evals} hits, {locks} locks")
    assert rate[23.5] > 2 * rate[45.0], f"hits per evaluation {rate}"


@cocotb.test()
@cocotb.parametrize(near_dc=[0, 1])
async def carrier(dut, near_dc):
    """A carrier 3 dB under the noise on one antenna."""
    cfg = await start(dut, amps=(26, 0, 0, 0), noise=45.0, cfo=-31250 + 300 if near_dc else 0)
    dut.st_cw.value = 1
    dut.st_npre.value, dut.st_npay.value = 255, 4000          # on for the whole test
    quiet = await rms(dut, 3000)
    dut.st_go.value = 1 - int(dut.st_go.value)
    await symbols(cfg, 2)
    level, carrier = await rms(dut, 3000), await tone(dut, 300 if near_dc else 31250, 3000)
    evals, hits, locks = await since(dut, counts(dut), cfg, 300)
    dut._log.info(f"LIMIT carrier near DC {near_dc}: noise {quiet:.1f}, with carrier {level:.1f} codes rms, {hits}/{evals} hits, {locks} locks")
    dut.st_cw.value = 0
    assert int(dut.st_busy.value) and carrier > 15, f"premise: a carrier of 26 codes is on, {carrier:.1f} seen before DC removal"
    if near_dc:
        assert locks == 0, f"{locks} locks on a carrier near DC"
    else:
        assert quiet < level < 1.3 * quiet, "premise: carrier under the noise"
        assert locks >= 5, f"only {locks} locks"


@cocotb.test()
async def debug_in_blind_mode(dut):
    cfg = await start(dut, amps=(0, 0, 0, 0), noise=30.0)
    await symbols(cfg, 4)
    await spi_write(dut, 0x1A, 1)
    for addr in (0x72, 0x73, 0x74):
        await spi_write(dut, addr, 0)
    await spi_write(dut, 0x75, 1)
    await symbols(cfg, 0.2)
    assert not await confirm_read(dut, 0x75) & 0x80, "debug read did not finish with the receiver on hold"
    await spi_write(dut, 0x27, 0x18)
    await symbols(cfg, 2)
    await spi_write(dut, 0x75, 1)
    for n in range(20):
        await symbols(cfg, 1)
        assert await confirm_read(dut, 0x75) & 0x80, f"debug read finished in blind mode, after {n + 1} symbols"
    assert not await confirm_read(dut, 0x1A) & 2, "the refusal is reported after all"
    await spi_write(dut, 0x27, 0x08)
    await symbols(cfg, 0.5)
    assert not await confirm_read(dut, 0x75) & 0x80, "debug read still waiting after blind mode"
