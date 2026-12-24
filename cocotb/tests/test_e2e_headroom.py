"""Z pair accumulator clamp at SF12 / 125 kHz, 15-symbol window, antiphase full-scale CW.
Own suite (own simulation): the stimulus generator carries state between tests, and this
check needs a clean start."""
import cocotb
from cocotb.triggers import Timer
import e2e_lib as L
from e2e_lib import spi_read, spi_write

def _lockcnt(d): return int(d.mon_lock_cnt.value)

@cocotb.test()
async def chip_710_antiphase_sf12(dut):
    """SPI: SF12, BW125, TACC_WINDOW_SYMS=15, TACC_FILT=0. Pins: full-scale (127-code)
    CW at +15.6 kHz on antennas 0 and 1, 180 deg apart. After TRAINING_DONE, SPI-read
    Z_01_I[31:8] (0x40-0x42): must be the negative clamp 0x800000, never positive."""
    cfg = L.Cfg(sf=12, bw=125, amps=(127, 127, 0, 0), phases=(0, 180, 0, 0), noise=1.0, timeout=60)
    dut.st_cw.value = 1
    await L.reset_and_configure(dut, cfg, dut._log)
    await spi_write(dut, 0x1A, 0x01)
    await spi_write(dut, 0x27, 0x0F)
    assert await spi_read(dut, 0x27) == 0x0F
    await spi_write(dut, 0x1A, 0x00)
    u = dut.u_dut
    dut.st_go.value = 1 - int(dut.st_go.value)
    for _ in range(40):
        await Timer(cfg.sym_ns, unit="ns")
        if int(u.training_done.value): break
    td = int(u.training_done.value)
    zb = await L.spi_burst_read(dut, 0x40, 3)
    z24 = (zb[0] << 16) | (zb[1] << 8) | zb[2]
    if z24 & 0x800000: z24 -= 1 << 24
    zint = u.u_tacc.Zpair_i0.value.to_signed(); nacc = int(u.u_tacc.n_acc.value)
    st = await spi_read(dut, 0x1C)
    dut._log.info(f"C710 training_done={td} n_acc={nacc} locks={_lockcnt(dut)} PACKET_STATUS=0x{st:02x} SPI Z_01_I[31:8]={z24} (0x{z24 & 0xFFFFFF:06x}) internal Zpair_i0={zint} Zdiag_0={int(u.u_tacc.Zdiag_0.value)}")
    dut.st_cw.value = 0
    assert td == 1, f"training window did not complete: done={td} n_acc={nacc}"
    assert z24 == -(1 << 23), f"SPI Z_01_I[31:8] = {z24}: expected negative clamp -8388608 for antiphase antennas"
