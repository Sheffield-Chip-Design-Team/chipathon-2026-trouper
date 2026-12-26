"""Cut 2048-clock windows out of the recordings for tb_win.v.

    windows.py <flops.txt> <outdir> [-k K] [--also scenario:block ...] <scenario>=<prefix> ...

Picks the fewest blocks so that every flip-flop that ever changes, changes in K different blocks (or in all there
are), with at least one block from every scenario. Writes <outdir>/<scenario>.<block>.win and all.lst.
"""
import argparse
from pathlib import Path

import numpy as np

CLOCKS = 2048


def memory(vec, cold, trim):
    """Decode the recorded memory pins of a window: {nibble address: value} for all it reads before writing it."""
    first, written, n, ce, qpi = {}, set(), None if not cold else 0, 1, not cold
    lo, out = vec[:, 0], vec[:, 2]
    for i in range(len(vec) - 1):
        now = int(out[i])
        if now >> 10 & 1:                                   # CE# high
            if ce == 0 and not qpi and n == 8 and cmd & 0xFF == 0x35:
                qpi = True
            ce, n = 1, 0
            continue
        ce = 0
        if n is None or int(out[i + 1]) >> 19 == now >> 19:   # inside the first transfer, or no SCK edge
            continue
        bus = (now >> 4) & now & 15
        if n == 0:
            cmd = addr = 0
        if not qpi:
            cmd = cmd << 1 | bus & 1
        elif n < 2:
            cmd = cmd << 4 | bus
        elif n < 8:
            addr = addr << 4 | bus
        elif cmd == 0x02:
            written.add((addr << 1) + n - 8)
        if qpi and cmd == 0xEB and n >= 13:
            a = ((addr & 0x7FFFFF) << 1) + n - 13
            j = i + 1 + trim
            if a not in written and a not in first and j < len(vec) and not out[i + 1] >> 10 & 1:   # CE# still low
                first[a] = int(lo[j]) >> 8 & 15
        n += 1
    return first


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("flops")
    ap.add_argument("out")
    ap.add_argument("-k", type=int, default=3)
    ap.add_argument("--also", nargs="*", default=[])
    ap.add_argument("--long", nargs="*", default=[], help="scenario:first block:blocks, one unbroken run each")
    ap.add_argument("--trim", nargs="*", default=[], help="scenario:PSRAM_RD_TRIM where it is not 0")
    ap.add_argument("rec", nargs="+")
    a = ap.parse_args()
    nflop = len(Path(a.flops).read_text().split("\n")) - 1
    words = (nflop + 31) // 32
    recs, tog, ids = {}, [], []
    for item in a.rec:
        name, prefix = item.split("=")
        st = np.fromfile(prefix + ".st", "<u4").reshape(-1, words)
        vec = np.memmap(prefix + ".vec", "<u4", "r")
        vec = vec[: len(vec) // 3 * 3].reshape(-1, 3)
        recs[name] = st, vec
        t = np.fromfile(prefix + ".tog", "<u4").reshape(-1, words)
        bits = np.unpackbits(t.view(np.uint8), axis=1, bitorder="little")[:, :nflop].astype(bool)
        tog.append(bits)
        ids += [(name, b) for b in range(len(t))]
    tog = np.concatenate(tog)
    total = tog.sum(0)
    need = np.minimum(total, a.k)
    live = int((need > 0).sum())
    picked, have = [], np.zeros(nflop, int)

    def take(i):
        picked.append(i)
        have[:] += tog[i]

    index = {x: i for i, x in enumerate(ids)}
    for x in a.also:
        n, b = x.split(":")
        take(index[n, int(b)])
    for name in recs:                                       # the busiest block of each scenario not there yet
        mine = [i for i, (n, _) in enumerate(ids) if n == name]
        if mine and not any(i in picked for i in mine):
            gain = tog[mine][:, have < need].sum(1)
            take(mine[int(gain.argmax())])
    while (have < need).any():
        gain = tog[:, have < need].sum(1)
        gain[picked] = 0
        take(int(gain.argmax()))
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    chosen = [(*ids[i], 1) for i in picked]
    chosen += [(n, 0, 1) for n, (st, _) in recs.items() if len(st) < 2]                          # shorter than a block
    chosen += [(n, int(b), int(k)) for n, b, k in (x.split(":") for x in a.long)]
    trims = dict(x.split(":") for x in a.trim)

    def hexbits(row):
        return "".join(f"{w:08x}" for w in row[::-1])[-((nflop + 3) // 4):]

    names = []
    for name, b, blocks in chosen:
        st, vec = recs[name]
        n = min(CLOCKS * blocks, len(vec) - 1 - b * CLOCKS)
        states = [hexbits(st[b + k]) for k in range(1, blocks + 1) if b + k < len(st) and k * CLOCKS <= n]
        snaps = min(len(states), (n - 1) // CLOCKS)           # the last one belongs to the last clock of the window
        path = out / f"{name}.{b}{f'x{blocks}' if blocks > 1 else ''}.win"
        trim = int(trims.get(name, 0))
        pre = memory(vec[b * CLOCKS: b * CLOCKS + n + 1], b == 0, trim)
        with open(path, "w") as f:
            f.write(f"{n} {hexbits(st[b])}\n{trim} {int(b == 0)} {len(pre)} {snaps} {len(states) - snaps}\n")
            f.writelines(f"{x:x} {y:x}\n" for x, y in pre.items())
            for i, (x, y, z) in enumerate(vec[b * CLOCKS: b * CLOCKS + n + 1]):
                f.write(f"{x:x} {y:x} {z:x}\n")
                if i and i % CLOCKS == 0:
                    f.write("".join(s + "\n" for s in states[i // CLOCKS - 1: i // CLOCKS]))
        names.append(str(path))
    (out / "all.lst").write_text("\n".join(names) + "\n")
    print(f"{len(names)} windows; {live} of {nflop} flip-flops ever change, "
          f"{int(((have > 0) & (need > 0)).sum())} of them in the windows, {int((have >= a.k).sum())} in {a.k} or more")


if __name__ == "__main__":
    main()
