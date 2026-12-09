#!/usr/bin/env python3
"""Check tb_tacc_blind logs: per-block Z / Zdiag / n_acc against a reference
built from the logged input samples (block grid of (W+1) symbols, W accumulated,
optional accumulate-and-dump over D = 2^sample_shift with round-half-up).
Usage: check_tacc_blind.py <log> [<log> ...]   exit 1 on any mismatch."""
import sys

PAIRS = [(0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3)]


def check(path):
    S, Z, c0, pkt = {}, [], None, None
    for ln in open(path):
        f = ln.split()
        if not f:
            continue
        if f[0] == "CFG":
            sf, ss, filt, win = map(int, f[1:])
        elif f[0] == "BLK":
            c0 = int(f[1])
        elif f[0] == "S":
            v = list(map(int, f[2:]))
            S[int(f[1])] = [(v[2 * k], v[2 * k + 1]) for k in range(4)]
        elif f[0] == "Z":
            Z.append(list(map(int, f[1:])))
        elif f[0] == "PKT":
            pkt = int(f[1])
    M = 1 << (sf + ss)
    D = (1 << ss) if filt else 1
    rnd = D // 2 if filt else 0
    P, L = (win + 1) * M, win * M
    bad = 0
    for b, z in enumerate(Z):
        start = c0 + b * P
        idx = list(range(start, start + L))
        groups = [idx[i:i + D] for i in range(0, L, D)]
        xs = []
        for g in groups:
            xs.append([((sum(S[k][a][0] for k in g) + rnd) >> (ss if filt else 0),
                        (sum(S[k][a][1] for k in g) + rnd) >> (ss if filt else 0))
                       for a in range(4)])
        zi = [sum(x[a][0] * x[b_][0] + x[a][1] * x[b_][1] for x in xs) for a, b_ in PAIRS]
        zq = [sum(x[a][1] * x[b_][0] - x[a][0] * x[b_][1] for x in xs) for a, b_ in PAIRS]
        zd = [sum(x[a][0] ** 2 + x[a][1] ** 2 for x in xs) for a in range(4)]
        exp = [len(xs)] + [v for p in zip(zi, zq) for v in p] + zd
        got = z[1:]
        ok = got == exp
        bad += not ok
        print(f"{path}: block {b} start {start} n_acc {got[0]} (exp {exp[0]}) "
              f"{'OK' if ok else 'MISMATCH'}")
        if not ok:
            print("   got", got)
            print("   exp", exp)
    if pkt:
        print(f"{path}: training_done_pkt fired in blind mode"); bad += 1
    if len(Z) < 2:
        print(f"{path}: fewer than 2 blocks"); bad += 1
    return bad


if __name__ == "__main__":
    nbad = sum(check(p) for p in sys.argv[1:])
    print("PASS" if nbad == 0 else f"FAIL ({nbad})")
    sys.exit(1 if nbad else 0)
