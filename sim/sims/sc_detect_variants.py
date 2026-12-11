#!/usr/bin/env python3
"""Schmidl-Cox detector variants: false-lock rate and lock sensitivity.

Float model of src/frontend/sc_detector.v's decision path (continuous
threshold, no 13-bit snapshot quantisation) plus cheap RTL variants:

  K       accumulate K consecutive symbols per window (lag still M) before
          the threshold test -- same accumulators, longer window
  nb      sum correlation and energies over nb antenna branches
  hits    lock after `hits` consecutive hit windows (RTL: SC_HITS_REQ+1)

Metric per window: rho2 = |sum c|^2 / (sum Ecur * sum Edel), hit if
rho2 >= tau.  RTL: tau = 2*SC_THR/8192 = SC_THR/4096.

Usage:
  python3 -m sim.sims.sc_detect_variants calib      # noise tail vs exp law
  python3 -m sim.sims.sc_detect_variants sweep      # sensitivity table
"""
import argparse, json, sys
import numpy as np
from scipy.signal import firwin, lfilter

FS = 500_000
# The chip's decimator (and the bench's remod->decimator injection path)
# low-passes the noise reaching the detector. A brickwall-ish filter at
# NOISE_FC keeps rho2's noise tail at exp(-C*N*tau) with C ~ 2*NOISE_FC/FS;
# 180 kHz (C ~ 0.72) reproduces the bench false-lock rates (calib).
NOISE_FC = 180e3
_NTAPS = firwin(129, NOISE_FC, fs=FS)


def shaped_noise(rng, shape, sigma2):
    """Complex noise with in-band (|f| < NOISE_FC) density sigma2/FS."""
    w = np.sqrt(sigma2 / 2) * (rng.standard_normal(shape) + 1j * rng.standard_normal(shape))
    return lfilter(_NTAPS, 1.0, w, axis=-1)
SX1302 = {7: -7.5, 8: -10.0, 9: -12.5, 10: -15.0, 11: -17.5, 12: -20.0}


def chirp(N, os_, shift=0, up=True):
    n = np.arange(N * os_) / os_
    k = (n + shift) % N
    ph = np.pi * (k * k / N - k)
    return np.exp(1j * ph) if up else np.exp(-1j * ph)


def preamble_burst(sf, bw, pre=8):
    N, os_ = 1 << sf, FS // (bw * 1000)
    up = chirp(N, os_)
    dn = chirp(N, os_, up=False)
    parts = [up] * pre + [chirp(N, os_, 8), chirp(N, os_, 16), dn, dn, dn[:len(dn) // 4]]
    return np.concatenate(parts)


def windows_rho2(x, M, K, start):
    """x: (trials, nb, n) complex. Non-overlapping windows of K*M samples from
    `start` (per trial), lag M. Returns rho2 (trials, nwin)."""
    T, nb, n = x.shape
    L = K * M
    prod = x[:, :, M:] * np.conj(x[:, :, :-M])         # sample index i -> x[i+M]*conj(x[i])
    ec = np.abs(x[:, :, M:]) ** 2
    ed = np.abs(x[:, :, :-M]) ** 2
    # sum over branches first (nb=1 is the RTL)
    prod, ec, ed = prod.sum(1), ec.sum(1), ed.sum(1)
    nwin = (n - M - start.max()) // L
    out = np.empty((T, nwin))
    for t in range(T):
        s = start[t]
        sl = slice(s, s + nwin * L)
        c = prod[t, sl].reshape(nwin, L).sum(1)
        e1 = ec[t, sl].reshape(nwin, L).sum(1)
        e2 = ed[t, sl].reshape(nwin, L).sum(1)
        out[t] = np.abs(c) ** 2 / (e1 * e2)
    return out


def first_run(hit, hits):
    """Index of the window completing the first run of `hits` consecutive
    True along axis 1, or -1."""
    T, W = hit.shape
    run = np.zeros(T, int)
    res = np.full(T, -1)
    for w in range(W):
        run = np.where(hit[:, w], run + 1, 0)
        done = (run >= hits) & (res < 0)
        res[done] = w
    return res


def noise_p(M, K, nb, taus, n_win, rng):
    """Per-window P(rho2 >= tau) on white noise, by Monte Carlo."""
    T = max(1, n_win // 2000)
    per = n_win // T
    hits = np.zeros(len(taus))
    tot = 0
    for _ in range(T):
        n = M + per * K * M
        x = shaped_noise(rng, (1, nb, n + 256), 2.0)[:, :, 256:]
        r = windows_rho2(x, M, K, np.zeros(1, int))[0]
        hits += (r[:, None] >= taus[None, :]).sum(0)
        tot += len(r)
    return hits / tot


C_EFF = 0.72   # effective-sample fraction of the shaped noise (calib)


def tau_for_rate(M, K, nb, hits, rate_per_s):
    """Threshold giving `rate_per_s` false locks on noise, from the exp tail
    P(rho2 >= tau) = exp(-C_EFF*nb*K*M*tau) (checked by `calib`), independent windows."""
    win_per_s = FS / (K * M)
    p = (rate_per_s / win_per_s) ** (1.0 / hits)
    return -np.log(p) / (C_EFF * nb * K * M)


def lock_prob(sf, bw, snr_db, tau, K, nb, hits, trials, rng, fading=False, sel_best=False):
    """P(lock inside the packet) at per-branch in-band SNR snr_db."""
    os_ = FS // (bw * 1000)
    M = (1 << sf) * os_
    burst = preamble_burst(sf, bw)
    pre_noise = 2 * M
    n = pre_noise + len(burst) + M
    sig = np.zeros(n, complex)
    sig[pre_noise:pre_noise + len(burst)] = burst
    sigma2 = 10 ** (-snr_db / 10) * (FS / (bw * 1e3))    # unit-power chirp, full-band noise var
    NB = nb if not sel_best else 1
    locked = 0
    chunk = max(1, min(trials, int(4e7 // (n * max(nb, 1)))))
    done = 0
    while done < trials:
        T = min(chunk, trials - done)
        g = np.ones((T, 4))
        if fading:
            g = np.abs(rng.standard_normal((T, 4)) + 1j * rng.standard_normal((T, 4))) / np.sqrt(2)
        if sel_best:
            g = g[:, :1]                                    # detector on one (fixed) branch
        gb = g[:, :NB]
        noise = shaped_noise(rng, (T, NB, n + 256), sigma2)[:, :, 256:]
        x = gb[:, :, None] * sig[None, None, :] + noise
        start = rng.integers(0, K * M, T)
        r = windows_rho2(x, M, K, start)
        fr = first_run(r >= tau, hits)
        # lock must complete before the burst ends
        end_ok = (start + (fr + 1) * K * M + M) <= pre_noise + len(burst)
        locked += int(np.sum((fr >= 0) & end_ok & ((start + (fr + 1) * K * M + M) > pre_noise)))
        done += T
    return locked / trials


def snr50(sf, bw, tau, K, nb, hits, trials, rng, lo=-30, hi=5, **kw):
    """Bisection for 50 % lock SNR (dB)."""
    for _ in range(9):
        mid = 0.5 * (lo + hi)
        if lock_prob(sf, bw, mid, tau, K, nb, hits, trials, rng, **kw) >= 0.5:
            hi = mid
        else:
            lo = mid
    return round(0.5 * (lo + hi), 2)


def cmd_calib(a):
    rng = np.random.default_rng(1)
    for M, K, nb in ((256, 1, 1), (256, 2, 1), (256, 1, 4), (2048, 1, 1)):
        taus = np.array([2, 3, 4, 5, 6]) / (C_EFF * nb * K * M)
        p = noise_p(M, K, nb, taus, 100_000, rng)
        print(f"M={M} K={K} nb={nb}: C*N*tau -> MC p / exp(-C N tau)")
        for t, pp in zip(taus, p):
            x = t * C_EFF * nb * K * M
            print(f"   {x:4.1f}  {pp:.2e} / {np.exp(-x):.2e}")
    print("bench SF7/BW250 false locks/s (3 hits): model vs measured")
    for thr, meas in ((82, 0.0), (58, 0.85), (41, 7.9), (29, 18)):
        p = np.exp(-C_EFF * 256 * thr / 4096)
        print(f"   SC_THR {thr}: model {FS / 256 * p ** 3:.3g}/s  bench {meas}/s")
    print("bench 50 % lock SNR (3 hits): model vs measured")
    for sf, bw, thr, meas in ((7, 250, 82, -5.5), (7, 125, 41, -5.5), (9, 125, 10, -8.0),
                              (11, 125, 3, -10.5)):
        s50 = snr50(sf, bw, thr / 4096, 1, 1, 3, a.trials, rng)
        print(f"   SF{sf}/BW{bw} SC_THR {thr}: model {s50} dB  bench ~{meas} dB")


def cmd_sweep(a):
    rng = np.random.default_rng(2)
    variants = [("RTL now (K1, 1 ant, 3 hits)", 1, 1, 3),
                ("2 hits", 1, 1, 2),
                ("1 hit", 1, 1, 1),
                ("K2 window, 2 hits", 2, 1, 2),
                ("K4 window, 1 hit", 4, 1, 1),
                ("4-ant sum, 3 hits", 1, 4, 3),
                ("4-ant sum, K2, 2 hits", 2, 4, 2)]
    rows = []
    for sf in [int(s) for s in a.sf.split(",")]:
        bw = a.bw
        M = (1 << sf) * (FS // (bw * 1000))
        for name, K, nb, hits in variants:
            tau = tau_for_rate(M, K, nb, hits, a.fa_rate)
            s = snr50(sf, bw, tau, K, nb, hits, a.trials, rng)
            row = dict(sf=sf, bw=bw, variant=name, K=K, nb=nb, hits=hits, tau=tau,
                       sc_thr_equiv=round(tau * 4096, 2), snr50_db=s, sx1302=SX1302[sf],
                       gap_db=round(s - SX1302[sf], 2))
            rows.append(row)
            print(f"SF{sf}/BW{bw} {name:28s} SC_THR~{row['sc_thr_equiv']:7.2f}  50% {s:6.2f} dB  "
                  f"(SX1302 {SX1302[sf]}, gap {row['gap_db']:+.2f})", flush=True)
    if a.out:
        json.dump(rows, open(a.out, "w"), indent=1)


def cmd_fade(a):
    """Rayleigh block fading per branch: P(lock) at per-branch mean SNR offsets
    from the SX1302 single-branch limit (4-ant MRC decodes ~6 dB below it)."""
    rng = np.random.default_rng(3)
    variants = [("RTL now (K1, 1 ant, 3 hits)", 1, 1, 3),
                ("K2 window, 2 hits", 2, 1, 2),
                ("4-ant sum, 3 hits", 1, 4, 3),
                ("4-ant sum, K2, 2 hits", 2, 4, 2)]
    rows = []
    for sf in [int(s) for s in a.sf.split(",")]:
        bw = a.bw
        M = (1 << sf) * (FS // (bw * 1000))
        for name, K, nb, hits in variants:
            tau = tau_for_rate(M, K, nb, hits, a.fa_rate)
            ps = []
            for off in (-3, 0, 3, 6, 10):
                snr = SX1302[sf] + off
                ps.append(lock_prob(sf, bw, snr, tau, K, nb, hits, a.trials, rng, fading=True))
                rows.append(dict(sf=sf, bw=bw, variant=name, off_db=off, snr_db=snr, p_lock=ps[-1]))
            print(f"SF{sf}/BW{bw} {name:28s} P(lock) @ limit-3/0/+3/+6/+10: "
                  + " ".join(f"{p:4.2f}" for p in ps), flush=True)
    if a.out:
        json.dump(rows, open(a.out, "w"), indent=1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("calib", "sweep", "fade"))
    ap.add_argument("--sf", default="7,9,11")
    ap.add_argument("--bw", type=int, default=125)
    ap.add_argument("--fa-rate", type=float, default=1 / 600, help="false locks per second target")
    ap.add_argument("--trials", type=int, default=40)
    ap.add_argument("--out")
    a = ap.parse_args()
    {"calib": cmd_calib, "sweep": cmd_sweep, "fade": cmd_fade}[a.cmd](a)


if __name__ == "__main__":
    main()
