# APS6404L 1 KB page-crossing check through the debug port (2026-11-21).
# For a boundary B and offset o (1..7): zero-guard the aligned lines B-8 and B, write an 8-byte line
# at B-o (crosses B), then read it back (a) crossing, at B-o, and (b) via the aligned non-crossing
# lines B-8 and B. Data uses only <=2-line simultaneous rises so the known SSO fault cannot interfere.
# Control: same at 8-byte boundaries that are NOT 1 KB page edges. Plus the top of the 8 MB array.
import os, sys, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from psr import *
P = [0x12, 0x34, 0x21, 0x43, 0x13, 0x31, 0x24, 0x42]
h = lambda l: ' '.join('%02X' % x for x in l)
wr(0x70, 0)
res = {'page': [0, 0], 'control': [0, 0]}; fails = []
cases = [('page', B) for B in (0x000400, 0x2A5C00, 0x5FF800, 0x7FFC00)] + \
        [('control', B) for B in (0x000408, 0x2A5C48, 0x5FF8F0, 0x7FFC10)]
for kind, B in cases:
    for o in range(1, 8):
        pwrite(B - 8, [0] * 8); pwrite(B, [0] * 8)
        pwrite(B - o, P)
        rc = pread(B - o); lo = pread(B - 8); hi = pread(B)
        exp_lo = [0] * (8 - o) + P[:o]; exp_hi = P[o:] + [0] * o
        ok = (rc == P, lo == exp_lo, hi == exp_hi)
        res[kind][0] += all(ok); res[kind][1] += 1
        if not all(ok): fails.append((kind, '%06X' % B, o, ok, h(rc), h(lo), h(hi)))
print('page-crossing write+read, all three reads exact:', res)
for f in fails: print('  FAIL', f)
# top of the 8 MB array: an 8-byte line at 0x7FFFFC runs past A[22:0] = 0x7FFFFF
pwrite(0x7FFFF8, [0] * 8); pwrite(0x000000, [0] * 8)
pwrite(0x7FFFFC, P)
print('array end: line @7FFFFC reads', h(pread(0x7FFFFC)), '| aligned 7FFFF8:', h(pread(0x7FFFF8)),
      '| aligned 000000:', h(pread(0x000000)), '(wrap-to-0 would put 13 31 24 42 at 000000)')
