import cocotb
from cocotb.clock import Clock
from cocotb.triggers import Timer, RisingEdge, FallingEdge
from test_trouper_top import spi_read, spi_write, sdm_driver, release_rx_hold, CLK_NS

SYM_NS = 256 * 64 * CLK_NS      # SF7 / BW250 symbol

async def reset(dut, stim=True):
    cocotb.start_soon(Clock(dut.IQ_CLK, CLK_NS, unit="ns").start())
    dut.HOST_CS.value = 1; dut.SPI_MOSI.value = 0; dut.SPI_SCK.value = 0
    dut.IQ_DATA_I.value = 0; dut.IQ_DATA_Q.value = 0
    dut.ARRAY_ACQ_N_IN.value = 1
    dut.RESETB.value = 0
    await Timer(4 * CLK_NS, unit="ns")
    dut.RESETB.value = 1
    await Timer(8 * CLK_NS, unit="ns")
    if stim:
        cocotb.start_soon(sdm_driver(dut, 7, 250))
    await spi_read(dut, 0x00)
    await spi_write(dut, 0x09, 7)
    await spi_write(dut, 0x0A, 0)

async def n_acc(dut):
    return (((await spi_read(dut, 0x21)) & 3) << 16) | ((await spi_read(dut, 0x22)) << 8) | (await spi_read(dut, 0x23))

async def wait_idle(dut, maxsym=30):
    for _ in range(maxsym):
        await Timer(SYM_NS, unit="ns")
        if not (await spi_read(dut, 0x1C)) & 1:
            return
    assert False, "packet never ended"
