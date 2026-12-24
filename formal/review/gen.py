#!/usr/bin/env python3
"""Build a proof input from unmodified src/ RTL, so no property ever lives in src/.

  gen.py <src.v> <out.v> [--module NAME] [--inject FILE] [--drop-formal-block]

--module NAME          keep only that module's text (for modules defined inside trouper_top.v)
--drop-formal-block    remove the last `ifdef FORMAL ... `endif block (the repo checker instance)
--inject FILE          paste FILE just before the final endmodule

This yosys drops `bind` (see the note in src/control/psram_buf_ctrl.v), and a checker
module only sees its ports, so properties over internal signals are pasted into a
generated copy instead. The copy is rebuilt from src/ on every run and is never committed.
"""
import re, sys

def main(a):
    src, out = a[0], a[1]
    opt = a[2:]
    t = open(src).read()
    if '--module' in opt:
        name = opt[opt.index('--module') + 1]
        m = re.search(r'^module\s+' + re.escape(name) + r'\b.*?^endmodule', t, re.S | re.M)
        if not m:
            sys.exit(f'gen.py: module {name} not found in {src}')
        t = m.group(0) + '\n'
    end = t.rfind('endmodule')
    if end < 0:
        sys.exit(f'gen.py: no endmodule in {src}')
    body, tail = t[:end], t[end:]
    if '--drop-formal-block' in opt:
        i = body.rfind('`ifdef FORMAL')
        j = body.rfind('`endif')
        if i < 0 or j < i:
            sys.exit(f'gen.py: no trailing `ifdef FORMAL block in {src}')
        body = body[:i] + body[j + len('`endif'):]
    if '--inject' in opt:
        inc = open(opt[opt.index('--inject') + 1]).read()
        body += '\n// ---- injected by formal/review/gen.py ----\n' + inc + '\n'
    open(out, 'w').write(body + tail)

if __name__ == '__main__':
    main(sys.argv[1:])
