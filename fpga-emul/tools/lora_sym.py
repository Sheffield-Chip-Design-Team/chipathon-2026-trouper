"""Minimal LoRa symbol demodulator for in-vs-out comparisons (no decoding).

Works on 500 kS/s complex windows: low-pass + decimate to fs = BW, find the
burst, locate the SFD on the preamble grid, then brute-force the payload
symbol timing that gives the sharpest dechirped peaks. Sign conventions of the
transmitter (IQ inversion, chirp direction) therefore do not matter for a
differential check, as long as input and output go through the same grid.
"""
import numpy as np
from scipy.signal import firwin, lfilter

FS = 500_000


def to_chip_rate(x, bw, fs=FS):
    os_ = int(round(fs / bw))
    h = firwin(127, 0.55 * bw, fs=fs)
    y = lfilter(h, 1.0, x)[63:]          # remove group delay
    return y[::os_], os_


def chirp(N):
    n = np.arange(N)
    return np.exp(1j * np.pi * (n * n / N - n))


def onset(y, N, k=6.0):
    p = np.convolve(np.abs(y) ** 2, np.ones(N // 4) / (N // 4), "same")
    nf = np.percentile(p, 10)
    hit = np.flatnonzero(p > k * nf)
    if len(hit) == 0:
        return None, None
    return int(hit[0]), int(hit[-1])


def dechirp_peaks(y, starts, ref, N):
    out = []
    for s in starts:
        blk = y[s:s + N]
        if len(blk) < N:
            break
        f = np.abs(np.fft.fft(blk * ref))
        k = int(np.argmax(f))
        out.append((k, f[k] / (np.mean(f) + 1e-12)))
    return out


def sync(y, sf):
    """Return (preamble bin, payload start, n payload symbols) or None."""
    N = 1 << sf
    up = chirp(N); dn = np.conj(up)
    o, e = onset(y, N)
    if o is None:
        return None
    s0 = o + N // 2
    # SFD: first symbol on the preamble grid where up-dechirp beats down-dechirp
    nsym = (e - s0) // N
    sfd = None
    pre = []
    for k in range(nsym):
        s = s0 + k * N
        (bd, rd), = dechirp_peaks(y, [s], dn, N)
        (bu, ru), = dechirp_peaks(y, [s], up, N)
        if k >= 4 and ru > 2 * rd:
            sfd = s
            break
        pre.append(bd)
    if sfd is None or len(pre) < 4:
        return None
    b_pre = int(np.bincount(pre[:4]).argmax())
    # payload begins ~2.25 symbols after the SFD block start (+ grid slip);
    # brute-force the exact start for the sharpest payload peaks
    guess = sfd + (9 * N) // 4
    best = None
    for d in range(-N // 2, N // 2 + 1):
        st = guess + d
        n = (e - st) // N
        if n < 4:
            continue
        r = np.mean([rr for _, rr in dechirp_peaks(y, [st + i * N for i in range(min(n, 12))], dn, N)])
        if best is None or r > best[0]:
            best = (r, st, n)
    _, st, n = best
    return b_pre, st, n


def symbols(y, sf, start, n, b_pre):
    N = 1 << sf
    pk = dechirp_peaks(y, [start + i * N for i in range(n)], np.conj(chirp(N)), N)
    return [((k - b_pre) % N) for k, _ in pk], [r for _, r in pk]


def align(x_in, x_out, max_lag=None):
    """Integer lag D, complex gain g with out[n + D] ~= g * in[n]."""
    L = len(x_in) + len(x_out)
    nfft = 1 << int(np.ceil(np.log2(L)))
    c = np.fft.ifft(np.fft.fft(x_out, nfft) * np.conj(np.fft.fft(x_in, nfft)))
    lags = np.arange(nfft); lags[lags > nfft // 2] -= nfft
    ok = lags >= 0
    if max_lag is not None:
        ok &= lags <= max_lag
    i = np.flatnonzero(ok)[np.argmax(np.abs(c[ok]))]
    D = int(lags[i])
    a = x_in[:max(0, min(len(x_in), len(x_out) - D))]
    b = x_out[D:D + len(a)]
    g = np.vdot(a, b) / max(np.vdot(a, a).real, 1e-12)
    return D, g


def _gross(p, q, N):
    return [i for i, (u, v) in enumerate(zip(p, q)) if min((u - v) % N, (v - u) % N) > 1]


def compare(x_in, x_out, sf, bw, x_ref=None):
    """Demodulate input and lag-aligned output on the input's symbol grid.

    x_ref: the clean window x_in was made from (before added noise). If given,
    the grid comes from it and both input and output are scored against its
    symbols, so chip-added errors are separated from errors already in x_in.
    """
    res = dict(ok=False)
    D, g = align(x_in, x_out)
    res.update(lag=D, gain_db=round(20 * np.log10(abs(g) + 1e-12), 2))
    a = x_in[:max(0, min(len(x_in), len(x_out) - D))]
    b = x_out[D:D + len(a)]
    yi, os_ = to_chip_rate(x_in, bw)
    yo, _ = to_chip_rate(x_out[D:], bw)
    yr = to_chip_rate(x_ref, bw)[0] if x_ref is not None else None
    s = sync(yr if yr is not None else yi, sf)
    if s is None:
        res["error"] = "no sync on input"
        return res
    b_pre, st, n = s
    if st + n * (1 << sf) > len(yo):
        n = max(0, (len(yo) - st) // (1 << sf))
        res["truncated"] = True
    si, ri = symbols(yi, sf, st, n, b_pre)
    so, ro = symbols(yo, sf, st, n, b_pre)
    # transparency: residual of the burst after the complex-gain fit
    burst = slice(st * os_, (st + n * (1 << sf)) * os_)
    err = b[burst] - g * a[burst]
    sig = g * a[burst]
    gross = _gross(si, so, 1 << sf)
    if yr is not None:
        sr, _ = symbols(yr, sf, st, n, b_pre)
        res.update(sym_ref=sr, gross_in_vs_ref=len(_gross(sr, si, 1 << sf)),
                   gross_out_vs_ref=len(_gross(sr, so, 1 << sf)))
    res.update(ok=True, n_sym=n, mismatches=int(sum(p != q for p, q in zip(si, so))),
               gross=len(gross), first_gross=gross[0] if gross else None,
               first_mismatch=next((i for i, (p, q) in enumerate(zip(si, so)) if p != q), None),
               sharp_in=round(float(np.median(ri)), 1), sharp_out=round(float(np.median(ro)), 1),
               residual_snr_db=round(10 * np.log10(np.mean(np.abs(sig) ** 2) /
                                                   max(np.mean(np.abs(err) ** 2), 1e-12)), 1),
               sym_in=si, sym_out=so)
    return res
