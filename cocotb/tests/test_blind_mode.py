"""
test_blind_mode.py -- BLIND_EN (0x27[4]) / TACC_FILT (0x27[5]) end to end
through trouper_top (planning/blind-combining-direction-2026-12-09.md).

Blind mode = continuous blind block combining with no SC gating:
  * training_acc runs a free-running grid of (W+1)-symbol periods: W symbols
    accumulated, TRAINING_DONE + IRQ, 1-symbol gap for the host Z read;
  * psram_buf_ctrl replays continuously at REPLAY_DELAY x 64 samples behind the
    live stream and never leaves S_REPLAY while BLIND_EN=1;
  * the combiner is forced to MRC, the W shadow stays writable, and a W write
    takes effect without W_COMMIT;
  * the packet FSM stays idle and the SC detector never locks (no delay-line
    reads), even with a one-hit lock threshold armed.
TACC_FILT adds a per-branch accumulate-and-dump over D = 2^sample_shift ahead of
the correlator (Z bit-exact against a Python reference from the recorded
correlator inputs).

Tests:
  test_blind_replay_fixed_delay    BLIND-1  continuous replay, fixed delay, bit-exact data
  test_blind_block_grid_z_filt     BLIND-2  grid timing, IRQ per block, Z/N_ACC bit-exact
                                            (TACC_FILT=1, BW250 D=2), SPI Z read in the gap,
                                            packet FSM idle / no sc_lock / noise trig rejected
  test_blind_block_grid_z_nofilt   BLIND-2  same, TACC_FILT=0
  test_blind_block_grid_z_bw125    BLIND-2  same, TACC_FILT=1 at BW125 (D=4)
  test_blind_mrc_weights           BLIND-3  combiner MRC on the replay stream, bit-exact vs
                                            reference, W rewrite takes effect with no commit
  test_blind_exit_to_packet        BLIND-4  leave blind mode under RX_HOLD -> S_WRITE, then a
                                            normal SC-locked packet trains and replays
"""

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, Timer

from test_trouper_top import CLK_NS, spi_read, spi_write, release_rx_hold, assert_rx_hold
from test_bypass_e2e import sdm_driver_multi
from test_mrc_golden import _ref as mrc_ref

PAIRS = [(0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3)]
S_WRITE, S_REPLAY = 2, 3
SF = 7


def _M(sample_shift):
    return 1 << (SF + sample_shift)


async def _blind_setup(dut, *, tag, win=8, filt=False, bw125=False, delay_units=None,
                       pgs=1):
    """Reset, configure blind mode under RX_HOLD, release the hold (SC live,
    one-hit threshold), bring PSRAM up. Returns (M, period_samples)."""
    ss = 2 if bw125 else 1
    M = _M(ss)
    period = (win + 1) * M
    if delay_units is None:
        delay_units = period // 64          # one whole block
    cocotb.start_soon(Clock(dut.IQ_CLK, CLK_NS, unit="ns").start())
    dut.HOST_CS.value = 1
    dut.SPI_MOSI.value = 0
    dut.SPI_SCK.value = 0
    dut.IQ_DATA_I.value = 0
    dut.IQ_DATA_Q.value = 0
    dut.RESETB.value = 0
    await Timer(4 * CLK_NS, unit="ns")
    dut.RESETB.value = 1
    await Timer(8 * CLK_NS, unit="ns")
    cocotb.start_soon(sdm_driver_multi(dut))
    await spi_read(dut, 0x00)

    await spi_write(dut, 0x09, SF)
    await spi_write(dut, 0x0A, 1 if bw125 else 0)
    await spi_write(dut, 0x0C, 0x01)        # low SC threshold: would lock fast
    await spi_write(dut, 0x0D, 0x00)
    await spi_write(dut, 0x0E, 0x00)        # one-hit mode
    v27 = 0x10 | (0x20 if filt else 0) | (win & 0x0F)
    await spi_write(dut, 0x27, v27)
    rb = await spi_read(dut, 0x27)
    assert rb == v27, f"{tag}: 0x27 readback 0x{rb:02X} != 0x{v27:02X}"
    await spi_write(dut, 0x77, delay_units & 0xFF)
    await spi_write(dut, 0x78, (delay_units >> 8) & 0xFF)
    await spi_write(dut, 0x0F, pgs & 0x07)  # REMOD_BACKOFF_SHIFT 0
    await release_rx_hold(dut)

    await spi_write(dut, 0x70, 0x01)
    for _ in range(500):
        await Timer(8 * CLK_NS, unit="ns")
        if (await spi_read(dut, 0x71)) & 0x08:
            break
    else:
        assert False, f"{tag}: PSRAM INIT_DONE never set"
    for _ in range(50):
        st = await spi_read(dut, 0x71)
        if (st & 0x03) == S_REPLAY:
            break
    assert (st & 0x03) == S_REPLAY, f"{tag}: PSRAM_STATUS 0x{st:02X}: not S_REPLAY in blind mode"
    assert st & 0x10, f"{tag}: REPLAY_ACTIVE not set in blind mode (0x{st:02X})"
    assert not (st & 0x80), f"{tag}: BUF_ACTIVE set in blind mode (0x{st:02X})"
    dut._log.info(f"{tag}: blind replay entered (PSRAM_STATUS=0x{st:02X}), M={M} period={period}")
    return M, period, delay_units * 64


class _Watchdog:
    """Fails loudly if the packet machinery wakes up while blind."""

    def __init__(self, dut):
        self.dut = dut
        self.armed = True
        self.events = []

    def start(self):
        cocotb.start_soon(self._run())

    async def _run(self):
        u = self.dut.u_dut
        while True:
            await RisingEdge(self.dut.IQ_CLK)
            if not self.armed:
                continue
            for name, sig in (("sc_lock", u.sc_lock), ("packet_active", u.packet_active),
                              ("training_done_pkt", u.training_done_pkt),
                              ("buf_active", u.u_psram.buf_active)):
                if int(sig.value):
                    self.events.append(name)

    def check(self, tag):
        assert not self.events, f"{tag}: packet machinery active in blind mode: " \
                                f"{sorted(set(self.events))}"


class _TaccRecorder:
    """Correlator inputs keyed by training_acc's own sample_count."""

    def __init__(self, dut):
        self.dut = dut
        self.s = {}

    def start(self):
        cocotb.start_soon(self._run())

    async def _run(self):
        t = self.dut.u_dut.u_tacc
        while True:
            await RisingEdge(self.dut.IQ_CLK)
            if int(t.iq_valid.value):
                self.s[int(t.sample_count.value)] = tuple(
                    (getattr(t, f"raw_i{a}").value.signed_integer,
                     getattr(t, f"raw_q{a}").value.signed_integer) for a in range(4))


def _z_ref(rec, start, end, D, ss):
    rnd = D // 2 if D > 1 else 0
    sh = ss if D > 1 else 0
    idx = list(range(start, end + 1))
    xs = []
    for g in range(0, len(idx), D):
        grp = idx[g:g + D]
        xs.append([((sum(rec[k][a][0] for k in grp) + rnd) >> sh,
                    (sum(rec[k][a][1] for k in grp) + rnd) >> sh) for a in range(4)])
    zi = [sum(x[a][0] * x[b][0] + x[a][1] * x[b][1] for x in xs) for a, b in PAIRS]
    zq = [sum(x[a][1] * x[b][0] - x[a][0] * x[b][1] for x in xs) for a, b in PAIRS]
    zd = [sum(x[a][0] ** 2 + x[a][1] ** 2 for x in xs) for a in range(4)]
    return len(xs), zi, zq, zd


def _z_rtl(t):
    zi = [getattr(t, f"Zpair_i{p}").value.signed_integer for p in range(6)]
    zq = [getattr(t, f"Zpair_q{p}").value.signed_integer for p in range(6)]
    zd = [int(getattr(t, f"Zdiag_{k}").value) for k in range(4)]
    return int(t.n_acc.value), zi, zq, zd


async def _spi_read24(dut, addr):
    v = 0
    for k in range(3):
        v = (v << 8) | await spi_read(dut, addr + k)
    return v


async def _block_grid(dut, *, tag, filt, bw125, nblocks=3):
    win = 8
    wd = _Watchdog(dut)
    wd.start()
    rec = _TaccRecorder(dut)
    rec.start()
    M, period, _ = await _blind_setup(dut, tag=tag, win=win, filt=filt, bw125=bw125)
    ss = 2 if bw125 else 1
    D = (1 << ss) if filt else 1
    t = dut.u_dut.u_tacc
    sym_ns = M * 64 * CLK_NS

    # Noise trigger must be rejected while the grid owns the accumulator.
    await spi_write(dut, 0x1F, 0x01)
    assert (await spi_read(dut, 0x1F)) & 0x02, f"{tag}: TACC_NOISE_TRIG not rejected in blind mode"
    await spi_write(dut, 0x1F, 0x02)        # W1C the sticky

    starts = []
    prev_done = 0
    blocks = 0
    await spi_write(dut, 0x03, 0xFF)        # clear IRQs
    budget = int((nblocks + 2) * period * 64 * 1.2)
    for _ in range(budget):
        await RisingEdge(dut.IQ_CLK)
        d = int(t.training_done.value)
        if d and not prev_done:
            a0 = int(t.acc_start.value); a1 = a0 + int(t.acc_len.value)
            assert a1 - a0 + 1 == win * M, f"{tag}: window {a1 - a0 + 1} != {win * M}"
            if starts:
                assert a0 - starts[-1] == period, \
                    f"{tag}: grid step {a0 - starts[-1]} != period {period}"
            starts.append(a0)
            got = _z_rtl(t)
            exp = _z_ref(rec.s, a0, a1, D, ss)
            assert got[0] == exp[0], f"{tag}: block {blocks} N_ACC {got[0]} != {exp[0]}"
            assert got == exp, f"{tag}: block {blocks} Z mismatch\n got {got}\n exp {exp}"
            dut._log.info(f"{tag}: block {blocks} start {a0} n_acc {got[0]} Z bit-exact")
            # Host-side read in the gap: IRQ set, Z01 over SPI == internal [31:8]
            irq = await spi_read(dut, 0x02)
            assert irq & 0x02, f"{tag}: TRAINING_DONE IRQ not set at block {blocks}"
            nacc = await _spi_read24(dut, 0x21)
            assert nacc == got[0], f"{tag}: N_ACC over SPI {nacc} != {got[0]}"
            zi01 = await _spi_read24(dut, 0x40)
            assert zi01 == ((got[1][0] >> 8) & 0xFFFFFF), \
                f"{tag}: Z01_I over SPI 0x{zi01:06X} != 0x{(got[1][0] >> 8) & 0xFFFFFF:06X}"
            assert int(t.training_done.value), \
                f"{tag}: Z read did not fit in the 1-symbol gap (next block re-armed)"
            await spi_write(dut, 0x03, 0x02)    # clear TRAINING_DONE IRQ for the next block
            blocks += 1
            if blocks >= nblocks:
                break
        prev_done = d
    assert blocks >= nblocks, f"{tag}: only {blocks}/{nblocks} blocks completed"
    st = await spi_read(dut, 0x71)
    assert (st & 0x03) == S_REPLAY and st & 0x10, f"{tag}: replay left S_REPLAY (0x{st:02X})"
    wd.check(tag)
    assert int(dut.u_dut.W_valid.value) == 0, f"{tag}: packet-FSM W_valid set in blind mode"
    del sym_ns


@cocotb.test()
async def test_blind_block_grid_z_filt(dut):
    """BLIND-2: grid, IRQ per block, Z bit-exact with TACC_FILT=1 (BW250, D=2)."""
    await _block_grid(dut, tag="blind2_filt", filt=True, bw125=False)


@cocotb.test()
async def test_blind_block_grid_z_nofilt(dut):
    """BLIND-2: same with TACC_FILT=0 (every sample correlated)."""
    await _block_grid(dut, tag="blind2_nofilt", filt=False, bw125=False)


@cocotb.test()
async def test_blind_block_grid_z_bw125(dut):
    """BLIND-2: TACC_FILT=1 at BW125 (D=4)."""
    await _block_grid(dut, tag="blind2_bw125", filt=True, bw125=True, nblocks=2)


@cocotb.test()
async def test_blind_replay_fixed_delay(dut):
    """BLIND-1: continuous replay, gap == REPLAY_DELAY x 64 x 8 bytes, data
    bit-exact against the live stream delayed by exactly that many samples."""
    tag = "blind1_delay"
    wd = _Watchdog(dut)
    wd.start()
    live = {}
    p = dut.u_dut.u_psram

    async def rec():
        while True:
            await RisingEdge(dut.IQ_CLK)
            if int(p.iq_valid.value):
                live[int(p.iq_sample_cnt.value)] = tuple(
                    getattr(p, f"iq_{c}{a}").value.signed_integer
                    for a in range(4) for c in "iq")
    cocotb.start_soon(rec())
    M, period, dly = await _blind_setup(dut, tag=tag, delay_units=20)   # 1280 samples

    # Wait out the stale-memory span, then collect replayed samples with the
    # live sample count at their rpl_valid.
    await Timer((dly + 64) * 64 * CLK_NS, unit="ns")
    got = []
    gaps = set()
    while len(got) < 600:
        await RisingEdge(dut.IQ_CLK)
        if int(p.rpl_valid.value):
            got.append((int(p.iq_sample_cnt.value), tuple(
                getattr(p, f"rpl_{c}{a}").value.signed_integer
                for a in range(4) for c in "iq")))
        if not int(p.qpi_busy.value):
            gaps.add((int(p.wr_ptr.value) - int(p.rd_ptr.value)) & 0x7FFFFF)
    assert gaps == {dly * 8}, f"{tag}: idle wr-rd gap {sorted(gaps)} != {{{dly * 8}}} bytes"
    best = None
    for off in range(-dly - 4, -dly + 5):
        hits = sum(1 for cnt, s in got if live.get(cnt + off) == s)
        if best is None or hits > best[1]:
            best = (off, hits)
    assert best[1] == len(got), \
        f"{tag}: replay not a fixed-delay copy (best offset {best[0]}: {best[1]}/{len(got)})"
    assert abs(best[0] + dly) <= 3, f"{tag}: replay delay {-best[0]} != {dly} (+-3)"
    nz = sum(1 for _, s in got if any(s))
    assert nz > len(got) // 2, f"{tag}: replayed stream mostly zero ({nz}/{len(got)})"
    wd.check(tag)
    dut._log.info(f"{tag}: {len(got)} replayed samples bit-exact at delay {-best[0]} "
                  f"(programmed {dly}), gap {dly * 8} B")


async def _check_mrc(dut, n, w, pgs, tag):
    """n clean x_valid->y_valid pairings, y == reference(x, W)."""
    c = dut.u_dut.u_comb
    pend, caps, ok = None, 0, 0
    for _ in range(n * 200):
        await RisingEdge(dut.IQ_CLK)
        if int(c.x_valid.value):
            pend = [complex(getattr(c, f"x_i{k}").value.signed_integer,
                            getattr(c, f"x_q{k}").value.signed_integer) for k in range(4)]
            caps += 1
        if int(dut.u_dut.comb_y_valid.value):
            if pend is not None and caps == 1:
                assert int(c.use_mrc.value) == 1, f"{tag}: combiner not in MRC (use_mrc=0)"
                assert int(dut.u_dut.psram_silence.value) == 0, f"{tag}: remod silenced"
                y = (dut.u_dut.comb_y_i.value.signed_integer, dut.u_dut.comb_y_q.value.signed_integer)
                exp = mrc_ref(pend, w, pgs)
                assert y == exp, f"{tag}: y={y} != ref {exp} for x={pend} W={w}"
                ok += 1
                if ok >= n:
                    return
            pend, caps = None, 0
    assert False, f"{tag}: only {ok}/{n} clean pairings"


async def _write_w(dut, w):
    """W shadow bytes: re_k at 0x30+4k, im_k at 0x32+4k (high bytes)."""
    for k in range(4):
        await spi_write(dut, 0x30 + 4 * k, int(w[k].real) & 0xFF)
        await spi_write(dut, 0x32 + 4 * k, int(w[k].imag) & 0xFF)


@cocotb.test()
async def test_blind_mrc_weights(dut):
    """BLIND-3: MRC on the replay stream, W rewritten twice without W_COMMIT."""
    tag = "blind3_mrc"
    pgs = 1
    wd = _Watchdog(dut)
    wd.start()
    await _blind_setup(dut, tag=tag, delay_units=8, pgs=pgs)
    c = dut.u_dut.u_comb
    for w in ([64 + 0j, 0j, 0j, 0j],
              [40 - 20j, -30 + 10j, 25 + 25j, -12 - 50j]):
        await _write_w(dut, w)
        got = [complex(getattr(c, f"W_re{k}").value.signed_integer,
                       getattr(c, f"W_im{k}").value.signed_integer) for k in range(4)]
        assert got == w, f"{tag}: W shadow write refused/blocked in blind mode: {got} != {w}"
        await _check_mrc(dut, 40, w, pgs, tag)
        dut._log.info(f"{tag}: 40 MRC outputs bit-exact with W={w}")
    assert int(dut.u_dut.W_valid.value) == 0, f"{tag}: packet-FSM W_valid set (no commit was sent)"
    # SC_FORCE_LOCK must not wake the packet path either (sc_clr held by BLIND_EN).
    await spi_write(dut, 0x19, 0x01)
    await Timer(64 * 64 * CLK_NS, unit="ns")
    wd.check(tag)


@cocotb.test()
async def test_blind_exit_to_packet(dut):
    """BLIND-4: clear BLIND_EN under RX_HOLD -> PSRAM back to S_WRITE, the
    accumulator released; then the ordinary SC packet flow locks, trains
    (TRAINING_DONE reaches the packet FSM) and replays."""
    tag = "blind4_exit"
    M, period, _ = await _blind_setup(dut, tag=tag, win=8)
    sym_ns = M * 64 * CLK_NS
    await Timer(period * 64 * CLK_NS, unit="ns")       # one block in blind mode
    assert int(dut.u_dut.sc_lock.value) == 0, f"{tag}: sc_lock while blind"

    await assert_rx_hold(dut)
    await spi_write(dut, 0x27, 0x08)                   # BLIND_EN=0, TACC_FILT=0
    assert (await spi_read(dut, 0x27)) == 0x08, f"{tag}: 0x27 not cleared"
    await spi_write(dut, 0x77, 32)                     # packet-mode margin (samples)
    await spi_write(dut, 0x78, 0)
    st = await spi_read(dut, 0x71)
    assert (st & 0x03) == S_WRITE and not (st & 0x10), \
        f"{tag}: PSRAM did not leave blind replay (0x{st:02X})"
    await spi_write(dut, 0x03, 0xFF)
    await release_rx_hold(dut)

    for _ in range(40):
        await Timer(sym_ns, unit="ns")
        if (await spi_read(dut, 0x02)) & 0x01:
            break
    else:
        assert False, f"{tag}: sc_lock never fired after leaving blind mode"
    st = await spi_read(dut, 0x71)
    assert st & 0x80, f"{tag}: BUF_ACTIVE not set on the packet lock (0x{st:02X})"
    pkt_seen = False
    for _ in range(int(20 * M * 64)):
        await RisingEdge(dut.IQ_CLK)
        if int(dut.u_dut.training_done_pkt.value):
            pkt_seen = True
            break
    assert pkt_seen, f"{tag}: packet-mode training never completed after blind exit"
    for _ in range(80):
        await Timer(sym_ns // 8, unit="ns")
        if (await spi_read(dut, 0x71)) & 0x10:
            break
    else:
        assert False, f"{tag}: packet replay never started after blind exit"
    assert int(dut.u_dut.packet_active.value), f"{tag}: packet_active low during packet replay"
    dut._log.info(f"{tag}: blind -> packet mode: lock, training_done_pkt, replay OK")
