"""Kill tests for mutants 108 113 122 124 209 (all stimulus and checks through chip pins)."""
import cocotb
from cocotb.triggers import Timer, RisingEdge
from gap_common import *

@cocotb.test()
async def k108_noise_trig_rejected_in_held_packet(dut):
    """Packet running, firmware asserts RX_HOLD mid-packet (sc_lock drops, tacc disarms,
    packet FSM keeps running to its timeout).  A TACC_NOISE_TRIG now must be refused."""
    await reset(dut)
    await release_rx_hold(dut)
    await spi_write(dut, 0x03, 0xFF)
    await spi_write(dut, 0x19, 0x01)                 # SC_FORCE_LOCK -> packet
    await Timer(SYM_NS, unit="ns")
    assert (await spi_read(dut, 0x1C)) & 1, "premise: packet active"
    await spi_write(dut, 0x1A, 0x01)                 # RX_HOLD mid-packet
    ts = await spi_read(dut, 0x20)
    assert not ts & 0x02, f"premise: tacc disarmed by RX_HOLD (0x{ts:02X})"
    n0 = await n_acc(dut)
    await spi_write(dut, 0x03, 0xFF)
    await spi_write(dut, 0x1F, 0x01)                 # noise trigger inside the packet
    ts = await spi_read(dut, 0x20)
    rej = await spi_read(dut, 0x1F)
    await Timer(SYM_NS, unit="ns")
    n1 = await n_acc(dut)
    await Timer(9 * SYM_NS, unit="ns")
    irq = await spi_read(dut, 0x02)
    pa = await spi_read(dut, 0x1C)
    dut._log.info(f"108: ts=0x{ts:02X} rej=0x{rej:02X} n0={n0} n1={n1} irq=0x{irq:02X} pkt=0x{pa:02X}")
    assert pa & 1, "premise: packet still active at the end"
    assert rej & 0x02, "NOISE_TRIG_REJECTED not flagged"
    assert not ts & 0x02, "training_acc ARMED by a noise trigger inside a packet"
    assert n1 == n0, f"N_ACC changed {n0}->{n1}: accumulator re-armed inside a packet"
    assert not irq & 0x12, f"TRAINING_DONE/NOISE_READY raised inside a packet (irq=0x{irq:02X})"

@cocotb.test()
async def k113_blind_forces_mrc_after_bypass_packet(dut):
    """Last packet latched ACTIVE_MODE=bypass.  Entering blind mode must still combine in
    MRC: with W shadow = 0 the combiner output is 0, so the comb_i sign bit on DBG0 stays low."""
    await reset(dut)
    await spi_write(dut, 0x0B, 0x01)                 # short packet
    await spi_write(dut, 0x08, 0xF1)                 # MIMO_CTRL: bypass, all antennas
    await release_rx_hold(dut)
    await spi_write(dut, 0x19, 0x01)
    await Timer(4 * CLK_NS, unit="ns")
    await wait_idle(dut)
    am = await spi_read(dut, 0x1D)
    await spi_write(dut, 0x1A, 0x01)
    await spi_write(dut, 0x04, 0xE0)                 # DBG0 = comb_i[7]
    assert (await spi_read(dut, 0x04)) == 0xE0
    hi0 = 0
    for _ in range(4096):
        await RisingEdge(dut.IQ_CLK); hi0 += int(dut.DBG0_OUT.value)
    await spi_write(dut, 0x27, 0x18)                 # BLIND_EN, W=8
    assert (await spi_read(dut, 0x27)) & 0x10, "premise: BLIND_EN set"
    await Timer(2000 * CLK_NS, unit="ns")
    hi1 = 0
    for _ in range(8192):
        await RisingEdge(dut.IQ_CLK); hi1 += int(dut.DBG0_OUT.value)
    dut._log.info(f"113: ACTIVE_STATUS=0x{am:02X} bypass-idle highs={hi0} blind highs={hi1}")
    assert hi0 > 0, "premise: probe shows the bypass output toggling before blind mode"
    assert hi1 == 0, f"blind mode with W=0 still outputs antenna data (bypass not overridden), highs={hi1}"

@cocotb.test()
async def k122_dbg_irq_group_uses_sel(dut):
    """DBG0 = IRQ group, ANT=1, SEL=0 must show IRQ_STATUS[0] (sc_lock), not bit 1."""
    await reset(dut)
    await spi_write(dut, 0x03, 0xFF)
    await spi_write(dut, 0x04, 0xF4)                 # EN | G_IRQ | ANT=1 | SEL=0
    await release_rx_hold(dut)
    assert int(dut.DBG0_OUT.value) == 0
    await spi_write(dut, 0x19, 0x01)
    await Timer(64 * CLK_NS, unit="ns")
    irq = await spi_read(dut, 0x02)
    d = int(dut.DBG0_OUT.value)
    dut._log.info(f"122: irq=0x{irq:02X} DBG0={d}")
    assert irq & 0x03 == 0x01, f"premise: only SC_LOCK set (0x{irq:02X})"
    assert d == 1, "DBG0 does not show IRQ_STATUS[SEL=0]"

@cocotb.test()
async def k124_w_pending_cleared_when_idle(dut):
    """After a packet has ended, a noise-window arm drops training_done_pkt; W_PENDING must
    then read 0 because no packet is active."""
    await reset(dut)
    await spi_write(dut, 0x0B, 0x01)
    await release_rx_hold(dut)
    await spi_write(dut, 0x19, 0x01)
    await Timer(4 * CLK_NS, unit="ns")
    await wait_idle(dut)
    ps0 = await spi_read(dut, 0x1C)
    await spi_write(dut, 0x1F, 0x01)
    rej = await spi_read(dut, 0x1F)
    ps1 = await spi_read(dut, 0x1C)
    wg = await spi_read(dut, 0x1E)
    dut._log.info(f"124: PACKET_STATUS after packet=0x{ps0:02X} after noise trig=0x{ps1:02X} WGT_CTRL=0x{wg:02X} rej=0x{rej:02X}")
    assert ps0 & 0x10, "premise: training completed in the packet"
    assert not rej & 0x02, "premise: noise trigger accepted"
    assert not ps1 & 0x20, "W_PENDING still set with no packet active and training_done_pkt low"
    assert not wg & 0x04

@cocotb.test()
async def k209_rd_trim_reject_flag(dut):
    """PSRAM_RD_TRIM (0x7A) written during a packet: refused AND flagged in CFG_WR_REJECTED."""
    await reset(dut)
    await spi_write(dut, 0x1A, 0x03)                 # hold, clear sticky flag
    await release_rx_hold(dut)
    await spi_write(dut, 0x19, 0x01)
    await Timer(64 * CLK_NS, unit="ns")
    assert (await spi_read(dut, 0x1C)) & 1, "premise: packet active"
    assert not (await spi_read(dut, 0x1A)) & 0x02, "premise: flag clear"
    await spi_write(dut, 0x7A, 0x05)
    f = await spi_read(dut, 0x1A); v = await spi_read(dut, 0x7A)
    dut._log.info(f"209: RX_HOLD=0x{f:02X} RD_TRIM=0x{v:02X}")
    assert v == 0, "write to 0x7A was not refused during a packet"
    assert f & 0x02, "refused 0x7A write not flagged in CFG_WR_REJECTED"
@cocotb.test()
async def k137_ce_n_high_in_reset(dut):
    cocotb.start_soon(Clock(dut.IQ_CLK, CLK_NS, unit="ns").start())
    dut.HOST_CS.value = 1; dut.SPI_MOSI.value = 0; dut.SPI_SCK.value = 0
    dut.IQ_DATA_I.value = 0; dut.IQ_DATA_Q.value = 0
    dut.RESETB.value = 1                      # give the simulator a real falling edge on RESETB
    await Timer(2, unit="ns")                 # (2-state flops start at 0 with no reset event otherwise)
    dut.RESETB.value = 0
    await Timer(2, unit="ns")
    low = 0
    for _ in range(64):                       # power-on reset, clock running
        await Timer(7.8, unit="ns")
        low += int(dut.psram_ce_n.value) == 0
    assert int(dut.PSRAM_CE_N_OE.value) == 1
    dut.RESETB.value = 1
    for _ in range(64):
        await Timer(7.8, unit="ns")
        low += int(dut.psram_ce_n.value) == 0
    dut._log.info(f"137: CE# low samples in/after power-on reset = {low}")
    assert low == 0, f"PSRAM CE# low on {low} samples during/just after power-on reset"
    # warm reset in the middle of a PSRAM transaction: CE# must go (and stay) high
    await spi_read(dut, 0)
    await spi_write(dut, 0x70, 0x01)          # PSRAM_EN -> init sequence, CE# goes low
    seen = False
    for _ in range(20000):
        await Timer(CLK_NS / 2, unit="ns")
        if int(dut.psram_ce_n.value) == 0:
            seen = True; break
    assert seen, "premise: PSRAM init pulls CE# low"
    dut.RESETB.value = 0
    await Timer(1, unit="ns")
    low = 0
    for _ in range(64):
        await Timer(7.8, unit="ns")
        low += int(dut.psram_ce_n.value) == 0
    dut._log.info(f"137: CE# low samples during warm reset = {low}")
    assert low == 0, f"PSRAM CE# low on {low} samples during a warm reset"
