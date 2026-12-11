#!/usr/bin/env python3
"""Blind block combining (BLIND_EN, 0x27[4]) on the no-AFE bench.

Loops one synthetic LoRa window through the BRAM injector with a distinct
complex gain per antenna (CHn_COEFF), puts trouper_top in blind mode and lets
the bench firmware play the host: every block IRQ it reads Z over the chip's
real host SPI, sums the last K blocks, computes the eigenvector and writes W
with no W_COMMIT (sw/main.c, CMD_BLIND_*). One PKT_BLIND record per block.

Checks, with no reference model of the chip:
  * gap deadline: TRAINING_STATUS.DONE (0x20[0]) is 1 only during the
    1-symbol gap, so the firmware reads it right after the in-gap SPI work
    (lag 2: W write + Z read; lag 1: Z read, then again after the W write).
    Any 0 = the deadline was missed;
  * block grid: IRQ-to-IRQ spacing is one period P = (W+1)*M samples (a
    missed IRQ shows up as ~2P) and N_ACC is constant;
  * weights: coherence |sum w_k h_k| / (|w||h|) against the programmed
    coefficients h (the combiner computes y = sum w_k x_k, so the right
    answer is w ~ conj(h)), on blocks that carry the packet;
  * optional --out-check: capture the combined output of a later pass and
    compare its LoRa symbols with the input (lora_sym.compare).

The bench noise caveat (fpga-emul/TODO.md): host AWGN is identical on all
four branches and the injector noise is not AWGN, so this measures timing,
replay integrity and weight correctness, not diversity gain.
"""
import argparse, json, socket, struct, sys, time
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rf_to_fpga import to_int8, chip_cfg, send, upload, drain, CMD_LOOP_CONFIG  # noqa: E402
from run_replay_sweep import CMD_CONFIG, q15  # noqa: E402
from synth_sweep import window  # noqa: E402
from out_symbol_check import out_arm, out_read, OUT_DEPTH  # noqa: E402
import lora_sym  # noqa: E402

FS = 500_000
CMD_BLIND_CONFIG, CMD_BLIND_START, CMD_BLIND_STOP = 26, 27, 28
PKT_BLIND = 8
REC_FMT = "<7I4B3sx48s16s"
REC_LEN = struct.calcsize(REC_FMT)     # 100


def parse(data):
    if len(data) < 12 + REC_LEN or data[:4] != b"LMIM" or data[4] != PKT_BLIND:
        return None
    (seq, s_irq, s_crit, s_w, t_crit, t_comp, loops, irq, st_crit, st_w, flags,
     nacc, z, w) = struct.unpack_from(REC_FMT, data, 12)
    return dict(seq=seq, s_irq=s_irq, s_crit=s_crit, s_w=s_w, t_crit=t_crit,
                t_compute=t_comp, loop_count=loops, irq=irq, st_crit=st_crit,
                st_w=st_w, flags=flags, n_acc=int.from_bytes(nacc, "big") & 0x3FFFF,
                z=z.hex(), w=w.hex())


def s24(b):
    v = int.from_bytes(b, "big")
    return v - (1 << 24) if v & 0x800000 else v


def w_complex(whex):
    b = bytes.fromhex(whex)
    return np.array([complex(int.from_bytes(b[4 * k:4 * k + 2], "big", signed=True),
                             int.from_bytes(b[4 * k + 2:4 * k + 4], "big", signed=True))
                     for k in range(4)])


def zdiag(zhex):
    b = bytes.fromhex(zhex)
    return [int.from_bytes(b[0x24 + 3 * k:0x27 + 3 * k], "big") for k in range(4)]


def coherence(w, h):
    den = np.linalg.norm(w) * np.linalg.norm(h)
    return float(abs(np.sum(w * h)) / den) if den else 0.0


def summarise(recs, a, h, P, M):
    out = dict(blocks=len(recs))
    if not recs:
        return out
    lost = (recs[-1]["seq"] - recs[0]["seq"] + 1) - len(recs)
    crit_miss = [r["seq"] for r in recs if not r["st_crit"] & 1]
    w_miss = [r["seq"] for r in recs if a.lag == 1 and r["flags"] & 2 and not r["st_w"] & 1]
    d = np.diff([r["s_irq"] for r in recs]).astype(np.int64)
    d = d[np.diff([r["seq"] for r in recs]) == 1]
    late = np.array([r["s_crit"] - r["s_irq"] for r in recs])
    lat_w = np.array([r["s_w"] - r["s_irq"] for r in recs if r["s_w"]])
    nacc = sorted({r["n_acc"] for r in recs})
    tc = np.array([r["t_crit"] for r in recs]) / 100.0
    tcomp = np.array([r["t_compute"] for r in recs]) / 100.0
    # weight coherence on full-ring blocks whose own Z carries the packet
    zd = np.array([zdiag(r["z"])[0] for r in recs])
    thr = 0.25 * zd.max() if len(zd) else 0
    coh = [coherence(w_complex(r["w"]), h) for r in recs
           if r["flags"] & 5 == 5 and zdiag(r["z"])[0] > thr]
    cohc = [coherence(np.conj(w_complex(r["w"])), h) for r in recs
            if r["flags"] & 5 == 5 and zdiag(r["z"])[0] > thr]
    out.update(
        udp_lost=lost, gap_samples=M, period_samples=P,
        crit_in_gap_fail=len(crit_miss), crit_in_gap_fail_seqs=crit_miss[:20],
        w_in_gap_fail=len(w_miss), w_in_gap_fail_seqs=w_miss[:20],
        irq_spacing_counts={int(k): int(v) for k, v in zip(*np.unique(d, return_counts=True))} if len(d) else {},
        irq_spacing_off_grid=int(np.sum(np.abs(d - P) > M // 2)) if len(d) else 0,
        n_acc_values=nacc,
        crit_samples=dict(min=int(late.min()), median=float(np.median(late)), max=int(late.max())),
        w_samples=(dict(min=int(lat_w.min()), median=float(np.median(lat_w)), max=int(lat_w.max()))
                   if len(lat_w) else None),
        crit_us=dict(median=round(float(np.median(tc)), 1), max=round(float(tc.max()), 1)),
        compute_us=dict(median=round(float(np.median(tcomp)), 1), max=round(float(tcomp.max()), 1)),
        signal_blocks=len(coh),
        coherence_w_h=dict(median=round(float(np.median(coh)), 4), min=round(float(np.min(coh)), 4)) if coh else None,
        coherence_conjw_h=dict(median=round(float(np.median(cohc)), 4), min=round(float(np.min(cohc)), 4)) if cohc else None,
    )
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--sf", type=int, default=7)
    ap.add_argument("--bw", type=int, choices=(125, 250), default=250)
    ap.add_argument("--win", type=int, default=8, help="W symbols per block (0x27[3:0])")
    ap.add_argument("--no-filt", action="store_true", help="TACC_FILT off")
    ap.add_argument("--k", type=int, default=8, help="blocks summed for W (1..8)")
    ap.add_argument("--lag", type=int, choices=(1, 2), default=2,
                    help="1: W in the same gap (delay 1 period); 2: pipelined (delay 2 periods)")
    ap.add_argument("--pre", type=int, default=8, help="preamble symbols")
    ap.add_argument("--preroll", type=int, default=1024)
    ap.add_argument("--gap", type=int, default=8192, help="noise-free gap samples after each window")
    ap.add_argument("--gains-db", default="0,-3,-6,-2")
    ap.add_argument("--phases-deg", default="0,70,-120,160")
    ap.add_argument("--seconds", type=float, default=20.0, help="run length")
    ap.add_argument("--out-check", action="store_true", help="capture + symbol-check a later pass")
    ap.add_argument("--out-delay", type=int, help="override the capture start (samples after loop start)")
    ap.add_argument("--peak", type=float, default=64.0)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--host", default="192.168.10.2")
    ap.add_argument("--log", type=Path, default=Path("blind_bench.json"))
    a = ap.parse_args()

    os_ = FS // (a.bw * 1000)
    M = (1 << a.sf) * os_
    P = (a.win + 1) * M
    if P % 64:
        ap.error("period not a multiple of 64 samples")
    delay_units = a.lag * P // 64
    D = delay_units * 64

    rng = np.random.default_rng(a.seed)
    w = window(a.sf, a.bw, a.pre, a.preroll, 100.0, rng, max_win=OUT_DEPTH - 2048)
    if w is None:
        ap.error("packet does not fit the BRAM window at this SF/BW")
    clean = w[0]
    iq = to_int8(clean, a.peak)
    xin = iq[:, 0].astype(float) + 1j * iq[:, 1]
    L = len(iq) + a.gap

    g = [float(v) for v in a.gains_db.split(",")]
    ph = [float(v) for v in a.phases_deg.split(",")]
    gmax = max(g)
    coeffs = [q15(gi - gmax - 0.01, p) for gi, p in zip(g, ph)]
    h = np.array([complex(c[0], c[1]) for c in coeffs])

    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("0.0.0.0", 5006))
    send(s, a.host, CMD_BLIND_STOP); time.sleep(0.02)
    chip_cfg(s, a.host, a.sf, a.bw)
    upload(s, a.host, iq)
    body = struct.pack(">HH", len(iq), a.seed) + b"".join(struct.pack(">hh", *c) for c in coeffs) + bytes(4)
    send(s, a.host, CMD_CONFIG, body); time.sleep(0.005)
    send(s, a.host, CMD_LOOP_CONFIG, struct.pack(">IB", a.gap, 0x1)); time.sleep(0.005)   # LOOP_EN
    send(s, a.host, CMD_BLIND_CONFIG, struct.pack(">BBBBH", a.win, 0 if a.no_filt else 1, a.k, a.lag,
                                                  delay_units)); time.sleep(0.005)
    drain(s)
    out_pass = None
    if a.out_check:
        # pass 3+ so the K-block window has filled; open 1000 samples ahead of the replay copy
        out_pass = max(3, -(-(a.k + 2) * P // L))
        out_arm(s, a.host, a.out_delay if a.out_delay is not None else out_pass * L + D - 1000, OUT_DEPTH)
        if a.out_delay is not None:
            out_pass = f"@{a.out_delay}"
    send(s, a.host, CMD_BLIND_START)
    print(f"SF{a.sf}/BW{a.bw} M={M} W={a.win} P={P} lag={a.lag} delay={delay_units}x64={D} "
          f"K={a.k} filt={not a.no_filt}; window {len(iq)} + gap {a.gap} = {L}/pass, {a.seconds:.0f} s",
          flush=True)

    recs, end = [], time.monotonic() + a.seconds
    s.settimeout(0.2)
    while time.monotonic() < end:
        try:
            data, _ = s.recvfrom(2048)
        except socket.timeout:
            continue
        r = parse(data)
        if r:
            recs.append(r)
    xout = out_read(s, a.host, OUT_DEPTH) if a.out_check else None
    send(s, a.host, CMD_BLIND_STOP)

    res = dict(cfg=vars(a) | dict(log=str(a.log)), M=M, P=P, delay_samples=D, pass_len=L,
               h=[[c.real, c.imag] for c in h], summary=summarise(recs, a, h, P, M))
    if xout is not None:
        c = lora_sym.compare(xin, xout, a.sf, a.bw * 1e3)
        res["out_check"] = {k: (v if not isinstance(v, np.generic) else v.item())
                            for k, v in c.items() if k not in ("sym_in", "sym_out")}
        res["out_check"]["out_rms"] = round(float(np.sqrt(np.mean(np.abs(xout) ** 2))), 1)
        res["out_check"]["pass"] = out_pass
        np.save(a.log.with_suffix(".out.npy"), xout); np.save(a.log.with_suffix(".in.npy"), xin)
    # long soaks: keep only deadline misses plus a sample, not every block
    res["records"] = recs if len(recs) <= 20000 else (
        [r for r in recs if not r["st_crit"] & 1 or (a.lag == 1 and r["flags"] & 2 and not r["st_w"] & 1)]
        + recs[:100] + recs[-100:])
    a.log.write_text(json.dumps(res, indent=1, default=float))

    sm = res["summary"]
    print(json.dumps({k: v for k, v in sm.items()}, indent=1, default=float))
    if "out_check" in res:
        oc = res["out_check"]
        print(f"out pass {oc['pass']}: lag={oc.get('lag')} gain={oc.get('gain_db')} dB sym={oc.get('n_sym')} "
              f"gross={oc.get('gross')} resid={oc.get('residual_snr_db')} dB {oc.get('error') or ''}")
    bad = (sm.get("blocks", 0) == 0 or sm.get("crit_in_gap_fail") or sm.get("w_in_gap_fail")
           or sm.get("irq_spacing_off_grid") or len(sm.get("n_acc_values", [])) > 1
           or ("out_check" in res and (not res["out_check"].get("ok") or res["out_check"].get("gross"))))
    print(("FAIL" if bad else "PASS") + f" -> {a.log}")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
