"""Antenna stimulus with a different gain and phase per antenna, for tests that must notice swapped, conjugated or
mis-scaled branches. (Identical antennas hide all of those.)"""
import math

import numpy as np
from cocotb.triggers import RisingEdge

# Antenna 0 stays strong because the detector keys on it.
CHANNEL = [a * np.exp(1j * math.radians(p)) for a, p in ((31, 0), (24, 75), (16, 230), (28, 160))]


async def sdm_channel(dut, h=CHANNEL, noise=None):
    """1-bit sigma-delta tone, period 8 samples, through the channel h, plus white noise of the given rms per antenna."""
    table = np.round(np.outer(h, np.exp(2j * np.pi * np.arange(8) / 8)))
    levels = np.stack([table.real, table.imag])              # [I/Q][antenna][phase]
    acc, n, rng, extra = np.zeros((2, 4)), 0, np.random.default_rng(1), 0
    while True:
        await RisingEdge(dut.IQ_CLK)
        bits = acc >= 0
        if noise is not None and n % 64 == 0:
            extra = rng.normal(size=(2, 4)) * np.asarray(noise) / math.sqrt(2)
        acc += np.clip(levels[:, :, n // 64 % 8] + extra, -120, 120) - np.where(bits, 127, -127)
        dut.IQ_DATA_I.value, dut.IQ_DATA_Q.value = (int(b @ [1, 2, 4, 8]) for b in bits)
        n += 1
