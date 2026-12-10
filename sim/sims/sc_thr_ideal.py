"""Ideal SC_THR per SF/BW, with and without SC_FILT, for a false-lock budget.

For each mode the noise-only input (AWGN, AGC to 40 counts rms, int8, the
same front end as sim/sims/sc_prefilter_study.py) is run through the integer
RTL decision path, and every window's largest passing threshold
t_w = floor(lhs / e_slice) is recorded, so p_hit(thr) = P(t_w >= thr) for every
SC_THR at once. A lock needs (hits_req+1) consecutive hits, so the false-lock
rate is ~ p_hit^(hits_req+1) * windows/s; the script checks that product law
against the counted run rate at a looser threshold.

The ideal SC_THR is the smallest value whose predicted false-lock rate meets
the budget (--fa-per-hour, and also 1/day). Sensitivity at that threshold
(50% / 90% lock, in-channel SNR, AWGN and Rayleigh) is then measured and
compared with the SX1302 demodulation limit.

Run from the repo root: python3 -m sim.sims.sc_thr_ideal
"""
from __future__ import annotations

import argparse
import json

import numpy as np

from sim.sims.sc_prefilter_study import (corr_params, first_lock, frames, prefilter,
                                         to_int8, window_stats)

FS = 500_000
SX1302_LIMIT = {7: -7.5, 8: -10.0, 9: -12.5, 10: -15.0, 11: -17.5, 12: -20.0}


def noise_tw(rng, sf, d, variant, n_win, chunk_samples=1 << 24):
    """Per-window max passing threshold on noise (0 = never hits), plus
    hit-run validation data."""
    m_raw = (1 << sf) * d
    per = max(chunk_samples // m_raw, 4)
    out = []
    while sum(len(o) for o in out) < n_win:
        L = (per + 1) * m_raw
        x = rng.normal(size=(1, L)) + 1j * rng.normal(size=(1, L))
        y = prefilter(to_int8(x), variant, d)
        m, sh = corr_params(sf, d, variant)
        lhs, es, e = window_stats(y, m, sh)
        lhs, es, e = lhs[0, 1:], es[0, 1:], e[0, 1:]          # drop window 0 (del = 0)
        tw = np.where((e > 0) & (es != 0), lhs // np.maximum(es, 1), 0)
        out.append(np.minimum(tw, 4096))
    return np.concatenate(out)[:n_win]


def run_rate(tw, thr, k):
    h = tw >= thr
    run, n = 0, 0
    for v in h:
        run = run + 1 if v else 0
        if run >= k:
            n += 1
            run = 0
    return n / len(tw)


def sens(rng, sf, d, variant, thr, hits_req, snrs, trials, rayleigh, batch):
    res = []
    for snr in snrs:
        ok_n = 0
        for b in range(0, trials, batch):
            x, guard = frames(rng, sf, d, snr, min(batch, trials - b), rayleigh)
            y = prefilter(to_int8(x), variant, d)
            m, sh = corr_params(sf, d, variant)
            lhs, es, e = window_stats(y, m, sh)
            h = (e > 0) & (es != 0) & (lhs >= thr * es)
            w = first_lock(h, hits_req)
            ds = 1 if variant == "rtl" else d
            ok_n += int(np.sum((w >= 0) & ((w + 1) * m * ds > guard)))
        res.append((snr, ok_n / trials))
        if ok_n == trials and len(res) > 2 and res[-2][1] == 1.0:
            break
    return res


def cross(pts, p):
    for (s0, p0), (s1, p1) in zip(pts, pts[1:]):
        if p0 < p <= p1:
            return round(s0 + (p - p0) / (p1 - p0) * (s1 - s0), 2)
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sfs", default="7,8,9,10,11,12")
    ap.add_argument("--bws", default="250,125")
    ap.add_argument("--variants", default="rtl,box")
    ap.add_argument("--hits-req", type=int, default=2)
    ap.add_argument("--fa-per-hour", type=float, default=1.0)
    ap.add_argument("--noise-windows", type=int, default=60000)
    ap.add_argument("--trials", type=int, default=300)
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--json", default=None)
    a = ap.parse_args()
    k = a.hits_req + 1
    rows = []
    for sf in (int(v) for v in a.sfs.split(",")):
        for bw in (int(v) for v in a.bws.split(",")):
            d = 500 // bw
            m_raw = (1 << sf) * d
            wps = FS / m_raw
            for v in a.variants.split(","):
                rng = np.random.default_rng([a.seed, sf, bw, hash(v) & 0xFFFF])
                nwin = max(a.noise_windows >> max(sf - 9, 0), 8000)
                tw = noise_tw(rng, sf, d, v, nwin)
                thr_axis = np.arange(1, 4096)
                p = np.array([(tw >= t).mean() for t in thr_axis])
                fa_h = p ** k * wps * 3600
                def pick(budget_h):
                    ok = np.flatnonzero(fa_h <= budget_h)
                    return int(thr_axis[ok[0]]) if len(ok) else None
                t_hour, t_day = pick(a.fa_per_hour), pick(a.fa_per_hour / 24)
                # product-law check where runs are countable (p ~ 0.1-0.2)
                tchk = int(thr_axis[np.argmin(np.abs(p - 0.15))])
                emp, pred = run_rate(tw, tchk, k), p[tchk - 1] ** k
                row = dict(sf=sf, bw=bw, variant=v, windows=len(tw), windows_per_s=round(wps, 2),
                           thr_1h=t_hour, thr_1d=t_day,
                           p_hit_1h=float(p[t_hour - 1]) if t_hour else None,
                           runlaw_thr=tchk, runlaw_emp=emp, runlaw_pred=float(pred))
                # p_hit resolution: is the picked threshold inside the measured range?
                row["p_floor"] = 1.0 / len(tw)
                print(f"SF{sf}/BW{bw} {v:3s}: thr(1/h) {t_hour} thr(1/day) {t_day}  "
                      f"[p_hit {row['p_hit_1h']}, floor {row['p_floor']:.1e}]  "
                      f"run law @thr {tchk}: counted {emp:.2e} vs p^{k} {pred:.2e}", flush=True)
                if t_hour:
                    lim = SX1302_LIMIT[sf]
                    snrs = list(np.arange(lim - 6, lim + 16, 1.0))
                    batch = max(1, (1 << 22) // (13 * m_raw))
                    trials = a.trials if sf <= 10 else max(a.trials // 3, 60)
                    for ch in ("awgn", "rayleigh"):
                        pts = sens(rng, sf, d, v, t_hour, a.hits_req, snrs, trials, ch == "rayleigh", batch)
                        row[f"{ch}_50"], row[f"{ch}_90"] = cross(pts, 0.5), cross(pts, 0.9)
                    row["sx1302_limit"] = lim
                    print(f"    lock @thr {t_hour}: AWGN 50% {row['awgn_50']} / 90% {row['awgn_90']} dB, "
                          f"Rayleigh 50% {row['rayleigh_50']} / 90% {row['rayleigh_90']} dB "
                          f"(SX1302 limit {lim} dB)", flush=True)
                rows.append(row)
    if a.json:
        json.dump(rows, open(a.json, "w"), indent=1)


if __name__ == "__main__":
    main()
