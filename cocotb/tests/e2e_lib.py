"""
e2e_lib.py -- chip-level "run it the way firmware will" harness.

Pin-level only: SPI, RESETB, and the IQ sigma-delta inputs (generated inside
hdl/tb_e2e.v + e2e_stim.vh as a real LoRa packet: 8 identical upchirps, sync,
2.25 downchirps, random payload, 4 antennas with different complex gains, AWGN).
DUT internals are READ for checking, never written.

Independent models here are written from the specs:
  * Z_kl = sum raw_k * conj(raw_l), Zdiag_k = sum |raw_k|^2 over the training
    window, read back as bits [31:8]            (Register Map 0x40-0x6F, TRPR-TAC-001)
  * weights: principal eigenvector of the Hermitian Z, conjugated, scaled to
    +-32767 Q1.15, HI byte consumed as int8      (Register Map 0x30, TRPR-WGN-006)
  * combiner: y = sat8( sum_k W_k*x_k >>> (8-pgs) ) (TRPR-MRC-001/002)
  * remod input = y >>> REMOD_BACKOFF_SHIFT on MRC output (Register Map 0x0F)
"""
import math
import numpy as np
import cocotb
from cocotb.triggers import Timer, RisingEdge, First

from known_issue import known_issue
from test_trouper_top import spi_read, spi_write, spi_burst_write, _spi_byte, one_transfer, SCK_HALF

CLK_NS = 31.25
BAND = 3


# Tests that document a known limit of the taped-out chip, with the failure each must show (2026-12 gap review).
# Every item of the failure list must match, so another bug in the same test is not hidden.
_SLIP = r"/pkt[23]: (replay starts 1 sample early|\d+/\d+ replayed samples differ|replay offset segments \(k, off, sample#\): \[\(0, -2, \d+\), \(\d+, -1, \d+\)\])"
_LATE = r"/pkt[12]: timing_ref is 1\.[56]\d\d symbols after the true preamble start"
_HITS = r"^%d single-symbol hits on pure noise in %d evaluations"          # exact: test_e2e_noise.py fixes the noise
_KNOWN = (  # name prefix, regex every reported failure must match, reason
    ("x_overlap", _SLIP, "a packet that overlaps the previous one is replayed one sample off (workaround: test_e2e_overlap.py)"),
    ("var_backdate3_sf", _SLIP, "REPLAY_BACKDATE=3 on a back-to-back second packet replays one sample off"),
    ("wrap_sf7_b3_hits3_bd3", _SLIP, "REPLAY_BACKDATE=3 on a back-to-back second packet replays one sample off"),
    ("var_antsel2_allstrong", _LATE, "SC_ANT_SEL=2 with all antennas strong: timing_ref up to 1.7 symbols late"),
    ("noise_sf7_bw125_n40_scfilt", _HITS % (1, 1500), "single-symbol false hits on pure noise with SC_FILT=1"),
    ("noise_sf7_bw250_n40_scfilt", _HITS % (5, 2500), "single-symbol false hits on pure noise with SC_FILT=1"),
    ("noise_guard_sf7_bw250_n24", _HITS % (1, 2500), "single-symbol false hits on noise near the level guard (23.5-24 codes rms)"),
    ("noise_stat_sf7_bw250_n24_long", _HITS % (4, 12000), "single-symbol false hits on noise near the level guard (23.5-24 codes rms)"),
    ("noise_stat_sf7_bw250_n24_hits1", _HITS % (1, 12000), "single-symbol false hits on noise near the level guard (23.5-24 codes rms)"),
)


def known_fail(name):
    """Regex for the known failure of test `name`, or None."""
    if name.startswith("var_backdate3_gap4"):
        return None
    for prefix, signature, _ in _KNOWN:
        if name == prefix if prefix.startswith("wrap_") else name.startswith(prefix):
            return signature
    return None


def register(mod_globals, name, coro):
    """Register coro as cocotb test `name`, as a known issue if it documents one."""
    coro.__name__ = name
    coro.__qualname__ = name
    signature = known_fail(name)
    mod_globals[name] = known_issue(signature, every=True)(coro) if signature else cocotb.test()(coro)


def sgn(v):
    return v.to_signed()


@one_transfer
async def spi_burst_read(dut, addr, n):
    dut.HOST_CS.value = 0
    await Timer(SCK_HALF, unit="ns")
    await _spi_byte(dut, 0x80 | (addr & 0x7F))
    out = []
    for _ in range(n):
        out.append(await _spi_byte(dut, 0xFF))
    await Timer(SCK_HALF, unit="ns")
    dut.HOST_CS.value = 1
    await Timer(500, unit="ns")
    return out


async def confirm_read(dut, addr, tries=6):
    """Firmware Spec read-coherency rule: two independent CS-framed reads agree."""
    last = await spi_read(dut, addr)
    for _ in range(tries):
        cur = await spi_read(dut, addr)
        if cur == last:
            return cur
        last = cur
    raise AssertionError(f"confirm_read(0x{addr:02X}) never stable")


class Cfg:
    def __init__(self, sf=7, bw=250, hits=None, sc_filt=0, tacc_filt=0, ant_sel=0,
                 mask=0xF, trim=0, backdate=None, amps=(40, 28, 20, 34),
                 phases=(0, 75, 230, 160), noise=4.0, cfo=0, npre=8, lead=3.37,
                 timeout=None, replay_delay=None, seed=1, name=None, model_extra_skip=None,
                 gap=1.3, npkts=2, thr=None, window=8, backoff=1):
        self.__dict__.update(locals())
        del self.__dict__['self']
        self.ss = 1 if bw == 250 else 2
        self.M = 1 << (sf + self.ss)
        bd = 1 if backdate is None else backdate
        rd = 1500 if replay_delay is None else replay_delay
        if timeout is None:
            self.timeout = 2 + window + bd + math.ceil(rd / self.M) + max(1, math.ceil(2500 / self.M))
        self.npay = max(2, self.timeout - npre - 6)
        self.sym_ns = self.M * 64 * CLK_NS
        self.name = name or f"sf{sf}bw{bw}"


class Rec:
    """Background recorders (read-only)."""

    def __init__(self, dut):
        self.dut = dut
        self.live = {}        # iq_samp_cnt -> 8-tuple (dcr output == training_acc/psram input)
        self.rpl = []         # (iq_samp_cnt, 8-tuple, rd_ptr)
        self.y = []           # dict per combiner output
        self.on = True

    def start(self):
        cocotb.start_soon(self._live())
        cocotb.start_soon(self._rpl())
        cocotb.start_soon(self._y())

    async def _live(self):
        d = self.dut
        p = d.u_dut.u_psram
        sig = (p.iq_i0, p.iq_q0, p.iq_i1, p.iq_q1, p.iq_i2, p.iq_q2, p.iq_i3, p.iq_q3)
        cnt = p.iq_sample_cnt
        ev = RisingEdge(d.u_dut.dcr_valid)
        while True:
            await ev
            self.live[int(cnt.value)] = tuple(s.value.to_signed() for s in sig)

    async def _rpl(self):
        d = self.dut
        p = d.u_dut.u_psram
        sig = (p.rpl_i0, p.rpl_q0, p.rpl_i1, p.rpl_q1, p.rpl_i2, p.rpl_q2, p.rpl_i3, p.rpl_q3)
        ev = RisingEdge(p.rpl_valid)
        while True:
            await ev
            self.rpl.append((int(p.iq_sample_cnt.value),
                             tuple(s.value.to_signed() for s in sig),
                             int(p.rd_ptr.value)))

    async def _y(self):
        d = self.dut
        u = d.u_dut
        c = u.u_comb
        ev = RisingEdge(c.y_valid)
        while True:
            await ev
            if not self.on:
                continue
            self.y.append(dict(
                cnt=int(u.iq_samp_cnt.value), nrpl=len(self.rpl),
                y=(c.y_i.value.to_signed(), c.y_q.value.to_signed()),
                mrc=int(c.use_mrc_r.value), ra=int(u.psram_replay_active_w.value),
                sil=int(u.psram_silence.value), pa=int(u.packet_active.value),
                pgs=int(u.rb_comb_post_gain_shift.value), bo=int(u.rb_remod_backoff_shift.value),
                rin=(u.remod_in_i.value.to_signed(), u.remod_in_q.value.to_signed()),
                rm=(d.mon_rm_i.value.to_signed(), d.mon_rm_q.value.to_signed())))


async def reset_and_configure(dut, cfg, log, restart_noise=False):
    d = dut
    d.HOST_CS.value = 1
    d.SPI_MOSI.value = 0
    d.SPI_SCK.value = 0
    d.RESETB.value = 0
    d.st_sf.value = cfg.sf
    d.st_bw125.value = 1 if cfg.bw == 125 else 0
    for k in range(4):
        getattr(d, f"st_amp{k}").value = int(round(cfg.amps[k] * 16))
        getattr(d, f"st_ph{k}").value = int(cfg.phases[k]) % 360
    d.st_noise.value = int(round(cfg.noise * 16))
    d.st_cfo.value = int(cfg.cfo)
    d.st_npre.value = cfg.npre
    d.st_npay.value = cfg.npay
    d.st_seed.value = cfg.seed
    d.psram_rd_skip.value = 5 + (cfg.trim if cfg.model_extra_skip is None else cfg.model_extra_skip)
    if restart_noise:       # during reset, so that nothing of an earlier test stays in the chip's filters
        d.st_restart.value = 1 - int(d.st_restart.value)
    await Timer(8 * CLK_NS, unit="ns")
    d.RESETB.value = 1
    await Timer(16 * CLK_NS, unit="ns")

    await spi_read(d, 0x00)
    assert await spi_read(d, 0x00) == 0xA7, "CHIP_ID"
    # reset values the firmware relies on
    rv = {a: await spi_read(d, a) for a in (0x0C, 0x0D, 0x0E, 0x0F, 0x1A, 0x27, 0x77, 0x78, 0x7B, 0x08)}
    assert rv[0x0E] == 0x02 and rv[0x0C] == 0x01 and rv[0x0D] == 0x00, f"SC reset values {rv}"
    assert rv[0x1A] & 1, "RX_HOLD not set out of reset"
    assert (rv[0x78] << 8 | rv[0x77]) == 1500 and rv[0x7B] == 1 and rv[0x0F] == 0x10, f"reset values {rv}"

    # ---- gated configuration under RX_HOLD (Firmware Spec section 0) ----
    await spi_write(d, 0x09, cfg.sf)
    await spi_write(d, 0x0A, 1 if cfg.bw == 125 else 0)
    await spi_write(d, 0x0B, cfg.timeout)
    if cfg.hits is not None:
        await spi_write(d, 0x0E, cfg.hits)
    if cfg.thr is not None:
        await spi_write(d, 0x0C, (cfg.thr >> 8) & 0xFF)
        await spi_write(d, 0x0D, cfg.thr & 0xFF)
    if cfg.ant_sel or cfg.sc_filt:
        await spi_write(d, 0x1B, (cfg.sc_filt << 2) | cfg.ant_sel)
    if cfg.tacc_filt or cfg.window != 8:
        await spi_write(d, 0x27, cfg.window | (cfg.tacc_filt << 5))
    if cfg.mask != 0xF:
        await spi_write(d, 0x08, (cfg.mask << 4))
    if cfg.trim:
        await spi_write(d, 0x7A, cfg.trim)
    if cfg.backdate is not None:
        await spi_write(d, 0x7B, cfg.backdate)
    if cfg.replay_delay is not None:
        await spi_write(d, 0x77, cfg.replay_delay & 0xFF)
        await spi_write(d, 0x78, cfg.replay_delay >> 8)
    # readback
    assert await spi_read(d, 0x09) == cfg.sf
    assert await spi_read(d, 0x0A) == (1 if cfg.bw == 125 else 0)
    assert await spi_read(d, 0x0B) == cfg.timeout
    assert await spi_read(d, 0x0E) == (2 if cfg.hits is None else cfg.hits)
    assert await spi_read(d, 0x1B) == ((cfg.sc_filt << 2) | cfg.ant_sel)
    assert await spi_read(d, 0x27) == (cfg.window | (cfg.tacc_filt << 5))
    assert await spi_read(d, 0x7A) == cfg.trim
    # PSRAM up, wait INIT_DONE
    await spi_write(d, 0x70, 0x01)
    ok = False
    for _ in range(400):
        await Timer(16 * CLK_NS, unit="ns")
        if (await confirm_read(d, 0x71)) & 0x08:
            ok = True
            break
    assert ok, "PSRAM INIT_DONE never set"
    assert not (await confirm_read(d, 0x1A)) & 0x02, "CFG_WR_REJECTED after config"
    await spi_write(d, 0x1A, 0x00)          # release RX_HOLD
    assert (await confirm_read(d, 0x1A)) == 0x00
    assert not int(d.IRQ_OUT.value), "IRQ pin high before any packet"


async def wait_irq_pin(dut, timeout_ns):
    """Wait for the IRQ pad to be high. Returns False on timeout."""
    if int(dut.IRQ_OUT.value):
        return True
    t = Timer(int(timeout_ns), unit="ns")
    r = RisingEdge(dut.IRQ_OUT)
    got = await First(r, t)
    return got is r


def z_from_bytes(zb):
    """48 bytes (0x40..0x6F) -> (6 complex pairs, 4 diag) as signed/unsigned 24-bit ints."""
    def s24(b):
        v = (b[0] << 16) | (b[1] << 8) | b[2]
        return v - (1 << 24) if v & 0x800000 else v
    pairs = []
    for p in range(6):
        o = p * 6
        pairs.append((s24(zb[o:o + 3]), s24(zb[o + 3:o + 6])))
    diag = [(zb[36 + 3 * k] << 16) | (zb[37 + 3 * k] << 8) | zb[38 + 3 * k] for k in range(4)]
    return pairs, diag


PAIRS = [(0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3)]


def internal_z(dut):
    t = dut.u_dut.u_tacc
    zi = [sgn(getattr(t, f"Zpair_i{p}").value) for p in range(6)]
    zq = [sgn(getattr(t, f"Zpair_q{p}").value) for p in range(6)]
    zd = [int(getattr(t, f"Zdiag_{k}").value) for k in range(4)]
    return zi, zq, zd


def model_z(live, a, b, D=1):
    """Spec model: Z over raw samples a..b inclusive. D>1: TACC_FILT accumulate-
    and-dump over D samples (rounded group mean), last partial group dumped."""
    xs = [live[i] for i in range(a, b + 1)]
    if D > 1:
        sh = {2: 1, 4: 2}[D]
        rnd = D // 2
        g = []
        for o in range(0, len(xs), D):
            grp = xs[o:o + D]
            vals = []
            for c in range(8):
                s = rnd + sum(x[c] for x in grp)
                v = (s >> sh)
                v = ((v + 128) & 0xFF) - 128
                vals.append(v)
            g.append(tuple(vals))
        xs = g
    x = np.array(xs, dtype=np.int64)
    c = x[:, 0::2] + 1j * x[:, 1::2]
    zi, zq = [], []
    for (k, l) in PAIRS:
        z = np.sum(c[:, k] * np.conj(c[:, l]))
        zi.append(int(round(z.real)))
        zq.append(int(round(z.imag)))
    zd = [int(np.sum(np.abs(c[:, k]) ** 2).round()) for k in range(4)]
    return zi, zq, zd, len(xs)


def weights_from_z(pairs, diag, mask=0xF, literal_spec=False):
    """Register-Map 'firmware eigenvector path': principal eigenvector of the
    Hermitian Z (Z_kl = sum x_k conj(x_l)), W = conj(v) * 32767 / vmax (Q1.15).
    literal_spec=True instead applies TRPR-WGN-005 literally: W_k = conj(Z_0k)."""
    Z = np.zeros((4, 4), dtype=complex)
    for p, (k, l) in enumerate(PAIRS):
        Z[k, l] = complex(pairs[p][0], pairs[p][1])
        Z[l, k] = np.conj(Z[k, l])
    for k in range(4):
        Z[k, k] = diag[k]
    en = [k for k in range(4) if (mask >> k) & 1]
    if literal_spec:
        v = np.zeros(4, dtype=complex)
        for k in en:
            v[k] = np.conj(Z[0, k])
        w = v
    else:
        Zs = Z[np.ix_(en, en)]
        ev, evec = np.linalg.eigh(Zs)
        v = np.zeros(4, dtype=complex)
        v[en] = evec[:, -1]
        w = np.conj(v)
    vmax = max(max(abs(w.real)), max(abs(w.imag)))
    w16 = []
    for k in range(4):
        w16.append((int(w[k].real * 32767 / vmax), int(w[k].imag * 32767 / vmax)))
    return w16


def w16_to_bytes(w16):
    out = []
    for (re, im) in w16:
        for v in (re, im):
            v &= 0xFFFF
            out += [v >> 8, v & 0xFF]
    return out


def w8_from_bytes(wb):
    def s8(b):
        return b - 256 if b & 0x80 else b
    return [(s8(wb[4 * k]), s8(wb[4 * k + 2])) for k in range(4)]


def model_comb(x, w8, pgs):
    """TRPR-MRC-001/002: plain complex MAC, >>> (8-pgs), saturate int8."""
    ai = aq = 0
    for k in range(4):
        xi, xq = x[2 * k], x[2 * k + 1]
        wr, wi = w8[k]
        ai += wr * xi - wi * xq
        aq += wr * xq + wi * xi
    sh = 8 - pgs
    yi, yq = ai >> sh, aq >> sh
    return (max(-128, min(127, yi)), max(-128, min(127, yq)))


def align(live, got, anchor, n=32):
    """Find |off|<=BAND such that got[k] == live[anchor+off+k] for the first n."""
    best = (None, -1)
    for off in range(-BAND, BAND + 1):
        hits = sum(1 for k in range(min(n, len(got))) if live.get(anchor + off + k) == got[k])
        if hits > best[1]:
            best = (off, hits)
    return best


class Result:
    def __init__(self):
        self.fail = []
        self.info = {}

    def check(self, cond, msg):
        if not cond:
            self.fail.append(msg)
        return cond


async def run_packet(dut, cfg, rec, res, tag, *, do_w=True, single_z=True, pgs_override=None,
                     early_commit=False, log=None, launched=False, late_max=1.25, next_at_before_end=None, allow_pre_irq=False, late_commit=None):
    """One packet, firmware view. Returns dict of measurements; failures go to res."""
    d = dut
    u = d.u_dut
    p = u.u_psram
    M = cfg.M
    log = log or d._log
    info = {}
    res.info[tag] = info
    ck = lambda c, m: res.check(c, f"{tag}: {m}")

    lock0 = int(d.mon_lock_cnt.value)
    # ---- launch the packet on the air ----
    if not launched:
        d.st_go.value = 1 - int(d.st_go.value)
    await Timer(4 * CLK_NS, unit="ns")

    if early_commit:
        # scenario 5: stray W_COMMIT during PREAMBLE_ACQ (after lock, before training done)
        pass

    # ---- IRQ: CORR_LOCK ----
    if not await wait_irq_pin(d, (cfg.npre + 6) * cfg.sym_ns):
        ck(False, f"no IRQ (lock) within {cfg.npre + 6} symbols of packet start; "
                  f"hits={int(d.mon_hit_cnt.value)} evals={int(d.mon_eval_cnt.value)} "
                  f"hit_count={int(u.u_sc.hit_count.value)}")
        return None
    st = await confirm_read(d, 0x02)
    pre = []
    while allow_pre_irq and not (st & 0x01) and len(pre) < 3:
        # e.g. a firmware noise window (TACC_NOISE_TRIG) completing during the preamble
        pre.append(st)
        await spi_write(d, 0x03, st)
        if not await wait_irq_pin(d, (cfg.npre + 6) * cfg.sym_ns):
            break
        st = await confirm_read(d, 0x02)
    info.update(pre_lock_irqs=pre)
    if not ck(st & 0x01, f"IRQ_STATUS=0x{st:02X} at first IRQ, CORR_LOCK not set"):
        return None
    await spi_write(d, 0x03, 0x01 | (st & 0x12 if allow_pre_irq else 0))
    t0 = int(d.st_start_samp.value)
    tref = int(p.timing_ref.value)
    lock_samp = int(d.mon_lock_samp.value)
    snaps = await spi_burst_read(d, 0x28, 8)
    first_hit = int.from_bytes(bytes(snaps[0:4]), "big")
    lock_snap = int.from_bytes(bytes(snaps[4:8]), "big")
    hits = (2 if cfg.hits is None else cfg.hits)
    info.update(t0=t0, tref=tref, lock_samp=lock_samp, first_hit=first_hit, lock_snap=lock_snap)
    ck(lock_snap - first_hit == hits * M, f"SC_LOCK_SNAP-SC_FIRST_HIT={lock_snap - first_hit}, expected {hits}*M={hits * M}")
    ck(tref == (lock_snap - (hits + 1) * M + 1) & 0xFFFFFFFF, f"timing_ref {tref} != lock_snap-(hits+1)M+1 ({lock_snap - (hits + 1) * M + 1})")
    ps = await confirm_read(d, 0x1C)
    ck(ps & 0x01, f"PACKET_STATUS=0x{ps:02X}: ACTIVE not set after lock")
    ast = await confirm_read(d, 0x1D)
    ck((ast >> 4) == cfg.mask and (ast & 3) == 0, f"ACTIVE_STATUS=0x{ast:02X}, expected mask {cfg.mask:X} mode 0")
    # buf_base arithmetic (address-exact; see test_replay_data._assert_buf_base_arith)
    nbd = int(p.replay_backdate_syms.value)
    ck(nbd in getattr(cfg, 'backdates', [1 if cfg.backdate is None else cfg.backdate]), f"replay_backdate_syms={nbd}")
    exp_bb = (int(p.lat_wr_ptr_bb.value) - (((int(p.lat_iq_sample_cnt_bb.value) - int(p.lat_timing_ref_bb.value)) + nbd * M) << 3)) & 0x7FFFFF
    ck(int(p.buf_base.value) == exp_bb, f"buf_base 0x{int(p.buf_base.value):06X} != 0x{exp_bb:06X}")
    info.update(buf_base=int(p.buf_base.value), wr_ptr_lock=int(p.lat_wr_ptr_bb.value))
    anchor = tref - nbd * M

    if early_commit:
        await spi_write(d, 0x1E, 0x01)

    # ---- IRQ: TRAINING_DONE ----
    if not await wait_irq_pin(d, (cfg.window + 4) * cfg.sym_ns):
        ck(False, "no IRQ (training_done) within 12 symbols of lock")
        return None
    st = await confirm_read(d, 0x02)
    if st & 0x04:
        ck(False, f"W_MISSED_PACKET IRQ before TRAINING_DONE (IRQ_STATUS=0x{st:02X})")
    if not ck(st & 0x02, f"IRQ_STATUS=0x{st:02X}, TRAINING_DONE not set"):
        return None
    tdone = int(d.mon_tdone_samp.value)
    info.update(tdone=tdone)
    ts = await confirm_read(d, 0x20)
    ck(ts & 0x01, f"TRAINING_STATUS=0x{ts:02X}")
    nb = await spi_burst_read(d, 0x21, 3)
    n_acc = ((nb[0] & 3) << 16) | (nb[1] << 8) | nb[2]
    zb = await spi_burst_read(d, 0x40, 48)            # one coherent burst (Firmware Spec)
    if single_z:
        zs = [await spi_read(d, 0x40 + i) for i in range(48)]
        ck(zs == zb, f"Z bank burst read != single reads: {[(hex(0x40+i), zb[i], zs[i]) for i in range(48) if zs[i] != zb[i]][:6]}")
        zb2 = await spi_burst_read(d, 0x40, 48)
        ck(zb2 == zb, "Z bank changed between two burst reads after TRAINING_DONE")
    pairs, diag = z_from_bytes(zb)
    zi, zq, zd = internal_z(d)
    n_int = int(u.u_tacc.n_acc.value)
    ck(n_acc == n_int, f"N_ACC SPI {n_acc} != internal {n_int}")
    ck([pp[0] for pp in pairs] == [v >> 8 for v in zi] and [pp[1] for pp in pairs] == [v >> 8 for v in zq]
       and diag == [v >> 8 for v in zd], f"Z bank over SPI != internal accumulators[31:8]: spi={pairs},{diag} int={zi},{zq},{zd}")
    # independent spec model of Z from the recorded stream
    D = (1 << cfg.ss) if cfg.tacc_filt else 1
    zmatch = None
    for off in range(-BAND, BAND + 1):
        b = tref + cfg.window * M - 1 + off
        for a_adj in range(D):
            nraw = n_acc * D - a_adj
            a = b - nraw + 1
            if a not in rec.live or b not in rec.live:
                continue
            mzi, mzq, mzd, ng = model_z(rec.live, a, b, D)
            if ng == n_acc and mzi == zi and mzq == zq and mzd == zd:
                zmatch = (off, a - tref, nraw)
                break
        if zmatch:
            break
    ck(zmatch is not None, f"Z accumulators do not equal spec model sum over any window ending timing_ref+{cfg.window}M-1+-{BAND} (n_acc={n_acc})")
    first = (hits + 1) * M + 1                       # training starts on the sample after the lock
    ck(zmatch is None or zmatch == (0, first, cfg.window * M - first),
       f"training window (end offset, first sample, length) {zmatch}, expected {(0, first, cfg.window * M - first)} from timing_ref")
    info.update(n_acc=n_acc, zmatch=zmatch, zdiag=diag, zwin_start_rel=(zmatch[1] if zmatch else None))
    ck(abs(tdone - (tref + cfg.window * M)) <= 3, f"training_done at sample {tdone}, expected timing_ref+{cfg.window}M={tref + cfg.window * M}")

    # ---- weights (firmware eigenvector path) ----
    w8 = None
    pgs = 0
    if do_w and late_commit is not None:
        n0 = len(rec.rpl)
        rvl = RisingEdge(p.rpl_valid)
        while len(rec.rpl) < n0 + late_commit:
            await rvl
    if do_w:
        w16 = weights_from_z(pairs, diag, cfg.mask)
        wbytes = w16_to_bytes(w16)
        amp = [math.sqrt(max(diag[k], 0) * 256.0 / max(n_acc, 1)) for k in range(4)]
        w8p = w8_from_bytes(wbytes)
        est = sum(math.hypot(*w8p[k]) * amp[k] for k in range(4)) / 256.0
        pgs = 0
        while pgs < 7 and est * (2 << pgs) <= 90:
            pgs += 1
        if pgs_override is not None:
            pgs = pgs_override
        info.update(amp=[round(a, 1) for a in amp], est_out=round(est * (1 << pgs), 1), pgs=pgs)
        for i, bte in enumerate(wbytes):
            await spi_write(d, 0x30 + i, bte)
        await spi_write(d, 0x0F, cfg.backoff << 4 | pgs)
        await spi_write(d, 0x1E, 0x01)                 # W_COMMIT
        commit_samp = int(u.iq_samp_cnt.value)
        await Timer(8 * CLK_NS, unit="ns")
        wc = await confirm_read(d, 0x1E)
        if early_commit:
            info.update(wgt_ctrl_after_commit=wc)
        elif late_commit is not None:
            info.update(wgt_ctrl_after_commit=wc)
            # W_MISSED (bit3) is legitimately set too if the commit came after the W_PENDING timeout (tref+13M)
            ck((wc & 0x32) == 0x12, f"WGT_CTRL=0x{wc:02X} after a commit during replay: expected W_VALID|W_COMMIT_LATE")
            ck(bool(wc & 0x08) == (commit_samp - tref > 13 * M), f"WGT_CTRL=0x{wc:02X}: W_MISSED vs commit at tref+{(commit_samp - tref) / M:.2f}M (timeout 13M)")
        else:
            ck(wc & 0x02, f"WGT_CTRL=0x{wc:02X}: W_VALID not set after commit")
            ck(not (wc & 0x38), f"WGT_CTRL=0x{wc:02X}: W_MISSED/W_COMMIT_LATE/W_WR_REJECTED set")
        rb = await spi_burst_read(d, 0x30, 16)
        if not early_commit:
            ck(rb == wbytes, f"W bank readback {rb} != written {wbytes}")
        w8 = w8_from_bytes(rb)
        info.update(w8=w8, commit_rel_tdone=commit_samp - tdone, w_written=w8p)
        ps = await confirm_read(d, 0x1C)
        if not early_commit:
            ck((ps & 0x4F) == 0x47, f"PACKET_STATUS=0x{ps:02X}, expected ACTIVE, phase 3, W_VALID")
        if late_commit is None:
            ck(not int(p.replay_active.value), "replay already active when W committed (firmware too slow for check)")
    await spi_write(d, 0x03, 0x02)

    if next_at_before_end is not None:
        async def _pre():
            target = tref + cfg.timeout * M - int(next_at_before_end * M)
            ev = RisingEdge(u.dcr_valid)
            while int(u.iq_samp_cnt.value) < target:
                await ev
            while int(d.st_busy.value):
                await ev
            d.st_seed.value = cfg.seed + 7
            d.st_go.value = 1 - int(d.st_go.value)
        cocotb.start_soon(_pre())

    # ---- mid-replay status ----
    n_before = len(rec.rpl) if late_commit is None or not do_w else n0
    rv = RisingEdge(p.rpl_valid)
    tmo = Timer(int((cfg.timeout + 4) * cfg.sym_ns), unit="ns")
    got_rpl = True
    while len(rec.rpl) < n_before + 200:
        if (await First(rv, tmo)) is tmo:
            got_rpl = False
            break
    ck(got_rpl, f"fewer than 200 replayed samples ({len(rec.rpl) - n_before}) before packet timeout")
    if got_rpl:
        pst = await confirm_read(d, 0x71)
        ck((pst & 0x10) and not (pst & 0x64), f"PSRAM_STATUS=0x{pst:02X} mid-replay (want REPLAY_ACTIVE, no SKIP/MISSED/OVERFLOW)")
    tog0 = (int(d.mon_remod_tog_i.value), int(d.mon_remod_tog_q.value))

    # ---- IRQ: PACKET_DONE ----
    if not await wait_irq_pin(d, (cfg.timeout + 6) * cfg.sym_ns):
        ck(False, "no PACKET_DONE IRQ")
        return None
    st = await confirm_read(d, 0x02)
    for _ in range(4 * (cfg.timeout + 6)):
        if st & 0x08:
            break
        await Timer(int(0.25 * cfg.sym_ns), unit="ns")
        st = await confirm_read(d, 0x02)
    exp_end = 0x08 if do_w else 0x0C
    if do_w and late_commit is not None and info.get('wgt_ctrl_after_commit', 0) & 0x08:
        exp_end = 0x0C
    ck(st == exp_end, f"IRQ_STATUS=0x{st:02X} at packet end, expected 0x{exp_end:02X}")
    await spi_write(d, 0x03, 0xFF)
    await Timer(8 * CLK_NS, unit="ns")
    ck(not int(d.IRQ_OUT.value), "IRQ pin still high after clearing all")
    tog1 = (int(d.mon_remod_tog_i.value), int(d.mon_remod_tog_q.value))
    info.update(wr_ptr_end=int(p.wr_ptr.value))
    pa_fall = int(d.mon_pa_fall_samp.value)
    info.update(pa_fall=pa_fall, pkt_len_syms=(pa_fall - tref) / M)
    ck(abs((pa_fall - tref) - cfg.timeout * M) <= 3, f"packet ended {pa_fall - tref} samples after timing_ref, expected T*M={cfg.timeout * M}")
    pst = await confirm_read(d, 0x71)
    ck(not (pst & 0x74), f"PSRAM_STATUS=0x{pst:02X} after packet (REPLAY_ACTIVE/SKIP/MISSED/OVERFLOW)")
    wc = await confirm_read(d, 0x1E)
    ck(not (wc & 0x3A) or early_commit or late_commit is not None or not do_w, f"WGT_CTRL=0x{wc:02X} after packet")
    info.update(wgt_ctrl_end=wc)
    hold = await confirm_read(d, 0x1A)
    ck(hold == 0, f"RX_HOLD reg=0x{hold:02X} after packet (CFG_WR_REJECTED?)")
    ps = await confirm_read(d, 0x1C)
    ck((ps & 0x4F) == 0, f"PACKET_STATUS=0x{ps:02X} after packet")
    ck(int(d.mon_lock_cnt.value) == lock0 + 1, f"{int(d.mon_lock_cnt.value) - lock0} locks during this packet")

    # ================= offline checks =================
    # (1) timing_ref vs the true preamble start (energy onset in the recorded stream)
    ksel = cfg.ant_sel
    pw = lambda i: (rec.live[i][2 * ksel] ** 2 + rec.live[i][2 * ksel + 1] ** 2) if i in rec.live else 0
    plateau = sum(pw(i) for i in range(t0 + 2 * M, t0 + 3 * M)) / M
    onset = None
    W8 = 8
    for i in range(t0 - 8, t0 + 200):
        if sum(pw(j) for j in range(i, i + W8)) / W8 > 0.5 * plateau:
            onset = i
            break
    late = (tref - onset) / M if onset is not None else None
    info.update(onset=onset, dec_delay=(onset - t0 if onset is not None else None),
                late_syms=late, plateau_rms=round(math.sqrt(plateau), 1),
                lock_after_start_syms=(lock_samp - onset) / M if onset is not None else None)
    if ck(onset is not None, "could not find preamble energy onset in recorded stream"):
        ck(-0.02 <= late <= late_max, f"timing_ref is {late:.3f} symbols after the true preamble start (expect 0..~1.15)")
        info.update(anchor_rel_start_syms=(anchor - onset) / M)

    # (2) replay: bit-exact from the anchor, contiguous to packet end
    rp = rec.rpl[n_before:]
    if ck(len(rp) > 0, "no replayed samples"):
        got = [r[1] for r in rp]
        off, h = align(rec.live, got, anchor)
        ck(h == min(32, len(got)), f"replay does not start at timing_ref-{nbd}M (+-{BAND}): best {h}/32 at off={off}")
        # the sample captured at timing_ref carries the count before it: the replay starts exactly there
        ck(h < min(32, len(got)) or off == -1, f"replay starts {abs(off + 1)} sample{'s' * (abs(off + 1) != 1)} {'early' if off < -1 else 'late'}")
        mism = [k for k in range(len(got)) if rec.live.get(anchor + off + k) != got[k]]
        ck(not mism, f"{len(mism)}/{len(got)} replayed samples differ from the captured stream "
                     f"(first k={mism[0] if mism else None}: got {got[mism[0]] if mism else None} exp {rec.live.get(anchor + off + mism[0]) if mism else None})")
        if mism:
            # diagnose: piecewise offset of the replayed stream vs the captured stream
            segs = []
            k = 0
            while k < len(got):
                o2 = None
                for o in range(-6, 7):
                    if all(rec.live.get(anchor + o + k + j) == got[k + j] for j in range(min(8, len(got) - k))):
                        o2 = o
                        break
                if not segs or segs[-1][1] != o2:
                    segs.append((k, o2, anchor + k))
                k += 1 if o2 is None else 8
            info.update(rpl_segments=segs[:12])
            ck(False, f"replay offset segments (k, off, sample#): {segs[:12]}")
        info.update(rd_wrapped=any(rp[i + 1][2] < rp[i][2] for i in range(len(rp) - 1)),
                    rd_step_ok=all(((rp[i + 1][2] - rp[i][2]) & 0x7FFFFF) == 8 for i in range(len(rp) - 1)),
                    rpl_last_rdptr=rp[-1][2])
        ck(info['rd_step_ok'], "rd_ptr did not advance by +8 mod 2^23 on every replayed sample")
        cnts = [r[0] for r in rp]
        gaps = [cnts[i + 1] - cnts[i] for i in range(len(cnts) - 1)]
        ck(all(g == 1 for g in gaps), f"replay not one-per-sample: gap histogram {sorted(set(gaps))}")
        exp_first = tdone + (1500 if cfg.replay_delay is None else cfg.replay_delay)
        info.update(n_rpl=len(rp), rpl_off=off, rpl_mism=len(mism), rpl_first_rel_tdone=cnts[0] - tdone,
                    rpl_last_rel_end=cnts[-1] - pa_fall, rpl_first_rdptr=rp[0][2])
        ck(abs(cnts[0] - exp_first) <= 8, f"replay started {cnts[0] - tdone} samples after training_done, expected REPLAY_DELAY")
        ck(-3 <= cnts[-1] - pa_fall <= 1, f"replay stopped {cnts[-1] - pa_fall} samples relative to packet end")

    # (3) combiner / remod-input vs spec model
    ys = [yy for yy in rec.y if tref + 0 <= yy['cnt'] <= pa_fall + 2 and yy['cnt'] >= lock_samp]
    n_mrc = n_bad = n_sil_bad = n_byp_replay = n_rin_bad = n_byp_bad = n_byp_after_mrc = 0
    first_bad = None
    yrep = []
    for yy in ys:
        if yy['sil']:
            if yy['rin'] != (0, 0):
                n_sil_bad += 1
            continue
        if not yy['ra']:
            continue
        x = rec.rpl[yy['nrpl'] - 1][1]
        if yy['mrc'] and w8 is not None:
            n_mrc += 1
            exp = model_comb(x, w8, pgs)
            if exp != yy['y']:
                n_bad += 1
                first_bad = first_bad or (yy['cnt'], x, yy['y'], exp)
            exp_r = (yy['y'][0] >> cfg.backoff, yy['y'][1] >> cfg.backoff)
            if yy['rin'] != exp_r:
                n_rin_bad += 1
            yrep.append(yy)
        else:
            n_byp_replay += 1
            ba = [k for k in range(4) if (cfg.mask >> k) & 1][0]
            if yy['y'] != (x[2 * ba], x[2 * ba + 1]) or yy['rin'] != yy['y']:
                n_byp_bad += 1
            if n_mrc:
                n_byp_after_mrc += 1
    info.update(n_y_mrc=n_mrc, n_y_bad=n_bad, n_byp_replay=n_byp_replay, n_byp_bad=n_byp_bad)
    ck(n_byp_bad == 0, f"{n_byp_bad} bypass outputs during replay != raw lowest-enabled-antenna sample (or remod input backed off)")
    ck(n_byp_after_mrc == 0, f"{n_byp_after_mrc} bypass outputs AFTER the output had switched to MRC")
    if not do_w:
        ck(n_mrc == 0 and n_byp_replay > 100, f"no-commit packet: mrc={n_mrc} bypass={n_byp_replay}")
    if late_commit is not None and do_w:
        ck(abs(n_byp_replay - late_commit) < 200 and n_mrc > 100, f"late commit after {late_commit} replayed samples: bypass={n_byp_replay} mrc={n_mrc}")
    ck(n_sil_bad == 0, f"{n_sil_bad} non-zero remod inputs while psram_silence")
    if do_w and not early_commit and late_commit is None:
        ck(n_byp_replay == 0, f"{n_byp_replay} replayed samples went out as BYPASS although W was committed before replay start")
    if do_w and not early_commit:
        ck(n_mrc > 100, f"only {n_mrc} MRC outputs during replay")
        ck(n_bad == 0, f"{n_bad}/{n_mrc} combiner outputs != spec model sat8(sum(W*x)>>>(8-pgs)); first {first_bad}")
        ck(n_rin_bad == 0, f"{n_rin_bad} remod inputs != y>>>1 (REMOD_BACKOFF_SHIFT=1)")
        # coherence: |sum W x| vs sum |W||x|
        if yrep:
            num = den = 0.0
            sat = 0
            for yy in yrep:
                x = rec.rpl[yy['nrpl'] - 1][1]
                s = sum(complex(*w8[k]) * complex(x[2 * k], x[2 * k + 1]) for k in range(4))
                num += abs(s)
                den += sum(abs(complex(*w8[k])) * abs(complex(x[2 * k], x[2 * k + 1])) for k in range(4))
                if abs(yy['y'][0]) >= 127 or abs(yy['y'][1]) >= 127:
                    sat += 1
            yr = math.sqrt(sum(yy['y'][0] ** 2 + yy['y'][1] ** 2 for yy in yrep) / len(yrep))
            # same data, weights per the LITERAL text of TRPR-WGN-005 (W_k = conj(Z_0k))
            wl = w8_from_bytes(w16_to_bytes(weights_from_z(pairs, diag, cfg.mask, literal_spec=True)))
            numl = denl = 0.0
            for yy in yrep:
                x = rec.rpl[yy['nrpl'] - 1][1]
                numl += abs(sum(complex(*wl[k]) * complex(x[2 * k], x[2 * k + 1]) for k in range(4)))
                denl += sum(abs(complex(*wl[k])) * abs(complex(x[2 * k], x[2 * k + 1])) for k in range(4))
            info.update(coherence=round(num / max(den, 1e-9), 3), y_rms=round(yr, 1), y_sat=sat,
                        coh_literal_wgn005=round(numl / max(denl, 1e-9), 3))
            ck(num / max(den, 1e-9) > 0.85, f"MRC not coherent: |sum W x|/sum|W||x| = {num / max(den, 1e-9):.3f}")
            # (4) REMOD pins carry the signal: sinc^2 of the pin stream vs remod input
            best = 0.0
            for lag in range(0, 6):
                a = np.array([complex(*yrep[i]['rin']) for i in range(len(yrep) - lag)])
                b = np.array([complex(*yrep[i + lag]['rm']) for i in range(len(yrep) - lag)])
                a = a - a.mean()
                b = b - b.mean()
                c = abs(np.vdot(a, b)) / max(1e-9, np.linalg.norm(a) * np.linalg.norm(b))
                best = max(best, c)
            info.update(remod_corr=round(float(best), 3), remod_tog=(tog1[0] - tog0[0], tog1[1] - tog0[1]))
            ck(best > 0.8, f"REMOD pin stream does not track remod input (corr {best:.3f})")
            ck(tog1[0] - tog0[0] > 1000 and tog1[1] - tog0[1] > 1000, f"REMOD pins not toggling: {tog1[0] - tog0[0]}, {tog1[1] - tog0[1]}")
    log.info(f"{tag}: {info}")
    return info


async def run_flow(dut, cfg, npkts=None, start_hook=None, overlap=None, **kw):
    log = dut._log
    res = Result()
    rec = Rec(dut)
    await reset_and_configure(dut, cfg, log)
    if start_hook is not None:
        await start_hook(dut, cfg)
    rec.start()
    await Timer(int(cfg.lead * cfg.sym_ns), unit="ns")
    n = cfg.npkts if npkts is None else npkts
    for i in range(n):
        kw2 = dict(kw)
        if overlap is not None:
            if i + 1 < n:
                kw2['next_at_before_end'] = overlap
            if i > 0:
                kw2['launched'] = True
                kw2['late_max'] = overlap + 2.3
        info = await run_packet(dut, cfg, rec, res, f"{cfg.name}/pkt{i + 1}", **kw2)
        if info is None:
            break
        if i + 1 < n and overlap is None:
            # wait for the transmitter to go quiet, then an idle gap
            while int(dut.st_busy.value):
                await Timer(int(0.05 * cfg.sym_ns), unit="ns")
            await Timer(int(cfg.gap * cfg.sym_ns), unit="ns")
            dut.st_seed.value = cfg.seed + i + 1
    for f in res.fail:
        log.error("E2E-FAIL " + f)
    log.info(f"E2E-SUMMARY {cfg.name}: {'PASS' if not res.fail else 'FAIL(%d)' % len(res.fail)}")
    return res, rec
