# Split a 200 MHz RISK72 ILA capture into CE#-low bursts: start (ns, relative to the trigger
# sample), duration, SCK rising edges, first command nibbles as driven (sio_out) and the
# controller context bits (dbg_mode, dbg_wr_mode, qpi_busy). Usage: python3 ila_bursts.py <csv>
import csv, sys
rows = list(csv.reader(open(sys.argv[1])))
hdr = rows[0]
col = next(i for i, h in enumerate(hdr) if 'risk72_trace' in h)
tcol = next(i for i, h in enumerate(hdr) if 'risk72_trigger' in h)
data = [r for r in rows[1:] if r and r[0].strip().isdigit()]
v = [int(r[col], 16) for r in data]; tr = [int(r[tcol], 16) for r in data]
ce = [(x >> 31) & 1 for x in v]; sck = [(x >> 30) & 1 for x in v]
out = [(x >> 26) & 0xF for x in v]; inp = [(x >> 22) & 0xF for x in v]
if not v: sys.exit('empty capture: the ILA did not trigger (no samples)')
t0 = next((i for i, x in enumerate(tr) if x), len(v) - 1)
print(f'{len(v)} samples @5 ns; trigger at sample {t0}')
i = 0
while i < len(v):
    if ce[i] == 0:
        j = i
        while j + 1 < len(v) and ce[j + 1] == 0: j += 1
        edges = [k for k in range(i + 1, j + 1) if sck[k] and not sck[k - 1]]
        cmd = ''.join('%X' % out[k] for k in edges[:8])
        ctx = v[i] & 7
        flag = '  <-- LONG' if (j - i + 1) * 5 >= 2000 else ''
        print('  CE# low @%+6d ns  for %5d ns  %3d SCK edges  first nibbles out %-8s  ctx dbg/wr/busy=%s%s'
              % ((i - t0) * 5, (j - i + 1) * 5, len(edges), cmd, format(ctx, '03b'), flag))
        i = j + 1
    else:
        i += 1
