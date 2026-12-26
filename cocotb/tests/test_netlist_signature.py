"""The routed netlist against the RTL, clock by clock, on every functional output pin (issue #82).

GATES=0 WRITE=1 records the RTL's behaviour in netlist_gls/golden.json. GATES=0 then checks the record is current and
GATES=1 checks the netlist against it. RESETB is released 5 ns after a clock edge: exactly on the edge, zero-delay
gates and RTL disagree about which clock the reset ends on, and every later sample is shifted.
"""
import json
import os
import re
import zlib
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge, Timer

from channel import sdm_channel
from test_trouper_top import CLK_NS, spi_burst_write, spi_read, spi_write

GOLDEN = Path(__file__).resolve().parents[1] / "netlist_gls" / "golden.json"
CHUNK = 4096
PINS = ("REMOD_A_I REMOD_A_Q SPI_MISO IRQ_OUT ARRAY_ACQ_N_OUT ARRAY_ACQ_N_OE DBG0_OUT DBG0_OE "
        "psram_ce_n psram_sio_out psram_sio_oe").split()
PADS = sorted(re.findall(r"output\s+wire\s+(\w+_(?:OE|IE|CS|SL|PU|PD|PDRV0|PDRV1))\b",
                         (Path(__file__).resolve().parents[1] / "hdl" / "tb_trouper_cocotb.v").read_text()))
SYM_NS = 256 * 64 * CLK_NS


async def recorder(dut, chunks):
    pins = [getattr(dut, p) for p in PINS]
    while True:
        crc = 0
        for _ in range(CHUNK):
            await FallingEdge(dut.IQ_CLK)
            crc = zlib.crc32("".join(str(p.value) for p in pins).encode(), crc)
        chunks.append(crc)


async def irq(dut, mask, syms):
    for _ in range(syms * 4):
        await Timer(SYM_NS / 4, unit="ns")
        if (await spi_read(dut, 0x02)) & mask:
            return
    raise AssertionError(f"IRQ 0x{mask:02X} never set")


async def registers(dut, z=True):
    """All 128 registers. The Z bank has no reset and is unknown until the first training window zeroes it."""
    return [await spi_read(dut, a) if z or not 0x40 <= a < 0x70 else 0 for a in range(0x80)]


@cocotb.test()
async def test_netlist_matches_rtl(dut):
    dut.HOST_CS.value = 1
    dut.SPI_MOSI.value = dut.SPI_SCK.value = 0
    dut.IQ_DATA_I.value = dut.IQ_DATA_Q.value = 0
    dut.ARRAY_ACQ_N_IN.value = 1
    dut.RESETB.value = 1
    cocotb.start_soon(Clock(dut.IQ_CLK, CLK_NS, unit="ns").start())
    await Timer(3, unit="ns")
    dut.RESETB.value = 0
    for _ in range(6):
        await RisingEdge(dut.IQ_CLK)
    await Timer(5, unit="ns")
    dut.RESETB.value = 1
    for _ in range(8):
        await RisingEdge(dut.IQ_CLK)
    chunks, regs = [], {}
    cocotb.start_soon(recorder(dut, chunks))
    regs["reset"] = await registers(dut, z=False)

    # every plain register holds a value of its own
    for addr, value in ((0x08, 0xF1), (0x0F, 0x21), (0x18, 1), (0x27, 0x09), (0x77, 0x40), (0x78, 0x00), (0x7B, 2),
                        (0x72, 0x15), (0x73, 0x2A), (0x74, 0x33), (0x0C, 1), (0x0D, 0x23), (0x0B, 13)):
        await spi_write(dut, addr, value)
    await spi_burst_write(dut, 0x30, [(37 * i + 11) & 255 for i in range(16)])
    regs["written"] = await registers(dut, z=False)
    await spi_write(dut, 0x08, 0xF0)                          # combining, not bypass: the weights must reach the pins
    await spi_write(dut, 0x0F, 0x10)
    await spi_write(dut, 0x7B, 1)

    # PSRAM debug line, then a packet: lock, training, commit, replay, timeout
    cocotb.start_soon(sdm_channel(dut))
    await spi_write(dut, 0x70, 1)
    await Timer(8, unit="us")
    for i in range(8):
        await spi_write(dut, 0x79, 0x91 + 23 * i & 255)
    await spi_write(dut, 0x75, 4)
    await Timer(6, unit="us")
    await spi_write(dut, 0x75, 1)
    await Timer(6, unit="us")
    regs["debug"] = [await spi_read(dut, 0x76) for _ in range(8)]
    assert regs["debug"] == [0x91 + 23 * i & 255 for i in range(8)], "PSRAM loopback"
    await spi_write(dut, 0x1A, 0)
    await irq(dut, 0x01, 8)
    await irq(dut, 0x02, 16)
    regs["trained"] = await registers(dut)
    await spi_burst_write(dut, 0x30, [0x50, 0x12, 0x08, 0x34, 0x11, 0x56, 0xC8, 0x78, 0xE2, 0x9A, 0x1D, 0xBC, 0xBE,
                                      0xDE, 0xE5, 0xF0])
    await spi_write(dut, 0x1E, 1)
    await Timer(1.5 * SYM_NS + 1, unit="ns")
    regs["replay"] = await registers(dut)
    await irq(dut, 0x08, 20)
    regs["end"] = await registers(dut)

    # built-in source: DC with a negative and an over-range amplitude, tone, PRBS
    await spi_write(dut, 0x1A, 3)
    for ampl, mode in ((0xCD, 1), (0x7F, 1), (0x33, 2), (0x33, 3)):
        await spi_write(dut, 0x11, ampl)
        await spi_write(dut, 0x10, mode << 1 | 1)
        await Timer(0.1 * SYM_NS + 1, unit="ns")
    # pad controls: direction, input enable, pulls, drive and slew of every pad
    regs["pads"] = [int(getattr(dut, p).value) for p in PADS]

    m = dut.u_psram
    assert int(m.viol.value) == 0, "PSRAM pin violations (PINVIOL lines above)"
    record = {"chunk_clocks": CHUNK, "pins": PINS, "psram": [int(m.nrd.value), int(m.nwr.value)],
              "crc": chunks, "registers": regs}
    if os.environ.get("WRITE") == "1":
        GOLDEN.write_text(json.dumps(record) + "\n")
        dut._log.info(f"recorded {len(chunks) * CHUNK} clocks")
        return
    want = json.loads(GOLDEN.read_text())
    bad = [i for i, (a, b) in enumerate(zip(chunks, want["crc"])) if a != b]
    diff = {k: [(hex(a), hex(x), hex(y)) for a, (x, y) in enumerate(zip(regs[k], want["registers"][k])) if x != y][:6]
            for k in regs if regs[k] != want["registers"][k]}
    dut._log.info(f"compared {len(chunks) * CHUNK} clocks on {len(PINS)} pins: {len(bad)} chunks differ; "
                  f"registers that differ (address, got, RTL): {diff}")
    assert len(chunks) == len(want["crc"]) and record["psram"] == want["psram"], "run length or PSRAM traffic differs"
    assert not bad, f"pins first differ within clocks {bad[0] * CHUNK}..{(bad[0] + 1) * CHUNK} after reset; {diff}"
    assert not diff, f"registers differ from the RTL: {diff}"
