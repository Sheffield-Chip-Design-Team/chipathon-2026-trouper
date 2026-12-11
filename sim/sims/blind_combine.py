#!/usr/bin/env python3
"""Blind frame-based eigen-combining vs the SC-gated chip vs 4 receivers.

Link model, NR=4, coherent branches (shared reference), block channel
h_k ~ CN(0,1) per packet (--fading) or unit-magnitude random phase (AWGN).
Everything runs at the chip's 500 kS/s with noise band-limited to
+-180 kHz (decimator shaping, as in sc_detect_variants). The SX1302 is an
ideal genie-timed dechirp/FFT demodulator at critical rate (channel filter =
brickwall +-BW/2, decimate by the oversampling). A packet counts as received
when >= 6 of the 8 preamble symbols dechirp to bin 0 (detection proxy) and
every payload symbol is correct (no FEC).

Schemes, all on the same channel/noise realisation per trial:

  ant0      one receiver on antenna 0
  sel4      4 independent receivers, packet OK if any branch decodes
  mrc       genie MRC (w = h), the ceiling
  chip      RTL today: SC detector on ant0 (3 hits, SC_THR for 1 false lock
            per 10 min); on lock, eigenvector of the covariance over the 5
            symbols after the lock, MRC replay of the whole packet; no lock
            -> ant0 bypass
  chip4     same, SC metric summed over 4 branches
  blind:W   free-running frames of W symbols: per frame, eigenvector of the
            frame covariance (phase-normalised to w0 real), frame replayed
            combined with its own weights. Frame grid random vs the packet.
            blind:W#split = a frame boundary fell inside the packet,
            blind:W#okspl = received and split.
  slide:H/W Z accumulated per H-symbol block, host sums the W-symbol window
            centred on each output block (sliding window, delay ~W/2+H).
  hybrid:W  blind:W, but when the ant0 SC detector locks inside the packet,
            weights from the W symbols around the lock held for the packet.

--cov-filter: blindF/slideF = same, but Z built from samples low-passed to
+-BW/2 (ideal; e.g. two more half-band stages on the Z path), weights applied
to the unfiltered stream.

--doppler fd: Clarke time-varying Rayleigh within the packet (indoor people
moving ~3 Hz at 868 MHz); genie MRC then tracks h(t) per sample.

Usage:
  python3 -m sim.sims.blind_combine --sf 7 --fading --trials 300 --out f.json
"""
import argparse, json, time
import numpy as np
from scipy.fft import fft, ifft, next_fast_len

from sim.sims.sc_detect_variants import (FS, SX1302, windows_rho2, first_run,
                                         tau_for_rate)

NOISE_FC = 180e3
PRE, PAY = 8, 16
TRAIN_SYMS = 5


def bandlimit(x, fc):
    """Brickwall low-pass |f| < fc along the last axis (FFT, circular; used
    on white noise only, so the wrap is harmless)."""
    n = x.shape[-1]
    X = fft(x, axis=-1)
    f = np.fft.fftfreq(n, 1 / FS)
    X[..., np.abs(f) >= fc] = 0
    return ifft(X, axis=-1)


def lora_sym(N, s, up=True):
    n = np.arange(N)
    c = np.exp(2j * np.pi * (n * n / (2 * N) + (s / N - 0.5) * n))
    return c if up else np.conj(c)


def packet_crit(sf, rng):
    """Critical-rate packet, unit power. Returns (x, payload values)."""
    N = 1 << sf
    pay = rng.integers(0, N, PAY)
    dn = lora_sym(N, 0, up=False)
    parts = ([lora_sym(N, 0)] * PRE + [lora_sym(N, 8), lora_sym(N, 16), dn, dn, dn[:N // 4]]
             + [lora_sym(N, int(s)) for s in pay])
    return np.concatenate(parts), pay


def upsample(x, os_):
    """Ideal (FFT zero-pad) interpolation by os_, amplitude preserved."""
    n0 = len(x)
    n = next_fast_len(n0)
    X = fft(np.concatenate([x, np.zeros(n - n0, complex)]))
    Y = np.zeros(n * os_, complex)
    h = n // 2
    Y[:h] = X[:h]
    Y[-(n - h):] = X[h:]
    return (ifft(Y) * os_)[:n0 * os_]


def demod(y, sf, os_):
    """y: combined 500 kS/s packet segment (aligned). Returns (pre_ok, pay_vals)."""
    N = 1 << sf
    n = next_fast_len(len(y) // os_)             # zero-pad to a fast length
    y = np.concatenate([y, np.zeros(n * os_ - len(y), complex)])
    Y = fft(y)
    h = n // 2
    Z = np.concatenate([Y[:h], Y[-(n - h):]])
    z = ifft(Z) / os_                            # critical rate, ideal channel filter
    base = np.conj(lora_sym(N, 0))
    pre = z[:PRE * N].reshape(PRE, N) * base
    pre_bins = np.argmax(np.abs(np.fft.fft(pre, axis=1)), axis=1)
    p0 = (PRE + 4) * N + N // 4
    pl = z[p0:p0 + PAY * N].reshape(PAY, N) * base
    vals = np.argmax(np.abs(np.fft.fft(pl, axis=1)), axis=1)
    return int(np.sum(pre_bins == 0)), vals


def ok(y, sf, os_, pay):
    npre, vals = demod(y, sf, os_)
    return npre >= 6 and np.array_equal(vals, pay)


def eigw(X):
    """Principal eigenvector of X X^H (X: 4 x n), phase-normalised w0 real."""
    R = X @ X.conj().T
    _, V = np.linalg.eigh(R)
    w = V[:, -1]
    return w * np.exp(-1j * np.angle(w[0]))


def clarke(rng, n, fd, step=64, paths=32):
    """Unit-power Rayleigh gain h(t) for 4 independent branches, Clarke
    sum-of-sinusoids at max Doppler fd (Hz), evaluated every `step` samples
    and linearly interpolated. Returns (4, n) complex."""
    tc = np.arange(0, n + step, step) / FS
    hc = np.zeros((4, len(tc)), complex)
    for k in range(4):
        th = rng.uniform(0, 2 * np.pi, paths)
        ph = rng.uniform(0, 2 * np.pi, paths)
        hc[k] = np.exp(1j * (2 * np.pi * fd * np.cos(th)[:, None] * tc[None, :] + ph[:, None])).sum(0)
    hc /= np.sqrt(paths)
    t = np.arange(n) / FS
    return np.array([np.interp(t, tc, hc[k].real) + 1j * np.interp(t, tc, hc[k].imag)
                     for k in range(4)])


def trial(sf, bw, snr_db, fading, frames, rng, taus, doppler=0.0, sliding=(), hybrid_w=64,
          cov_filter=False):
    os_ = FS // (bw * 1000)
    N = 1 << sf
    M = N * os_
    pc, pay = packet_crit(sf, rng)
    s = upsample(pc, os_)
    L = len(s)
    sigma2 = 10 ** (-snr_db / 10) * (FS / (bw * 1e3))
    Wmax = max(list(frames) + [W for _, W in sliding] + [hybrid_w]) * M
    lead = Wmax + 4 * M                          # noise before the packet
    n = lead + L + Wmax
    nf = next_fast_len(n)                        # FFT length with small factors only
    x = np.sqrt(sigma2 / 2) * (rng.standard_normal((4, nf)) + 1j * rng.standard_normal((4, nf)))
    x = bandlimit(x, NOISE_FC)[:, :n]
    if doppler > 0:
        h_t = clarke(rng, L, doppler)            # time-varying over the packet
        x[:, lead:lead + L] += h_t * s[None, :]
    else:
        if fading:
            h = (rng.standard_normal(4) + 1j * rng.standard_normal(4)) / np.sqrt(2)
        else:
            h = np.exp(2j * np.pi * rng.random(4))
        h_t = None
        x[:, lead:lead + L] += h[:, None] * s[None, :]
    # covariance-path channel filter (ideal brickwall +-BW/2); the data path
    # stays unfiltered -- the SX1302 applies its own channel filter
    xf = None
    if cov_filter == "box":
        # RTL-cheap version: per-branch accumulate-and-dump over D = os_ samples
        # (= 1 << sample_shift), decimated; each group mean is held D samples so
        # the downstream covariance windows see the decimated stream (x D).
        ng = n // os_
        g = x[:, :ng * os_].reshape(4, ng, os_).mean(axis=2)
        xf = np.zeros_like(x)
        xf[:, :ng * os_] = np.repeat(g, os_, axis=1)
    elif cov_filter:
        xf = np.zeros_like(x)
        xf[:, :n] = bandlimit(np.concatenate([x, np.zeros((4, nf - n), complex)], axis=1),
                              bw * 500.0)[:, :n]
    seg = slice(lead, lead + L)
    res = {}
    br = [ok(x[k, seg], sf, os_, pay) for k in range(4)]
    res["ant0"] = br[0]
    res["sel4"] = any(br)
    if h_t is None:
        res["mrc"] = ok((h.conj() / np.linalg.norm(h)) @ x[:, seg], sf, os_, pay)
    else:                                        # genie per-sample MRC
        g = h_t.conj() / np.linalg.norm(h_t, axis=0)
        res["mrc"] = ok((g * x[:, seg]).sum(0), sf, os_, pay)

    # SC-gated chip: detector windows from a random grid phase before the packet
    locks = {}
    for name, nb in (("chip", 1), ("chip4", 4)):
        g0 = lead - 2 * M - int(rng.integers(M))
        xs = x[None, :nb, g0:lead + L]
        r = windows_rho2(xs, M, 1, np.zeros(1, int))[0]
        fr = first_run((r >= taus[nb])[None], 3)[0]
        lock = g0 + (fr + 1) * M + M if fr >= 0 else -1   # sample index of the lock
        locks[name] = lock
        if lead < lock <= lead + L:
            w = eigw(x[:, lock:lock + TRAIN_SYMS * M])
            res[name] = ok(w.conj() @ x[:, seg], sf, os_, pay)
        else:
            res[name] = br[0]                    # bypass (or early false lock -> treat as bypass)

    # blind frames (free-running grid, random phase vs the packet)
    ys = {}
    for W in frames:
      for src, sfx in ((x, ""), (xf, "F")):
        if src is None:
            continue
        F = W * M
        g = lead - int(rng.integers(F))
        y = np.empty(L, complex)
        f0 = g
        split = False
        while f0 < lead + L:
            w = eigw(src[:, f0:f0 + F])
            a, b = max(f0, lead), min(f0 + F, lead + L)
            if b > a:
                y[a - lead:b - lead] = w.conj() @ x[:, a:b]
            if lead < f0 + F < lead + L:
                split = True
            f0 += F
        if not sfx:
            ys[W] = y
        good = ok(y, sf, os_, pay)
        res[f"blind{sfx}:{W}"] = good
        res[f"blind{sfx}:{W}#split"] = split
        res[f"blind{sfx}:{W}#okspl"] = good and split

    # sliding windows: Z accumulated per block of H symbols (host-summed),
    # output block b weighted from the W-symbol window centred on it
    for (H, W), src, sfx in [(hw, sx, sf_) for hw in sliding
                             for sx, sf_ in ((x, ""), (xf, "F")) if sx is not None]:
        B = H * M
        nb_w = max(1, W // H)
        k1 = nb_w // 2
        k2 = nb_w - 1 - k1
        g = lead - int(rng.integers(B))
        b_first = (lead - g) // B
        b_last = (lead + L - 1 - g) // B
        Rb = {}

        def R(b):
            if b not in Rb:
                X = src[:, g + b * B:g + (b + 1) * B]
                Rb[b] = X @ X.conj().T
            return Rb[b]
        y = np.empty(L, complex)
        for b in range(b_first, b_last + 1):
            Rs = sum(R(c) for c in range(b - k1, b + k2 + 1))
            _, V = np.linalg.eigh(Rs)
            w = V[:, -1] * np.exp(-1j * np.angle(V[0, -1]))
            a0, a1 = max(g + b * B, lead), min(g + (b + 1) * B, lead + L)
            y[a0 - lead:a1 - lead] = w.conj() @ x[:, a0:a1]
        res[f"slide{sfx}:{H}/{W}"] = ok(y, sf, os_, pay)

    # hybrid: blind frames of hybrid_w; on an ant0 SC lock inside the packet,
    # weights from the hybrid_w symbols around the lock held for the packet
    lock = locks["chip"]
    if lead < lock <= lead + L:
        w = eigw(x[:, lock - 8 * M:lock + (hybrid_w - 8) * M])
        res[f"hybrid:{hybrid_w}"] = ok(w.conj() @ x[:, seg], sf, os_, pay)
    else:
        res[f"hybrid:{hybrid_w}"] = res[f"blind:{hybrid_w}"] if hybrid_w in ys else False
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sf", type=int, default=7)
    ap.add_argument("--bw", type=int, default=125)
    ap.add_argument("--fading", action="store_true")
    ap.add_argument("--frames", default="16,64", help="blind frame lengths in symbols")
    ap.add_argument("--offsets", default="-14,-12,-10,-8,-6,-4,-2,0,2,4,6,8",
                    help="per-branch SNR offsets from the SX1302 limit (dB)")
    ap.add_argument("--trials", type=int, default=200)
    ap.add_argument("--fa-rate", type=float, default=1 / 600)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--doppler", type=float, default=0.0,
                    help="max Doppler (Hz): Clarke time-varying Rayleigh within the packet")
    ap.add_argument("--sliding", default="", help="H/W block/window pairs in symbols, e.g. 8/32,8/64")
    ap.add_argument("--hybrid", type=int, default=64, help="hybrid frame length (symbols)")
    ap.add_argument("--cov-filter", nargs="?", const=True, default=False,
                    help="also run blind/slide with a covariance-path channel filter (suffix F): "
                         "bare flag = ideal +-BW/2 brickwall; 'box' = accumulate-and-dump over "
                         "the oversampling factor (the RTL implementation)")
    ap.add_argument("--out")
    a = ap.parse_args()
    frames = [int(f) for f in a.frames.split(",")]
    sliding = [tuple(int(v) for v in p.split("/")) for p in a.sliding.split(",") if p]
    if a.doppler > 0:
        a.fading = True
    M = (1 << a.sf) * (FS // (a.bw * 1000))
    taus = {nb: tau_for_rate(M, 1, nb, 3, a.fa_rate) for nb in (1, 4)}
    rng = np.random.default_rng([a.sf, a.bw, int(a.fading), a.seed, int(10 * a.doppler)])
    rows = []
    t0 = time.time()
    for off in (float(o) for o in a.offsets.split(",")):
        snr = SX1302[a.sf] + off
        cnt = {}
        for _ in range(a.trials):
            for k, v in trial(a.sf, a.bw, snr, a.fading, frames, rng, taus,
                                  a.doppler, sliding, a.hybrid, a.cov_filter).items():
                cnt[k] = cnt.get(k, 0) + int(v)
        row = dict(sf=a.sf, bw=a.bw, fading=a.fading, doppler=a.doppler, off_db=off, snr_db=snr, trials=a.trials,
                   **{k: v / a.trials for k, v in cnt.items()})
        rows.append(row)
        print(f"SF{a.sf}/BW{a.bw} {'fade' if a.fading else 'awgn'} {snr:6.1f} dB ({off:+.0f}) "
              + "  ".join(f"{k} {v / a.trials:4.2f}" for k, v in cnt.items() if "#" not in k)
              + f"   [{time.time() - t0:.0f} s]", flush=True)
        if a.out:
            json.dump(rows, open(a.out, "w"), indent=1)


if __name__ == "__main__":
    main()
