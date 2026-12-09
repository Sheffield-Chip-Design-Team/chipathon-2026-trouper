#!/usr/bin/env python3
"""Summarise blind_combine JSONs: per-branch SNR at which each scheme reaches
the target success rate (AWGN 50 %, fading 90 % and 99 %), linear
interpolation, plus the share of blind-frame packets split by a frame
boundary and their success rate.

  python3 -m sim.sims.blind_combine_summary <dir> [prefix ...]
Files: <prefix>_sf<N>.json (default prefixes awgn, fade).
"""
import glob, json, os, sys

ORDER = ["ant0", "sel4", "chip", "chip4"]


def cross(rows, k, target):
    pts = sorted((r["snr_db"], r.get(k, 0)) for r in rows)
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if y0 < target <= y1:
            return x0 + (target - y0) * (x1 - x0) / (y1 - y0)
    return None


def schemes(rows):
    ks = [k for k in rows[0] if isinstance(rows[0][k], float) and "#" not in k
          and k not in ("off_db", "snr_db", "doppler")]
    rest = sorted(k for k in ks if k not in ORDER and k != "mrc")
    return [k for k in ORDER if k in ks] + rest + (["mrc"] if "mrc" in ks else [])


def table(files, target):
    for f in files:
        rows = json.load(open(f))
        sc = schemes(rows)
        ref = cross(rows, "ant0", target)
        print(f"  {os.path.basename(f)}  ({int(target * 100)} %, dB; gain vs ant0)")
        for s in sc:
            v = cross(rows, s, target)
            g = "" if v is None or ref is None else f" ({ref - v:+.1f})"
            print(f"    {s:14s} {'—' if v is None else f'{v:6.1f}'}{g}")
        spl = [k for k in rows[0] if k.endswith("#split")]
        for k in spl:
            base = k[:-6]
            n = sum(r[k] * r["trials"] for r in rows)
            okk = sum(r[base + "#okspl"] * r["trials"] for r in rows)
            tot = sum(r[base] * r["trials"] for r in rows)
            T = sum(r["trials"] for r in rows)
            if n:
                print(f"    {base}: split {n / T:.0%} of packets; success split "
                      f"{okk / n:.2f} vs unsplit {(tot - okk) / max(1, T - n):.2f} (all SNRs)")


def main(d, prefixes):
    for p in prefixes:
        files = sorted(glob.glob(os.path.join(d, f"{p}_sf*.json")),
                       key=lambda q: int(q.rsplit("sf", 1)[-1].split(".")[0]))
        if not files:
            continue
        targets = (0.5,) if p.startswith("awgn") else (0.9, 0.99)
        for t in targets:
            print(f"\n== {p} @ {int(t * 100)} %")
            table(files, t)


if __name__ == "__main__":
    d = sys.argv[1] if len(sys.argv) > 1 else "fpga-emul/rf_results/blind"
    main(d, sys.argv[2:] or ["awgn", "fade"])
