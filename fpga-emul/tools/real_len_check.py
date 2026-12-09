#!/usr/bin/env python3
"""Real-packet PKT_TIMEOUT_SYMS check (Open Risks #14).

Phase 1: the Heltec (lora_tx_ctl) sends packets of each requested payload
length; the RTL-SDR captures them (rf_to_fpga Rx/Detector) into windows long
enough for the whole packet, saved as .npy.
Phase 2: each window is replayed once from DDR per timeout value T, the
stitched remod output is demodulated blind on the input's own grid
(lora_sym.compare) and the first symbol where in/out differ by > 1 bin is
reported. Symbol index 0 is the first symbol after the SFD (header block).
"""
import argparse, csv, socket, sys, time
from pathlib import Path
import numpy as np
import serial

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rf_to_fpga import (Rx, Detector, HELTEC, chip_cfg, send, to_int8, CMD_LOOP_STOP,  # noqa: E402
                        CMD_REG_WRITE, IRQ_CORR_LOCK, IRQ_TRAINING_DONE, IRQ_PACKET_DONE, FS)
from synth_sweep import run_ddr  # noqa: E402
import ddr_io  # noqa: E402
import lora_sym  # noqa: E402


def n_syms(sf, pl, bw):
    """Semtech symbol count after the SFD: explicit header, CRC on, CR 4/5."""
    de = 1 if sf >= 11 and bw == 125 else 0
    return 8 + max(int(np.ceil((8 * pl - 4 * sf + 28 + 16) / (4 * (sf - 2 * de)))) * 5, 0)


def capture(a, pl, out_dir):
    tx = serial.Serial(HELTEC, 115200, timeout=0.3)
    tx.reset_input_buffer()
    tx.write(f"STOP\nCFG {a.sf} {a.bw} {a.pre} {a.power} {a.freq / 1e6:.4f}\n".encode())
    time.sleep(0.3)
    resp = tx.read(400).decode(errors="replace")
    if "CFG OK" not in resp:
        sys.exit(f"Heltec did not accept config: {resp!r}")
    rx = Rx(a.freq, a.gain, a.rtl_serial)
    det = Detector(a.window, a.preroll, a.thr_db)
    got, t0, started = [], time.monotonic(), False
    try:
        for blk in rx.blocks():
            if not started and time.monotonic() - t0 > 1.0:
                tx.write(f"TX {a.packets} {a.interval_ms} {pl}\n".encode())
                started = True
            if not started:
                continue
            for _, w, snr in det.feed(blk):
                f = out_dir / f"pl{pl}_{len(got):02d}.npy"
                np.save(f, to_int8(w, a.peak))
                got.append(f)
                print(f"  captured {f.name} SNR~{snr:.1f} dB", flush=True)
            if len(got) >= a.packets or time.monotonic() - t0 > 5 + a.packets * (a.interval_ms / 1e3 + 1):
                break
    finally:
        rx.stop()
        tx.write(b"STOP\n")
    return got


def set_timeout(sock, host, t):
    for ad, v in ((0x1A, 1), (0x0B, t), (0x1A, 0)):
        send(sock, host, CMD_REG_WRITE, bytes((ad, v))); time.sleep(0.01)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--payloads", default="24,32,64")
    ap.add_argument("--timeouts", default="80,255")
    ap.add_argument("--packets", type=int, default=3)
    ap.add_argument("--sf", type=int, default=7)
    ap.add_argument("--bw", type=int, choices=(125, 250), default=250)
    ap.add_argument("--pre", type=int, default=8)
    ap.add_argument("--power", type=int, default=-9)
    ap.add_argument("--freq", type=float, default=868.1e6)
    ap.add_argument("--gain", type=float, default=49.6)
    ap.add_argument("--interval-ms", type=int, default=700)
    ap.add_argument("--window", type=int, default=36000)
    ap.add_argument("--preroll", type=int, default=2048)
    ap.add_argument("--peak", type=float, default=64.0)
    ap.add_argument("--thr-db", type=float, default=10.0)
    ap.add_argument("--rtl-serial", default="00000001")
    ap.add_argument("--host", default="192.168.10.2")
    ap.add_argument("--dir", type=Path, default=Path("rf_results/real_len"))
    ap.add_argument("--reuse", action="store_true", help="skip capture, replay saved windows")
    a = ap.parse_args()
    a.dir.mkdir(parents=True, exist_ok=True)
    pls = [int(x) for x in a.payloads.split(",")]

    files = {}
    for pl in pls:
        files[pl] = (sorted(a.dir.glob(f"pl{pl}_*.npy")) if a.reuse else capture(a, pl, a.dir))

    M = (1 << a.sf) * (FS // (a.bw * 1000))
    lag_syms = 9 + 1516 / M
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("0.0.0.0", 5006))
    send(sock, a.host, CMD_LOOP_STOP); time.sleep(0.2)
    chip_cfg(sock, a.host, a.sf, a.bw)
    rows = []
    try:
        for T in map(int, a.timeouts.split(",")):
            set_timeout(sock, a.host, T)
            pred = T - a.pre - 4.25 - lag_syms          # last fully replayed symbol index (approx)
            for pl in pls:
                n = n_syms(a.sf, pl, a.bw)
                for f in files[pl]:
                    iq = np.load(f)
                    xin = iq[:, 0].astype(float) + 1j * iq[:, 1]
                    recs, xout, lag, nseg, st = run_ddr(sock, a.host, iq, xin, max(32768, 100 * M), M)
                    ev = lambda m: next((r for r in recs if r["irq"] & m), None)
                    lk, tr, dn = ev(IRQ_CORR_LOCK), ev(IRQ_TRAINING_DONE), ev(IRQ_PACKET_DONE)
                    c = lora_sym.compare(xin, xout, a.sf, a.bw * 1e3)
                    fg = c.get("first_gross")
                    expect_cut = n - 1 > pred
                    row = dict(T=T, payload=pl, n_sym_formula=n, file=f.name, lock=bool(lk), td=bool(tr),
                               status=dn["packet_status"] if dn else "", lag=lag,
                               n_sym_seen=c.get("n_sym", ""), gross=c.get("gross", ""),
                               first_gross=fg if fg is not None else "",
                               predicted_last_ok=round(pred, 2), expect_cut=expect_cut,
                               err=c.get("error") or "")
                    ok = (c.get("ok") and ((fg is None) != expect_cut) and
                          (fg is None or abs(fg - pred) <= 3))
                    row["matches_prediction"] = bool(ok)
                    rows.append(row)
                    print(f"T={T:3d} {pl:2d} B (n={n:3d}) {f.name}: lock={'Y' if lk else 'N'} "
                          f"td={'Y' if tr else 'N'} st={row['status']} sym seen {row['n_sym_seen']} "
                          f"gross {row['gross']} first {row['first_gross']} "
                          f"(pred last ok ~{pred:.1f}, cut expected {expect_cut}) "
                          f"{'OK' if ok else 'MISMATCH'} {row['err']}", flush=True)
    finally:
        send(sock, a.host, CMD_LOOP_STOP)
        set_timeout(sock, a.host, 80)
        try:
            ddr_io.config(sock, a.host, 0, src=False)
        except (TimeoutError, RuntimeError):
            pass
        if rows:
            out = a.dir / "real_len_check.csv"
            with out.open("w", newline="") as fh:
                wr = csv.DictWriter(fh, fieldnames=rows[0].keys()); wr.writeheader(); wr.writerows(rows)
            print(f"{sum(r['matches_prediction'] for r in rows)}/{len(rows)} match the prediction -> {out}")


if __name__ == "__main__":
    main()
