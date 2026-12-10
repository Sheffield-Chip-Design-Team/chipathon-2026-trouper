#!/usr/bin/env python3
"""Packet-error cost of combiner saturation in blind mode, decoded by gr-lora_sdr.

Coded LoRa packets (gr-lora_sdr TX: whitening, explicit header, CR 4/5,
CRC) each pass through their own 4-antenna Rayleigh channel, AWGN per branch,
total per-branch rms = --rms int8 codes, quantised/clipped to int8. Blind
weights (whitened shifted power iteration, K-block window, 8-bit, max
component 127) are applied four ways and each output is decoded by the full
gr-lora_sdr receiver (CRC):
  ideal   float combining, no saturation
  chip    exact mrc_combiner arithmetic, POST_GAIN_SHIFT 0, sat8
  remod   chip -> >>> REMOD_BACKOFF_SHIFT 1 -> cycle-accurate sd_remod ->
          ideal brick-wall decimation back to 500 kS/s
  ant0    antenna 0 alone (int8)
"""
import argparse, sys, types
from pathlib import Path
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1]))
import grlora                                                      # noqa: E402
from blind_remod_check import blind_w8, combine, OSR               # noqa: E402
from sim.models.sd_remod import SdRemodRTL, production_stream      # noqa: E402

FS, BW, SF = 500_000, 250_000, 7


def build(n_pkt, snr_db, rms, spacing, rng):
    M = (1 << SF) * (FS // BW)
    P = 9 * M
    pays = [f"T{i:03d}" + "".join(chr(65 + int(c)) for c in rng.integers(0, 26, 12)) for i in range(n_pkt)]
    frames = [grlora.tx([p], SF, BW, FS, pad_syms=0) for p in pays]
    T = sum(len(f) + spacing * M for f in frames) + 4 * M
    T += (-T) % P
    snr = 10 ** (snr_db / 10)
    nvar = FS / BW / snr
    A = rms / np.sqrt(1 + nvar)
    x = np.zeros((4, T), complex)
    pos = spacing * M // 2
    for f in frames:
        h = (rng.normal(size=4) + 1j * rng.normal(size=4)) / np.sqrt(2)
        x[:, pos:pos + len(f)] += A * h[:, None] * f[None, :]
        pos += len(f) + spacing * M
    x += np.sqrt(A * A * nvar / 2) * (rng.normal(size=(4, T)) + 1j * rng.normal(size=(4, T)))
    xi = np.clip(np.rint(x.real), -128, 127)
    xq = np.clip(np.rint(x.imag), -128, 127)
    clip_in = float(np.mean((np.abs(x.real) > 127) | (np.abs(x.imag) > 127)))
    return (xi + 1j * xq).T, pays, T, M, clip_in


def chan_filter(y):
    """Ideal |f| < BW/2 channel filter. gr-lora_sdr frame_sync decimates by
    fs/bw without filtering, so without this the 125-250 kHz noise aliases in
    (~3 dB pessimistic); a real SX1302 channel-filters first."""
    F = np.fft.fft(y)
    F[np.abs(np.fft.fftfreq(len(y), 1 / FS)) >= BW / 2] = 0
    return np.fft.ifft(F)


def decode(y, pays):
    y = chan_filter(np.asarray(y, complex))
    data, oks, _ = grlora.rx(y / (np.std(y) + 1e-9), SF, BW, FS)
    got = data.decode("latin1")
    good = sum(1 for p in pays if p in got)                         # payload recovered intact
    return 1 - good / len(pays), sum(oks)


def remod_path(r):
    oi, oq = SdRemodRTL().run(*production_stream(r))
    b = (2.0 * oi - 1) + 1j * (2.0 * oq - 1)
    F = np.fft.fft(b)
    F[np.abs(np.fft.fftfreq(len(b), 1 / (FS * OSR))) >= FS / 2] = 0
    y = np.fft.ifft(F)
    # interpolator group delay is a few samples: any phase works for the receiver
    return y[OSR // 2::OSR][:len(r)]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--rms", default="16,64,100")
    ap.add_argument("--snrs", default="-12,-9,-6,10")
    ap.add_argument("--packets", type=int, default=60)
    ap.add_argument("--spacing", type=int, default=10)
    ap.add_argument("--k", type=int, default=4)
    ap.add_argument("--no-remod", action="store_true")
    ap.add_argument("--seed", type=int, default=3)
    a0 = ap.parse_args()
    a = types.SimpleNamespace(win=8, k=a0.k, bw=250, nf_blocks=64, ema_gate=1.25)
    print(" rms   SNR  in-clip%  comb-sat% |  PER ideal  chip  remod  ant0")
    for rms in (float(v) for v in a0.rms.split(",")):
        for snr in (float(v) for v in a0.snrs.split(",")):
            rng = np.random.default_rng(a0.seed)
            x, pays, T, M, clip_in = build(a0.packets, snr, rms, a0.spacing, rng)
            st = dict(M=M, T=T, nscale=np.ones(4))
            W = blind_w8(x, st, a, 0)
            ideal = np.sum(x * W, 1)
            chip, sat = combine(x, W, 0, 0)
            per_i, _ = decode(ideal, pays)
            per_c, _ = decode(chip, pays)
            per_r = float("nan")
            if not a0.no_remod:
                per_r, _ = decode(remod_path(np.asarray(chip.real, int) // 2 + 1j * (np.asarray(chip.imag, int) // 2)), pays)
            per_a, _ = decode(x[:, 0], pays)
            print(f"{rms:4.0f} {snr:+5.0f}  {100 * clip_in:7.2f}  {100 * sat:8.2f} |  {per_i:8.3f} {per_c:5.3f} {per_r:6.3f} {per_a:5.3f}",
                  flush=True)


if __name__ == "__main__":
    main()
