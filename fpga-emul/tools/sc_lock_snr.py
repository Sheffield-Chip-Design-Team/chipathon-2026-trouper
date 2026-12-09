#!/usr/bin/env python3
"""SC lock probability vs in-band SNR at any SF (DDR replay), plus false locks.

For each SF/BW and SC_THR: synthetic LoRa packets (synth_sweep.packet) with
host AWGN at each in-band SNR (rf_to_fpga.add_awgn), random 0..M-1 arrival
offset, int8 requantised, uploaded to DDR and replayed once. Only the lock is
scored (no output capture): a lock between burst start and burst end is a
hit, one before the burst is early (noise lock), none is a miss.
PKT_TIMEOUT_SYMS is set to 2 during the run so each pass ends quickly.

False locks: one long white-noise buffer (same int8 level as a low-SNR
packet) replayed once per threshold; every CORR_LOCK record counts.

Needs a DDR_REPLAY bitstream whose psram_model holds M samples (256 KB model:
every SF).
"""
import argparse, csv, socket, struct, sys, time
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rf_to_fpga import (add_awgn, to_int8, chip_cfg, send, configure, drain, parse,  # noqa: E402
                        CMD_LOOP_STOP, CMD_LOOP_CONFIG, CMD_LOOP_START, CMD_REG_WRITE,
                        IRQ_CORR_LOCK, FS)
from sc_thr_sweep import set_thr  # noqa: E402
from synth_sweep import packet  # noqa: E402
import ddr_io  # noqa: E402

SX1302_LIMIT = {7: -7.5, 8: -10.0, 9: -12.5, 10: -15.0, 11: -17.5, 12: -20.0}


def set_reg(sock, host, addr, val):
    for ad, v in ((0x1A, 1), (addr, val), (0x1A, 0)):
        send(sock, host, CMD_REG_WRITE, bytes((ad, v))); time.sleep(0.01)


def run_pass(sock, host, iq, gap):
    """Upload to DDR, replay once, return every soak record of the pass."""
    ddr_io.upload(sock, host, iq, progress=False)
    configure(sock, host, 1, 1, 0.0, 0.0, 0); time.sleep(0.005)
    ddr_io.config(sock, host, len(iq))
    send(sock, host, CMD_LOOP_CONFIG, struct.pack(">IB", gap, 0x2)); time.sleep(0.003)
    drain(sock)
    t0 = time.monotonic()
    send(sock, host, CMD_LOOP_START)
    end = t0 + (len(iq) + gap) / FS + 0.3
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
    ap.add_argument("--cfg", default="7/125,8/125,9/125,10/125,11/125,12/125",
                    help="comma list of SF/BW")
    ap.add_argument("--thr", default="reset,scaled",
                    help="'reset' (460), 'scaled' (82*256/M) or integers")
    ap.add_argument("--hits", type=int, default=2)
    ap.add_argument("--packets", type=int, default=8)
    ap.add_argument("--snr-lo", type=float, default=-2.0, help="dB below the SX1302 limit")
    ap.add_argument("--snr-hi", type=float, default=2.0, help="highest SNR (dB)")
    ap.add_argument("--snr-step", type=float, default=2.0)
    ap.add_argument("--noise-sec", type=float, default=0.0, help="noise-only seconds per threshold")
    ap.add_argument("--preroll", type=int, default=2048)
    ap.add_argument("--peak", type=float, default=64.0)
    ap.add_argument("--host", default="192.168.10.2")
    ap.add_argument("--csv", type=Path, default=Path("rf_results/sc_lock_snr.csv"))
    a = ap.parse_args()

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("0.0.0.0", 5006))
    send(sock, a.host, CMD_LOOP_STOP); time.sleep(0.2)
    rows, summary = [], []
    noise_iq = None
    try:
        for cfg in a.cfg.split(","):
            sf, bw = map(int, cfg.split("/"))
            send(sock, a.host, CMD_LOOP_STOP); time.sleep(0.3)
            M = chip_cfg(sock, a.host, sf, bw)
            set_reg(sock, a.host, 0x0B, 2)
            thrs = []
            for t in a.thr.split(","):
                thrs.append(460 if t == "reset" else max(1, round(82 * 256 / M)) if t == "scaled" else int(t))
            lim = SX1302_LIMIT[sf]
            snrs = list(np.arange(lim - abs(a.snr_lo), a.snr_hi + 1e-9, a.snr_step))
            gap = 16 * M + 4096
            for thr in thrs:
                set_thr(sock, a.host, thr, a.hits)
                rho = np.sqrt(2 * thr / 8192)
                print(f"SF{sf}/BW{bw} M={M} SC_THR {thr} (corr > {rho:.4f})  SX1302 limit {lim} dB", flush=True)
                for snr in snrs:
                    t = {"lock": 0, "early": 0, "miss": 0}
                    for k in range(a.packets):
                        rng = np.random.default_rng([sf, bw, k, int(round(10 * snr)) + 1000])
                        jit = int(rng.integers(M))
                        p, _ = packet(sf, bw, 8, 4, rng)
                        pre = a.preroll + jit
                        clean = np.zeros(pre + len(p) + M, complex)
                        clean[pre:pre + len(p)] = 40.0 * p
                        w, *_ = add_awgn(clean, a.preroll, bw * 1e3, snr, rng)
                        recs = run_pass(sock, a.host, to_int8(w, a.peak), gap)
                        lk = next((r for r in recs if r["irq"] & IRQ_CORR_LOCK), None)
                        if lk is None:
                            res = "miss"
                        elif lk["sample_count"] < pre:
                            res = "early"
                        else:
                            res = "lock"
                        t[res] += 1
                        rows.append(dict(sf=sf, bw=bw, M=M, thr=thr, kind="packet", snr_db=round(snr, 2),
                                         pkt=k, result=res, lock_at=lk["sample_count"] - pre if lk else "",
                                         n_locks=sum(1 for r in recs if r["irq"] & IRQ_CORR_LOCK)))
                    print(f"  {snr:6.1f} dB  lock {t['lock']}/{a.packets}  early {t['early']}", flush=True)
                    summary.append((sf, bw, thr, snr, t["lock"] / a.packets))
                if a.noise_sec > 0:
                    if noise_iq is None:
                        rng = np.random.default_rng(424242)
                        nz = rng.normal(size=(int(a.noise_sec * FS), 2)) @ np.array([1, 1j])
                        noise_iq = to_int8(nz, a.peak)
                    recs = run_pass(sock, a.host, noise_iq, 16 * M + 4096)
                    fl = sum(1 for r in recs if r["irq"] & IRQ_CORR_LOCK)
                    syms = len(noise_iq) / M
                    print(f"  noise only: {fl} locks in {len(noise_iq) / FS:.1f} s ({syms:.0f} symbols)", flush=True)
                    rows.append(dict(sf=sf, bw=bw, M=M, thr=thr, kind="noise", snr_db="", pkt="",
                                     result=fl, lock_at="", n_locks=fl))
    finally:
        send(sock, a.host, CMD_LOOP_STOP)
        set_thr(sock, a.host, 0x1CC, 2)
        set_reg(sock, a.host, 0x0B, 80)
        try:
            ddr_io.config(sock, a.host, 0, src=False)
        except (TimeoutError, RuntimeError):
            pass
        if rows:
            a.csv.parent.mkdir(parents=True, exist_ok=True)
            with a.csv.open("w", newline="") as fh:
                wr = csv.DictWriter(fh, fieldnames=rows[0].keys()); wr.writeheader(); wr.writerows(rows)
            print(f"-> {a.csv}")


if __name__ == "__main__":
    main()
