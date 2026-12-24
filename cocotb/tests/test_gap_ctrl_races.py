"""SPI write alignment and IRQ clear races, swept over phase (2026-12 gap review)."""
import random
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, Timer, ReadOnly
from test_trouper_top import CLK_NS, spi_read, spi_write, spi_burst_write
from test_bypass_e2e import _reset_and_lock
from test_noise_trig import _StimMode, _noise_or_cw_driver

M = 256
SYM_CLK = M * 64

async def wait(dut, f, n, tag):
    for k in range(n):
        await RisingEdge(dut.IQ_CLK)
        if f():
            return k
    assert False, f"timeout {tag}"

async def reset(dut):
    cocotb.start_soon(Clock(dut.IQ_CLK, CLK_NS, unit="ns").start())
    dut.HOST_CS.value = 1; dut.SPI_MOSI.value = 0; dut.SPI_SCK.value = 0
    dut.IQ_DATA_I.value = 0; dut.IQ_DATA_Q.value = 0; dut.RESETB.value = 0
    await Timer(4 * CLK_NS, unit="ns"); dut.RESETB.value = 1
    await Timer(8 * CLK_NS, unit="ns")

@cocotb.test()
async def test_d_spi_write_alignment(dut):
    """Exactly one bank write and one 2-clock commit pulse per SPI write at any phase/rate."""
    await reset(dut); t = dut.u_dut; rng = random.Random(5)
    seen = {"we": 0, "wc": 0, "wcw": 0}
    async def mon():
        p = 0
        while True:
            await RisingEdge(dut.IQ_CLK); await ReadOnly()
            if int(t.rb_we.value) and int(t.ce_16m.value): seen["we"] += 1
            c = int(t.rb_w_commit_pulse.value)
            seen["wc"] += c and not p; seen["wcw"] += c; p = c
    cocotb.start_soon(mon())
    n = 400; model = {}
    async def byte(v, h):
        for b in range(7, -1, -1):
            dut.SPI_MOSI.value = (v >> b) & 1
            await Timer(h, unit="ps"); dut.SPI_SCK.value = 1
            await Timer(h, unit="ps"); dut.SPI_SCK.value = 0
    commits = 0
    for k in range(n):
        await Timer(rng.randrange(1, 70000), unit="ps")
        h = rng.choice([31300, 50000, 62500, 250000]) + rng.randrange(0, 900)
        a = rng.choice([0x1E, 0x0C, 0x0D, 0x72, 0x73]); v = rng.randrange(256)
        if a == 0x1E: v = 1; commits += 1
        else: model[a] = v
        dut.HOST_CS.value = 0; await Timer(h, unit="ps")
        await byte(a, h); await byte(v, h)
        await Timer(1000, unit="ps"); dut.HOST_CS.value = 1
        await Timer(40000, unit="ps")
    await Timer(1, unit="us")
    dut._log.info(f"RESULT writes={n} bank_we={seen['we']} commits={commits} pulses={seen['wc']} pulse_clks={seen['wcw']}")
    assert seen["we"] == n and seen["wc"] == commits and seen["wcw"] == 2*commits
    for a, v in model.items(): assert await spi_read(dut, a) == v

@cocotb.test()
async def test_e_irq_clear_race(dut):
    """Sweep IRQ_CLEAR across the TRAINING_DONE set event, both CE phases."""
    await reset(dut); t = dut.u_dut; rb = t.u_rb
    await spi_write(dut, 0x27, 0x18)
    await wait(dut, lambda: int(t.training_done_pulse.value), 12*SYM_CLK, "e0")
    from cocotb.utils import get_sim_time
    per_ns = 9*SYM_CLK*CLK_NS
    last = get_sim_time("ns"); near = {}
    for k in range(24):
        await spi_write(dut, 0x03, 0xFF)
        # 16 SCK * 125 ns + sync latency ~ 75 clk before the bank edge
        await Timer(round((last + per_ns - (82 - k)*CLK_NS - get_sim_time("ns"))*1000), unit="ps")
        cocotb.start_soon(spi_write(dut, 0x03, 0x02))
        ev = clr = None; c = 0
        while ev is None or clr is None or c < max(ev, clr) + 6:
            await RisingEdge(dut.IQ_CLK); c += 1
            if int(t.training_done_pulse.value): ev = c; last = get_sim_time("ns")
            if int(t.rb_we.value) and int(t.rb_addr.value) == 3 and int(t.ce_16m.value): clr = c
            assert c < 400, f"ev={ev} clr={clr}"
        near.setdefault(clr - ev, set()).add((int(rb.irq_status.value) >> 1) & 1)
        await Timer(3, unit="us")
    dut._log.info(f"RESULT clear_edge-minus-event -> IRQ still set: {dict(sorted(near.items()))}")
    assert all(v == {1} for d, v in near.items() if d <= 0)
