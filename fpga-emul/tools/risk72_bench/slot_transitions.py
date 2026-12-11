# Offline (Open Risks #72/#73, 2026-11-21): how often do REAL PSRAM bursts contain the
# simultaneous-rise transitions that fail on the bench, and would a per-nibble shim help?
#
# Measured LoRa capture -> 4-branch fan-out + 1-bit ΣΔ at 32 MS/s (cocotb/tests/iq_capture.py)
# -> RTL decimator model (sim/models/decimator.py) -> RTL DC removal (sim/models/dc_removal.py)
# -> PSRAM slot bytes exactly as psram_buf_ctrl packs them: {i0,q0,i1,q1,i2,q2,i3,q3},
#    high nibble first, the first data nibble following the wait-state bus value 0.
# Bursts modelled: capture WRITE (8 B), SC delay-line READ (2 B lane for sc_ant_sel=0),
# REPLAY read (8 B). Failure prediction uses measured per-transition hazards keyed by
# (lines rising, lines falling) from the bench campaigns (stats_analyze.py --json output).
#
# Usage: python3 slot_transitions.py <hazard.json> [<hazard2.json> ...]
import os, sys, json, itertools, random
import numpy as np
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', '..'))
sys.path.insert(0, ROOT); sys.path.insert(0, os.path.join(ROOT, 'cocotb', 'tests'))
from iq_capture import load_capture, resample_to_chip_rate, fan_out_branches, sigma_delta_1bit
from sim.models.decimator import SigmaDeltaDecimator
from sim.models.dc_removal import DCRemovalRTL

CAP = '/srv/eda/shared/lora-mimo-captures/captures/lora_20260621_092907_SF7-BW250-Pre8.npy'
pc = lambda x: bin(x).count('1')

def int8_slots(start, n_src, snr_db, seed=1):
    x = load_capture(CAP)[start:start + n_src]
    x32 = resample_to_chip_rate(x, 2_000_000)
    br = fan_out_branches(x32, 4, snr_db, channels=None, seed=seed)
    peak = max(max(np.max(np.abs(b.real)), np.max(np.abs(b.imag))) for b in br)
    scale = 0.95 / peak
    dec = SigmaDeltaDecimator()
    out = []
    for b in br:
        bi, bq = sigma_delta_1bit(b, scale)
        out.append(dec.process_int8((2.0 * bi - 1) + 1j * (2.0 * bq - 1)))
    n = min(len(o) for o in out)
    y = DCRemovalRTL(4).process(np.stack([o[:n] for o in out]))[:, 64:]   # drop DC warm-up
    i = np.real(y).astype(int) & 0xFF; q = np.imag(y).astype(int) & 0xFF
    return np.stack([i[0], q[0], i[1], q[1], i[2], q[2], i[3], q[3]], axis=1)   # (N, 8) bytes

def nibbles(slot_bytes, nbytes):
    return [n for b in slot_bytes[:nbytes] for n in (b >> 4, b & 15)]

def load_h(p):
    d = json.load(open(p)); return {tuple(map(int, k.split(','))): (e / n if n else 0) for k, (e, n) in d['hazard'].items()}

def p_fail(nibs, H, m):
    s, prev = 1.0, 0                       # bus value before data nibble 0 = wait-state 0 (unmapped)
    for v in nibs:
        a = m[v]
        key = (pc(~prev & a & 15), pc(prev & ~a & 15))
        s *= 1 - H.get(key, H.get((key[0], 0), 0)); prev = a
    return 1 - s

def stats(slots, H, m):
    out = {}
    for name, nb in (('capture write 8B', 8), ('SC delay read 2B', 2), ('replay read 8B', 8)):
        nibs = [nibbles(s, nb) for s in slots]
        mr = []
        for ns in nibs:
            prev, worst = 0, 0
            for v in ns:
                a = m[v]; worst = max(worst, pc(~prev & a & 15)); prev = a
            mr.append(worst)
        mr = np.array(mr)
        out[name] = dict(pf=float(np.mean([p_fail(ns, H, m) for ns in nibs])),
                         r3=float(np.mean(mr >= 3)), r4=float(np.mean(mr == 4)))
    return out

if __name__ == '__main__':
    hz = [(os.path.basename(p), load_h(p)) for p in sys.argv[1:]]
    ident = list(range(16)); gray = [n ^ (n >> 1) for n in range(16)]; x5 = [n ^ 5 for n in range(16)]
    windows = {'packet (replay-sweep window)': (138500, 32768), 'noise only': (2_000_000, 32768)}
    SNR = float(os.environ.get('SNR_DB', '10'))   # independent AWGN per branch (identical copies are unrealistic)
    data = {w: int8_slots(s, n, SNR) for w, (s, n) in windows.items()}
    for w, sl in data.items():
        v = sl.astype(np.int8).astype(int)
        print(f'\n== {w}: {len(sl)} slots; int8 |x| mean {np.mean(np.abs(v)):.1f}, '
              f'fraction of nibbles that are 0/F: {np.mean([(n in (0, 15)) for s in sl[:2000] for n in nibbles(s, 8)]):.2f}')
    for hname, H in hz:
        # search a nibble permutation minimising predicted replay+write failures on the packet window
        rng = random.Random(0); best = gray[:]; tr = data['packet (replay-sweep window)'][:1500]
        cost = lambda m: sum(stats(tr, H, m)[k]['pf'] for k in ('capture write 8B', 'replay read 8B'))
        bc = cost(best)
        for _ in range(400):
            m = best[:]; a, b = rng.sample(range(16), 2); m[a], m[b] = m[b], m[a]
            c = cost(m)
            if c < bc: best, bc = m, c
        maps = {'raw': ident, 'gray': gray, 'xor 0101': x5, 'searched perm': best}
        print(f'\n#### hazards from {hname}   (searched perm = {[format(v, "X") for v in best]})')
        for w, sl in data.items():
            print(f'  -- {w}')
            for mn, m in maps.items():
                s = stats(sl, H, m)
                print('    %-14s ' % mn + ' | '.join('%s: P(fail) %5.1f%%  >=3-rise %4.1f%%  4-rise %4.1f%%'
                      % (k, 100 * v['pf'], 100 * v['r3'], 100 * v['r4']) for k, v in s.items()))
