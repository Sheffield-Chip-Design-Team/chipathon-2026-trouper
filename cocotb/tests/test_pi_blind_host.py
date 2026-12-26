"""Run the synchronous RPi driver on the chip's SPI pins at 2 MHz.

Part of cocotb/pi_host.
The clock is simulated. Linux scheduling and spidev overhead are excluded.
"""
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import cocotb
from cocotb.clock import Clock
from cocotb.task import bridge, resume
from cocotb.triggers import Timer
from cocotb.utils import get_sim_time

import test_trouper_top as bus
from test_bypass_e2e import sdm_driver_multi

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fpga-emul" / "tools"))
import pi_blind_host as host


@cocotb.test()
async def pi_blind_spi(dut):
    cocotb.start_soon(Clock(dut.IQ_CLK, bus.CLK_NS, unit="ns").start())
    dut.HOST_CS.value = 1
    dut.SPI_SCK.value = dut.SPI_MOSI.value = 0
    dut.IQ_DATA_I.value = dut.IQ_DATA_Q.value = 0
    dut.RESETB.value = 0
    await Timer(150, unit="ns")
    dut.RESETB.value = 1
    await Timer(500, unit="ns")
    cocotb.start_soon(sdm_driver_multi(dut))
    now = 0
    writes = []

    @resume
    async def xfer2(data):
        nonlocal now
        if data[0] == 0x30:
            writes.append(data[1:])
        dut.HOST_CS.value = 0
        await Timer(250, unit="ns")
        result = [await bus._spi_byte(dut, b) for b in data]
        await Timer(250, unit="ns")
        dut.HOST_CS.value = 1
        await Timer(500, unit="ns")
        now = int(get_sim_time(unit="ns"))
        return result

    @resume
    async def sleep(seconds):
        await Timer(round(seconds * 1e9), unit="ns")

    @bridge
    def exercise():
        chip = host.Chip.__new__(host.Chip)
        chip.spi = SimpleNamespace(xfer2=xfer2)
        args = SimpleNamespace(sf=7, bw=250, win=8, no_filt=False, lag=2, k=4,
                               method="wshift8", nf_blocks=64, poll="spi", irq_gpio=25,
                               log="memory", spi_hz=2e6, seconds=0.010, trim=0, sc_thr=256)
        clock = SimpleNamespace(sleep=sleep, monotonic=lambda: now / 1e9,
                                perf_counter=lambda: now / 1e9, perf_counter_ns=lambda: now)
        log = io.StringIO()
        with patch.object(host, "time", clock), patch.object(host, "signal"):
            with chip.blind(args, 72):
                host.run(chip, args, 256, 2304, 72, 512, log)
        blocks = [json.loads(line) for line in log.getvalue().splitlines()]
        assert len(blocks) >= 2 and all(b["used"] for b in blocks), blocks
        assert writes and all(len(w) == 16 and any(w[::2]) for w in writes)
        assert chip.rd(0x27) == bytes([8])
        assert chip.rd(0x1A) == bytes([1])                   # nobody serves the receiver from here on

    with patch.object(bus, "SCK_HALF", 250):
        await exercise()
