"""List the flip-flops of the routed netlist and write the two include files that read and load their state.

    flops.py <netlist> <outdir>

flops.txt     instance names, one per line; line k is bit k of the state vector
flop_q.vh     concatenation of every Q pin            (recorder, Verilator)
flop_load.vh  one assignment per flip-flop from s[k]  (timed bench; needs the *_func model with a plain register q)
flop_read.vh  the same, copied back into q[k]
flop_norst.vh bit k is 1 for a flip-flop without set or reset
"""
import re
import sys
from pathlib import Path

CELL = re.compile(r"^\s*(gf180mcu_fd_sc_mcu7t5v0__(dff\w+?)_\d+)\s+(\\\S+|\w+)\s*\(", re.M)


def main(netlist, out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    text = Path(netlist).read_text()
    cells = [(m[2], m[3]) for m in CELL.finditer(text)]
    # registers that sample the memory bus on every clock: between transfers they hold whatever is on the bus
    index = {n: k for k, (_, n) in enumerate(cells)}
    bus = {int(m[2]): index[m[1]] for m in re.finditer(r"(\w+) \([^;]*?\.Q\(\\psram_sio_in_q\[(\d)\] \)", text)}
    assert sorted(bus) == [0, 1, 2, 3], bus
    assert len(cells) > 5000 and len({n for _, n in cells}) == len(cells)
    func = [f"u_dut.{n} .gf180mcu_fd_sc_mcu7t5v0__{t}_inst.q" for t, n in cells]
    (out / "flops.txt").write_text("".join(n.lstrip("\\") + "\n" for _, n in cells))
    (out / "flop_q.vh").write_text(",\n".join(f"tb.u_dut.{n} .Q" for _, n in reversed(cells)) + "\n")
    (out / "flop_read.vh").write_text("".join(f"q[{k}] = {f};\n" for k, f in enumerate(func)))
    (out / "flop_load.vh").write_text("".join(f"{f} = s[{k}];\n" for k, f in enumerate(func)))
    (out / "flop_n.vh").write_text(f"`define NFLOP {len(cells)}\n`define BUSFLOP(k) ("
                                    + " || ".join(f"k == {k}" for k in bus.values()) + ")\n`define BUSQ {"
                                    + ", ".join(f"q[{bus[b]}]" for b in (3, 2, 1, 0)) + "}\n")
    norst = [t in ("dffq", "dffnq") for t, _ in cells]
    (out / "flop_norst.vh").write_text(f"wire [{len(cells) - 1}:0] norst = {len(cells)}'b"
                                       + "".join("01"[x] for x in reversed(norst)) + ";\n")
    print(len(cells), "flip-flops,", sum(norst), "without reset")


if __name__ == "__main__":
    main(*sys.argv[1:])
