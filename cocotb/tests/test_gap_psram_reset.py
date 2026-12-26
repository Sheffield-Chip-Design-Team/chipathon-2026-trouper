"""RESETB pulsed while the PSRAM keeps its power, on the A40 RTL (no QPI-exit sequence).

After such a reset the PSRAM is still in QPI, but the chip's start-up drives 66h/99h/35h one bit at a time on
SIO0 with SIO[3:1] floating. The device then decodes {float,SIO0} nibbles. These tests answer whether the
memory works afterwards, whatever level the floating pins have (+SIOFLOAT, see psram_model_pins.v), and
whether a debug write/read loopback tells the host when it does not.
"""
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, Timer

from test_gap_psram_pins import I, PAT, PAT2, boot, dbg_read, dbg_write
from test_trouper_top import CLK_NS, release_rx_hold, sdm_driver, spi_read, spi_write


async def warm_reset(dut, low_clks=20):
    dut.RESETB.value = 0
    await Timer(low_clks * CLK_NS, unit="ns")
    dut.RESETB.value = 1
    await Timer(8 * CLK_NS, unit="ns")


async def restart(dut):
    await spi_write(dut, 0x70, 1)
    await Timer(6000, unit="ns")
    st = await spi_read(dut, 0x71)
    assert st & 8, f"INIT_DONE not set: 0x{st:02X}"


async def loopback(dut):
    """The check a host can make: two lines written, then both read back."""
    await dbg_write(dut, 0x7C000, PAT)
    await dbg_write(dut, 0x7C008, PAT2)
    return await dbg_read(dut, 0x7C000), await dbg_read(dut, 0x7C008)


@cocotb.test()
async def t_warm_reset_any_phase(dut):
    """Reset at 64 clock offsets of the capture cycle (mid write, mid read, idle), PSRAM never reset."""
    m = dut.u_psram
    levels = [0, 1, 2, 4, 6, 7, 8, 14, 15, 16]
    bad = []
    await boot(dut)
    assert I(m.qpi) == 1
    rng = random.Random(1)
    for ph in range(0, 64):
        lvl = levels[ph % len(levels)]
        m.flt.value = lvl
        m.fv.value = 0 if lvl > 15 else lvl
        await Timer(ph * CLK_NS + rng.randrange(0, 31), unit="ns")
        await warm_reset(dut)
        assert I(m.qpi) == 1, "premise: a chip-only reset leaves the PSRAM in QPI"
        await restart(dut)
        got = await loopback(dut)
        if got != (PAT, PAT2) or I(m.qpi) != 1:
            bad.append((ph, lvl, I(m.qpi), got))
    dut._log.info(f"WARM 64 resets, failures {len(bad)}: {bad[:4]}")
    assert not bad, f"PSRAM unusable after a chip-only reset: {bad[:4]}"


@cocotb.test()
async def t_warm_reset_all_levels(dut):
    """Every steady level of the floating pins, reset inside a transfer: three clocks spread over it for each level."""
    m = dut.u_psram
    await boot(dut)
    bad = []
    for n in range(48):
        lvl = n % 16
        m.flt.value = lvl
        m.fv.value = lvl
        await FallingEdge(dut.psram_ce_n)
        await Timer((1 + n * 5 % 18) * CLK_NS + 3, unit="ns")
        assert not int(dut.psram_ce_n.value), "premise: a transfer is running"
        await warm_reset(dut)
        await restart(dut)
        got = await loopback(dut)
        if got != (PAT, PAT2):
            bad.append((lvl, I(m.qpi), got))
    assert not bad, f"loopback fails for floating levels {[b[0] for b in bad]}: {bad[:2]}"


@cocotb.test()
async def t_loopback_detects_dead_psram(dut):
    """INIT_DONE is set with no device answering; the loopback is what detects it."""
    m = dut.u_psram
    await boot(dut)
    m.ready.value = 0                      # device never leaves its power-up state
    st = await spi_read(dut, 0x71)
    assert st & 8, "premise: INIT_DONE does not depend on the PSRAM"
    got = await loopback(dut)
    assert got != (PAT, PAT2), "loopback passed with a dead PSRAM"
