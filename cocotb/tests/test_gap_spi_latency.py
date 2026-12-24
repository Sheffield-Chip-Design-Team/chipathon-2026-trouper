"""Mutant 127 characterisation: write latency at a pin, and fastest-rate burst / write-then-read integrity."""
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import Timer, RisingEdge
from cocotb.utils import get_sim_time
import test_trouper_top as T
from test_trouper_top import CLK_NS

HALF = float(__import__("os").environ.get("HALF", "62.5"))   # 8 MHz SCK default (the rate the repo tests use; signoff SDC is 2 MHz)

async def byte(dut, tx):
    rx = 0
    for bit in range(7, -1, -1):
        dut.SPI_MOSI.value = (tx >> bit) & 1
        await Timer(HALF, unit="ns"); dut.SPI_SCK.value = 1
        await Timer(HALF, unit="ns"); rx = (rx << 1) | int(dut.SPI_MISO.value); dut.SPI_SCK.value = 0
    return rx

async def xfer(dut, first, data, gap=HALF):
    dut.HOST_CS.value = 0
    await Timer(HALF, unit="ns")
    await byte(dut, first)
    out = [await byte(dut, b) for b in data]
    await Timer(HALF, unit="ns")
    dut.HOST_CS.value = 1
    await Timer(gap, unit="ns")
    return out

async def rst(dut, phase):
    dut.HOST_CS.value = 1; dut.SPI_MOSI.value = 0; dut.SPI_SCK.value = 0
    dut.IQ_DATA_I.value = 0xF; dut.IQ_DATA_Q.value = 0
    dut.RESETB.value = 0
    await Timer(4 * CLK_NS, unit="ns")
    dut.RESETB.value = 1
    await Timer(8 * CLK_NS + phase * 15.625, unit="ns")

@cocotb.test()
async def t127_latency_and_integrity(dut):
    cocotb.start_soon(Clock(dut.IQ_CLK, CLK_NS, unit="ns").start())
    lat = []
    for phase in range(8):
        await rst(dut, phase)
        dut.HOST_CS.value = 0
        await Timer(HALF, unit="ns")
        await byte(dut, 0x04)
        for bit in range(7, -1, -1):                      # 0x90: EN | G_RAW | ANT0 -> DBG0 = raw I[0] = 1
            dut.SPI_MOSI.value = (0x90 >> bit) & 1
            await Timer(HALF, unit="ns"); dut.SPI_SCK.value = 1
            if bit == 0: t0 = get_sim_time("ns")
            await Timer(HALF, unit="ns"); dut.SPI_SCK.value = 0
        dut.HOST_CS.value = 1
        n = 0
        while int(dut.DBG0_OUT.value) == 0 and n < 200:
            await RisingEdge(dut.IQ_CLK); n += 1
        lat.append(round((get_sim_time("ns") - t0) / CLK_NS, 2))
    dut._log.info(f"127: last-SCK-edge -> DBG0 latency in clk, per phase: {lat}")
    # integrity at the fastest rate: 16-byte burst to the W shadow, immediate burst read-back,
    # then single write + immediate read of the same register with the minimum CS-high gap
    await rst(dut, 1)
    pat = [(37 * i + 11) & 0xFF for i in range(16)]
    await xfer(dut, 0x30, pat)
    rb = await xfer(dut, 0x80 | 0x30, [0] * 16)
    bad = 0
    for i in range(64):
        v = (i * 73 + 5) & 0xFF
        await xfer(dut, 0x0C, [v], gap=HALF)
        r = (await xfer(dut, 0x80 | 0x0C, [0], gap=HALF))[0]
        bad += r != v
        await Timer(8 * (i % 5) + 1, unit="ns")
    dut._log.info(f"127: burst readback ok={rb == pat} write-then-read mismatches={bad}")
    assert rb == pat and bad == 0
