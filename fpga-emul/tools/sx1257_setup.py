#!/usr/bin/env python3
"""Set up one SX1257 radio for receiving, from the Pi. Run once per radio, after power-up and before a40_bringup.py.

    ./sx1257_setup.py --bus 0 --cs 1 --mhz 868.1               the radio whose CLK_OUT clocks Trouper and the SX1302
    ./sx1257_setup.py --bus 0 --cs 2 --mhz 868.1 --no-clock    a radio whose CLK_OUT goes nowhere

Which bus and chip select reach which radio is up to the board, so there are no defaults for them.
Trouper has no clock until its clock radio is powered: CLK_OUT is on after the radio's power-on reset. Never use
--no-clock on that radio. Wait 10 ms after power-up with the radio's RESET pin floating.

Registers are from the datasheet, rev 1.2, tables 5-1 to 5-7. Not tried on a radio yet.
There is no gain control: pick the gain from the levels that a40_bringup.py stage noise reports.
"""
import argparse
import json
import time

MODE, FRF, ANA_GAIN, RX_BW, CLK_SELECT, MODE_STATUS = 0x00, 0x01, 0x0C, 0x0D, 0x10, 0x11
STANDBY, RECEIVE = 0x01, 0x03
RX_BW_32M = 0xF9            # reset value 0xFD with RxAdcTrim = 110, for a 32 MHz reference
XTAL = 32e6


def write(spi, addr, value):
    spi.xfer2([addr | 0x80, value])


def read(spi, addr):
    return spi.xfer2([addr, 0])[1]


def setup(spi, hz, lna=1, baseband=15, zin=200, clock=True):
    frf = round(hz * 2 ** 19 / XTAL)
    gain = lna << 5 | baseband << 1 | (zin == 200)
    regs = {RX_BW: RX_BW_32M, ANA_GAIN: gain, CLK_SELECT: 2 * clock,
            FRF: frf >> 16, FRF + 1: frf >> 8 & 255, FRF + 2: frf & 255}       # writing the last one loads all three
    write(spi, MODE, STANDBY)
    time.sleep(0.002)
    for addr, value in regs.items():
        write(spi, addr, value)
    write(spi, MODE, RECEIVE)
    for addr, value in {**regs, MODE: RECEIVE}.items():
        got = read(spi, addr)
        if got != value:
            raise IOError(f"wrote 0x{value:02X} to 0x{addr:02X}, read 0x{got:02X}: wiring, chip select, supply or reset")
    for _ in range(20):
        time.sleep(0.001)
        if read(spi, MODE_STATUS) & 2:
            return dict(mhz=hz / 1e6, gain=f"0x{gain:02X}", clk_out=clock, pll_lock=True)
    raise IOError("receive PLL not locked: no 32 MHz reference on XTB, or the frequency is out of range")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--bus", type=int, required=True)
    parser.add_argument("--cs", type=int, required=True)
    parser.add_argument("--mhz", type=float, required=True, help="centre frequency, the same on all four radios")
    parser.add_argument("--lna", type=int, choices=range(1, 7), default=1, help="LNA gain step, 1 is the highest")
    parser.add_argument("--baseband", type=int, choices=range(16), default=15, help="baseband gain, 2 dB steps")
    parser.add_argument("--zin", type=int, choices=(50, 200), default=200, help="LNA input impedance, set by the board")
    parser.add_argument("--no-clock", action="store_true", help="switch CLK_OUT off. Never on Trouper's clock radio")
    args = parser.parse_args()
    if not 862 <= args.mhz <= 1020:
        parser.error("the SX1257 covers 862 to 1020 MHz")
    import spidev
    spi = spidev.SpiDev()
    spi.open(args.bus, args.cs)
    try:
        spi.mode, spi.max_speed_hz = 0, 1_000_000
        print(json.dumps(setup(spi, args.mhz * 1e6, args.lna, args.baseband, args.zin, not args.no_clock)))
    finally:
        spi.close()


if __name__ == "__main__":
    main()
