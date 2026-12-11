#!/usr/bin/env python3
"""Host emulation of the blind block loop on blind_snr_sweep streams, to
separate algorithm loss from implementation loss (no board needed).

Same stimulus generator as blind_snr_sweep.py. Blocks of W symbols on a
(W+1)-symbol grid, box filter over D = 2^sample_shift, sliding sum of the
last K blocks' Z, eigenvector by one of several methods, W applied to the
input from one switch point to the next (as the chip does), demod at the
known symbol positions. Methods:
  eigh       exact principal eigenvector (what the model assumes)
  pow<n>     n power iterations from e0 (firmware: n = 8)
  pows<n>    same after subtracting min(diag Z) * I (eigenvectors unchanged,
             convergence much faster when the noise floor dominates)
  w<method>[@est]  noise-whitened, noise-floor estimator est:
             min    min of each block's own Z_kk over the last --nf-blocks (default)
             ema    packet-mode policy (NoiseFloorEstimator): EMA alpha=2^-4 over
                    blocks whose Z_kk are all < --ema-gate x the current estimate
             genie  true per-antenna noise ratios
  fw@est     bit-accurate firmware path eigvec_fw.compute_eigvec_snrw_fw (Q1.15,
             8 iters) with sigma2 from est
  (old)      noise-whitened: per-antenna noise floor d_k = min over the last
             --nf-blocks blocks of that block's own Z_kk; eigenvector of
             D^-1/2 S D^-1/2, then w = conj(D^-1/2 u) (MRC for unequal noise)
Window strategies (--windows, all with the exact eigenvector unless a
method is given as win:method):
  causal     last K blocks (what the chip + firmware do today, delay 2 periods)
  centered   K blocks centred on the output block (needs ~K/2 more delay)
  gated      blocks within +-K of the output block whose own Z shows a
             signal (top eigenvalue > --gate x mean of the others), else causal
"""
import argparse, sys
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))       # repo root (sim.models)

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blind_snr_sweep import make_stream, demod, LEAD, FS  # noqa: E402


def weights(S, method, d=None):
    if method.startswith("w"):
        r = 1 / np.sqrt(d)
        u = np.conj(weights(S * np.outer(r, r), method[1:]))      # unwhitened eigvec u
        return np.conj(r * u)
    if method == "eigh":
        _, V = np.linalg.eigh(S)
        return np.conj(V[:, -1])
    n = int(method.lstrip("pows"))
    A = S - (np.min(np.real(np.diag(S))) * np.eye(4) if method.startswith("pows") else 0)
    v = np.array([1, 0, 0, 0], complex)
    for _ in range(n):
        v = A @ v
        v /= np.max(np.abs(v)) + 1e-30
    return np.conj(v)


def block_score(Zm):
    ev = np.linalg.eigvalsh(Zm)
    return ev[-1] / max(np.mean(ev[:-1]), 1e-12)


def nf_track(Z, nb, a, est, nscale):
    """Per-block noise-floor estimate d[m] (4,), causal, from blocks before m."""
    zd = np.real(np.einsum("mkk->mk", Z))
    d = np.zeros((nb, 4))
    if est == "genie":
        d[:] = nscale
    elif est == "min":
        for m in range(nb):
            d[m] = zd[[(m - i) % nb for i in range(a.nf_blocks)]].min(0)
    else:                                            # ema with gate, two passes to warm up
        e = zd[0].copy()
        for rep_ in range(2):
            for m in range(nb):
                d[m] = e
                if np.all(zd[m] < a.ema_gate * e):
                    e = e + (zd[m] - e) / 16.0
    return d


def run(st, a, method, phase, win="causal"):
    x = st["iq4"][..., 0].astype(float) + 1j * st["iq4"][..., 1]       # (T, 4)
    M, T = st["M"], st["T"]
    P = (a.win + 1) * M
    D = 2 if a.bw == 250 else 4
    nb = T // P
    # block m accumulates [e_m - W*M, e_m), e_m = phase + m*P (cyclic)
    Z = np.zeros((nb, 4, 4), complex)
    for m in range(nb):
        idx = (phase + m * P - a.win * M + np.arange(a.win * M)) % T
        xb = x[idx]
        if D > 1:
            xb = xb.reshape(-1, D, 4).mean(1)
        Z[m] = xb.T @ np.conj(xb)
    y = np.zeros(T, complex)
    est = method.split("@")[1] if "@" in method else "min"
    base = method.split("@")[0]
    dtrk = nf_track(Z, nb, a, est, st["nscale"]) if (base.startswith("w") or base == "fw") else None
    nacc_blk = a.win * M // D
    score = np.array([block_score(Z[m]) for m in range(nb)]) if win == "gated" else None
    for m in range(nb):
        if win == "centered":
            S = sum(Z[(m + i) % nb] for i in range(-(a.k // 2) + 1, a.k // 2 + 1))
        elif win == "gated":
            idx = [(m + i) % nb for i in range(-a.k, a.k + 1) if score[(m + i) % nb] > a.gate]
            S = sum(Z[i] for i in idx) if idx else sum(Z[(m - i) % nb] for i in range(a.k))
        else:
            S = sum(Z[(m - i) % nb] for i in range(a.k))
        if base == "fw":
            from sim.models.eigvec_fw import compute_eigvec_snrw_fw
            sig = dtrk[m] / nacc_blk if est != "genie" else dtrk[m] * np.mean(dtrk[m])  # per sample
            if est == "genie":
                sig = st["nscale"] * np.real(np.trace(Z[(m - 1) % nb])) / 4 / nacc_blk / np.mean(st["nscale"])
            Si = np.round(S.real) + 1j * np.round(S.imag)
            w = compute_eigvec_snrw_fw(Si, a.k * nacc_blk, sig, strict=False)
        else:
            w = weights(S, base, None if dtrk is None else dtrk[m])
        seg = (phase + m * P - P + a.delta + np.arange(P)) % T           # switch to switch
        y[seg] = x[seg] @ w
    out = []
    for key, sig in (("info", "s"), ("info2", "s2")):
        if not st.get(key) or (key == "info2" and st[key][0]["sf"] != a.sf):
            out.append(None); continue
        n = e = 0
        for inf in st[key]:
            idx = (inf["pay_start"] - LEAD + np.arange(LEAD + a.pay * M + 512)) % T
            f = demod(y[idx], st[sig][idx], 0, a.pay, M, st["N"], a.bw)
            n += len(f); e += sum(f)
        out.append(e / max(1, n))
    return out if a.int_db is not None else out[0]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--sf", type=int, default=7)
    ap.add_argument("--bw", type=int, choices=(125, 250), default=250)
    ap.add_argument("--snrs", default="-16,-14,-12,-10,-8,-6,-4")
    ap.add_argument("--channel", choices=("awgn", "rayleigh"), default="rayleigh")
    ap.add_argument("--packets", type=int, default=40)
    ap.add_argument("--pre", type=int, default=8)
    ap.add_argument("--pay", type=int, default=16)
    ap.add_argument("--spacing", type=int, default=80)
    ap.add_argument("--win", type=int, default=8)
    ap.add_argument("--k", type=int, default=8)
    ap.add_argument("--delta", type=int, default=20, help="switch offset after the block IRQ (samples)")
    ap.add_argument("--methods", default="eigh,pow8,pows8,pow32")
    ap.add_argument("--windows", default="causal", help="causal,centered,gated (each with eigh)")
    ap.add_argument("--gate", type=float, default=1.3)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--noise-db", default="0,0,0,0", help="per-antenna noise offsets dB (SNR = 0 dB antenna)")
    ap.add_argument("--nf-blocks", type=int, default=64, help="noise-floor min window (blocks)")
    ap.add_argument("--int-db", type=float, default=None, help="overlapping interferer power rel. wanted (dB)")
    ap.add_argument("--int-sf", type=int, default=None, help="interferer SF (default = --sf)")
    ap.add_argument("--fd", type=float, default=0.0, help="Doppler Hz (time-varying channel within packets)")
    ap.add_argument("--ema-gate", type=float, default=1.25, help="ema estimator: update only if all Z_kk < gate x est")
    a = ap.parse_args()
    M = (1 << a.sf) * (FS // (a.bw * 1000))
    meths = [("causal", m) for m in a.methods.split(",") if m] + \
            [(w, "eigh") for w in a.windows.split(",") if w and w != "causal"]
    print(f"{'SNR':>5} " + ("       " if a.int_db is not None else "")
          + " ".join(f"{(m if w == 'causal' else w):>8}" for w, m in meths) + "   ant0  genieMRC"
          + ("  genieMMSE" if a.int_db is not None else ""))
    for i, snr in enumerate(float(v) for v in a.snrs.split(",")):
        rng = np.random.default_rng(a.seed * 1000 + i)        # same streams as the board sweep
        st = make_stream(a.sf, a.bw, a.packets, snr, a.channel, a.pre, a.pay, a.spacing, 16.0, rng,
                         P=(a.win + 1) * M, noise_db=[float(v) for v in a.noise_db.split(",")],
                         int_db=a.int_db, int_sf=a.int_sf, fd=a.fd)
        phase = int(rng.integers(0, (a.win + 1) * M))
        from blind_snr_sweep import host_refs
        hr = host_refs(st, a.pay, a.bw)
        r = [run(st, a, m, phase, w) for w, m in meths]
        if a.int_db is None:
            print(f"{snr:+5.0f} " + " ".join(f"{v:8.3f}" for v in r)
                  + f"  {hr['ant0'][1] / hr['ant0'][0]:.3f}  {hr['mrc'][1] / hr['mrc'][0]:.3f}", flush=True)
        else:
            f = lambda d, k: d[k][1] / max(1, d[k][0])
            line = f"{snr:+5.0f} wanted " + " ".join(f"{v[0]:8.3f}" for v in r) + \
                f"  {f(hr, 'ant0'):.3f}  {f(hr, 'mrc'):.3f}  {f(hr, 'mmse'):.3f}"
            if r[0][1] is not None:
                hi = host_refs(st, a.pay, a.bw, "interferer")
                line += f"\n{'':5} interf " + " ".join(f"{v[1]:8.3f}" for v in r) + \
                    f"  {f(hi, 'ant0'):.3f}  {f(hi, 'mrc'):.3f}  {f(hi, 'mmse'):.3f}"
            print(line, flush=True)


if __name__ == "__main__":
    main()
