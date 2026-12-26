#!/usr/bin/env python3
"""Exact text replacements in a generated proof input: subst.py <file> <old> <new> [<old> <new> ...]. Each old text must
occur exactly once, so a change in src/ cannot silently switch an abstraction off. --macs makes the decimator's two
filters return any value (dec_math)."""
import re
import sys

f, a = sys.argv[1], sys.argv[2:]
s = open(f).read()
if a[0] == "--macs":
    s, n = re.subn(r"(module sd_decimator_poly_hb[12]_mac \(.*?\);\n).*?endmodule",
                   r"\1    (* anyseq *) wire signed [7:0] any; assign result = any;\nendmodule", s, flags=re.S)
    assert n == 2, "decimator filters not found"
else:
    for old, new in zip(a[::2], a[1::2]):
        assert s.count(old) == 1, f"{old!r} occurs {s.count(old)} times in {f}: update run.sh"
        s = s.replace(old, new)
open(f, "w").write(s)
