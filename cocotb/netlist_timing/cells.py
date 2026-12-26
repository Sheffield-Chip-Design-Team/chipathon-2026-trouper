"""Make the timed cell file for OSS CVC from the PDK's own Verilog.

    cells.py <pdk verilog directory> <output>

Delays, timing checks and logic stay as they are. Three changes:
- `ifnone` with an edge is removed (CVC and Icarus refuse it); the SDF has a value for every condition. Plain ones stay,
  and an input left without a path (XOR) gets a plain one
- wires made by the gates of the timing-check conditions are declared
- the flip-flop table becomes a register `q` that a window can load, clocked by clean edges only
"""
import re
import sys
from pathlib import Path

EDGE = re.compile(r"^[ \t]*ifnone[ \t]*\n(?:[ \t]*//[^\n]*\n)*[ \t]*\((?:pos|neg)edge[^;]*;[ \t]*\n", re.M)

FLOP = """
  reg q, last_clk;
  initial q = 1'b0;
  always @({clk}) begin
    if (last_clk === 1'b{a} && {clk} === 1'b{b}) begin {en}q <= D; end
    else if (last_clk === 1'b{a} && {clk} === 1'bx && q !== D) q <= 1'bx;
    last_clk = {clk};
  end
{rst}  buf (Q, q);
endmodule"""


def flop(m):
    head, kind = m[1], m[2]
    clk, a, b = ("CLKN", 1, 0) if kind.startswith("dffn") else ("CLK", 0, 1)
    pin, val = ("RN", 0) if "rn" in kind[4:] or kind == "dffrnq" else ("SETN", 1) if "sn" in kind else (None, 0)
    en = f"if ({pin} !== 1'b0) " if pin else ""
    rst = f"  always @({pin}) if ({pin} === 1'b0) q <= 1'b{val};\n" if pin else ""
    return head + FLOP.format(clk=clk, a=a, b=b, en=en, rst=rst)


def plain(m):
    """An input whose only paths are edge-triggered `ifnone` ones (XOR, some multiplexers) gets one plain path."""
    b = m[0]
    rest = EDGE.sub("", b)
    pairs = sorted({p for e in EDGE.findall(b) for p in re.findall(r"edge (\w+) => \((\w+):", e)})
    new = [f"({a} => {z}) = (1.0,1.0);\n\t" for a, z in pairs
           if not re.search(rf"\((?:(?:pos|neg)edge )?{a} => \(?{z}\b", rest)]
    return b.replace("endspecify", "".join(new) + "endspecify")


def main(pdk, out):
    s = (Path(pdk) / "gf180mcu_fd_sc_mcu7t5v0.v").read_text()
    s = re.sub(r"^[ \t]*specify\b.*?endspecify", plain, s, flags=re.M | re.S)
    s, edges = EDGE.subn("", s)
    s, n = re.subn(r"(module gf180mcu_fd_sc_mcu7t5v0__(dffq|dffrnq|dffsnq|dffnq|dffnrnq|dffnsnq)_func\([^)]*\);\n"
                   r"(?:(?!endmodule)[^\n]*\n)*?input[^\n]*\noutput Q;\n)(?:(?!endmodule).)*endmodule", flop, s, flags=re.S)
    lines, spec = [], False
    for line in s.split("\n"):
        spec = "spec_gates_begin" in line or (spec and "spec_gates_end" not in line)
        m = re.match(r"\s*(?:not|buf|and|or|nand|nor|xor|xnor)\s+MGM_G\d+\s*\(\s*(\w+)\s*,", line)
        if spec and m:
            lines.append(f"\twire {m[1]};")
        lines.append(line)
    assert edges and n >= 6, (edges, n)
    Path(out).write_text((Path(pdk) / "primitives.v").read_text() + "\n" + "\n".join(lines))


if __name__ == "__main__":
    main(*sys.argv[1:])
