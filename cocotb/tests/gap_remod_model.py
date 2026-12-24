import random, sys
def sat(v, lo, hi): return lo if v < lo else hi if v > hi else v
def run(xs, hold=32, s=(0,0,0,0), clamp=True, trace=False):
    s1,s2,s3,out = s
    mx = -10**9; mn = 10**9; hits=0; first=None; t=0; outs=[]
    for x in xs:
        for _ in range(hold):
            e = x - (508 if out else -508)
            v = 256*e + 334*s1 + 89*s2 + 10*s3
            n1 = s1 + e
            if n1 > mx: mx = n1
            if n1 < mn: mn = n1
            if n1 > 4095:
                hits += 1
                if first is None: first = t
                n1 = 4095 if clamp else ((n1 + 4096) % 8192) - 4096
            n1 = max(n1, -4096)
            s2n = sat(s2 + s1, -8192, 8191); s3n = sat(s3 + s2, -32768, 32767)
            s1,s2,s3 = n1,s2n,s3n
            out = 1 if v >= 0 else 0
            if trace: outs.append(out)
            t += 1
    return mx, mn, hits, first, outs
if __name__ == "__main__":
    for name, xs in [
        ("dc508", [508]*4000), ("dc511", [511]*4000), ("dc-512", [-512]*4000),
        ("dc448", [448]*4000), ("dc256(+-64 bringup)", [256]*4000), ("dc360", [360]*4000),
        ("sq +-511 slow", ([511]*200+[-512]*200)*20),
        ("sq +-508 fast", ([508]*2+[-508]*2)*2000),
        ("step -512->511", [-512]*500+[511]*500),
    ]:
        mx, mn, hits, first, _ = run(xs)
        print(f"{name:24s} s1next max {mx:6d} min {mn:6d} poshits {hits} first@{first}")
    random.seed(1)
    best = 0
    for amp in (256, 300, 362, 400, 448, 480, 508, 511):
        mxa = -10**9; h = 0
        for trial in range(30):
            xs = [random.randint(-amp-1 if amp==511 else -amp, amp) for _ in range(3000)]
            mx, mn, hits, first, _ = run(xs); mxa = max(mxa, mx); h += hits
            # slow sine
            import math
            f = random.uniform(0.0005, 0.2)
            xs = [int(round(amp*math.sin(2*math.pi*f*n))) for n in range(3000)]
            mx, mn, hits, first, _ = run(xs); mxa = max(mxa, mx); h += hits
        print("amp", amp, "max s1next", mxa, "poshits", h)
