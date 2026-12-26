"""Contract tests for open control-plane issues (2026-12 gap review, second pass).

Tests marked known_issue assert the INTENDED behaviour and fail on the current RTL; an
unexpected pass means the issue was fixed. See reports/verification-gap-review-2026-12.md.
"""
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import Timer, RisingEdge
from known_issue import known_issue
from test_trouper_top import CLK_NS, spi_read, spi_write, spi_burst_write, release_rx_hold

SF = 7; M = 1 << (SF + 1); SYM_NS = M * 64 * CLK_NS


async def reset(dut, pkt_syms=12, psram=False, extra=()):
    cocotb.start_soon(Clock(dut.IQ_CLK, CLK_NS, unit="ns").start())
    dut.HOST_CS.value = 1; dut.SPI_MOSI.value = 0; dut.SPI_SCK.value = 0
    dut.IQ_DATA_I.value = 0; dut.IQ_DATA_Q.value = 0
    dut.RESETB.value = 0
    await Timer(4 * CLK_NS, unit="ns")
    dut.RESETB.value = 1
    await Timer(8 * CLK_NS, unit="ns")
    await spi_write(dut, 0x09, SF)
    await spi_write(dut, 0x0A, 0)
    await spi_write(dut, 0x0B, pkt_syms)
    await spi_write(dut, 0x27, 8)
    for a, d in extra:
        await spi_write(dut, a, d)
    if psram:
        await spi_write(dut, 0x70, 0x01)
        for _ in range(200):
            if (await spi_read(dut, 0x71)) & 0x08:
                break
        else:
            assert False, "psram init never done"
    await release_rx_hold(dut)


async def wait_irq(dut, mask, syms):
    for _ in range(syms * 4):
        await Timer(SYM_NS / 4, unit="ns")
        v = await spi_read(dut, 0x02)
        if v & mask:
            return v
    assert False, f"IRQ mask 0x{mask:02X} never set"


async def one_packet(dut, trim):
    L = dut._log.info
    await reset(dut, pkt_syms=16, psram=True,
                extra=((0x77, 4), (0x78, 0), (0x7A, trim), (0x7B, 0)))
    ps = dut.u_dut.u_psram
    await Timer(3 * SYM_NS, unit="ns")
    while int(ps.qpi_busy.value):
        await RisingEdge(dut.IQ_CLK)
    d0 = (int(dut.u_dut.iq_samp_cnt.value) - (int(ps.wr_ptr.value) >> 3)) & 0xFFFFF
    st0 = await spi_read(dut, 0x71)
    await spi_write(dut, 0x19, 0x01)
    await wait_irq(dut, 0x02, 12)
    await Timer(2 * SYM_NS, unit="ns")
    st_mid = await spi_read(dut, 0x71)
    await wait_irq(dut, 0x08, 30)
    await Timer(SYM_NS, unit="ns")
    while int(ps.qpi_busy.value):
        await RisingEdge(dut.IQ_CLK)
    d1 = (int(dut.u_dut.iq_samp_cnt.value) - (int(ps.wr_ptr.value) >> 3)) & 0xFFFFF
    st1 = await spi_read(dut, 0x71)
    L(f"trim={trim} PSRAM_STATUS idle=0x{st0:02X} in-replay=0x{st_mid:02X} after=0x{st1:02X} "
      f"SAMPLE_SKIP={(st1>>2)&1} (iq_samp_cnt - wr_ptr/8) before={d0} after={d1} lost={d1-d0} "
      f"del_rdy={int(ps.del_rdy.value)}")
    return st_mid, st1, d1 - d0


async def spi_burst_read(dut, addr, n):
    from test_trouper_top import _spi_byte, SCK_HALF
    dut.HOST_CS.value = 0
    await Timer(SCK_HALF, unit="ns")
    await _spi_byte(dut, 0x80 | addr)
    out = [await _spi_byte(dut, 0xFF) for _ in range(n)]
    await Timer(SCK_HALF, unit="ns")
    dut.HOST_CS.value = 1
    await Timer(500, unit="ns")
    return out




@known_issue(r"^fresh weights rejected and no W_MISSED")
async def issue_idle_commit_must_not_lock_out_next_packet(dut):
    """A W_COMMIT that lands outside a packet (late host, or firmware reacting to the
    TRAINING_DONE raised by a noise window) must not stop the next packet's weights from
    being written. Current RTL: W_VALID stays set in IDLE, the shadow is write-locked, the
    next packet is combined with the old vector and W_MISSED is never raised."""
    await reset(dut)
    await spi_write(dut, 0x1F, 0x01)                       # noise window
    await wait_irq(dut, 0x02, 12)
    await Timer(SYM_NS, unit="ns")
    await spi_burst_write(dut, 0x30, [0x11] * 16)
    await spi_write(dut, 0x1E, 0x01)                       # commit while idle
    await spi_write(dut, 0x03, 0xFF)
    await spi_write(dut, 0x19, 0x01)                       # packet (forced lock)
    await wait_irq(dut, 0x02, 12)
    await spi_burst_write(dut, 0x30, [0x22] * 16)          # this packet's weights
    w0 = await spi_read(dut, 0x30); wg = await spi_read(dut, 0x1E)
    await spi_write(dut, 0x1E, 0x01)
    await wait_irq(dut, 0x08, 30)
    ps = await spi_read(dut, 0x1C)
    dut._log.info(f"W[0] readback=0x{w0:02X} (wrote 0x22) WGT_CTRL=0x{wg:02X} PACKET_STATUS at end=0x{ps:02X}")
    assert w0 == 0x22 or (ps & 0x80), "fresh weights rejected and no W_MISSED: packet combined with stale weights, silently"


@known_issue(r"^1 capture\(s\) lost at packet end with SAMPLE_SKIP=0")
async def issue_no_capture_lost_at_packet_end(dut):
    """Ending a replayed packet must not drop a captured sample without flagging it.
    Current RTL: the packet-end abort always lands in a write burst; one sample is lost,
    SAMPLE_SKIP stays 0 and the detector delay line is one sample long until re-armed."""
    st_mid, st1, lost = await one_packet(dut, 0)
    assert st_mid & 0x10, "premise: replay active"
    assert lost == 0 or (st1 & 0x04), f"{lost} capture(s) lost at packet end with SAMPLE_SKIP=0"


@cocotb.test()
async def rd_trim_4_replays_cleanly(dut):
    """PSRAM_RD_TRIM=4 is the largest value that still fits the 64-clock sample slot."""
    st_mid, st1, lost = await one_packet(dut, 4)
    assert st_mid & 0x10 and not (st1 & 0x04)


@known_issue(r"^SAMPLE_SKIP at PSRAM_RD_TRIM=5")
async def issue_rd_trim_5_and_6_as_documented(dut):
    """Register Map 0x7A and the reg_bank comment say only values >= 7 overrun.
    Current RTL: trim 5 already sets SAMPLE_SKIP and drops about half the replay."""
    st_mid, st1, lost = await one_packet(dut, 5)
    assert st_mid & 0x10, "premise: replay active"
    assert not (st1 & 0x04), "SAMPLE_SKIP at PSRAM_RD_TRIM=5 (documented limit is 7)"


@known_issue(r"^read burst stuck at 0x79: \['0xdc', '0x5', '0x0', '0x0', '0x0'\]")
async def issue_burst_address_exemptions_are_directional(dut):
    """spi_slave.v header: 0x76 holds the address for READ bursts, 0x79 for WRITE bursts.
    Current RTL holds at both addresses in both directions, so a config write burst
    0x77..0x7B never reaches 0x7A/0x7B and a read burst cannot show it."""
    await reset(dut)
    await spi_write(dut, 0x7A, 0x03); await spi_write(dut, 0x7B, 0x02)
    rb = await spi_burst_read(dut, 0x77, 5)
    dut._log.info(f"burst read 0x77..0x7B = {[hex(x) for x in rb]} (0x7A=0x03, 0x7B=0x02 expected at the end)")
    assert rb[3:] == [0x03, 0x02], f"read burst stuck at 0x79: {[hex(x) for x in rb]}"
