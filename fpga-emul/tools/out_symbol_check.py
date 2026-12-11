#!/usr/bin/env python3
"""Full-loop output check: replay saved real-RF packets through trouper_top,
capture the chip's remod output (out_capture, CIC /64 -> 500 kS/s), and
compare LoRa symbols demodulated from the input window and from the output.

Needs a BENCH_CLK bitstream with out_capture and firmware with CMD_OUT_ARM /
CMD_OUT_READ. Per packet it reports the output lag and gain, symbols
compared, exact and gross (> 1 bin) mismatches, dechirp peak sharpness in and
out, and the residual SNR of the output after a complex-gain fit to the input
(how transparent the chip is to the waveform). Optional --snr adds calibrated
host noise first (same as rf_to_fpga.py).
"""
import argparse, csv, json, socket, struct, sys, time
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rf_to_fpga import (add_awgn, to_int8, chip_cfg, send, upload, configure, drain,  # noqa: E402
                        parse, CMD_LOOP_CONFIG, CMD_LOOP_START, CMD_LOOP_STOP,
                        IRQ_CORR_LOCK, IRQ_TRAINING_DONE, IRQ_PACKET_DONE, FS)
import ddr_io  # noqa: E402
import lora_sym  # noqa: E402

CMD_OUT_ARM, CMD_OUT_READ, PKT_OUT_DATA = 23, 24, 6
OUT_DEPTH = 16384


def out_arm(sock, host, delay, n):
    return ddr_io._cmd_ack(sock, host, CMD_OUT_ARM, struct.pack(">IH", delay, n), delay)


def out_read(sock, host, n):
    words = np.zeros(n, np.uint32)
    for a in range(0, n, 350):
        m = min(350, n - a)
        for _ in range(8):
            ddr_io._send(sock, host, CMD_OUT_READ, struct.pack(">HH", a, m))
            d = ddr_io._wait(sock, PKT_OUT_DATA, lambda d: struct.unpack_from(">H", d, 6)[0] == a, 0.2)
            if d:
                words[a:a + m] = np.frombuffer(d[10:10 + 4 * m], "<u4")
                break
        else:
            raise TimeoutError(f"no OUT_READ reply @{a}")
    i = (words >> 16).astype(np.uint16).view(np.int16).astype(float)
    q = (words & 0xFFFF).astype(np.uint16).view(np.int16).astype(float)
    return i + 1j * q


def run_one(sock, host, iq, gap, out_delay, out_len, timeout_s):
    upload(sock, host, iq)
    configure(sock, host, len(iq), 1, 0.0, 0.0, 0)
    time.sleep(0.003)
    send(sock, host, CMD_LOOP_CONFIG, struct.pack(">IB", gap, 0x2))
    time.sleep(0.003)
    drain(sock)
    out_arm(sock, host, out_delay, out_len)
    send(sock, host, CMD_LOOP_START)
    recs, end = [], time.monotonic() + timeout_s
    sock.settimeout(0.05)
    while time.monotonic() < end:
        try:
            data, _ = sock.recvfrom(2048)
        except socket.timeout:
            continue
        r = parse(data)
        if r:
            recs.append(r)
            if r["irq"] & IRQ_PACKET_DONE:
                break
    # capture spans out_delay + out_len samples from replay start
    rest = (out_delay + out_len) / FS - (timeout_s - max(end - time.monotonic(), 0))
    time.sleep(max(rest, 0) + 0.01)
    return recs, out_read(sock, host, out_len)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("windows", type=Path)
    ap.add_argument("--packets", type=int, default=10)
    ap.add_argument("--sf", type=int, default=7)
    ap.add_argument("--bw", type=int, choices=(125, 250), default=250)
    ap.add_argument("--snr", type=float, help="add host AWGN to this in-band SNR first")
    ap.add_argument("--preroll", type=int, default=2048)
    ap.add_argument("--gap", type=int, default=32768)
    ap.add_argument("--out-delay", type=int, default=0, help="output samples skipped after replay start")
    ap.add_argument("--out-len", type=int, default=OUT_DEPTH)
    ap.add_argument("--peak", type=float, default=64.0)
    ap.add_argument("--host", default="192.168.10.2")
    ap.add_argument("--save", type=Path, help="directory for in/out .npy pairs")
    ap.add_argument("--csv", type=Path, default=Path("out_symbol_check.csv"))
    a = ap.parse_args()

    files = sorted(a.windows.glob("pkt*.npy"))[:a.packets]
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("0.0.0.0", 5006))
    send(sock, a.host, CMD_LOOP_STOP); time.sleep(0.02)
    chip_cfg(sock, a.host, a.sf, a.bw)
    if a.save:
        a.save.mkdir(parents=True, exist_ok=True)
    rows = []
    try:
        for k, f in enumerate(files):
            x = np.load(f).astype(float); x = x[:, 0] + 1j * x[:, 1]
            xref = x.copy() if a.snr is not None else None
            if a.snr is not None:
                x, *_ = add_awgn(x, a.preroll, a.bw * 1e3, a.snr, np.random.default_rng(k))
            iq = to_int8(x, a.peak)
            xin = iq[:, 0].astype(float) + 1j * iq[:, 1]
            recs, xout = run_one(sock, a.host, iq, a.gap, a.out_delay, a.out_len,
                                 (len(iq) + a.gap) / FS + 1.0)
            lk = next((r for r in recs if r["irq"] & IRQ_CORR_LOCK), None)
            tr = next((r for r in recs if r["irq"] & IRQ_TRAINING_DONE), None)
            dn = next((r for r in recs if r["irq"] & IRQ_PACKET_DONE), None)
            c = lora_sym.compare(xin, xout, a.sf, a.bw * 1e3, xref)
            if a.save:
                np.save(a.save / f"in{k:04d}.npy", xin); np.save(a.save / f"out{k:04d}.npy", xout)
            row = dict(pkt=k, file=f.name, lock=bool(lk), training_done=bool(tr),
                       packet_status=dn["packet_status"] if dn else "",
                       out_rms=round(float(np.sqrt(np.mean(np.abs(xout) ** 2))), 1),
                       **{kk: c.get(kk, "") for kk in ("ok", "error", "lag", "gain_db", "n_sym",
                                                         "mismatches", "gross", "first_gross",
                                                         "sharp_in", "sharp_out", "residual_snr_db",
                                                         "gross_in_vs_ref", "gross_out_vs_ref",
                                                         "truncated")},
                       sym_in=json.dumps(c.get("sym_in", [])), sym_out=json.dumps(c.get("sym_out", [])))
            rows.append(row)
            vs = ("" if xref is None else
                  f"err in/out vs clean {row['gross_in_vs_ref']}/{row['gross_out_vs_ref']} ")
            print(f"pkt {k:3d} lock={'Y' if lk else 'N'} lag={row['lag']} gain={row['gain_db']} dB "
                  f"sym={row['n_sym']} mism={row['mismatches']} gross={row['gross']} "
                  f"sharp {row['sharp_in']}->{row['sharp_out']} resid={row['residual_snr_db']} dB {vs}"
                  f"{row['error'] or ''}{' TRUNC' if row['truncated'] else ''}", flush=True)
    finally:
        send(sock, a.host, CMD_LOOP_STOP)
        if rows:
            with a.csv.open("w", newline="") as fh:
                wr = csv.DictWriter(fh, fieldnames=rows[0].keys()); wr.writeheader(); wr.writerows(rows)
            g = sum(1 for r in rows if r["ok"] and r["gross"] == 0)
            print(f"{g}/{len(rows)} packets with every symbol within 1 bin -> {a.csv}")


if __name__ == "__main__":
    main()
