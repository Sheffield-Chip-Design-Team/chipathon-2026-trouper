"""Does a channel prefilter on the Schmidl-Cox path buy sensitivity?

The RTL detector (src/frontend/sc_detector.v, model sim/models/sc_rtl.py)
correlates the raw 500 kS/s stream, i.e. D = 2^sample_shift times the channel
bandwidth of noise (D = 2 at BW250, 4 at BW125). Variants, all integer and
bit-faithful to the RTL decision path except where noted:

  A  rtl      as deployed: M = 2^(sf+ss) products per window, shift sf+ss+2
  B  box      integrate-and-dump boxcar like training_acc TACC_FILT:
              g[k] = (sum of D samples + D/2) >>> ss (int8), applied to cur
              and del; M/D chip-rate products per window, shift sf+2
  C  ideal    brick-wall |f| < BW/2 (float), decimate by D, round to int8,
              same chip-rate correlator as B (upper bound for any filter)

SNR is IN-CHANNEL (LoRa/SX1302 convention): signal power over noise power in
the channel bandwidth. Stimulus: one antenna, AWGN (or --rayleigh), a random
2..3-symbol noise guard (randomises preamble vs the free-running grid), 8
upchirps, 2 random data symbols, AGC to 40 counts complex rms, int8.
Lock = (hits_req+1) consecutive hits with the locking window ending after the
preamble starts (a lock on the guard counts as a miss).

Thresholds: each variant gets the integer SC_THR whose noise-only per-window
hit probability is closest to --p-hit (matched false-alarm), plus the reset
SC_THR 0x1CC for reference.

Run from the repo root: python3 -m sim.sims.sc_prefilter_study
"""
from __future__ import annotations

import argparse
import json
import sys

import numpy as np

from sim.models.sc_rtl import SC_THR_RESET, sc_rtl_detect

AGC_RMS = 40.0
N_PRE = 8


def chirp_os(n_chip: int, d: int, sym: int = 0) -> np.ndarray:
    t = np.arange(n_chip * d) / d
    t = (t + sym) % n_chip
    return np.exp(1j * np.pi * (t * t / n_chip - t))


def to_int8(x: np.ndarray) -> np.ndarray:
    sc = AGC_RMS / np.sqrt(np.mean(np.abs(x) ** 2, axis=-1, keepdims=True))
    y = x * sc
    return (np.clip(np.rint(y.real), -128, 127) + 1j * np.clip(np.rint(y.imag), -128, 127))


def frames(rng, sf, d, snr_db, trials, rayleigh):
    n = 1 << sf
    m = n * d
    guard = rng.integers(2 * m, 3 * m, trials)
    length = 3 * m + (N_PRE + 2) * m
    x = np.zeros((trials, length), complex)
    up = chirp_os(n, d)
    for t in range(trials):
        h = (rng.normal() + 1j * rng.normal()) / np.sqrt(2) if rayleigh else np.exp(2j * np.pi * rng.random())
        pk = np.concatenate([np.tile(up, N_PRE)] + [chirp_os(n, d, int(rng.integers(0, n))) for _ in range(2)])
        g = guard[t]
        x[t, g:g + len(pk)] = h * pk[:length - g]
    nvar = d / 10 ** (snr_db / 10)                       # in-channel SNR -> full-band variance
    x += np.sqrt(nvar / 2) * (rng.normal(size=x.shape) + 1j * rng.normal(size=x.shape))
    return x, guard


def prefilter(xi: np.ndarray, variant: str, d: int, bw_frac: float = 1.0) -> np.ndarray:
    """xi: int8-valued complex (trials, L). Returns the stream the correlator sees."""
    if variant == "rtl" or d == 1:
        return xi
    L = xi.shape[1] // d * d
    if variant == "box":
        ss = int(np.log2(d))
        g = xi[:, :L].reshape(xi.shape[0], -1, d)
        re = (np.sum(g.real, -1).astype(np.int64) + d // 2) >> ss
        im = (np.sum(g.imag, -1).astype(np.int64) + d // 2) >> ss
        return np.clip(re, -128, 127) + 1j * np.clip(im, -128, 127)
    if variant == "ideal":
        F = np.fft.fft(xi[:, :L], axis=1)
        f = np.fft.fftfreq(L)                             # cycles/sample; channel = +-1/(2d)
        F[:, np.abs(f) >= 0.5 / d * bw_frac] = 0
        y = np.fft.ifft(F, axis=1)[:, ::d]
        return np.clip(np.rint(y.real), -128, 127) + 1j * np.clip(np.rint(y.imag), -128, 127)
    raise ValueError(variant)


def window_stats(y: np.ndarray, m: int, sh: int):
    """Per-window (lhs, e_slice, e) of the RTL hit test, vectorised over trials."""
    yi = y.real.astype(np.int64)
    yq = y.imag.astype(np.int64)
    W = yi.shape[1] // m
    yi, yq = yi[:, :W * m], yq[:, :W * m]
    di = np.concatenate([np.zeros((yi.shape[0], m), np.int64), yi[:, :-m]], 1)
    dq = np.concatenate([np.zeros((yq.shape[0], m), np.int64), yq[:, :-m]], 1)
    r = lambda a: a.reshape(a.shape[0], W, m).sum(-1)
    sat = lambda v: np.clip(v >> sh, -4096, 4095)
    ci, cq = sat(r(yi * di + yq * dq)), sat(r(yq * di - yi * dq))
    e = sat(r(yi * yi + yq * yq)) * sat(r(di * di + dq * dq))
    return (ci * ci + cq * cq) >> 1, (e >> 13) & 0x1FFF, e


def hits(stats, thr):
    lhs, es, e = stats
    return (e > 0) & (es != 0) & (lhs >= thr * es)


def first_lock(h: np.ndarray, hits_req: int):
    """Index of the locking window per trial (or -1)."""
    k = hits_req + 1
    run = np.zeros(h.shape[0], int)
    out = np.full(h.shape[0], -1)
    for w in range(h.shape[1]):
        run = np.where(h[:, w], run + 1, 0)
        newly = (run >= k) & (out < 0)
        out[newly] = w
        run[run >= k] = 0
    return out


def corr_params(sf, d, variant):
    if variant == "rtl":
        return (1 << sf) * d, sf + int(np.log2(d)) + 2
    return 1 << sf, sf + 2


def noise_phit(rng, sf, d, variant, thrs, n_win):
    m_raw = (1 << sf) * d
    L = (n_win + 1) * m_raw
    x = rng.normal(size=(1, L)) + 1j * rng.normal(size=(1, L))
    y = prefilter(to_int8(x), variant, d)
    m, sh = corr_params(sf, d, variant)
    st = window_stats(y, m, sh)
    st = tuple(s[:, 1:] for s in st)                     # drop window 0 (del = zeros)
    return {t: float(hits(st, t).mean()) for t in thrs}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--modes", default="7:250,7:125,10:125,12:125")
    ap.add_argument("--snrs", default="-10:4:1", help="start:stop:step in-channel dB")
    ap.add_argument("--trials", type=int, default=300)
    ap.add_argument("--p-hit", type=float, default=1e-2, help="matched noise-only per-window hit prob")
    ap.add_argument("--noise-windows", type=int, default=20000)
    ap.add_argument("--hits-req", type=int, default=2)
    ap.add_argument("--rayleigh", action="store_true")
    ap.add_argument("--variants", default="rtl,box,ideal")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--json", default=None)
    ap.add_argument("--selfcheck", action="store_true")
    a = ap.parse_args()
    lo, hi, st = (float(v) for v in a.snrs.split(":"))
    snrs = list(np.round(np.arange(lo, hi + st / 2, st), 2))
    variants = a.variants.split(",")
    out = []

    if a.selfcheck:                                       # vectorised 'rtl' == sim/models/sc_rtl.py
        rng = np.random.default_rng(5)
        for sf, d in ((7, 2), (7, 4)):
            for snr in (-6, 0, 6):
                x, _ = frames(rng, sf, d, snr, 40, False)
                xi = to_int8(x)
                m, sh = corr_params(sf, d, "rtl")
                for thr in (82, SC_THR_RESET):
                    w = first_lock(hits(window_stats(xi, m, sh), thr), a.hits_req)
                    for t in range(40):
                        lk, _ = sc_rtl_detect(xi[t], sf, int(np.log2(d)), thr, a.hits_req)
                        assert lk == (w[t] >= 0), (sf, d, snr, thr, t)
        print("selfcheck: vectorised rtl variant matches sc_rtl.sc_rtl_detect", flush=True)

    for mode in a.modes.split(","):
        sf, bw = (int(v) for v in mode.split(":"))
        d = 500 // bw
        rng = np.random.default_rng([a.seed, sf, bw])
        thr_of = {}
        for v in variants:
            cand = list(range(1, 4096))
            ph = noise_phit(rng, sf, d, v, cand, max(a.noise_windows >> max(sf - 7, 0), 2000))
            best = min(cand, key=lambda t: (abs(np.log10(max(ph[t], 1e-9)) - np.log10(a.p_hit)), t))
            thr_of[v] = (best, ph[best], ph[SC_THR_RESET])
            print(f"SF{sf}/BW{bw} {v:5s}: matched SC_THR {best:4d} (noise p_hit {ph[best]:.2e}); "
                  f"reset 0x1CC noise p_hit {ph[SC_THR_RESET]:.2e}", flush=True)
        for snr in snrs:
            x, guard = frames(rng, sf, d, snr, a.trials, a.rayleigh)
            xi = to_int8(x)
            row = dict(sf=sf, bw=bw, snr=snr)
            for v in variants:
                y = prefilter(xi, v, d)
                m, sh = corr_params(sf, d, v)
                stt = window_stats(y, m, sh)
                ds = 1 if v == "rtl" else d                 # window index -> raw samples
                for tag, thr in (("m", thr_of[v][0]), ("r", SC_THR_RESET)):
                    w = first_lock(hits(stt, thr), a.hits_req)
                    ok = (w >= 0) & ((w + 1) * m * ds > guard)
                    row[f"{v}_{tag}"] = float(ok.mean())
            out.append(row)
            print(f"SF{sf}/BW{bw} {snr:+5.1f} dB  " + "  ".join(
                f"{v}: {row[v + '_m']:.2f} (reset {row[v + '_r']:.2f})" for v in variants), flush=True)
        for v in variants:
            pts = [(r["snr"], r[f"{v}_m"]) for r in out if r["sf"] == sf and r["bw"] == bw]
            def cross(p):
                for (s0, p0), (s1, p1) in zip(pts, pts[1:]):
                    if p0 < p <= p1:
                        return s0 + (p - p0) / (p1 - p0) * (s1 - s0)
                return float("nan")
            print(f"  SF{sf}/BW{bw} {v:5s} matched-FA: 50% lock at {cross(0.5):+.1f} dB, 90% at {cross(0.9):+.1f} dB")
    if a.json:
        json.dump(out, open(a.json, "w"), indent=1)


if __name__ == "__main__":
    sys.exit(main())
