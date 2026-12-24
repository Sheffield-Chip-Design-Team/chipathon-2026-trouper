"""classify/io: 523 -- blind (continuous) replay must stay bit-exact while the capture pointer crosses 4 MiB.
Full-size 8 MiB non-aliasing PSRAM model, pins only for stimulus/config; internals read for checking."""
import cocotb
from cocotb.triggers import Timer
from e2e_lib import Rec, CLK_NS, confirm_read
from test_trouper_top import spi_read, spi_write

async def bring_up(d, delay_units):
    d.HOST_CS.value = 1; d.SPI_MOSI.value = 0; d.SPI_SCK.value = 0; d.RESETB.value = 0
    d.st_sf.value = 7; d.st_bw125.value = 0
    for k in range(4):
        getattr(d, f"st_amp{k}").value = 0
    d.st_noise.value = 20 * 16
    d.st_seed.value = 5
    d.psram_rd_skip.value = 5
    await Timer(8 * CLK_NS, unit="ns"); d.RESETB.value = 1
    await Timer(16 * CLK_NS, unit="ns")
    assert await spi_read(d, 0x00) == 0xA7
    await spi_write(d, 0x77, delay_units & 0xFF); await spi_write(d, 0x78, delay_units >> 8)
    await spi_write(d, 0x27, 0x18)                 # BLIND_EN, window 8
    await spi_write(d, 0x70, 0x01)
    for _ in range(400):
        await Timer(16 * CLK_NS, unit="ns")
        if (await confirm_read(d, 0x71)) & 0x08:
            return
    raise AssertionError("INIT_DONE never set")

async def run_to(d, target_samples):
    p = d.u_dut.u_psram
    while True:
        rem = target_samples - (int(p.wr_ptr.value) >> 3)
        if rem <= 0: break
        await Timer(max(1, int(rem * 0.98)) * 64 * CLK_NS, unit="ns")

def check(d, rec, name):
    live = rec.live; rp = rec.rpl
    assert len(rp) > 3000, f"only {len(rp)} replay samples"
    off = None
    for k in range(200, 330):
        if all(live.get(c - k) == v for c, v, _ in rp[300:800]):
            off = k; break
    assert off is not None, "no constant live->replay offset found before the boundary"
    bad = [(i, c, hex(r)) for i, (c, v, r) in enumerate(rp[300:], 300) if live.get(c - off) != v]
    nz = len({v for _, v, _ in rp})
    d._log.info(f"E2E-IO {name}: n_rpl={len(rp)} offset={off} distinct={nz} mismatches={len(bad)} first={bad[:2]} "
                f"rd_ptr first=0x{rp[0][2]:06X} last=0x{rp[-1][2]:06X} wr_ptr end=0x{int(d.u_dut.u_psram.wr_ptr.value):06X}")
    assert nz > 100, "stimulus not varied enough to prove anything"
    assert not bad, f"{len(bad)} replayed samples differ from the captured stream; first {bad[:2]}"

@cocotb.test()
async def blind_cross_4m(dut):
    await bring_up(dut, 4)                       # replay 256 samples behind live
    await run_to(dut, (1 << 19) - 2500)
    rec = Rec(dut); rec.start()
    await Timer(6000 * 64 * CLK_NS, unit="ns")
    st = await confirm_read(dut, 0x71)
    dut._log.info(f"E2E-IO PSRAM_STATUS=0x{st:02X}")
    check(dut, rec, "blind_cross_4m")
    assert st & 0x10 and not st & 0x44, f"PSRAM_STATUS 0x{st:02X}"
