"""Functional run of the routed netlist (final/nl), issue #82.

Pins only: SPI, the 1-bit IQ inputs and the PSRAM pads, with the datasheet
driven psram_model_pins.v. Zero-delay cell models, so this checks function,
not timing (STA does that).

All four antennas get the same bits, so every |Z_kk| and every Re(Z_kl) must
be equal and every Im(Z_kl) zero; that checks the training and readback path
without a golden value.
"""

import cocotb
from cocotb.triggers import Timer

from test_trouper_top import run_scenario, spi_read


async def _z24(dut, addr):
    b = [await spi_read(dut, addr + i) for i in range(3)]
    v = (b[0] << 16) | (b[1] << 8) | b[2]
    return v - (1 << 24) if v & 0x800000 else v


@cocotb.test()
async def test_netlist_sf7_bw250(dut):
    """SF7/BW250: PSRAM init, SC lock, training, weights, remod, Z readback."""
    m = dut.u_psram
    dut.RESETB.value = 0                      # with a power cycle of the PSRAM: another test may have left it in QPI
    await Timer(100, unit="ns")
    m.qpi.value = m.ready.value = m.rsten.value = 0
    before = int(m.viol.value)
    await run_scenario(dut, sf=7, bw_khz=250, full=True)

    diag = [await _z24(dut, 0x64 + 3 * k) for k in range(4)]
    pairs = [(await _z24(dut, 0x40 + 6 * k), await _z24(dut, 0x43 + 6 * k)) for k in range(6)]
    dut._log.info(f"Zdiag={diag} Zpair={pairs}")
    assert diag[0] > 0 and len(set(diag)) == 1, f"Zdiag differ or zero: {diag}"
    assert all(p == (diag[0], 0) for p in pairs), f"cross terms != Zdiag: {pairs}"

    viol, nrd, nwr = int(m.viol.value) - before, int(m.nrd.value), int(m.nwr.value)
    dut._log.info(f"PSRAM pins: viol={viol} reads={nrd} writes={nwr}")
    assert viol == 0, f"{viol} PSRAM pin violations (PINVIOL lines above)"
    assert nrd > 0 and nwr > 0, "PSRAM never accessed"
