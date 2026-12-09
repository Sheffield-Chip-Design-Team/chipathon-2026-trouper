#!/usr/bin/env python3
"""Synthetic SF x BW x preamble-length sweep through the bench chip.

Generates ideal LoRa packets at 500 kS/s (P up-chirp preamble, 2 sync-word
symbols, 2.25 down-chirp SFD, random payload) with host AWGN at a set in-band
SNR, replays each once through trouper_top (BRAM injector, <= 16384 samples)
and checks lock / TRAINING_DONE / PACKET_DONE status plus the remod output's
symbols against the clean reference (lora_sym.compare).

Configs whose packet does not fit the BRAM window are reported as SKIP (they
need the DDR replay path).
"""
import argparse, csv, json, socket, sys, time
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rf_to_fpga import add_awgn, to_int8, chip_cfg, send, CMD_LOOP_STOP, FS, CMD_REG_WRITE  # noqa: E402
from rf_to_fpga import IRQ_CORR_LOCK, IRQ_TRAINING_DONE, IRQ_PACKET_DONE  # noqa: E402
from out_symbol_check import run_one, out_arm, out_read, OUT_DEPTH  # noqa: E402
from rf_to_fpga import configure, drain, parse, CMD_LOOP_CONFIG, CMD_LOOP_START  # noqa: E402
import ddr_io  # noqa: E402
import lora_sym  # noqa: E402
import struct  # noqa: E402

MAX_WIN = 16384


def chirp_os(N, os_, up=True, shift=0):
    """One chirp of N chips at os_ samples/chip, cyclically shifted by `shift` chips."""
    n = np.arange(N * os_) / os_
    k = (n + shift) % N
    ph = np.pi * (k * k / N - k)
    return np.exp(1j * ph) if up else np.exp(-1j * ph)


def packet(sf, bw, pre_syms, n_pay, rng, sync=(8, 16)):
    N, os_ = 1 << sf, FS // (bw * 1000)
    parts = [chirp_os(N, os_) for _ in range(pre_syms)]
    parts += [chirp_os(N, os_, shift=s) for s in sync]
    dn = chirp_os(N, os_, up=False)
    parts += [dn, dn, dn[:len(dn) // 4]]
    pay = rng.integers(0, N, n_pay)
    parts += [chirp_os(N, os_, shift=int(s)) for s in pay]
    return np.concatenate(parts), pay


def window(sf, bw, pre_syms, preroll, snr, rng, max_pay=20, tail_syms=1, max_win=MAX_WIN):
    M = (1 << sf) * (FS // (bw * 1000))
    room = max_win - preroll - tail_syms * M
    n_pay = min(max_pay, int(room // M - pre_syms - 4.25))
    if n_pay < 4:
        return None
    p, pay = packet(sf, bw, pre_syms, n_pay, rng)
    clean = np.zeros(preroll + len(p) + tail_syms * M, complex)
    clean[preroll:preroll + len(p)] = p * 40.0
    noisy, *_ = add_awgn(clean, preroll, bw * 1e3, snr, rng)
    window.last = dict(pay=pay, pre_start=preroll, pay_start=preroll + int((pre_syms + 4.25) * M))
    return clean, noisy, n_pay, M


def known_check(xin, xout, lag, sf, bw, info):
    """Dechirp payload symbols at their generated positions (no blind sync)."""
    N = 1 << sf
    os_ = FS // (bw * 1000)
    yi = lora_sym.to_chip_rate(xin, bw * 1e3)[0]
    yo = lora_sym.to_chip_rate(xout[lag:], bw * 1e3)[0]
    dn = np.conj(lora_sym.chirp(N))
    p0 = info["pre_start"] // os_ + N          # 2nd preamble symbol
    b_pre = lora_sym.dechirp_peaks(yi, [p0], dn, N)[0][0]
    st = [info["pay_start"] // os_ + i * N for i in range(len(info["pay"]))]
    def syms(y):
        return [(k - b_pre) % N for k, _ in lora_sym.dechirp_peaks(y, st, dn, N)]
    si, so = syms(yi), syms(yo)
    ref = [int(v) for v in info["pay"]]
    d = lambda u, v: min((u - v) % N, (v - u) % N) > 1
    off = (si[0] - ref[0]) % N if si else 0     # generator vs demod bin convention
    ref = [(r + off) % N for r in ref]
    return dict(n=len(so), err_in=sum(d(u, v) for u, v in zip(ref, si)),
                err_out=sum(d(u, v) for u, v in zip(ref, so)),
                first_bad=next((i for i, (u, v) in enumerate(zip(ref, so)) if d(u, v)), ""))


def one_pass(sock, host, gap, n_win, out_delay):
    """Replay the loaded (DDR) window once; output capture from out_delay."""
    drain(sock)
    out_arm(sock, host, out_delay, OUT_DEPTH)
    send(sock, host, CMD_LOOP_CONFIG, struct.pack(">IB", gap, 0x2)); time.sleep(0.003)
    drain(sock)
    t0 = time.monotonic()
    send(sock, host, CMD_LOOP_START)
    recs, end = [], t0 + (n_win + gap) / FS + 1.0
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
    rest = t0 + (out_delay + OUT_DEPTH) / FS + 0.02 - time.monotonic()
    time.sleep(max(rest, 0))
    return recs, out_read(sock, host, OUT_DEPTH)


def run_ddr(sock, host, iq, xin, gap, M, log=print):
    """DDR-sourced replay; the 16k output capture is stitched over repeated passes."""
    ddr_io.upload(sock, host, iq, progress=False)
    ddr_io.verify(sock, host, iq)
    configure(sock, host, 1, 1, 0.0, 0.0, 0); time.sleep(0.005)
    ddr_io.config(sock, host, len(iq))
    o0 = max(0, 9 * M + 1500 - 2048)
    recs, seg = one_pass(sock, host, gap, len(iq), o0)
    D, _ = lora_sym.align(xin[:OUT_DEPTH], seg)
    lag = o0 + D
    xout = np.zeros(lag + len(iq), complex)
    xout[o0:o0 + OUT_DEPTH] = seg[:len(xout) - o0]
    pos, nseg = o0 + OUT_DEPTH, 1
    while True:
        while pos < len(xout):
            _, seg = one_pass(sock, host, gap, len(iq), pos)
            n = min(OUT_DEPTH, len(xout) - pos)
            xout[pos:pos + n] = seg[:n]
            pos += OUT_DEPTH; nseg += 1
        # the first-chunk lag is ambiguous by whole symbols (identical preamble
        # chirps); re-align on the whole packet, whose random payload is unique
        lag, _ = lora_sym.align(xin, xout)
        if lag + len(iq) <= len(xout):
            break
        xout = np.concatenate([xout, np.zeros(lag + len(iq) - len(xout), complex)])
    st, fetched = ddr_io.status(sock, host)
    if st & 0x6:
        log(f"  WARNING DDR_STATUS 0x{st:08x} underrun/axi err")
    return recs, xout, lag, nseg, st


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--sf", default="7,8")
    ap.add_argument("--bw", default="250,125")
    ap.add_argument("--pre", default="6,8,12,16")
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--snr", type=float, default=20.0)
    ap.add_argument("--preroll", type=int, default=2048)
    ap.add_argument("--peak", type=float, default=64.0)
    ap.add_argument("--host", default="192.168.10.2")
    ap.add_argument("--csv", type=Path, default=Path("rf_results/synth_sweep.csv"))
    ap.add_argument("--save", type=Path)
    ap.add_argument("--timeout-syms", type=int, help="PKT_TIMEOUT_SYMS (0x0B) to program")
    ap.add_argument("--max-pay", type=int, default=20)
    ap.add_argument("--ddr", action="store_true", help="source from DDR (any window length)")
    ap.add_argument("--grid-jitter", action="store_true",
                    help="random 0..M-1 extra preroll per packet (sweeps arrival vs SC symbol grid)")
    a = ap.parse_args()

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("0.0.0.0", 5006))
    send(sock, a.host, CMD_LOOP_STOP); time.sleep(0.2)
    rows, rng = [], np.random.default_rng(1)
    if a.save:
        a.save.mkdir(parents=True, exist_ok=True)
    try:
        for sf in map(int, a.sf.split(",")):
            for bw in map(int, a.bw.split(",")):
                send(sock, a.host, CMD_LOOP_STOP); time.sleep(0.2)
                chip_cfg(sock, a.host, sf, bw)
                if a.timeout_syms is not None:
                    for ad, v in ((0x1A, 1), (0x0B, a.timeout_syms), (0x1A, 0)):
                        send(sock, a.host, CMD_REG_WRITE, bytes((ad, v))); time.sleep(0.01)
                for P in map(int, a.pre.split(",")):
                    for rep in range(a.reps):
                        M0 = (1 << sf) * (FS // (bw * 1000))
                        jit = int(rng.integers(M0)) if a.grid_jitter else 0
                        w = window(sf, bw, P, a.preroll + jit, a.snr, rng, max_pay=a.max_pay,
                                   max_win=(1 << 24) if a.ddr else MAX_WIN)
                        tag = f"SF{sf}/BW{bw}/Pre{P}#{rep}"
                        if w is None:
                            print(f"{tag:22s} SKIP (needs DDR)", flush=True)
                            rows.append(dict(sf=sf, bw=bw, pre=P, rep=rep, skip=True))
                            break
                        clean, noisy, n_pay, M = w
                        iq = to_int8(noisy, a.peak)
                        xin = iq[:, 0].astype(float) + 1j * iq[:, 1]
                        # replay output lags the input by ~training + REPLAY_DELAY;
                        # start the capture a few symbols early so the packet fits
                        # measured lag = 9*M + REPLAY_DELAY(1500) + ~20 (SF7/SF8 bench)
                        gap = max(32768, 100 * M)
                        if a.ddr:
                            t0 = time.monotonic()
                            recs, xout, lag0, nseg, dst = run_ddr(sock, a.host, iq, xin, gap, M)
                            out_delay = 0
                        else:
                            out_delay = max(0, 9 * M + 1500 - 256)
                            recs, xout = run_one(sock, a.host, iq, gap, out_delay, OUT_DEPTH,
                                                 (len(iq) + gap) / FS + 1.0)
                        ev = lambda m: next((r for r in recs if r["irq"] & m), None)
                        lk, tr, dn = ev(IRQ_CORR_LOCK), ev(IRQ_TRAINING_DONE), ev(IRQ_PACKET_DONE)
                        info = window.last
                        if a.ddr:
                            c = {}
                            lag = lag0
                            k = known_check(xin, xout, lag, sf, bw, info)
                            c.update(n_sym=k["n"], gross_out_vs_ref=k["err_out"], gross_in_vs_ref=k["err_in"],
                                     sym_ref=[], sym_out=[], first_bad=k["first_bad"])
                        else:
                            c = lora_sym.compare(xin, xout, sf, bw * 1e3, clean)
                            lag = c.get("lag")
                        row = dict(sf=sf, bw=bw, pre=P, rep=rep, skip=False, M=M, n_pay=n_pay, jit=jit,
                                   lock=bool(lk), td=bool(tr), pd=bool(dn),
                                   lock_to_td=(tr["sample_count"] - lk["sample_count"]) if lk and tr else "",
                                   lock_to_pd=(dn["sample_count"] - lk["sample_count"]) if lk and dn else "",
                                   n_acc=tr["n_acc"] if tr else "",
                                   status=dn["packet_status"] if dn else "",
                                   lag=(lag + out_delay) if lag is not None else "",
                                   n_sym=c.get("n_sym", ""), gross_out=c.get("gross_out_vs_ref", ""),
                                   first_bad=next((i for i, (u, v) in enumerate(zip(c.get("sym_ref", []), c.get("sym_out", [])))
                                                   if min((u - v) % (1 << sf), (v - u) % (1 << sf)) > 1), c.get("first_bad", "")),
                                   gross_in=c.get("gross_in_vs_ref", ""),
                                   resid_db=c.get("residual_snr_db", ""),
                                   err=c.get("error") or "", trunc=bool(c.get("truncated")))
                        rows.append(row)
                        if a.save:
                            np.save(a.save / f"sf{sf}_bw{bw}_p{P}_{rep}_in.npy", xin)
                            np.save(a.save / f"sf{sf}_bw{bw}_p{P}_{rep}_out.npy", xout)
                        print(f"{tag:22s} jit={jit:4d} lock={'Y' if lk else 'N'} td={'Y' if tr else 'N'}"
                              f"(n_acc {row['n_acc']}) st={row['status']} l->td {row['lock_to_td']} l->pd {row['lock_to_pd']} lag={row['lag']} "
                              f"sym={row['n_sym']}/{n_pay} err in/out {row['gross_in']}/{row['gross_out']} first_bad={row['first_bad']} "
                              f"resid={row['resid_db']} {row['err']}{' TRUNC' if row['trunc'] else ''}",
                              flush=True)
    finally:
        send(sock, a.host, CMD_LOOP_STOP)
        if a.ddr:
            try:
                ddr_io.config(sock, a.host, 0, src=False)
            except (TimeoutError, RuntimeError):
                pass
        if rows:
            keys = sorted({k for r in rows for k in r}, key=lambda k: list(rows[-1]).index(k)
                          if k in rows[-1] else 99)
            a.csv.parent.mkdir(parents=True, exist_ok=True)
            with a.csv.open("w", newline="") as fh:
                wr = csv.DictWriter(fh, fieldnames=keys); wr.writeheader(); wr.writerows(rows)
            print(f"-> {a.csv}")


if __name__ == "__main__":
    main()
