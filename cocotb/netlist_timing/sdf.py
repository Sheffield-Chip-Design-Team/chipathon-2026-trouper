"""Prepare an OpenSTA delay file for tb_win.v: sdf.py <in> <out> max|min

An XOR has two IOPATH lines for one input (output rising with it, or falling), and so do the select inputs of a
multiplexer, with conditional paths in between. A simulator without edge paths keeps the last. Within a cell, all lines
for the same input, output and condition become one with the slowest value of each (max, for setup) or the fastest (min,
for hold), in all three columns.
"""
import re
import sys

PATH = re.compile(r"^(\s*\(IOPATH \S+ \S+) (\([^()]*\)(?: \([^()]*\))*)(\)+)$")


def triples(text):
    return [[float(x) for x in t.split(":")] if t else None for t in re.findall(r"\(([\d.:]*)\)", text)]


def main(src, dst, mode):
    pick, merged = {"max": max, "min": min}[mode], 0
    out = open(dst, "w")
    cell, paths = [], {}                                    # lines of this cell; key -> [head, values, tail]

    def flush():
        for x in cell:
            if isinstance(x, str):
                out.write(x)
            else:
                vals = " ".join("()" if v is None else "({0:.3f}:{0:.3f}:{0:.3f})".format(pick(v)) for v in x[2])
                out.write(f"{x[0]}{x[1]} {vals}{x[3]}\n")
        cell.clear()
        paths.clear()

    cond = ""
    for line in open(src):
        line = line.replace("\\.", "_")                     # CVC takes no dot inside a name; run.sh renames the netlist alike
        if line.startswith(" (CELL"):
            flush()
        m = PATH.match(line.rstrip("\n"))
        if not m:
            if cond:
                cell.append(cond)
            cond = line if line.lstrip().startswith("(COND") else ""
            if not cond:
                cell.append(line)
            continue
        key, new = (cond, m[1], m[3]), triples(m[2])
        old = paths.get(key)
        if old:
            if len(old[2]) != len(new):                     # one value stands for both directions
                assert 1 in (len(old[2]), len(new)), line
                old[2][:], new = [old[2] * 2, old[2]][len(old[2]) == 2], [new * 2, new][len(new) == 2]
            old[2][:] = [a if b is None else b if a is None else a + b for a, b in zip(old[2], new)]
            merged += 1
        else:
            paths[key] = [cond, m[1], new, m[3]]
            cell.append(paths[key])
        cond = ""
    flush()
    out.close()
    print(f"{dst}: {merged} repeated paths merged ({mode})")


if __name__ == "__main__":
    main(*sys.argv[1:])
