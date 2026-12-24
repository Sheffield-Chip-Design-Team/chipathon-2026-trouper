"""Chip-level (pins + SPI) classification runs on tb_e2e for mutants 604/610/906/1105."""
import os, sys
import numpy as np
import cocotb
from cocotb.triggers import Timer, RisingEdge, ClockCycles, ReadOnly
import e2e_lib as L
from e2e_lib import spi_read, spi_write, CLK_NS
import test_decimator_golden as G
from sim.models.sd_remod import SdRemodRTL

def _lockcnt(d): return int(d.mon_lock_cnt.value)

@cocotb.test()
async def chip_604_noise_thr0800(dut):
    """SPI: SC_THR=0x0800. Pins: noise only on all antennas for 60 symbols (SF7/BW250).
    No lock allowed. Then a clean packet must lock."""
    cfg = L.Cfg(sf=7, bw=250, thr=0x0800, amps=(0, 0, 0, 0), noise=45.0)
    await L.reset_and_configure(dut, cfg, dut._log)
    assert await spi_read(dut, 0x0C) == 0x08 and await spi_read(dut, 0x0D) == 0x00
    l0 = _lockcnt(dut); h0 = int(dut.mon_hit_cnt.value); e0 = int(dut.mon_eval_cnt.value)
    await Timer(60 * cfg.sym_ns, unit="ns")
    n_noise = _lockcnt(dut) - l0; hits = int(dut.mon_hit_cnt.value) - h0; ev = int(dut.mon_eval_cnt.value) - e0
    stat = (await spi_read(dut, 0x1C))
    dut._log.info(f"C604 noise phase: locks={n_noise} hits={hits} evals={ev} PACKET_STATUS=0x{stat:02x}")
    assert n_noise == 0 and hits == 0, f"false SC lock on noise with SC_THR=0x0800: locks={n_noise} hits={hits}/{ev}"

@cocotb.test()
async def chip_604_clean_packet_thr0800(dut):
    cfg = L.Cfg(sf=7, bw=250, thr=0x0800, amps=(70, 0, 0, 0), noise=3.0)
    await L.reset_and_configure(dut, cfg, dut._log)
    await Timer(4 * cfg.sym_ns, unit="ns")
    l0 = _lockcnt(dut)
    dut.st_go.value = 1 - int(dut.st_go.value)
    await Timer(14 * cfg.sym_ns, unit="ns")
    dut._log.info(f"C604 clean packet: locks={_lockcnt(dut) - l0}")
    assert _lockcnt(dut) - l0 >= 1, "clean strong packet did not lock at SC_THR=0x0800"

async def _overdrive(dut, amp, nsym=16, rec_dec=False):
    cfg = L.Cfg(sf=7, bw=250, amps=(amp, 0, 0, 0), noise=2.0)
    await L.reset_and_configure(dut, cfg, dut._log)
    u = dut.u_dut
    evals = []; s1max = [0]; dec = []; bits_i = []; bits_q = []
    async def mon_eval():
        while True:
            await RisingEdge(u.sc_eval_done_pulse)
            evals.append((u.u_sc.eval_E0cur.value.to_signed(), u.u_sc.eval_E0del.value.to_signed(),
                          u.u_sc.eval_ci0.value.to_signed(), u.u_sc.eval_cq0.value.to_signed(), int(u.u_sc.eval_hit.value)))
    async def mon_remod():
        while True:
            await RisingEdge(u.remod_in_valid)
            v = u.u_remod.u_remod.s1_i.value.to_signed()
            if v > s1max[0]: s1max[0] = v
    t1 = cocotb.start_soon(mon_eval()); t2 = cocotb.start_soon(mon_remod())
    while int(dut.st_busy.value):
        await Timer(cfg.sym_ns, unit="ns")
    await Timer(3 * cfg.sym_ns, unit="ns")
    l0 = _lockcnt(dut); h0 = int(dut.mon_hit_cnt.value)
    dut.st_go.value = 1 - int(dut.st_go.value)
    await Timer(3 * cfg.sym_ns, unit="ns")
    dcr = []
    if rec_dec:
        # per-clock record of decimator input bits (antenna 0) and its int8 output
        n_out = 400
        await RisingEdge(dut.IQ_CLK)
        k = 0
        while len(dec) < n_out:
            await RisingEdge(dut.IQ_CLK)
            await ReadOnly()
            bits_i.append(int(u.u_dec.iq_in_i.value) & 1); bits_q.append(int(u.u_dec.iq_in_q.value) & 1)
            if int(u.u_dec.iq_valid.value) & 1:
                wi = int(u.u_dec.iq_out_i.value) & 0xFF; wq = int(u.u_dec.iq_out_q.value) & 0xFF
                dec.append((len(bits_i), wi - 256 if wi > 127 else wi, wq - 256 if wq > 127 else wq))
            await Timer(1, unit="ns")
    await Timer((nsym - 3) * cfg.sym_ns, unit="ns")
    t1.kill(); t2.kill()
    return dict(amp=amp, evals=evals, locks=_lockcnt(dut) - l0, hits=int(dut.mon_hit_cnt.value) - h0,
                lock_samp=int(dut.mon_lock_samp.value) - int(dut.st_start_samp.value), s1max=s1max[0],
                dec=dec, bits_i=bits_i, bits_q=bits_q)

@cocotb.test()
async def chip_906_overdriven_packet_decimator(dut):
    """Pins: one LoRa packet at 5x full scale on antenna 0 (first-order SD stimulus
    overloads into long runs, like a saturated SX1257). The decimator int8 output
    must equal the bit-true model fed with the same pin bits."""
    r = await _overdrive(dut, 635, nsym=5, rec_dec=True)
    worst = None
    for nm, bits, col in (("I0", r["bits_i"], 1), ("Q0", r["bits_q"], 2)):
        rtl = np.array([d[col] for d in r["dec"]]); pos = np.array([d[0] for d in r["dec"]])
        best = None
        for lead in range(0, 80):
            pm = np.concatenate([np.ones(lead), 2.0 * np.asarray(bits, float) - 1.0])
            from sim.models.decimator import _cic_r16_int8, _hb1, _hb2
            m = np.asarray(_hb2(_hb1(_cic_r16_int8(pm))))
            for sh in range(-3, 4):
                idx = np.arange(20, len(rtl) - 4)
                mi = idx + sh
                ok = (mi >= 0) & (mi < len(m))
                nbad = int(np.sum(rtl[idx[ok]] != m[mi[ok]]))
                if best is None or nbad < best[0]:
                    best = (nbad, lead, sh, m, idx[ok], mi[ok])
        nbad, lead, sh, m, idx, mi = best
        bad = idx[rtl[idx] != m[mi]]
        ex = [(int(i), int(rtl[i]), int(m[i + sh])) for i in bad[:6]]
        dut._log.info(f"C906 {nm}: rtl range [{rtl.min()},{rtl.max()}] best alignment lead={lead} shift={sh}: {nbad} mismatches of {len(idx)}; (idx, rtl, model) {ex}")
        if nbad and worst is None: worst = (nm, nbad, ex)
    assert worst is None, f"decimator output != model on {worst[0]}: {worst[1]} mismatches, e.g. (idx, rtl, model) {worst[2]}"

@cocotb.test()
async def chip_610_overdrive_sweep(dut):
    """Pins: one packet per amplitude (codes; 127 = SD full scale). Logs the SC
    snapshots per symbol, lock count and lock position. Asserts energy snapshots
    are never negative and the packet locks."""
    amps = [float(a) for a in os.environ.get("C_AMPS", "110,127,140,180,300,635").split(",")]
    bad = []
    for a in amps:
        r = await _overdrive(dut, a)
        ev = r["evals"]
        neg = [e for e in ev if e[0] < 0 or e[1] < 0]
        dut._log.info(f"C610 amp={a}: locks={r['locks']} hits={r['hits']} lock_rel_samp={r['lock_samp']} remod_s1max={r['s1max']} "
                      f"n_eval={len(ev)} n_negE={len(neg)} n_E4095={sum(1 for e in ev if e[0]==4095)} E0cur={[e[0] for e in ev[:13]]} hit={[e[4] for e in ev[:13]]}")
        if neg or r["locks"] < 1: bad.append((a, len(neg), r["locks"]))
    assert not bad, f"(amp, #negative-energy snapshots, locks): {bad}"

@cocotb.test()
async def chip_1105_blind_clipping(dut):
    """SPI: BLIND_EN (MRC always on), W0=127, COMB_POST_GAIN_SHIFT=7, REMOD_BACKOFF_SHIFT=0.
    Pins: 2 kHz CW at 60 codes on antenna 0 -> combiner clips to a +-127 square.
    REMOD pins must equal the bit-true model driven by the recorded remod inputs."""
    cfg = L.Cfg(sf=7, bw=250, amps=(60, 0, 0, 0), noise=1.0, cfo=-31250 + 2000)
    d = dut; u = dut.u_dut
    d.HOST_CS.value = 1; d.SPI_MOSI.value = 0; d.SPI_SCK.value = 0; d.RESETB.value = 0
    d.st_sf.value = 7; d.st_bw125.value = 0; d.st_cw.value = 1
    d.st_amp0.value = 60 * 16; d.st_amp1.value = 0; d.st_amp2.value = 0; d.st_amp3.value = 0
    d.st_noise.value = 16; d.st_cfo.value = -31250 + 2000; d.st_npre.value = 200; d.st_npay.value = 200; d.st_seed.value = 1
    await Timer(8 * CLK_NS, unit="ns")
    # record from the reset release, every clock
    rec = dict(v=[], i=[], q=[], oi=[], oq=[], s1=0, s1hits=0, mrc=0)
    stop = [False]
    async def recorder():
        r = u.u_remod
        while not stop[0]:
            await RisingEdge(d.IQ_CLK)
            await ReadOnly()
            rec["oi"].append(int(d.REMOD_A_I.value)); rec["oq"].append(int(d.REMOD_A_Q.value))
            await Timer(1, unit="ns")          # just after the edge: inputs seen by the NEXT edge
            rec["v"].append(int(r.in_valid.value)); rec["i"].append(r.in_i.value.to_signed()); rec["q"].append(r.in_q.value.to_signed())
            s = r.u_remod.s1_i.value.to_signed()
            if s > rec["s1"]: rec["s1"] = s
            if s == 4095: rec["s1hits"] += 1
            rec["mrc"] += int(u.comb_use_mrc.value)
    d.RESETB.value = 1
    cocotb.start_soon(recorder())
    await Timer(16 * CLK_NS, unit="ns")
    await spi_read(d, 0x00)
    assert await spi_read(d, 0x00) == 0xA7
    for i, b in enumerate([0x7F, 0xFF] + [0] * 14):
        await spi_write(d, 0x30 + i, b)
    await spi_write(d, 0x0F, 0x07)            # backoff 0, post-gain 7
    await spi_write(d, 0x27, 0x18)            # BLIND_EN, window 8 (RX_HOLD is set out of reset)
    rb = (await spi_read(d, 0x0F), await spi_read(d, 0x27), await spi_read(d, 0x30))
    await spi_write(d, 0x1A, 0x00)
    d.st_go.value = 1
    await Timer(1400 * 64 * CLK_NS, unit="ns")
    stop[0] = True
    await RisingEdge(d.IQ_CLK); await RisingEdge(d.IQ_CLK)
    n = min(len(rec["oi"]), len(rec["v"]))
    oi = np.array(rec["oi"][:n], np.uint8); oq = np.array(rec["oq"][:n], np.uint8)
    ii = np.array(rec["i"][:n]); vv = np.array(rec["v"][:n])
    samp = ii[vv == 1]
    dut._log.info(f"C1105 readback(0x0F,0x27,0x30)={rb} clocks={n} use_mrc_clocks={rec['mrc']} remod_in range [{samp.min()},{samp.max()}] "
                  f"n(+127)={int((samp==127).sum())}/{len(samp)} s1_i max={rec['s1']} clocks_at_4095={rec['s1hits']}")
    best = None
    V = [0] + rec["v"][:n - 1]; I = [0] + rec["i"][:n - 1]; Q = [0] + rec["q"][:n - 1]
    for o in range(0, 10):          # o = clocks the DUT is still held in (synchronised) reset
        mi, mq = SdRemodRTL().run(V[o:], I[o:], Q[o:])
        a = oi[o:]; aq = oq[o:]
        diff = (a != mi) | (aq != mq)
        nb = int(np.sum(diff))
        if best is None or nb < best[0]: best = (nb, o, int(np.argmax(diff)) + o if nb else -1, mi, o)
    mi = best[3]; a = oi[best[4]:]
    dut._log.info(f"C1105 REMOD_A_I/Q pins vs model: {best[0]} differing clocks of {n} (reset offset {best[1]}, first at {best[2]}); "
                  f"ones-density pin={a.mean():.4f} model={mi.mean():.4f}")
    assert rec["s1"] <= 4095
    assert best[0] == 0, f"REMOD_A_I/Q differ from the bit-true model on {best[0]} clocks (first at clock {best[2]})"
