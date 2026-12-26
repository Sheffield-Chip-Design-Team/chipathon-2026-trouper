"""Situations that the functional coverage plan (fcov.py) asks for and no other suite reaches. Every test also checks the result."""
import cocotb
from cocotb.triggers import RisingEdge, Timer

import e2e_lib as L
from e2e_lib import BAND, CLK_NS, Cfg, Rec, Result, confirm_read, model_z, reset_and_configure, run_packet, spi_burst_read
from test_trouper_top import spi_read, spi_write


async def flow(dut, cfg, packets):
    """One packet per entry of packets (options of run_packet), all through the full checks of e2e_lib."""
    res, rec = Result(), Rec(dut)
    await reset_and_configure(dut, cfg, dut._log)
    rec.start()
    await Timer(int(cfg.lead * cfg.sym_ns), unit="ns")
    for i, kw in enumerate(packets):
        if await run_packet(dut, cfg, rec, res, f"{cfg.name}/pkt{i + 1}", **kw) is None:
            break
        while int(dut.st_busy.value):
            await Timer(int(0.05 * cfg.sym_ns), unit="ns")
        await Timer(int(cfg.gap * cfg.sym_ns), unit="ns")
        dut.st_seed.value = cfg.seed + i + 1
    assert not res.fail, f"{len(res.fail)} failures: " + " | ".join(res.fail)
    return res


@cocotb.test()
@cocotb.parametrize(mask=list(range(1, 16)))
async def every_antenna_set(dut, mask):
    """Combined, then bypassed, with each set of enabled antennas. Training window 8 to 15 and hit count 1 to 4 rotate with it."""
    ant = (mask & -mask).bit_length() - 1
    await flow(dut, Cfg(sf=7, mask=mask, ant_sel=ant, amps=(36, 40, 32, 38), window=8 + mask % 8, hits=(None, 0, 1, 3)[mask % 4],
                        name=f"mask{mask}"), [{}, {"do_w": False}])


@cocotb.test()
@cocotb.parametrize(sf=[7, 8, 9, 10, 11, 12], bw=[125, 250])
async def every_rate(dut, sf, bw):
    """A packet without weights, then a combined one, at every spreading factor and bandwidth."""
    await flow(dut, Cfg(sf=sf, bw=bw, name=f"rate_sf{sf}bw{bw}"), [{"do_w": False}, {}])


@cocotb.test()
@cocotb.parametrize(gain=list(range(8)))
async def every_gain(dut, gain):
    """COMB_POST_GAIN 0 to 7 with each re-modulator back-off; from gain 1 the combiner output clips (compared bit by bit)."""
    cfg = Cfg(sf=7, amps=(44, 44, 44, 44), backoff=gain % 4, name=f"gain{gain}")
    res, rec = Result(), Rec(dut)
    await reset_and_configure(dut, cfg, dut._log)
    rec.start()
    await Timer(int(cfg.lead * cfg.sym_ns), unit="ns")
    await run_packet(dut, cfg, rec, res, cfg.name, pgs_override=gain)
    # a clipped or unattenuated output is allowed to overload the re-modulator, so only its input is compared
    fail = [f for f in res.fail if "REMOD pin stream" not in f]
    assert not fail, " | ".join(fail)
    info = res.info[cfg.name]
    assert info["n_y_mrc"] > 1000 and info["n_y_bad"] == 0
    assert (info["y_sat"] > 0) == (gain >= 1), f"clipped outputs: {info['y_sat']} at gain {gain}"


async def blind_block(dut, cfg):
    """First block of blind mode: length and sums equal to the model of the recorded samples. Up to SF9 also the second
    block, which must end exactly one window and a one-symbol gap later."""
    t, rec = dut.u_dut.u_tacc, Rec(dut)
    await reset_and_configure(dut, cfg, dut._log)
    rec.start()
    dut.st_go.value = 1 - int(dut.st_go.value)
    await spi_write(dut, 0x1A, 1)
    await spi_write(dut, 0x27, 0x10 | cfg.window)
    await spi_write(dut, 0x1A, 0)
    assert await spi_read(dut, 0x27) == 0x10 | cfg.window
    await RisingEdge(t.training_done)
    await Timer(4 * CLK_NS, unit="ns")
    n, (zi, zq, zd) = int(t.n_acc.value), L.internal_z(dut)
    assert n == cfg.window * cfg.M, f"block of {n} samples, expected {cfg.window * cfg.M}"
    a = int(t.acc_start.value)
    fits = [o for o in range(-BAND, BAND + 1) if all(i in rec.live for i in (a + o, a + o + n - 1))
            and model_z(rec.live, a + o, a + o + n - 1)[:3] == (zi, zq, zd)]
    assert fits == [0], f"block sums match the samples at offsets {fits}"
    assert min(zd) > 0
    if cfg.sf <= 9:
        before = int(dut.u_dut.iq_samp_cnt.value)
        await RisingEdge(t.training_done)
        await Timer(4 * CLK_NS, unit="ns")
        apart = int(dut.u_dut.iq_samp_cnt.value) - before
        assert apart == (cfg.window + 1) * cfg.M, f"next block ended {apart} samples later"


@cocotb.test()
@cocotb.parametrize(window=list(range(9, 16)))
async def blind_every_window(dut, window):
    await blind_block(dut, Cfg(sf=7, window=window, npre=20, name=f"blind_w{window}"))


@cocotb.test()
@cocotb.parametrize(sf=[8, 9, 10, 11, 12])
async def blind_every_sf(dut, sf):
    await blind_block(dut, Cfg(sf=sf, npre=12, name=f"blind_sf{sf}"))


RESET = {0x00: 0xA7, 0x01: 0x01, 0x08: 0xF0, 0x09: 0x07, 0x0B: 0x50, 0x0C: 0x01, 0x0E: 0x02, 0x0F: 0x10, 0x1A: 0x01, 0x1D: 0x10,
         0x27: 0x08, 0x75: 0x80, 0x77: 0xDC, 0x78: 0x05, 0x7B: 0x01}      # planning/Register Map.md; all others 0


@cocotb.test()
async def every_register_after_reset(dut):
    cfg = Cfg(sf=7, amps=(0, 0, 0, 0), noise=0.0)
    await reset_and_configure(dut, cfg, dut._log)       # something other than the reset state first
    dut.RESETB.value = 0
    await Timer(8 * CLK_NS, unit="ns")
    dut.RESETB.value = 1
    await Timer(16 * CLK_NS, unit="ns")
    await spi_read(dut, 0)
    # 0x40 to 0x6F, the sums, have no reset (register map): they keep what was there until the next window starts
    bad = {hex(a): (hex(v), hex(RESET.get(a, 0))) for a in range(0x80) if not 0x40 <= a <= 0x6F
           and (v := await spi_read(dut, a)) != RESET.get(a, 0)}
    assert not bad, f"(read, specified) after reset: {bad}"
    kept = [await spi_read(dut, a) for a in range(0x40, 0x70)]
    dut.RESETB.value = 0
    await Timer(64 * CLK_NS, unit="ns")
    dut.RESETB.value = 1
    await Timer(16 * CLK_NS, unit="ns")
    assert kept == [await spi_read(dut, a) for a in range(0x40, 0x70)], "a reset changed the sums"


async def packet_running(dut, cfg):
    res, rec = Result(), Rec(dut)
    await reset_and_configure(dut, cfg, dut._log)
    rec.start()
    await Timer(int(cfg.lead * cfg.sym_ns), unit="ns")
    dut.st_go.value = 1 - int(dut.st_go.value)
    await RisingEdge(dut.u_dut.packet_active)
    await Timer(1000, unit="ns")
    return res, rec


async def next_packet_is_good(dut, cfg, res, rec):
    while int(dut.st_busy.value) or int(dut.u_dut.packet_active.value):
        await Timer(int(0.05 * cfg.sym_ns), unit="ns")
    await spi_write(dut, 0x70, 0x03)
    await spi_write(dut, 0x03, 0xFF)
    await Timer(int(cfg.gap * cfg.sym_ns), unit="ns")
    dut.st_seed.value = cfg.seed + 1
    await run_packet(dut, cfg, rec, res, "next")
    assert not res.fail, " | ".join(res.fail)


@cocotb.test()
async def writes_refused_during_a_packet(dut):
    """Every register that is locked during a packet keeps its value and reports it; the next packet is received normally."""
    cfg = Cfg(sf=7, timeout=60)
    res, rec = await packet_running(dut, cfg)
    for addr, value in ((0x09, 8), (0x0A, 1), (0x0B, 9), (0x0E, 0), (0x10, 7), (0x11, 0x55), (0x18, 1), (0x1B, 7), (0x27, 0x3F),
                        (0x04, 0x81), (0x06, 0x81), (0x19, 1), (0x77, 0x11), (0x78, 0x22), (0x7A, 3), (0x7B, 2)):
        before = await spi_read(dut, addr)
        assert before != value
        await spi_write(dut, addr, value)
        assert await spi_read(dut, addr) == before, f"0x{addr:02X} changed during a packet"
        assert await confirm_read(dut, 0x1A) == 2, f"0x{addr:02X}: refused write not reported"
        await spi_write(dut, 0x1A, 2)
        assert await confirm_read(dut, 0x1A) == 0
    await spi_write(dut, 0x70, 0)                        # PSRAM_EN: ignored, no flag
    assert await spi_read(dut, 0x70) == 1 and await confirm_read(dut, 0x1A) == 0
    assert int(dut.u_dut.packet_active.value), "the packet ended too early for this test"
    await next_packet_is_good(dut, cfg, res, rec)


@cocotb.test()
async def debug_port_refused_during_a_packet(dut):
    """PSRAM debug read and write during a packet: busy, no data, nothing written, the packet's samples intact."""
    cfg = Cfg(sf=7, timeout=60)
    res, rec = await packet_running(dut, cfg)
    p = dut.u_dut.u_psram
    for trig in (1, 4):
        for a in (0x72, 0x73, 0x74):
            await spi_write(dut, a, 0)
        for i in range(8):
            await spi_write(dut, 0x79, 0xA0 + i)
        await spi_write(dut, 0x75, trig)
        assert await spi_read(dut, 0x75) & 0x80, "debug port not busy during a packet"
        await Timer(5000, unit="ns")
        assert not int(p.dbg_pend.value) and not int(p.dbg_wr_pend.value), "debug access accepted during a packet"
        assert await spi_read(dut, 0x76) == 0
    assert not await confirm_read(dut, 0x71) & 0x64, "the packet lost samples"
    await next_packet_is_good(dut, cfg, res, rec)


@cocotb.test()
async def psram_handed_over_during_a_packet(dut):
    """QSPI_OWNER during a packet: the pads go quiet, and the next packet is good after handing back.
    The samples lost meanwhile set no flag: the chip counts only those that meet a busy memory link."""
    cfg = Cfg(sf=7, timeout=40)
    res, rec = await packet_running(dut, cfg)
    await spi_write(dut, 0x70, 0x09)
    await Timer(4000, unit="ns")
    for _ in range(500):
        await RisingEdge(dut.IQ_CLK)
        assert int(dut.u_dut.PSRAM_CE_N_OUT.value) == 1, "PSRAM still selected after the hand-over"
    assert not await confirm_read(dut, 0x71) & 0x04, "SAMPLE_SKIP is set: update the Register Map"
    await spi_write(dut, 0x70, 0x01)
    await next_packet_is_good(dut, cfg, res, rec)


@cocotb.test()
async def sums_clamp_at_the_rails(dut):
    """Four overdriven antennas (one inverted) over the longest block: sums stop at the largest value and never wrap."""
    t, cfg = dut.u_dut.u_tacc, Cfg(sf=12, bw=125, window=15, npre=20, amps=(400,) * 4, phases=(0, 0, 180, 0), noise=1.0)
    await reset_and_configure(dut, cfg, dut._log)
    dut.st_go.value = 1 - int(dut.st_go.value)
    await spi_write(dut, 0x1A, 1)
    await spi_write(dut, 0x27, 0x1F)
    await spi_write(dut, 0x1A, 0)
    await RisingEdge(t.training_done)
    await Timer(4 * CLK_NS, unit="ns")
    zi, zq, zd = L.internal_z(dut)
    dut._log.info(f"n={int(t.n_acc.value)} zi={zi} zq={zq} zd={zd}")
    assert int(t.n_acc.value) == 15 * cfg.M
    assert zd == [2 ** 32 - 1] * 4
    assert zi == [2 ** 31 - 1 if 2 not in pair else -2 ** 31 for pair in L.PAIRS]


@cocotb.test()
async def broken_preamble_does_not_lock(dut):
    """Two preamble symbols are too few for three hits: the count starts, falls back to 0, and no packet begins."""
    cfg = Cfg(sf=7, npre=2)
    await reset_and_configure(dut, cfg, dut._log)
    await Timer(int(cfg.lead * cfg.sym_ns), unit="ns")
    dut.st_go.value = 1 - int(dut.st_go.value)
    sc, seen = dut.u_dut.u_sc, []
    for _ in range(12):
        await RisingEdge(sc.sc_eval_done_pulse)
        await Timer(4 * CLK_NS, unit="ns")
        seen.append(int(sc.hit_count.value))
        assert not int(dut.u_dut.packet_active.value), f"locked on a two-symbol preamble: {seen}"
    dut._log.info(f"hit counts {seen}")
    assert max(seen) > 0 and seen[-1] == 0, f"hit counts {seen}"


@cocotb.test()
async def debug_pads_show_the_selected_signal(dut):
    """Every debug selection, both pads, sampled all through a noise window and a packet, against the signals of the
    probe table. The selectors are changed directly in the register, because the chip locks them during a packet."""
    cfg = Cfg(sf=7)
    u = dut.u_dut
    await reset_and_configure(dut, cfg, dut._log)
    raw = {}

    def bit(sig, n=0):
        return lambda: int(sig.value) >> n & 1

    r, p = u.u_remod, u.u_psram
    lane, zero = (7, 6, 1, 0), lambda: 0
    want = {}                                            # (group, antenna, select) -> (DBG0, DBG1)
    for ant in range(4):
        for sel in range(4):
            want[0, ant, sel] = (zero, zero)
            want[1, ant, sel] = (lambda a=ant: raw["i"] >> a & 1, lambda a=ant: raw["q"] >> a & 1)
            want[2, ant, sel] = (bit(getattr(p, f"iq_i{ant}"), lane[sel]), bit(getattr(p, f"iq_q{ant}"), lane[sel]))
            want[6, ant, sel] = (bit(r.in_i, lane[sel]), bit(r.in_q, lane[sel]))
            want[7, ant, sel] = (bit(u.u_rb.irq_status, sel), bit(u.rb_irq_out_sticky))
            want[3, ant, sel] = ((bit(u.u_sc.sc_hit_dbg), bit(u.sc_lock)), (bit(p.del_rdy), bit(u.sc_tdm_busy_dbg)),
                                 (bit(u.sc_lock), bit(u.packet_active)), (zero, zero))[sel]
            want[4, ant, sel] = ((bit(u.packet_active), bit(u.training_done)), (bit(u.w_pending), bit(u.W_valid)),
                                 (bit(u.packet_phase), bit(u.packet_phase, 1)), (zero, zero))[sel]
            want[5, ant, sel] = ((bit(p.qe_init_done), lambda: int(int(p.state_dbg.value) != 0)), (bit(p.buf_active), bit(p.replay_active)),
                                 (bit(p.sample_skip), bit(p.replay_missed)), (bit(p.dbg_busy), lambda: int(u.u_rb.psram_ctrl.value) >> 3 & 1))[sel]
    seen, bad, stop = {}, [], [False]

    async def compare():
        n = 0
        keys = list(want)
        while not stop[0]:
            key = keys[n * 37 % len(keys)]
            n += 1
            for ctrl in (u.u_rb.dbg_ctrl0, u.u_rb.dbg_ctrl1):
                ctrl.value = 0x80 | key[0] << 4 | key[1] << 2 | key[2]
            await RisingEdge(dut.IQ_CLK)
            for _ in range(3):
                await Timer(2, unit="ns")
                raw["i"], raw["q"] = int(u.IQ_DATA_I.value), int(u.IQ_DATA_Q.value)      # the raw group is one clock later
                await RisingEdge(dut.IQ_CLK)
                await Timer(2, unit="ns")
                got = int(u.DBG0_OUT.value), int(u.IRQ_OUT_OUT.value)
                exp = want[key][0](), want[key][1]()
                seen.setdefault(key, set()).update((("0", got[0]), ("1", got[1])))
                if got != exp and len(bad) < 5:
                    bad.append((key, got, exp))
            await Timer(int(20 * CLK_NS), unit="ns")

    # A debug access with the receiver on drops one sample: SAMPLE_SKIP stays set, so it differs from REPLAY_MISSED
    await spi_write(dut, 0x75, 1)
    await Timer(int(2 * 64 * CLK_NS), unit="ns")
    assert int(p.sample_skip.value) and not int(p.replay_missed.value)
    await spi_write(dut, 0x1F, 1)
    task = cocotb.start_soon(compare())
    await Timer(int(9 * cfg.sym_ns), unit="ns")
    dut.st_go.value = 1 - int(dut.st_go.value)
    await Timer(int((cfg.timeout + 4) * cfg.sym_ns), unit="ns")
    stop[0] = True
    await task
    assert not bad, f"(group, antenna, select), pads, expected: {bad}"
    still = sorted({(g, s) for (g, a, s), v in seen.items() if len(v) < 4 and g})
    dut._log.info(f"{len(seen)} selections compared; at least one pad constant in {still}")
    assert len(seen) == len(want) and not [k for k in still if k[0] in (1, 2)]
    assert ("0", 1) in seen[5, 0, 2] and ("1", 1) not in seen[5, 0, 2], "SAMPLE_SKIP and REPLAY_MISSED look alike"
    # Two selections of a group that showed the same thing all the time could be swapped without notice
    alike = sorted({(g, s, q) for (g, a, s) in seen for q in range(s) if g in (3, 4, 5, 7) and seen[g, a, s] == seen[g, a, q]})
    dut._log.info(f"selections with the same set of levels: {alike}")
