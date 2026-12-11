#!/usr/bin/env python3
"""Blind-mode output -> sigma-delta re-modulator integration check (no board).

Per-block blind weights from the host emulation (whitened shifted power
iteration, sliding K-block window, as tools/pi_blind_host.py) are quantised to
the chip's 8-bit weights (high byte of the Q1.15 shadow, max component 127),
combined with the exact mrc_combiner arithmetic

    acc = sum_k w_k * x_k            (complex, ints)
    y   = sat8(acc >>> (8 - POST_GAIN_SHIFT))
    r   = y >>> REMOD_BACKOFF_SHIFT  (MRC path)

and r is run through the cycle-accurate sd_remod model (sim/models/sd_remod.py,
CIFF3). The 32 MS/s 1-bit output is low-passed and decimated back to 500 kS/s
and compared with r: in-band SQNR, worst SQNR over 2048-sample windows, and how
often the combiner saturates / r exceeds the -3 dBFS remod input limit (|.|>90).
A collapsed SQNR means the loop went unstable.
"""
import argparse, sys
from pathlib import Path
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1]))
from blind_snr_sweep import make_stream, FS                      # noqa: E402
from blind_host_emul import weights, nf_track                     # noqa: E402
from sim.models.sd_remod import SdRemodRTL, production_stream     # noqa: E402

OSR = 64
LIM = 90            # ~ -3 dBFS of int8 full scale (127)


def blind_w8(x, st, a, phase):
    """Per-sample int8 weights (T, 4) complex, switching once per block."""
    M, T = st["M"], st["T"]
    P = (a.win + 1) * M
    D = 2 if a.bw == 250 else 4
    nb = T // P
    Z = np.zeros((nb, 4, 4), complex)
    for m in range(nb):
        idx = (phase + m * P - a.win * M + np.arange(a.win * M)) % T
        xb = x[idx].reshape(-1, D, 4).mean(1)
        Z[m] = xb.T @ np.conj(xb)
    d = nf_track(Z, nb, a, "min", st["nscale"])
    W = np.zeros((T, 4), complex)
    for m in range(nb):
        S = sum(Z[(m - i) % nb] for i in range(a.k))
        w = weights(S, "wpows8", d[m])
        w = w / (np.max(np.abs(np.concatenate([w.real, w.imag]))) + 1e-30) * 127
        seg = (phase + m * P - P + 20 + np.arange(P)) % T
        W[seg] = np.round(w.real) + 1j * np.round(w.imag)
    return W


def combine(x, W, pgs, bo):
    xi, xq = x.real.astype(np.int64), x.imag.astype(np.int64)
    wr, wi = W.real.astype(np.int64), W.imag.astype(np.int64)
    acc_i = np.sum(wr * xi - wi * xq, 1)
    acc_q = np.sum(wr * xq + wi * xi, 1)
    sh = 8 - pgs
    yi = np.clip(acc_i >> sh, -128, 127)
    yq = np.clip(acc_q >> sh, -128, 127)
    sat = np.mean((np.abs(acc_i >> sh) > 127) | ((acc_i >> sh) < -128) |
                  (np.abs(acc_q >> sh) > 127) | ((acc_q >> sh) < -128))
    return (yi >> bo) + 1j * (yq >> bo), sat


def decimate(bits):
    """+-1 complex at 32 MS/s -> 500 kS/s: ideal brick-wall |f| < 250 kHz, then
    the 64-phase subsample that best matches (returns all 64 phases)."""
    n = len(bits)
    F = np.fft.fft(bits)
    f = np.fft.fftfreq(n, 1 / (FS * OSR))
    F[np.abs(f) >= FS / 2] = 0
    y = np.fft.ifft(F)
    return [y[p::OSR] for p in range(OSR)]


def sqnr(r, out, win=2048):
    """Fit out ~ g * r(shifted) and report overall + worst-window SQNR (dB)."""
    best = None
    for lag in range(-3, 4):
        o = np.roll(out, -lag)
        g = np.vdot(r, o) / max(np.vdot(r, r).real, 1e-30)
        e = o - g * r
        v = np.mean(np.abs(e) ** 2)
        if best is None or v < best[0]:
            best = (v, lag, g)
    v, lag, g = best
    o = np.roll(out, -lag)
    e = o - g * r
    sig = np.abs(g * r) ** 2
    n = len(r) // win
    w = [10 * np.log10(np.mean(sig[i * win:(i + 1) * win]) / max(np.mean(np.abs(e[i * win:(i + 1) * win]) ** 2), 1e-30))
         for i in range(n) if np.mean(sig[i * win:(i + 1) * win]) > 0.1 * np.mean(sig)]
    return 10 * np.log10(np.mean(sig) / v), (min(w) if w else float("nan")), abs(g)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--rms", default="8,16,32,64,100", help="per-branch input rms (int8 codes)")
    ap.add_argument("--snrs", default="-10,0,20")
    ap.add_argument("--pgs", default="0")
    ap.add_argument("--bo", default="0,1")
    ap.add_argument("--packets", type=int, default=6)
    ap.add_argument("--k", type=int, default=4)
    a0 = ap.parse_args()
    import types
    a = types.SimpleNamespace(win=8, k=a0.k, bw=250, nf_blocks=64, ema_gate=1.25)
    M = 256
    print(" rms  SNR pgs bo | peak|r| dBFS  >-3dBFS%  comb_sat% | SQNR dB  worst-win dB  gain   (calibration ceiling ~32 dB)")
    for rms in (float(v) for v in a0.rms.split(",")):
        for snr in (float(v) for v in a0.snrs.split(",")):
            rng = np.random.default_rng(11)
            st = make_stream(7, 250, a0.packets, snr, "rayleigh", 8, 64, 10, rms, rng, P=9 * M)
            x = st["iq4"][..., 0].astype(float) + 1j * st["iq4"][..., 1]
            W = blind_w8(x, st, a, int(rng.integers(0, 9 * M)))
            for pgs in (int(v) for v in a0.pgs.split(",")):
                for bo in (int(v) for v in a0.bo.split(",")):
                    r, sat = combine(x, W, pgs, bo)
                    oi, oq = SdRemodRTL().run(*production_stream(r))
                    ph = decimate((2.0 * oi - 1) + 1j * (2.0 * oq - 1))
                    s, sw, g = max((sqnr(r.astype(complex), o_[:len(r)]) for o_ in ph[::4]), key=lambda t: t[0])
                    pk = np.max(np.maximum(np.abs(r.real), np.abs(r.imag)))
                    over = 100 * np.mean((np.abs(r.real) > LIM) | (np.abs(r.imag) > LIM))
                    print(f"{rms:4.0f} {snr:+4.0f} {pgs:3d} {bo:2d} | {20 * np.log10(max(pk, 1) / 127):8.1f}"
                          f"  {over:8.3f}  {100 * sat:8.3f} | {s:7.1f}  {sw:9.1f}  {g:6.3f}", flush=True)


if __name__ == "__main__":
    main()
