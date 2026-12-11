"""Paired, quantized SC acquisition study for the single Risk #84 capture gap.

Run from the repo root: python3 -m sim.sims.risk84_degradation --output DIR
SNR is signal/noise power at the selected SC antenna's 500 kS/s input (full-band;
in-channel LoRa SNR = +3 dB at BW250, +6 dB at BW125).
This measures acquisition before an eight-symbol preamble ends, not decoder PER.
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

import numpy as np

from sim.models.sc_rtl import SC_THR_RESET, SC_HITS_REQ_RESET, sc_rtl_detect


def chirp(sf, shift):
    """Centered LoRa upchirp spanning BW=fs/2**shift, not the full sample rate."""
    chips = 1 << sf
    u = np.arange(chips << shift) / (1 << shift)
    return np.exp(1j * np.pi * (u * u / chips - u))


def decisions(ci, cq, ec, ed, sf, shift, threshold=SC_THR_RESET):
    sh = sf + shift + 2
    ci, cq, ec, ed = [np.clip(v >> sh, -4096, 4095) for v in (ci, cq, ec, ed)]
    energy = ec * ed
    es = (energy >> 13) & 0x1FFF
    return (energy > 0) & (es != 0) & (((ci * ci + cq * cq) >> 1) >= threshold * es)


def stats(ci, cq, di, dq):
    def dot(a, b):
        return np.einsum("...m,...m->...", a, b, dtype=np.int64)
    return (dot(ci, di) + dot(cq, dq), dot(cq, di) - dot(ci, dq),
            dot(ci, ci) + dot(cq, cq), dot(di, di) + dot(dq, dq))


def first_lock(hits, required=SC_HITS_REQ_RESET + 1):
    count = np.zeros(len(hits), dtype=int)
    lock = np.full(len(hits), -1, dtype=int)
    for w in range(hits.shape[1]):
        count = np.where(hits[:, w], count + 1, 0)
        lock[(lock < 0) & (count >= required)] = w
    return lock


def paired_hits(xi, xq, sf, shift, windows):
    """Time n=0 is the dropped write. Both paths resume del_valid at n=1.

    For n=1..M the faulty read is x[n-M-1], otherwise x[n-M]. The clean
    write-drain reference always reads x[n-M]. sc_clr resets sym_cnt, so
    window 0 covers n=1..M and every later window is identical in both paths.
    Input arrays start at absolute sample -M-1 and have shape (batch, time).
    """
    m = 1 << (sf + shift)
    b = len(xi)
    size = windows * m
    cur_i = xi[:, m + 2:m + 2 + size].reshape(b, windows, m)
    cur_q = xq[:, m + 2:m + 2 + size].reshape(b, windows, m)
    del_i = xi[:, 2:2 + size].reshape(b, windows, m)
    del_q = xq[:, 2:2 + size].reshape(b, windows, m)
    clean = decisions(*stats(cur_i, cur_q, del_i, del_q), sf, shift)
    faulty = clean.copy()
    faulty[:, 0] = decisions(*stats(cur_i[:, 0], cur_q[:, 0],
                                    xi[:, 1:m + 1], xq[:, 1:m + 1]), sf, shift)
    return clean, faulty


def waveforms(rng, sf, shift, onset, snr, batch, prior_db=None):
    m = 1 << (sf + shift)
    start = round(onset * m)
    end = start + 8 * m
    windows = (end - 1) // m
    n = np.arange(-m - 1, windows * m + 1)
    up = chirp(sf, shift)
    signal = np.where((n >= start) & (n < end), up[(n - start) % m], 0)
    # Optional preceding same-SF payload: independent random cyclic chirp
    # shifts per trial and symbol; stops at packet end. Relative power is
    # referred to the target. No CFO/multipath or frontend filter is modeled.
    if prior_db is not None:
        symbols = (n // m - n.min() // m).astype(int)
        bins = rng.integers(0, 1 << sf, (batch, symbols.max() + 1))
        old = up[(n[None, :] + bins[:, symbols] * (1 << shift)) % m]
        signal = signal[None, :] + (n < 0)[None, :] * old * 10 ** (prior_db / 20)
    noise_power = 10 ** (-snr / 10)
    scale = 40 / np.sqrt(1 + noise_power + (0 if prior_db is None else 10 ** (prior_db / 10)))
    noise_sd = np.sqrt(noise_power / 2)
    xi = np.clip(np.rint((signal.real + noise_sd * rng.standard_normal((batch, len(n)))) * scale), -128, 127).astype(np.int16)
    xq = np.clip(np.rint((signal.imag + noise_sd * rng.standard_normal((batch, len(n)))) * scale), -128, 127).astype(np.int16)
    return xi, xq, windows


def cell(sf, shift, onset, snr, trials, seed, prior_db=None):
    rng = np.random.default_rng(seed)
    clean_all, fault_all, first_clean, first_fault = [], [], [], []
    for base in range(0, trials, 16):
        xi, xq, windows = waveforms(rng, sf, shift, onset, snr, min(16, trials-base), prior_db)
        clean, faulty = paired_hits(xi, xq, sf, shift, windows)
        clean_all.extend(first_lock(clean))
        fault_all.extend(first_lock(faulty))
        first_clean.extend(clean[:, 0])
        first_fault.extend(faulty[:, 0])
    c, f = np.asarray(clean_all), np.asarray(fault_all)
    both = (c >= 0) & (f >= 0)
    delta = f[both] - c[both]
    return dict(sf=sf, bw_khz=500 // (1 << shift), onset_symbols=onset,
                snr_db=snr, prior_db=prior_db, trials=trials,
                clean_detect=int(np.sum(c >= 0)), fault_detect=int(np.sum(f >= 0)),
                clean_only=int(np.sum((c >= 0) & (f < 0))),
                fault_only=int(np.sum((f >= 0) & (c < 0))),
                delayed=int(np.sum(delta > 0)), advanced=int(np.sum(delta < 0)),
                max_delay_symbols=int(max(delta, default=0)),
                first_hit_clean=int(np.sum(first_clean)), first_hit_fault=int(np.sum(first_fault)))


def self_check():
    rng = np.random.default_rng(84)
    # Independent cross-check of vectorized decision arithmetic against the
    # existing RTL-correlated integer model, with its normal zero history.
    for sf, shift in [(7, 1), (7, 2), (12, 2)]:
        m = 1 << (sf + shift)
        for snr in [-4, 0, 10]:
            x = np.tile(chirp(sf, shift), 6)
            x += np.sqrt(10 ** (-snr / 10) / 2) * (rng.normal(size=len(x)) + 1j*rng.normal(size=len(x)))
            x = np.clip(np.rint(x.real * 20), -128, 127) + 1j*np.clip(np.rint(x.imag * 20), -128, 127)
            xi = np.concatenate([np.zeros(m+2, np.int16), x.real.astype(np.int16)])[None, :]
            xq = np.concatenate([np.zeros(m+2, np.int16), x.imag.astype(np.int16)])[None, :]
            hits, _ = paired_hits(xi, xq, sf, shift, 6)
            w = first_lock(hits)[0]
            expected = (False, None) if w < 0 else (True, (int(w)+1-3)*m+1)
            assert sc_rtl_detect(x, sf, shift) == expected
        assert np.allclose(chirp(sf, shift)[::1 << shift], chirp(sf, 0))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--trials", type=int, default=256)
    p.add_argument("--sfs", type=int, nargs="+", default=[7, 9, 12])
    p.add_argument("--snrs", type=float, nargs="+", default=[-6, -4, -3, -2, -1, 0, 2, 6])
    p.add_argument("--onsets", type=float, nargs="+", default=[-4.75, -2, -1, 0, .25, 1])
    p.add_argument("--prior-db", type=float)
    args = p.parse_args()
    self_check()
    args.output.mkdir(parents=True, exist_ok=True)
    rows = []
    for sf in args.sfs:
        for shift in [1, 2]:
            for onset in args.onsets:
                for snr in args.snrs:
                    seed = 840000 + len(rows)
                    rows.append(cell(sf, shift, onset, snr, args.trials, seed, args.prior_db))
                print(f"sf={sf} bw={500//(1<<shift)} onset={onset}: {len(rows)} cells complete", flush=True)
                (args.output / "results.json").write_text(json.dumps(rows, indent=2)+"\n")
    with (args.output / "results.csv").open("w") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    metadata = vars(args).copy()
    metadata["output"] = str(args.output)
    metadata.update(seed_rule="840000 + row index", threshold=SC_THR_RESET,
                    hits_required=SC_HITS_REQ_RESET+1, model="int8, AWGN, AGC 40 counts rms, 8-symbol centered oversampled chirp")
    (args.output / "metadata.json").write_text(json.dumps(metadata, indent=2)+"\n")


if __name__ == "__main__":
    main()
