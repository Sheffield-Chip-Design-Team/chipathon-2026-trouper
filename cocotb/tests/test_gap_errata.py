"""Host rules of docs/A40 Silicon Errata.md, checked against the taped-out RTL.

Each test first shows the hazard (so it cannot pass vacuously), then that the documented rule avoids it.
"""
import cocotb
from cocotb.triggers import RisingEdge, Timer

import test_gap_issues_ctrl as C
import test_gap_latency as LAT
from gap_common import SYM_NS, n_acc
from test_gap_issues_ctrl import spi_burst_read
from test_trouper_top import CLK_NS, SCK_HALF, _spi_byte, release_rx_hold, spi_burst_write, spi_read, spi_write

NOISE_READY, CORR_LOCK, PACKET_DONE = 0x10, 0x01, 0x08


async def noise_lock(dut, d, syms_after):
    """Noise window, a peer lock d clocks after its drain starts, host reads syms_after symbols later."""
    u = dut.u_dut
    await LAT.rst(dut)
    await spi_write(dut, 0x0B, 12)                         # 12-symbol packet timeout
    await spi_write(dut, 0x18, 0x01)                       # listen to the peer lock line
    await release_rx_hold(dut)
    await spi_write(dut, 0x03, 0xFF)                       # rule, step 1: clear IRQ_STATUS before the trigger
    await spi_write(dut, 0x1F, 0x01)
    await RisingEdge(u.noise_window_draining)
    if d is not None:
        for _ in range(d):
            await RisingEdge(dut.IQ_CLK)
        await Timer(1, unit="ns")
        dut.ARRAY_ACQ_N_IN.value = 0
    await Timer((40 + 64 * 40) * CLK_NS, unit="ns")
    dut.ARRAY_ACQ_N_IN.value = 1
    await Timer(syms_after * SYM_NS + 1, unit="ns")
    n = await n_acc(dut)                                   # step 2: read the result
    irq = await spi_read(dut, 0x02)                        # step 3: IRQ_STATUS last
    old = ((await spi_read(dut, 0x26)) & 0x08 or (await spi_read(dut, 0x20)) & 0x02
           or (await spi_read(dut, 0x1C)) & 0x01)          # SC_LOCK / ARMED / PACKET_ACTIVE
    return irq, n, bool(old)


@cocotb.test()
async def noise_result_rule(dut):
    """#75: NOISE_READY can be set for a window a packet has overwritten. Rule: clear IRQ_STATUS before the
    trigger, read N_ACC and Z, then discard if CORR_LOCK is set. Checking the live lock and packet state
    instead misses a packet that has already ended."""
    await LAT.begin(dut)
    irq, n, _ = await noise_lock(dut, None, 0)
    assert irq & NOISE_READY and not irq & CORR_LOCK and n == 2048, f"clean window not accepted: 0x{irq:02X} {n}"
    wrong_ready, rule_misses, live_misses = [], [], []
    for d in list(range(0, 64, 8)) + list(range(64, 76)) + [200]:
        for late in (0, 16):
            irq, n, live = await noise_lock(dut, d, late)
            if irq & NOISE_READY and n != 2048:
                wrong_ready.append((d, late))
                if not irq & CORR_LOCK:
                    rule_misses.append((d, late))
                if not live:
                    live_misses.append((d, late))
    dut._log.info(f"ERRATA75 NOISE_READY with a foreign Z: {wrong_ready}; live-state check misses {live_misses}")
    first = min(d for d, _ in wrong_ready)
    assert first == 69, f"NOISE_READY survives a lock from {first} clocks after the drain start (expected 69)"
    assert {d for d, _ in wrong_ready} == {69, 70, 71, 72, 73, 74, 75, 200}, wrong_ready
    assert live_misses, "premise: the live-state check is not enough"
    assert not rule_misses, f"the documented rule accepts a foreign Z at {rule_misses}"


async def write_then_lock(dut, addr, data, k, hold):
    """SPI write whose last SCK edge is followed by a peer lock k clocks later."""
    dut.HOST_CS.value = 0
    await Timer(SCK_HALF, unit="ns")
    word = (addr << 8) | data
    for bit in range(15, -1, -1):
        dut.SPI_MOSI.value = (word >> bit) & 1
        await Timer(SCK_HALF, unit="ns")
        dut.SPI_SCK.value = 1
        if bit == 0:
            cocotb.start_soon(LAT.fall_after(dut, k))
        await Timer(SCK_HALF, unit="ns")
        dut.SPI_SCK.value = 0
    await Timer(SCK_HALF, unit="ns")
    dut.HOST_CS.value = 1
    await Timer(60 * CLK_NS, unit="ns")


@cocotb.test()
async def psram_en_write_on_lock_edge(dut):
    """#74: a PSRAM_EN write is gated on PACKET_ACTIVE sampled before the lock edge, so it can land on it.
    Rule: write 0x70 only with RX_HOLD = 1 and PACKET_ACTIVE = 0. The other registers of the rule are in
    test_ctrl_combo.py::write_at_the_edges."""
    await LAT.begin(dut)
    u = dut.u_dut
    seen = {}
    for hold in (0, 1):
        hit = []
        for k in range(0, 12):
            await LAT.rst(dut)
            await spi_write(dut, 0x0C, 0x0F)
            await spi_write(dut, 0x18, 0x01)
            await spi_write(dut, 0x70, 0x01)
            await Timer(6000, unit="ns")
            await release_rx_hold(dut)
            if hold:
                await spi_write(dut, 0x1A, 0x01)
            await write_then_lock(dut, 0x70, 0x00, k, hold)
            act, en = int(u.packet_active.value), int(u.rb_psram_ctrl.value) & 1
            if act and not en:
                # did the write take effect before the packet (harmless order) or on its first clock?
                hit.append((k, int(u.u_psram.buf_active.value)))
            dut.ARRAY_ACQ_N_IN.value = 1
        seen[hold] = hit
    dut._log.info(f"ERRATA74 (k, buf_active) with PSRAM_EN=0 inside a packet: RX_HOLD=0 {seen[0]}, RX_HOLD=1 {seen[1]}")
    assert any(b for _, b in seen[0]), "premise: no write landed on the lock edge"
    assert not seen[1], "a packet started under RX_HOLD"


async def stale_commit(dut, psram):
    await C.reset(dut, psram=psram)
    await spi_write(dut, 0x1F, 0x01)
    await C.wait_irq(dut, 0x02, 12)
    await Timer(SYM_NS, unit="ns")
    await spi_burst_write(dut, 0x30, [0x11] * 16)
    await spi_write(dut, 0x1E, 0x01)                       # commit outside a packet
    assert (await spi_read(dut, 0x1C)) & 0x40, "premise: W_VALID stuck"
    await spi_write(dut, 0x30, 0x22)
    assert await spi_read(dut, 0x30) == 0x11, "premise: shadow locked"


async def forced_packet_recovery(dut):
    """The sequence pi_packet_host.recover_idle_w_valid() uses."""
    await spi_write(dut, 0x1A, 0x03)
    await spi_write(dut, 0x0B, 0x01)                       # one-symbol packet timeout
    await spi_write(dut, 0x03, 0xFF)
    await spi_write(dut, 0x1A, 0x00)
    await spi_write(dut, 0x19, 0x01)                       # SC_FORCE_LOCK
    await C.wait_irq(dut, PACKET_DONE, 40)
    await spi_write(dut, 0x1A, 0x03)
    await spi_write(dut, 0x1E, 0x20)                       # W1C W_WR_REJECTED


@cocotb.test()
async def stale_w_valid_recovers_without_reset(dut):
    """#73: W_VALID stuck in idle is cleared by an empty forced packet, PSRAM off and on. With the PSRAM on the
    empty packet ends before replay, which sets REPLAY_MISSED (its only stimulus-driven test)."""
    for psram in (False, True):
        await stale_commit(dut, psram)
        await forced_packet_recovery(dut)
        st = await spi_read(dut, 0x1C)
        await spi_burst_write(dut, 0x30, [0x33] * 16)
        w = await spi_burst_read(dut, 0x30, 16)
        wg = await spi_read(dut, 0x1E)
        assert not st & 0x41, f"psram={psram}: PACKET_STATUS=0x{st:02X}"
        assert w == [0x33] * 16 and not wg & 0x20, f"psram={psram}: weights still locked {w} WGT=0x{wg:02X}"
        if psram:
            ps = await spi_read(dut, 0x71)
            assert ps & 0x20, f"REPLAY_MISSED not set: 0x{ps:02X}"
            await spi_write(dut, 0x70, 0x03)               # clear errors, stay enabled
            ps = await spi_read(dut, 0x71)
            assert ps & 0x6C == 0x08, f"sticky errors not cleared: 0x{ps:02X}"
        dut.IQ_DATA_I.value = 0
