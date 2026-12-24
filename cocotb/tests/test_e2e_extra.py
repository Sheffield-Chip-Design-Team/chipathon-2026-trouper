"""Scenario 5 extras."""
import cocotb
from e2e_lib import register, Cfg, run_flow

def _mk(name, flow_kw=None, expect_fail_ok=False, **kw):
    async def t(dut):
        cfg = Cfg(name=name, **kw)
        res, rec = await run_flow(dut, cfg, **(flow_kw or {}))
        if not expect_fail_ok:
            assert not res.fail, f"{len(res.fail)} failures: " + " | ".join(res.fail[:6])
    register(globals(), name, t)

_mk("x_shortgap_sf7", gap=0.02, npkts=3)
_mk("x_shortgap_sf9bw125", sf=9, bw=125, gap=0.02, npkts=3)
_mk("x_overlap2_sf7", flow_kw=dict(overlap=2.0), npkts=3)
_mk("x_overlap1_sf9bw125", sf=9, bw=125, flow_kw=dict(overlap=1.0), npkts=2)
_mk("x_long_sf7_t255", timeout=255)
_mk("x_long_sf7bw125_t255", bw=125, timeout=255)
_mk("x_long_sf9bw125_t180", sf=9, bw=125, timeout=180)
_mk("x_default_timeout80_sf7", timeout=80)
_mk("x_early_commit_sf7", flow_kw=dict(early_commit=True), expect_fail_ok=True)
_mk("x_pre12_sf7", npre=12)
_mk("x_pre6_sf7_hits3", npre=6, hits=3)
_mk("x_grid_a", lead=3.05)
_mk("x_grid_b", lead=3.20)
_mk("x_grid_c", lead=3.55)
_mk("x_grid_d", lead=3.80)
_mk("x_grid_e", lead=3.95)

# ---- reconfiguration between packets (Firmware Spec section 0: hold -> write -> release) ----
from cocotb.triggers import Timer
from e2e_lib import (Result, Rec, reset_and_configure, run_packet, confirm_read, wait_irq_pin,
                     spi_burst_read, CLK_NS)
from test_trouper_top import spi_read, spi_write


async def reconfigure(dut, cfg, res, tag):
    d = dut
    while int(d.st_busy.value):
        await Timer(int(0.05 * cfg.sym_ns), unit="ns")
    ps = await confirm_read(d, 0x1C)
    res.check(not (ps & 1), f"{tag}: PACKET_ACTIVE before reconfig")
    await spi_write(d, 0x1A, 0x01)
    await spi_write(d, 0x09, cfg.sf)
    await spi_write(d, 0x0A, 1 if cfg.bw == 125 else 0)
    await spi_write(d, 0x0B, cfg.timeout)
    if cfg.hits is not None:
        await spi_write(d, 0x0E, cfg.hits)
    h = await confirm_read(d, 0x1A)
    res.check(h == 0x01, f"{tag}: RX_HOLD reg 0x{h:02X} after reconfig writes (CFG_WR_REJECTED?)")
    res.check(await spi_read(d, 0x09) == cfg.sf and await spi_read(d, 0x0A) == (1 if cfg.bw == 125 else 0),
              f"{tag}: SF/BW readback wrong")
    d.st_sf.value = cfg.sf
    d.st_bw125.value = 1 if cfg.bw == 125 else 0
    d.st_npay.value = cfg.npay
    await spi_write(d, 0x1A, 0x00)
    # idle: noise only; a lock here would be a false lock caused by the reconfiguration
    got = await wait_irq_pin(d, cfg.lead * cfg.sym_ns)
    if got:
        st = await confirm_read(d, 0x02)
        res.check(False, f"{tag}: IRQ_STATUS=0x{st:02X} during noise-only idle right after reconfiguration (false lock)")
        await spi_write(d, 0x03, 0xFF)
        await wait_irq_pin(d, (cfg.timeout + 12) * cfg.sym_ns)     # ride out the false packet
        await spi_write(d, 0x03, 0xFF)
        await Timer(int(2 * cfg.sym_ns), unit="ns")


def _mk_reconf(name, seq):
    async def t(dut):
        cfgs = [Cfg(name=f"{name}/{i}_sf{sf}bw{bw}", sf=sf, bw=bw, **kw) for i, (sf, bw, kw) in enumerate(seq)]
        res = Result()
        rec = Rec(dut)
        await reset_and_configure(dut, cfgs[0], dut._log)
        rec.start()
        await Timer(int(cfgs[0].lead * cfgs[0].sym_ns), unit="ns")
        for i, c in enumerate(cfgs):
            if i:
                await reconfigure(dut, c, res, c.name)
            dut.st_seed.value = 11 + i
            await run_packet(dut, c, rec, res, c.name)
        for f in res.fail:
            dut._log.error("E2E-FAIL " + f)
        assert not res.fail, f"{len(res.fail)} failures: " + " | ".join(res.fail[:6])
    register(globals(), name, t)

_mk_reconf("x_reconf_7_250__9_125__7_250", [(7, 250, {}), (9, 125, {}), (7, 250, {})])
_mk_reconf("x_reconf_9_250__7_125__8_250", [(9, 250, {}), (7, 125, {}), (8, 250, {})])
_mk_reconf("x_reconf_7_125__10_250__7_250", [(7, 125, {}), (10, 250, {}), (7, 250, {})])


# ---- firmware noise measurement (TACC_NOISE_TRIG) around a packet ----
def _mk_noise(name, mode, **kw):
    async def t(dut):
        cfg = Cfg(name=name, **kw)
        d = dut
        res = Result()
        rec = Rec(d)
        await reset_and_configure(d, cfg, d._log)
        rec.start()
        await Timer(int(cfg.lead * cfg.sym_ns), unit="ns")
        if mode == "complete":
            # idle noise window runs to completion, firmware reads ZDIAG, then a packet
            await spi_write(d, 0x1F, 0x01)
            ok = await wait_irq_pin(d, 12 * cfg.sym_ns)
            st = await confirm_read(d, 0x02)
            for _ in range(40):                      # NOISE_READY follows TRAINING_DONE after the SC drain
                if st & 0x10:
                    break
                await Timer(int(0.1 * cfg.sym_ns), unit="ns")
                st = await confirm_read(d, 0x02)
            res.check(ok and st == 0x12, f"{name}: IRQ_STATUS=0x{st:02X} after idle noise window, expected TRAINING_DONE|NOISE_READY (0x12)")
            nb = await spi_burst_read(d, 0x21, 3)
            zb = await spi_burst_read(d, 0x40, 48)
            n_acc = ((nb[0] & 3) << 16) | (nb[1] << 8) | nb[2]
            zd = [int.from_bytes(bytes(zb[36 + 3 * k:39 + 3 * k]), "big") * 256.0 / max(n_acc, 1) for k in range(4)]
            d._log.info(f"E2E-X {name}: noise window n_acc={n_acc} sigma2/antenna={[round(v, 1) for v in zd]}")
            res.check(n_acc == 8 * cfg.M, f"{name}: noise n_acc={n_acc}, expected 8M")
            await spi_write(d, 0x03, 0xFF)
            await Timer(int(0.3 * cfg.sym_ns), unit="ns")
        else:
            # trigger, then the packet arrives inside the noise window
            await spi_write(d, 0x1F, 0x01)
            await Timer(int(mode * cfg.sym_ns), unit="ns")
        i1 = await run_packet(d, cfg, rec, res, f"{name}/pkt1", allow_pre_irq=(mode != "complete"))
        d._log.info(f"E2E-X {name}: IRQs seen before CORR_LOCK: {[hex(v) for v in (i1 or {}).get('pre_lock_irqs', [])]}")
        nt = await confirm_read(d, 0x1F)
        res.check(not (nt & 2), f"{name}: NOISE_TRIG_REJECTED set (0x{nt:02X})")
        while int(d.st_busy.value):
            await Timer(int(0.05 * cfg.sym_ns), unit="ns")
        await Timer(int(cfg.gap * cfg.sym_ns), unit="ns")
        await run_packet(d, cfg, rec, res, f"{name}/pkt2")
        for f in res.fail:
            d._log.error("E2E-FAIL " + f)
        assert not res.fail, f"{len(res.fail)} failures: " + " | ".join(res.fail[:6])
    register(globals(), name, t)

_mk_noise("x_noise_complete_then_pkt", "complete")
_mk_noise("x_noise_trig_0p2_before_pkt", 0.2)
_mk_noise("x_noise_trig_3_before_pkt", 3.0)
_mk_noise("x_noise_trig_6p5_before_pkt", 6.5)
_mk_noise("x_noise_trig_4p4_before_pkt_bw125", 4.4, bw=125)

_mk("x_strong_sf7", amps=(88, 80, 70, 85), noise=6.0)
_mk("x_strong_sf9bw125", sf=9, bw=125, amps=(88, 80, 70, 85), noise=6.0)

for dd in (4.2, 4.38, 4.40, 4.42, 4.5, 5.5, 7.5, 7.9, 8.1):
    _mk_noise(f"x_noise_trig_{str(dd).replace('.', 'p')}_before_pkt", dd)
_mk_noise("x_noise_trig_6p5_before_pkt_sf9bw125", 6.5, sf=9, bw=125)


# ---- noise-window completion racing the packet's lock, sample/clock-accurate sweep ----
from cocotb.triggers import RisingEdge


async def _wait_sample(dut, n):
    ev = RisingEdge(dut.u_dut.dcr_valid)
    while int(dut.u_dut.iq_samp_cnt.value) < n:
        await ev


def _mk_race(name, deltas, clks, **kw):
    async def t(dut):
        cfg = Cfg(name=name, **kw)
        d = dut
        M = cfg.M
        G = 6 * M + 37
        res = Result()
        rec = Rec(d)
        await reset_and_configure(d, cfg, d._log)
        rec.start()
        await Timer(int(cfg.lead * cfg.sym_ns), unit="ns")
        i0 = await run_packet(d, cfg, rec, res, f"{name}/p0")
        pe = i0['pa_fall']
        await _wait_sample(d, pe + G)
        i1 = await run_packet(d, cfg, rec, res, f"{name}/p1")
        K = i1['lock_samp'] - pe
        pe = i1['pa_fall']
        d._log.info(f"E2E-X {name}: lock lands K={K} samples after previous packet end (G={G})")
        n = 0
        for dl, c in ([(a, b) for a in deltas for b in clks] if clks is not None else deltas):
            if True:
                n += 1
                await _wait_sample(d, pe + K - 8 * M + dl)
                if c:
                    await Timer(c * CLK_NS, unit="ns")
                await spi_write(d, 0x1F, 0x01)
                await _wait_sample(d, pe + G)
                d.st_seed.value = 100 + n
                tag = f"{name}/d{dl}c{c}"
                inf = await run_packet(d, cfg, rec, res, tag, allow_pre_irq=True)
                nt = await confirm_read(d, 0x1F)
                res.check(not (nt & 2), f"{tag}: NOISE_TRIG_REJECTED (0x{nt:02X})")
                if nt & 2:
                    await spi_write(d, 0x1F, 0x02)
                if inf is None:
                    break
                res.check(inf['lock_samp'] - pe == K, f"{tag}: lock moved ({inf['lock_samp'] - pe} vs K={K}) -- sweep not aligned")
                d._log.info(f"E2E-X {tag}: pre-lock IRQs {[hex(v) for v in inf['pre_lock_irqs']]} n_acc={inf['n_acc']} zmatch={inf['zmatch']}")
                pe = inf['pa_fall']
        for f in res.fail:
            d._log.error("E2E-FAIL " + f)
        assert not res.fail, f"{len(res.fail)} failures: " + " | ".join(res.fail[:6])
    register(globals(), name, t)

_mk_race("x_noise_race_sf7", list(range(-8, 6)), (0, 21, 42))
_mk_race("x_noise_race_sf7bw125_hits1", list(range(-8, 6)), (0, 32), bw=125, hits=1)

_mk_race("x_noise_race_fine_sf7", [(-5, c) for c in range(40, 64)] + [(-4, c) for c in range(0, 24)], None)


# ---- firmware late / absent: commit during replay, and no commit at all, then a normal packet ----
def _mk_seq(name, kws, **kw):
    async def t(dut):
        cfg = Cfg(name=name, **kw)
        d = dut
        res = Result()
        rec = Rec(d)
        await reset_and_configure(d, cfg, d._log)
        rec.start()
        await Timer(int(cfg.lead * cfg.sym_ns), unit="ns")
        for i, k in enumerate(kws):
            d.st_seed.value = 40 + i
            k = dict(k)
            g = k.pop('_gap', cfg.gap)
            inf = await run_packet(d, cfg, rec, res, f"{name}/pkt{i + 1}", **k)
            if inf is None:
                break
            while int(d.st_busy.value):
                await Timer(int(0.05 * cfg.sym_ns), unit="ns")
            await Timer(int(g * cfg.sym_ns), unit="ns")
        for f in res.fail:
            d._log.error("E2E-FAIL " + f)
        assert not res.fail, f"{len(res.fail)} failures: " + " | ".join(res.fail[:6])
    register(globals(), name, t)

_mk_seq("x_latecommit_sf7", [dict(late_commit=700), dict(), dict(late_commit=5), dict()])
_mk_seq("x_latecommit_sf9bw125", [dict(late_commit=1500), dict()], sf=9, bw=125)
_mk_seq("x_nocommit_sf7", [dict(do_w=False), dict(), dict(do_w=False), dict()])
_mk_seq("x_nocommit_sf9bw125_mask6", [dict(do_w=False), dict()], sf=9, bw=125, mask=0x6)
_mk("x_long_sf12bw125_t100", sf=12, bw=125, timeout=100, npkts=1)

_GS = [dict(_gap=1.3 + 0.05 * i) for i in range(22)]
_mk_seq("x_gridsweep_sf7", _GS)
_mk_seq("x_gridsweep_sf7bw125_hits3", _GS, bw=125, hits=3)
_mk_seq("x_gridsweep_sf9_hits1", _GS, sf=9, hits=1)
_mk_seq("x_gridsweep_sf7_weak", [dict(k, late_max=2.3) for k in _GS], amps=(22, 20, 14, 22), noise=10.0)
_mk_seq("x_latecommit_sf12bw250", [dict(late_commit=3000), dict()], sf=12, bw=250)
