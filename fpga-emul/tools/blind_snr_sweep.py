#!/usr/bin/env python3
"""Stage 2 blind-combining gain on the bench: symbol errors vs SNR, chip
blind mode vs one antenna, from four independent noisy streams.

Needs the DDR_REPLAY=1 BENCH_CLK image with the injector QUAD mode
(DDR_CTRL[3]) and OUT_AT capture trigger (OUT_CTRL[1], 0x98), and firmware
with CMD_BLIND_* and the QUAD / OUT_AT command fields.

Per SNR point the host builds one long stimulus: N synthetic LoRa packets
(random payload) spaced --spacing symbols apart, each with its own per-antenna
channel h (random-phase unit gains for --channel awgn, CN(0,1) for rayleigh)
and independent complex white noise on every antenna at the given in-band
SNR per branch (E|h|^2 = 1). The four streams go to DDR interleaved, the
injector loops them with unity coefficients and no noise of its own.

Modes, both on the same stimulus:
  blind  -- BLIND_EN, firmware eigenvector of the last K blocks, W per block;
  single -- RX_HOLD=1 (no lock), so the chip passes antenna 0 through bypass.
The combined output (remod -> CIC /64) of each packet's payload is captured
with OUT_AT, back to back while the stimulus loops, aligned to the clean
reference and dechirped at the known symbol positions. A symbol error is a
peak more than 1 bin from the reference (the tools' usual 'gross' rule).

Host-side references on the very same int8 streams (no chip): antenna 0
alone and genie MRC with the true h. chip single vs host ant0 shows what
the chip path costs; chip blind vs genie MRC is the blind loss.
"""
import argparse, csv, json, socket, struct, sys, time
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rf_to_fpga import chip_cfg, send, drain, CMD_LOOP_CONFIG, CMD_LOOP_START, CMD_LOOP_STOP, CMD_REG_WRITE  # noqa: E402
from run_replay_sweep import CMD_CONFIG  # noqa: E402
from synth_sweep import packet  # noqa: E402
from out_symbol_check import out_read, OUT_DEPTH, CMD_OUT_ARM  # noqa: E402
from blind_bench import CMD_BLIND_CONFIG, CMD_BLIND_START, CMD_BLIND_STOP, parse as parse_blind  # noqa: E402
import ddr_io  # noqa: E402
import lora_sym  # noqa: E402

FS = 500_000
CMD_STIM_START = 29
REG_RX_HOLD = 0x1A
LEAD = 512            # reference starts this many samples before the payload
OUT_LEAD = 768        # capture opens this many samples before the payload (+ latency),
                      # i.e. 256 before the reference, so align() finds lag ~256 >= 0


def make_stream(sf, bw, n_pkt, snr_db, channel, pre, pay, spacing, rms, rng, P=2, noise_db=(0, 0, 0, 0),
                int_db=None, int_sf=None, int_seed=7, fd=0.0):
    """noise_db: per-antenna noise power offsets (dB); snr_db is the SNR of a 0 dB antenna.
    fd: Doppler (Hz); > 0 makes each packet's channel time-varying (Jakes sum of
    sinusoids, 16 paths per antenna, own RNG, starting from the static draw's
    statistics); genie MRC then tracks the true h(t).
    int_db: if set, every packet gets an overlapping interferer from another
    transmitter (own channel, power int_db relative to the wanted packet, SF
    int_sf or sf, random start overlapping the wanted packet). Interferer draws
    use their own RNG, so the wanted packets/noise match the int_db=None stream."""
    os_ = FS // (bw * 1000)
    M, N = (1 << sf) * os_, 1 << sf
    pkts = [packet(sf, bw, pre, pay, rng) for _ in range(n_pkt)]
    plen = len(pkts[0][0])
    slot = plen + spacing * M
    T = n_pkt * slot
    T += (-T) % P            # whole blocks (P even): the W-switch phase repeats every pass
    snr = 10 ** (snr_db / 10)
    nvar = FS / (bw * 1e3) / snr                     # per unit signal power
    A = rms / np.sqrt(1 + nvar)
    s = np.zeros(T, complex)
    h = np.zeros((n_pkt, 4), complex)
    x = np.zeros((4, T), complex)
    info = []
    for j, (p, sym) in enumerate(pkts):
        st = j * slot + (spacing * M) // 2 + int(rng.integers(0, M))
        if channel == "awgn":
            h[j] = np.exp(2j * np.pi * rng.random(4))
        else:
            h[j] = (rng.normal(size=4) + 1j * rng.normal(size=4)) / np.sqrt(2)
        s[st:st + plen] = p
        if fd > 0:
            if j == 0:
                drng = np.random.default_rng(4242 + n_pkt)
                ht = []
            t = np.arange(plen) / FS
            L = 16
            th = drng.uniform(0, 2 * np.pi, (4, L)); ph = drng.uniform(0, 2 * np.pi, (4, L))
            hj = np.exp(1j * (2 * np.pi * fd * np.cos(th)[..., None] * t + ph[..., None])).sum(1) / np.sqrt(L)
            ht.append(hj)
            h[j] = hj[:, plen // 2]
            x[:, st:st + plen] += A * hj * p[None, :]
        else:
            x[:, st:st + plen] += A * h[j][:, None] * p[None, :]
        info.append(dict(start=st, pay_start=st + int(round((pre + 4.25) * M)), sym=[int(v) for v in sym]))
    s2, h2, info2 = np.zeros(T, complex), np.zeros((n_pkt, 4), complex), []
    if int_db is not None:
        irng = np.random.default_rng(int_seed * 7919 + n_pkt)
        isf = int_sf or sf
        ai = A * 10 ** (int_db / 20)
        Mi = (1 << isf) * os_
        for j in range(n_pkt):
            p2, sym2 = packet(isf, bw, pre, pay, irng)
            st0 = info[j]["start"] + int(irng.integers(-len(p2) // 2, plen // 2))
            idx = (st0 + np.arange(len(p2))) % T
            if channel == "awgn":
                h2[j] = np.exp(2j * np.pi * irng.random(4))
            else:
                h2[j] = (irng.normal(size=4) + 1j * irng.normal(size=4)) / np.sqrt(2)
            x[:, idx] += ai * h2[j][:, None] * p2[None, :]
            s2[idx] += ai * p2
            info2.append(dict(start=st0 % T, pay_start=(st0 + int(round((pre + 4.25) * Mi))) % T,
                              sym=[int(v) for v in sym2], sf=isf))
    nscale = 10 ** (np.asarray(noise_db, float) / 10)          # per-antenna noise power factor
    x += np.sqrt(A * A * nvar * nscale / 2)[:, None] * (rng.normal(size=(4, T)) + 1j * rng.normal(size=(4, T)))
    q = np.stack([np.clip(np.rint(x.real), -127, 127), np.clip(np.rint(x.imag), -127, 127)], -1).astype(np.int8)
    clip = float(np.mean(np.abs(np.concatenate([x.real.ravel(), x.imag.ravel()])) > 127))
    iq4 = np.ascontiguousarray(q.transpose(1, 0, 2))   # (T, 4, 2): antenna-interleaved
    return dict(iq4=iq4, s=A * s, h=h, info=info, T=T, M=M, N=N, A=A, clip=clip, nscale=nscale,
                ht=ht if fd > 0 else None,
                s2=s2, h2=h2, info2=info2, nvar=nvar, int_db=int_db)


def demod(y_out, ref, lag, n_sym, M, N, bw):
    """Symbols of y_out (aligned by lag) vs ref at LEAD + i*M."""
    yo, os_ = lora_sym.to_chip_rate(y_out[lag:], bw * 1e3)
    yr, _ = lora_sym.to_chip_rate(ref, bw * 1e3)
    dn = np.conj(lora_sym.chirp(N))
    st = [(LEAD + i * M) // os_ for i in range(n_sym)]
    po = [k for k, _ in lora_sym.dechirp_peaks(yo, st, dn, N)]
    pr = [k for k, _ in lora_sym.dechirp_peaks(yr, st, dn, N)]
    n = min(len(po), len(pr))
    return [min((a - b) % N, (b - a) % N) > 1 for a, b in zip(po[:n], pr[:n])]


def arm_at(sock, host, at, n):
    """OUT_AT arm; returns the SAMPLE_COUNT the firmware saw while arming."""
    return ddr_io._cmd_ack(sock, host, CMD_OUT_ARM, struct.pack(">IHI", 0, n, at), 0)


def switch_phase(sock, lag, P, n=12, timeout=2.0, ext_off=None):
    """Median W-write SAMPLE_COUNT mod P from the firmware's block records."""
    ph, end = [], time.monotonic() + timeout
    sock.settimeout(0.1)
    while len(ph) < n and time.monotonic() < end:
        try:
            d, _ = sock.recvfrom(2048)
        except socket.timeout:
            continue
        r = parse_blind(d)
        if r and r["seq"] > 2:
            # lag 1: W written after compute (s_w); lag 2: first thing in the gap
            if ext_off is not None:          # external host: firmware IRQ-edge stamp + host W delay
                t = r["s_irq"] + ext_off
            else:
                t = r["s_w"] if lag == 1 and r["s_w"] else r["s_irq"] + 20
            ph.append(t % P)
    return int(np.median(ph)) if ph else None


def capture_all(sock, host, st, lat, n_sym, bw, warm_passes, log):
    """Capture every packet's payload once (any pass >= warm_passes)."""
    T, M = st["T"], st["M"]
    span = (OUT_LEAD - LEAD) + LEAD + n_sym * M + 384
    cap = min(OUT_DEPTH, span)
    todo = set(range(len(st["info"])))
    res, cur, t_cur = {}, 0, time.monotonic()
    tries = 0
    while todo and tries < 20 * len(st["info"]):
        tries += 1
        guess = cur + int((time.monotonic() - t_cur) * FS) + 25_000
        best = None
        for j in todo:
            base = st["info"][j]["pay_start"] - OUT_LEAD + lat
            p = max(warm_passes, -(-(guess - base) // T))
            at = p * T + base
            if best is None or at < best[0]:
                best = (at, j)
        at, j = best
        cur = arm_at(sock, host, at, cap); t_cur = time.monotonic()
        if cur >= at - 200:
            continue                                   # too late, pick again
        time.sleep((at + cap - cur) / FS + 0.03)
        y = out_read(sock, host, cap)
        ps = st["info"][j]["pay_start"]
        ref = st["s"][ps - LEAD: ps - LEAD + cap + LEAD]
        D, _ = lora_sym.align(ref, y)
        res[j] = (y, D)
        todo.discard(j)
    if todo:
        log(f"  WARNING: {len(todo)} packets not captured")
    # latency is constant: use the modal alignment for every packet
    lags = [D for _, D in res.values()]
    vals, cnt = np.unique(lags, return_counts=True)
    lag0 = int(vals[np.argmax(cnt)])
    out = {}
    for j, (y, D) in res.items():
        ps = st["info"][j]["pay_start"]
        ref = st["s"][ps - LEAD: ps - LEAD + len(y) + LEAD]
        # y[n + lag0] ~ ref[n] (lag0 = OUT_LEAD - LEAD + latency error)
        out[j] = demod(y, ref, lag0, n_sym, M, st["N"], bw)
    return out, lag0, float(np.mean(np.array(lags) == lag0))


def host_refs(st, n_sym, bw, which="wanted"):
    """antenna 0 alone, genie MRC (conj(h)/sigma^2) and, with an interferer,
    genie MMSE (conj(R^-1 h), R = noise + interferer covariance) on the int8
    streams (no chip). which="interferer" scores the interferer packets (same SF)."""
    x = st["iq4"][..., 0].astype(float) + 1j * st["iq4"][..., 1]
    M, N, T = st["M"], st["N"], st["T"]
    ns = st.get("nscale", np.ones(4))
    r = dict(ant0=[0, 0], mrc=[0, 0], mmse=[0, 0])
    mine, other = (("s", "h", "info"), ("s2", "h2")) if which == "wanted" else (("s2", "h2", "info2"), ("s", "h"))
    for j, inf in enumerate(st[mine[2]]):
        idx = (inf["pay_start"] - LEAD + np.arange(LEAD + n_sym * M + 512)) % T
        ref = st[mine[0]][idx]
        h, hi = st[mine[1]][j], st[other[1]][j]
        Rn = np.diag(ns * st["A"] ** 2 * st.get("nvar", 1.0))
        if st.get("int_db") is not None:
            pi_ = st["A"] ** 2 * 10 ** ((st["int_db"] if which == "wanted" else -st["int_db"]) / 10)
            R = Rn + pi_ * np.outer(hi, np.conj(hi))
        else:
            R = Rn
        for name, w in (("mrc", np.conj(h) / ns), ("mmse", np.conj(np.linalg.solve(R, h)))):
            if st.get("ht") is not None and which == "wanted":     # time-varying: track h(t)
                hv = np.zeros((len(idx), 4), complex) + h
                off = (idx - inf["start"]) % T
                ok = off < st["ht"][j].shape[1]
                hv[ok] = st["ht"][j][:, off[ok]].T
                y = np.sum(x[idx] * np.conj(hv) / ns, 1)
            else:
                y = x[idx] @ w
            f = demod(y, ref, 0, n_sym, M, N, bw)
            r[name][0] += len(f); r[name][1] += sum(f)
        f = demod(x[idx, 0], ref, 0, n_sym, M, N, bw)
        r["ant0"][0] += len(f); r["ant0"][1] += sum(f)
    return r


def run_mode(sock, a, st, mode, log):
    if not a.ext_host:
        send(sock, a.host, CMD_BLIND_STOP); time.sleep(0.02)
    send(sock, a.host, CMD_LOOP_STOP); time.sleep(0.02)
    body = struct.pack(">HH", 1, 1) + struct.pack(">hh", 32767, 0) * 4 + bytes(4)
    send(sock, a.host, CMD_CONFIG, body); time.sleep(0.005)
    ddr_io.config(sock, a.host, st["T"], quad=True)
    send(sock, a.host, CMD_LOOP_CONFIG, struct.pack(">IB", 0, 0x1)); time.sleep(0.005)
    P = (a.win + 1) * st["M"]
    if a.ext_host:
        # the RPi owns the chip (SW0 up) and runs tools/pi_blind_host.py with the
        # same --sf/--bw/--win/--k/--lag; we only drive stimulus + capture
        units = a.lag * P // 64
        drain(sock)
        send(sock, a.host, CMD_STIM_START)
        lat = units * 64 + 15
        warm = max(1, -(-(a.k + 2) * P // st["T"]))
        psi = switch_phase(sock, a.lag, P, ext_off=a.ext_w_offset)
    elif mode == "blind":
        units = a.lag * P // 64
        send(sock, a.host, CMD_BLIND_CONFIG, struct.pack(">BBBBH", a.win, 1 | (2 if a.no_shift else 0), a.k, a.lag, units)); time.sleep(0.005)
        drain(sock)
        send(sock, a.host, CMD_BLIND_START)
        psi = switch_phase(sock, a.lag, P)
        lat = units * 64 + 15
        warm = max(1, -(-(a.k + 2) * P // st["T"]))
    else:
        send(sock, a.host, CMD_REG_WRITE, bytes((REG_RX_HOLD, 1))); time.sleep(0.01)
        drain(sock)
        send(sock, a.host, CMD_LOOP_START)
        lat, warm, psi = 15, 0, None
    time.sleep(0.05)
    try:
        out, lag0, agree = capture_all(sock, a.host, st, lat, a.pay, a.bw, warm, log)
    finally:
        send(sock, a.host, CMD_LOOP_STOP if (a.ext_host or mode != "blind") else CMD_BLIND_STOP)
        time.sleep(0.02)
        if mode != "blind" and not a.ext_host:
            send(sock, a.host, CMD_REG_WRITE, bytes((REG_RX_HOLD, 0))); time.sleep(0.01)
    st_ddr, _ = ddr_io.status(sock, a.host)
    n = sum(len(f) for f in out.values()); e = sum(sum(f) for f in out.values())
    per = sum(1 for f in out.values() if any(f)) / max(1, len(out))
    r = dict(sym=n, err=e, ser=e / max(1, n), per=per, pkts=len(out), lag=lag0,
             lag_agree=round(agree, 3), ddr_status=st_ddr, w_switch_phase=psi)
    if psi is not None:
        # symbols whose input span contains the W switch (input phase psi mod P)
        sx = [0, 0]; cl = [0, 0]
        for j, f in out.items():
            ps = st["info"][j]["pay_start"]
            for i, bad in enumerate(f):
                hit = (psi - (ps + i * st["M"])) % P < st["M"]
                (sx if hit else cl)[0] += 1
                (sx if hit else cl)[1] += int(bad)
        r.update(straddle_sym=sx[0], straddle_err=sx[1], clean_sym=cl[0], clean_err=cl[1])
    return r


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--sf", type=int, default=7)
    ap.add_argument("--bw", type=int, choices=(125, 250), default=250)
    ap.add_argument("--snrs", help="comma list of per-branch in-band SNR dB (default: SF-scaled range)")
    ap.add_argument("--channel", choices=("awgn", "rayleigh"), default="rayleigh")
    ap.add_argument("--packets", type=int, default=40)
    ap.add_argument("--pre", type=int, default=8)
    ap.add_argument("--pay", type=int, default=16, help="payload symbols checked")
    ap.add_argument("--spacing", type=int, default=80, help="idle symbols between packets")
    ap.add_argument("--rms", type=float, default=16.0, help="per-branch int8 rms")
    ap.add_argument("--win", type=int, default=8)
    ap.add_argument("--k", type=int, default=4)
    ap.add_argument("--lag", type=int, choices=(1, 2), default=2)
    ap.add_argument("--modes", default="single,blind")
    ap.add_argument("--ext-host", action="store_true",
                    help="RPi is the chip host (SW0 up, tools/pi_blind_host.py running); blind mode only")
    ap.add_argument("--ext-w-offset", type=int, default=33,
                    help="--ext-host: samples from the IRQ edge to the Pi's W write (pi log w_us / 2 + poll)")
    ap.add_argument("--noise-db", default="0,0,0,0", help="per-antenna noise offsets dB (SNR = 0 dB antenna)")
    ap.add_argument("--no-shift", action="store_true", help="firmware plain power iteration (no min-diag shift)")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--host", default="192.168.10.2")
    ap.add_argument("--out", type=Path, default=Path("blind_snr_sweep.json"))
    a = ap.parse_args()
    M = (1 << a.sf) * (FS // (a.bw * 1000))
    a.pay = min(a.pay, (OUT_DEPTH - OUT_LEAD - 512) // M)
    if a.lag * (a.win + 1) * M > 32768:
        ap.error("blind delay exceeds the bench PSRAM model (32768 samples); use --lag 1 or a lower SF")
    if a.snrs:
        snrs = [float(v) for v in a.snrs.split(",")]
    else:
        lo = -16.0 - 2.5 * (a.sf - 7)
        snrs = [lo + 2.0 * i for i in range(8)]
    modes = ["blind"] if a.ext_host else a.modes.split(",")

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("0.0.0.0", 5006))
    if not a.ext_host:
        chip_cfg(sock, a.host, a.sf, a.bw)
    rows = []
    log = lambda m: print(m, flush=True)
    for i, snr in enumerate(snrs):
        rng = np.random.default_rng(a.seed * 1000 + i)
        st = make_stream(a.sf, a.bw, a.packets, snr, a.channel, a.pre, a.pay, a.spacing, a.rms, rng,
                         P=(a.win + 1) * M, noise_db=[float(v) for v in a.noise_db.split(",")])
        log(f"SNR {snr:+.1f} dB: {st['T']} samples x4 ({st['T'] * 8 / 1e6:.1f} MB), clip {st['clip']:.1e}")
        drain(sock)
        ddr_io.upload(sock, a.host, st["iq4"].reshape(-1, 2), progress=False)
        hr = host_refs(st, a.pay, a.bw)
        row = dict(sf=a.sf, bw=a.bw, channel=a.channel, snr_db=snr, packets=a.packets, pay=a.pay,
                   host_ant0_ser=hr["ant0"][1] / max(1, hr["ant0"][0]),
                   host_mrc_ser=hr["mrc"][1] / max(1, hr["mrc"][0]))
        for m in modes:
            r = run_mode(sock, a, st, m, log)
            row.update({f"{m}_{k}": v for k, v in r.items()})
        rows.append(row)
        log("  " + "  ".join(f"{m}: SER {row[f'{m}_ser']:.3f} PER {row[f'{m}_per']:.2f} lag {row[f'{m}_lag']} "
                             f"(agree {row[f'{m}_lag_agree']})" for m in modes)
            + f"  | host ant0 {row['host_ant0_ser']:.3f} genie MRC {row['host_mrc_ser']:.3f}"
            + (f"  | blind err straddling W switch {row['blind_straddle_err']}/{row['blind_straddle_sym']}"
               f" vs other {row['blind_clean_err']}/{row['blind_clean_sym']}" if 'blind_straddle_sym' in row else ""))
        a.out.write_text(json.dumps(dict(cfg={k: str(v) for k, v in vars(a).items()}, rows=rows), indent=1))
    with a.out.with_suffix(".csv").open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=rows[0].keys()); w.writeheader(); w.writerows(rows)
    print(f"-> {a.out}")


if __name__ == "__main__":
    main()
