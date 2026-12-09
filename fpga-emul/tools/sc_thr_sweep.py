#!/usr/bin/env python3
"""SC_THR sweep on saved real-RF packets: lock probability vs in-band SNR, and
false locks on noise-only windows, for each threshold.

Packet windows come from `rf_to_fpga.py --save-iq` (int8, ~20 dB SNR, burst
starting --preroll samples in). For each (threshold, SNR, packet) calibrated
white Gaussian noise is added on the host (same seed for every threshold, so
thresholds see identical noise), the window is requantised and replayed once
through trouper_top. A lock whose record says fewer than --preroll samples had
been paced is counted as early (a noise lock before the burst), not a hit.

Noise-only windows use the same int8 scaling as a noisy packet, so the SC
detector sees the level it would at low SNR.
"""
import argparse, csv, socket, struct, sys, time
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rf_to_fpga import (add_awgn, to_int8, chip_cfg, replay_one, parse_snr,  # noqa: E402
                        send, IRQ_CORR_LOCK, IRQ_TRAINING_DONE, IRQ_PACKET_DONE, FS)
from run_loop_soak import CMD_LOOP_STOP  # noqa: E402

CMD_SET_SC_THR = 2


def set_thr(sock, host, thr, hits):
    send(sock, host, CMD_SET_SC_THR, bytes([0]) + struct.pack(">HBB", thr, hits, 0))   # fw wants plen >= 10
    time.sleep(0.02)


def outcome(recs, preroll):
    lk = next((r for r in recs if r["irq"] & IRQ_CORR_LOCK), None)
    tr = next((r for r in recs if r["irq"] & IRQ_TRAINING_DONE), None)
    if lk is None:
        return "miss", lk, tr
    return ("early" if lk["sample_count"] < preroll else "lock"), lk, tr


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("windows", type=Path, help="directory of pkt*.npy from rf_to_fpga --save-iq")
    ap.add_argument("--thr", default="460,230,115,58,29", help="SC_THR values (12-bit)")
    ap.add_argument("--hits", type=int, default=2, help="SC_HITS_REQ (reset value 2)")
    ap.add_argument("--snr", default="-12:0:2", help="'none' = noise-only run")
    ap.add_argument("--packets", type=int, default=10, help="packet windows per point")
    ap.add_argument("--noise-windows", type=int, default=20, help="noise-only windows per threshold")
    ap.add_argument("--noise-len", type=int, default=16384, help="samples per noise-only window")
    ap.add_argument("--sf", type=int, default=7)
    ap.add_argument("--bw", type=int, choices=(125, 250), default=250)
    ap.add_argument("--preroll", type=int, default=2048)
    ap.add_argument("--gap", type=int, default=4096)
    ap.add_argument("--peak", type=float, default=64.0)
    ap.add_argument("--host", default="192.168.10.2")
    ap.add_argument("--csv", type=Path, default=Path("sc_thr_sweep.csv"))
    a = ap.parse_args()

    files = sorted(a.windows.glob("pkt*.npy"))[:a.packets]
    wins = []
    for f in files:
        x = np.load(f).astype(np.float64)
        wins.append(x[:, 0] + 1j * x[:, 1])
    thrs = [int(t, 0) for t in a.thr.split(",")]
    snrs = [] if a.snr == "none" else parse_snr(a.snr)
    L = len(wins[0])
    timeout = (L + a.gap) / FS + 0.6
    NL = a.noise_len
    ntimeout = (NL + a.gap) / FS + 0.6

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("0.0.0.0", 5006))
    send(sock, a.host, CMD_LOOP_STOP); time.sleep(0.02)
    M = chip_cfg(sock, a.host, a.sf, a.bw)
    rows = []
    try:
        for thr in thrs:
            set_thr(sock, a.host, thr, a.hits)
            rho = np.sqrt(2 * thr / 8192)
            print(f"SC_THR {thr} (corr > {rho:.3f}, ~{10*np.log10(rho/(1-rho)):.1f} dB)")
            for snr in snrs:
                tally = {"lock": 0, "early": 0, "miss": 0}
                for k, w in enumerate(wins):
                    rng = np.random.default_rng([k, int(round(10 * snr)) + 1000])
                    wn, meas, eff, capped = add_awgn(w, a.preroll, a.bw * 1e3, snr, rng)
                    recs = replay_one(sock, a.host, to_int8(wn, a.peak), a.gap, 0, k + 1, timeout)
                    res, lk, tr = outcome(recs, a.preroll)
                    tally[res] += 1
                    rows.append(dict(thr=thr, hits=a.hits, kind="packet", snr_db=snr, pkt=k,
                                     rf_snr_db=round(meas, 2), capped=capped, result=res,
                                     lock_sample=lk["sample_count"] if lk else "",
                                     lock_minus_first_hit=(lk["sc_lock_snap"] - lk["sc_first_hit"]) if lk else "",
                                     n_acc=tr["n_acc"] if tr else ""))
                print(f"  {snr:6.1f} dB  lock {tally['lock']:2d}/{len(wins)}  early {tally['early']}")
            if not a.noise_windows:
                continue
            fl = 0
            for k in range(a.noise_windows):
                rng = np.random.default_rng(99991 + k)
                nz = rng.normal(size=(NL, 2)) @ np.array([1, 1j])
                recs = replay_one(sock, a.host, to_int8(nz, a.peak), a.gap, 0, k + 1, ntimeout)
                res, lk, _ = outcome(recs, 0)
                fl += res != "miss"
                rows.append(dict(thr=thr, hits=a.hits, kind="noise", snr_db="", pkt=k, rf_snr_db="",
                                 capped="", result=res, lock_sample=lk["sample_count"] if lk else "",
                                 lock_minus_first_hit="", n_acc=""))
            secs = a.noise_windows * NL / FS
            print(f"  noise only: {fl}/{a.noise_windows} windows locked "
                  f"({fl / secs:.2f} false locks/s over {secs:.2f} s, {secs * FS / M:.0f} symbols)")
    finally:
        set_thr(sock, a.host, 0x1CC, 2)
        send(sock, a.host, CMD_LOOP_STOP)
        if rows:
            with a.csv.open("w", newline="") as f:
                wr = csv.DictWriter(f, fieldnames=rows[0].keys()); wr.writeheader(); wr.writerows(rows)
            print(f"-> {a.csv}")


if __name__ == "__main__":
    main()
