"""
test_moderate_risks.py -- directed benches for the Open Risks moderate RTL
fixes of 2026-12-10 (branch fix/moderate-risks).

  test_rx_hold_release_mid_packet_no_relock  #85  sc_clr held while
      packet_active && !sc_lock: releasing RX_HOLD mid-packet must not lock a
      second time inside the same packet; the next packet still locks.
  test_psram_en_toggle_rearms_del_rdy        #86  PSRAM_EN=0 drops del_rdy and
      re-enable restarts the full M-sample warm-up.
  test_first_del_valid_pair_is_real          #76  the first del_valid pair after
      warm-up is a genuine M-sample delay (CW period 8 | M, so del == cur);
      before the fix it was the unwritten slot -1.
  test_noise_window_across_counter_wrap      #87  an 8-symbol noise window that
      straddles the 2^32 sample-counter wrap accumulates the full window.
"""

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, Timer

from test_trouper_top import CLK_NS, spi_read, spi_write, release_rx_hold
from test_bypass_e2e import _reset_and_lock
from test_noise_trig import _StimMode, _noise_or_cw_driver

SF, SS = 7, 1
M = 1 << (SF + SS)
CLK_PER_IQ = 64
SYM_NS = M * CLK_PER_IQ * CLK_NS


def _s8(v):
    v = int(v) & 0xFF
    return v - 256 if v & 0x80 else v


async def _wait_level(dut, sig, level, max_clk, tag):
    for _ in range(max_clk):
        await RisingEdge(dut.IQ_CLK)
        if int(sig.value) == level:
            return
    assert False, f"{tag}: {sig._name} never reached {level} in {max_clk} clocks"


@cocotb.test()
async def test_rx_hold_release_mid_packet_no_relock(dut):
    tag = "or85"
    await _reset_and_lock(dut, mode=0, ant_mask=0xF, tag=tag, pkt_timeout_syms=20)
    top = dut.u_dut
    await _wait_level(dut, top.packet_active, 1, 4 * M * CLK_PER_IQ, tag)

    # Reconfiguration bracket mid-packet: hold, short gap, release.
    await spi_write(dut, 0x1A, 0x01)
    await _wait_level(dut, top.sc_lock, 0, 64, tag)
    await Timer(2 * SYM_NS, unit="ns")
    await spi_write(dut, 0x1A, 0x00)
    assert int(top.packet_active.value) == 1, f"{tag}: packet ended before release"

    # CW keeps correlating: before the fix the detector re-locked ~3-5 symbols
    # after release.  It must stay unlocked until packet_end.
    clk = 0
    while int(top.packet_active.value) == 1:
        await RisingEdge(dut.IQ_CLK)
        clk += 1
        assert int(top.sc_lock.value) == 0, \
            f"{tag}: sc_lock re-fired {clk} clocks after RX_HOLD release, inside the same packet"
        assert clk < 200 * M * CLK_PER_IQ, f"{tag}: packet never ended"
    dut._log.info(f"{tag}: no re-lock for {clk / (M * CLK_PER_IQ):.1f} symbols to packet_end")

    # The detector must still acquire the next packet.
    await _wait_level(dut, top.sc_lock, 1, 12 * M * CLK_PER_IQ, tag + " next-packet lock")


@cocotb.test()
async def test_psram_en_toggle_rearms_del_rdy(dut):
    tag = "or86"
    await _reset_and_lock(dut, mode=0, ant_mask=0xF, tag=tag, pkt_timeout_syms=20)
    top, ps = dut.u_dut, dut.u_dut.u_psram
    # Hold so the CW cannot start another packet once this one ends.
    await spi_write(dut, 0x1A, 0x01)
    await _wait_level(dut, top.packet_active, 0, 200 * M * CLK_PER_IQ, tag)
    assert int(ps.del_rdy.value) == 1, f"{tag}: del_rdy not high before the toggle"

    await spi_write(dut, 0x70, 0x00)               # PSRAM_EN = 0 (outside a packet)
    await _wait_level(dut, ps.del_rdy, 0, 64, tag + " del_rdy drop")
    await Timer(3 * SYM_NS, unit="ns")             # capture paused, wr_ptr frozen
    assert int(ps.del_rdy.value) == 0, f"{tag}: del_rdy re-rose while PSRAM_EN=0"

    await spi_write(dut, 0x70, 0x01)
    t0 = 0
    while int(ps.del_rdy.value) == 0:
        await RisingEdge(dut.IQ_CLK)
        t0 += 1
        assert t0 < 4 * M * CLK_PER_IQ, f"{tag}: del_rdy never re-armed"
    samples = t0 / CLK_PER_IQ
    dut._log.info(f"{tag}: del_rdy back after {samples:.0f} samples (M={M})")
    assert samples >= 0.95 * M, \
        f"{tag}: del_rdy back after {samples:.0f} samples < M={M}: pre-pause history exposed"


@cocotb.test()
async def test_first_del_valid_pair_is_real(dut):
    tag = "or76"
    pairs = []

    async def mon():
        while len(pairs) < 24:
            await RisingEdge(dut.IQ_CLK)
            t = dut.u_dut
            if int(t.psram_del_valid.value):
                pairs.append((_s8(t.psram_cur_i0.value), _s8(t.psram_cur_q0.value),
                              _s8(t.psram_del_i0.value), _s8(t.psram_del_q0.value)))

    cocotb.start_soon(mon())
    await _reset_and_lock(dut, mode=0, ant_mask=0xF, tag=tag)
    for _ in range(4 * M):
        if len(pairs) >= 24:
            break
        await RisingEdge(dut.IQ_CLK)
    assert len(pairs) >= 24, f"{tag}: only {len(pairs)} del_valid pairs"
    # ant0 CW has period 8 samples and 8 | M, so a true M-sample delay gives
    # del == cur; slot -1 (one sample short) is 45 degrees off (~24 LSB).
    for k, (ci, cq, di, dq) in enumerate(pairs):
        assert abs(ci - di) <= 2 and abs(cq - dq) <= 2, \
            f"{tag}: del_valid pair {k}: cur=({ci},{cq}) del=({di},{dq}) -- not an M-sample delay"
    dut._log.info(f"{tag}: first {len(pairs)} pairs all del==cur (first {pairs[0]})")


@cocotb.test()
async def test_noise_window_across_counter_wrap(dut):
    tag = "or87"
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
    cocotb.start_soon(_noise_or_cw_driver(dut, _StimMode()))
    await spi_read(dut, 0x00)
    await spi_write(dut, 0x09, SF)
    await spi_write(dut, 0x0A, 0)
    await release_rx_hold(dut)
    await Timer(4 * SYM_NS, unit="ns")

    # Advance the whole sample-counter domain (top iq_samp_cnt, u_sc, u_tacc --
    # the TB's drift checker requires they move together) so training_acc sits
    # 3 symbols before the 2^32 wrap; the forward 8-symbol noise window then
    # straddles it (PSRAM off: no lock possible).
    await RisingEdge(dut.IQ_CLK)
    t = dut.u_dut
    delta = ((1 << 32) - 3 * M - int(t.u_tacc.sample_count.value)) & 0xFFFFFFFF
    for c in (t.iq_samp_cnt, t.u_sc.sample_count, t.u_tacc.sample_count):
        c.value = (int(c.value) + delta) & 0xFFFFFFFF
    await spi_write(dut, 0x1F, 0x01)

    ready = False
    for _ in range(20):
        await Timer(SYM_NS, unit="ns")
        if (await spi_read(dut, 0x02)) & 0x10:
            ready = True
            break
    assert ready, f"{tag}: NOISE_READY never fired for a window across the counter wrap"
    n_acc = (((await spi_read(dut, 0x21)) & 0x03) << 16) | \
            ((await spi_read(dut, 0x22)) << 8) | (await spi_read(dut, 0x23))
    assert abs(n_acc - 8 * M) <= 2, f"{tag}: n_acc={n_acc}, expected 8*M={8 * M}"
    dut._log.info(f"{tag}: window across wrap accumulated n_acc={n_acc}")


@cocotb.test()
async def test_blind_blocks_across_counter_wrap(dut):
    """#87 in blind mode: a block window straddling the 2^32 sample-counter
    wrap must still complete, and the block engine must keep re-arming.
    With the non-modular window compare the straddling block never sets
    training_done, so blk_rearm (needs !armed or training_done) never fires
    and blind combining stalls until BLIND_EN is toggled."""
    from test_blind_mode import _blind_setup
    tag = "or87_blind"
    M_, period, _ = await _blind_setup(dut, tag=tag)
    t = dut.u_dut
    ta = t.u_tacc

    async def next_done(max_clk):
        prev = int(ta.training_done.value)
        for _ in range(max_clk):
            await RisingEdge(dut.IQ_CLK)
            d = int(ta.training_done.value)
            if d and not prev:
                return True
            prev = d
        return False

    budget = 3 * period * CLK_PER_IQ
    for k in range(2):
        assert await next_done(budget), f"{tag}: pre-wrap block {k} never completed"

    # Just after a completion: time-shift the whole counter domain so the next
    # block (armed at blk_next) starts 3 symbols before the 2^32 wrap.
    s = int(ta.sample_count.value)
    remaining = (int(ta.blk_next.value) - (s & 0x3FFFF)) & 0x3FFFF
    delta = ((1 << 32) - 3 * M_ - remaining - s) & 0xFFFFFFFF
    regs32 = [t.iq_samp_cnt, t.u_sc.sample_count, ta.sample_count, ta.acc_start]
    try:
        regs32.append(ta.acc_end)
    except AttributeError:
        pass                                  # variant B: acc_len is relative
    for r in regs32:
        r.value = (int(r.value) + delta) & 0xFFFFFFFF
    ta.blk_next.value = (int(ta.blk_next.value) + delta) & 0x3FFFF
    dut._log.info(f"{tag}: shifted counters by {delta}; next block starts 3 symbols before wrap")

    for k in range(3):
        ok = await next_done(budget)
        assert ok, (f"{tag}: blind block {k} after the counter wrap never completed "
                    f"-- block engine stalled (sample_count=0x{int(ta.sample_count.value):08X}, "
                    f"armed={int(ta.armed.value)}, training_done={int(ta.training_done.value)})")
        dut._log.info(f"{tag}: post-wrap block {k} completed, acc_start=0x{int(ta.acc_start.value):08X}")
