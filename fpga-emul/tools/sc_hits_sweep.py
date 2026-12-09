#!/usr/bin/env python3
"""SC_THR x SC_HITS_REQ sweep on the bench: false-lock rate and lock vs SNR.

How far can firmware alone push SC sensitivity (Risk #88)? For each
SC_HITS_REQ (0x0E, written under RX_HOLD with no packet active and read back)
and SC_THR, one long white-noise buffer at DDR offset 0 (uploaded once, same
noise for every setting) is replayed and every CORR_LOCK counted; then
synthetic packets at each in-band SNR are replayed from a second DDR region
and the lock scored as in sc_lock_snr.py.

Needs the DDR_REPLAY bitstream (arty_dsp_emul_ddr3.bit).
"""
import argparse, csv, socket, struct, sys, time
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rf_to_fpga import (add_awgn, to_int8, chip_cfg, send, configure, drain, parse,  # noqa: E402
                        CMD_LOOP_STOP, CMD_LOOP_CONFIG, CMD_LOOP_START, IRQ_CORR_LOCK, FS)
from sc_thr_sweep import set_thr  # noqa: E402
from sc_lock_snr import set_reg  # noqa: E402
from synth_sweep import packet  # noqa: E402
import ddr_io  # noqa: E402

CMD_TIMED_OPS, PKT_TW_ACK, OP_READ = 25, 7, 1
PKT_OFF = 160 << 20          # packet region in DDR (noise buffer sits at 0)


def read_regs(sock, host, addrs):
    body = bytes([len(addrs)]) + b"".join(struct.pack(">IBBB", 0, OP_READ, a, 0) for a in addrs)
    for _ in range(5):
        drain(sock)
        sock.sendto(b"CTLR" + bytes([CMD_TIMED_OPS]) + body, (host, 5008))
        end = time.monotonic() + 0.5
        sock.settimeout(0.05)
        while time.monotonic() < end:
            try:
                d, _ = sock.recvfrom(2048)
            except socket.timeout:
                continue
            if d[:4] == b"LMIM" and d[4] == PKT_TW_ACK and d[5] == len(addrs):
                return [struct.unpack_from(">IIIBBBB", d, 8 + 16 * i)[6] for i in range(len(addrs))]
    raise TimeoutError("no register readback")


def set_thr_hits(sock, host, thr, hits_req):
    set_thr(sock, host, thr, hits_req)          # its 0x0E write is gated (rejected) -- fine
    set_reg(sock, host, 0x0E, hits_req)         # RX_HOLD=1, write, RX_HOLD=0
    rb = read_regs(sock, host, [0x0C, 0x0D, 0x0E])
    got_thr = rb[0] | (rb[1] << 8)
    if rb[2] != hits_req or got_thr != thr:
        got_thr2 = (rb[0] << 8) | rb[1]
        if rb[2] != hits_req or got_thr2 != thr:
            raise RuntimeError(f"readback thr/hits {rb} != {thr}/{hits_req}")


def replay(sock, host, length, off, gap):
    configure(sock, host, 1, 1, 0.0, 0.0, 0); time.sleep(0.005)
    ddr_io.config(sock, host, length, off=off)
    send(sock, host, CMD_LOOP_CONFIG, struct.pack(">IB", gap, 0x2)); time.sleep(0.003)
    drain(sock)
    send(sock, host, CMD_LOOP_START)
    end = time.monotonic() + (length + gap) / FS + 0.3
    recs = []
    sock.settimeout(0.05)
    while time.monotonic() < end:
        try:
            data, _ = sock.recvfrom(2048)
        except socket.timeout:
            continue
        r = parse(data)
        if r:
            recs.append(r)
    st, _ = ddr_io.status(sock, host)
    if st & 0x6:
        print(f"  WARNING DDR_STATUS 0x{st:08x}", flush=True)
    return recs


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--sf", type=int, default=7)
    ap.add_argument("--bw", type=int, default=250)
    ap.add_argument("--grid", default="0:160,200,240;1:84,110,130;2:56,73,87;3:42,55,65",
                    help="hits_req:thr,thr;... for the false-lock runs")
    ap.add_argument("--lock-grid", default="", help="hits_req:thr;... for lock vs SNR")
    ap.add_argument("--noise-sec", type=float, default=30.0)
    ap.add_argument("--packets", type=int, default=16)
    ap.add_argument("--snrs", default="-9,-8,-7,-6,-5,-4")
    ap.add_argument("--preroll", type=int, default=2048)
    ap.add_argument("--peak", type=float, default=64.0)
    ap.add_argument("--host", default="192.168.10.2")
    ap.add_argument("--csv", type=Path, default=Path("rf_results/sc_hits_sweep.csv"))
    a = ap.parse_args()

    def parse_grid(g):
        return [(int(h), [int(t) for t in ts.split(",")]) for h, ts in
                (x.split(":") for x in g.split(";") if x)]

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("0.0.0.0", 5006))
    send(sock, a.host, CMD_LOOP_STOP); time.sleep(0.3)
    rows = []
    try:
        M = chip_cfg(sock, a.host, a.sf, a.bw)
        set_reg(sock, a.host, 0x0B, 2)
        gap = 16 * M + 4096
        if a.grid:
            rng = np.random.default_rng(777)
            nz = rng.normal(size=(int(a.noise_sec * FS), 2)) @ np.array([1, 1j])
            noise = to_int8(nz, a.peak)
            ddr_io.upload(sock, a.host, noise, off=0)
            ddr_io.verify(sock, a.host, noise, off=0)
            for h, thrs in parse_grid(a.grid):
                for thr in thrs:
                    set_thr_hits(sock, a.host, thr, h)
                    recs = replay(sock, a.host, len(noise), 0, gap)
                    fl = sum(1 for r in recs if r["irq"] & IRQ_CORR_LOCK)
                    print(f"SF{a.sf}/BW{a.bw} hits_req {h} SC_THR {thr:4d}: {fl:5d} false locks in "
                          f"{a.noise_sec:.0f} s = {fl / a.noise_sec:.3g}/s", flush=True)
                    rows.append(dict(sf=a.sf, bw=a.bw, hits_req=h, thr=thr, kind="noise",
                                     snr_db="", locked=fl, n=a.noise_sec))
        for h, thrs in parse_grid(a.lock_grid):
            for thr in thrs:
                set_thr_hits(sock, a.host, thr, h)
                for snr in (float(s) for s in a.snrs.split(",")):
                    t = {"lock": 0, "early": 0, "miss": 0}
                    for k in range(a.packets):
                        rng = np.random.default_rng([a.sf, a.bw, k, int(round(10 * snr)) + 1000])
                        jit = int(rng.integers(M))
                        p, _ = packet(a.sf, a.bw, 8, 4, rng)
                        pre = a.preroll + jit
                        clean = np.zeros(pre + len(p) + M, complex)
                        clean[pre:pre + len(p)] = 40.0 * p
                        w, *_ = add_awgn(clean, a.preroll, a.bw * 1e3, snr, rng)
                        iq = to_int8(w, a.peak)
                        ddr_io.upload(sock, a.host, iq, off=PKT_OFF, progress=False)
                        recs = replay(sock, a.host, len(iq), PKT_OFF, gap)
                        lk = next((r for r in recs if r["irq"] & IRQ_CORR_LOCK), None)
                        res = "miss" if lk is None else "early" if lk["sample_count"] < pre else "lock"
                        t[res] += 1
                    print(f"SF{a.sf}/BW{a.bw} hits_req {h} SC_THR {thr:4d} {snr:5.1f} dB  "
                          f"lock {t['lock']}/{a.packets}  early {t['early']}", flush=True)
                    rows.append(dict(sf=a.sf, bw=a.bw, hits_req=h, thr=thr, kind="packet",
                                     snr_db=snr, locked=t["lock"], n=a.packets))
    finally:
        send(sock, a.host, CMD_LOOP_STOP); time.sleep(0.3)
        set_thr(sock, a.host, 0x1CC, 2)
        set_reg(sock, a.host, 0x0E, 2)
        set_reg(sock, a.host, 0x0B, 80)
        chip_cfg(sock, a.host, 7, 250)
        try:
            ddr_io.config(sock, a.host, 0, src=False)
            print("restored: 0x0C/0D/0E/0B =", read_regs(sock, a.host, [0x0C, 0x0D, 0x0E, 0x0B, 0x09, 0x0A]))
        except (TimeoutError, RuntimeError) as e:
            print("restore readback failed:", e)
        if rows:
            a.csv.parent.mkdir(parents=True, exist_ok=True)
            with a.csv.open("w", newline="") as fh:
                wr = csv.DictWriter(fh, fieldnames=rows[0].keys()); wr.writeheader(); wr.writerows(rows)
            print(f"-> {a.csv}")


if __name__ == "__main__":
    main()
