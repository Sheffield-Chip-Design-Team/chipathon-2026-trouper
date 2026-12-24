import sys, numpy as np
import os
R=os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
sys.path.insert(0, R)
from sim.models.decimator import _cic_r16_int8, _hb1, _hb2
from gap_remod_model import run
def dcr(x):
    acc = 0; out = []
    for s in x:
        est = acc >> 5
        d = int(s) - est
        acc += d
        acc = ((acc + 4096) % 8192) - 4096
        out.append(max(-128, min(127, d)))
    return out
def interp(x):
    z = [0]*6; xs = []
    for s in x:
        z = [s] + z[:5]
        ev = (64 + 19*(z[0]+z[5]) - 73*(z[1]+z[4]) + 312*(z[2]+z[3])) >> 7
        xs.append(max(-512, min(511, ev))); xs.append(z[2] << 2)
    return xs
def hb2_presat(x):
    coeff = np.array([-27,0,45,0,-96,0,321,512,321,0,-96,0,45,0,-27]); d = np.zeros(15, dtype=np.int64); o=[]
    for n, s in enumerate(x):
        d[1:] = d[:-1]; d[0] = s
        if n & 1: o.append((int(np.dot(coeff, d)) + 512) >> 10)
    return o
def pins_to_int8(bits):
    pm = 2.0*np.asarray(bits, float) - 1.0
    h1 = _hb1(_cic_r16_int8(pm))
    return np.asarray(_hb2(h1)), hb2_presat(np.asarray(h1))
if __name__ == "__main__":
    print("== int8 square wave +-127 direct into remod (bypass, as if dcr out) ==")
    for hp in (1,2,3,4,6,8,12,16,24,32,48,64):
        x = ([127]*hp + [-128]*hp) * (2000//hp)
        mx, mn, hits, first, _ = run(interp(x))
        print(f" half-period {hp:3d} samp: s1next max {mx} min {mn} poshits {hits}")
    print("== pin square wave (1-bit full scale) -> decimator -> dcr -> remod ==")
    for hpb in (64, 96, 128, 192, 256, 400, 640, 1280, 2560, 6400):
        bits = np.tile(np.r_[np.ones(hpb), np.zeros(hpb)], 64*1200//(2*hpb))
        y, pre = pins_to_int8(bits)
        d = dcr(y)
        mx, mn, hits, first, _ = run(interp(d))
        print(f" pin half-period {hpb:5d} clk ({16e3/hpb:7.1f} kHz): dec out [{y.min()},{y.max()}] HB2 presat min {min(pre)} max {max(pre)}; dcr [{min(d)},{max(d)}]; s1next max {mx} poshits {hits} first clk {first}")
