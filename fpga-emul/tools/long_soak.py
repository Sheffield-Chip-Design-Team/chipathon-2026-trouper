#!/usr/bin/env python3
"""Long Mode A soak with periodic output checks and #87 wrap steering.

Loops one saved real-RF packet window (BRAM replay, MOD_SYNC) for hours and
streams one JSON line per pass. Every pass is checked for:
  - lock-step residual: SC_LOCK_SNAP minus its prediction from the previous
    pass's lock and the pass length actually programmed;
  - N_ACC, packet status (W_MISSED etc.), and Z/W identity (MOD_SYNC makes
    every pass bit-identical, so any new Z/W hash is logged with its pass);
  - every --out-every passes: the chip's remod output (out_capture, armed so
    it triggers at the next pass start) demodulated against the input window
    (lag, gross symbol errors, gain, residual).

#87 steering: the training window is [timing_ref, timing_ref + W*M - 1] with
timing_ref = SC_LOCK_SNAP - (hits+1)*M + 1 (sc_detector natural lock). When
the 32-bit sample-count wrap is at most ~2 passes ahead, the gap of the
current pass is changed once (keeping the pass length congruent mod M) so
that the window of a chosen later pass is centred on 2^32. With #87 present
that pass should lose training (no TRAINING_DONE, W_MISSED). The gap returns
to nominal after the target pass.
"""
import argparse, hashlib, json, socket, struct, sys, time
from collections import Counter
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rf_to_fpga import (chip_cfg, send, upload, configure, drain, parse,  # noqa: E402
                        CMD_LOOP_CONFIG, CMD_LOOP_START, CMD_LOOP_STOP,
                        IRQ_CORR_LOCK, IRQ_TRAINING_DONE, IRQ_PACKET_DONE, FS)
import lora_sym  # noqa: E402

MAGIC = b"CTLR"
CMD_OUT_ARM, CMD_OUT_READ = 23, 24
PKT_DDR_ACK, PKT_OUT_DATA = 4, 5 + 1
IRQ_W_MISSED = 4
W32 = 1 << 32


def sdiff(a, b):
    d = (a - b) % W32
    return d - W32 if d >= W32 // 2 else d


class Link:
    """One socket; every reply wait stashes soak records instead of dropping them."""
    def __init__(self, host):
        self.host = host
        self.s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.s.bind(("0.0.0.0", 5006))
        self.pending = []

    def send(self, cmd, body=b""):
        self.s.sendto(MAGIC + bytes([cmd]) + body, (self.host, 5008))

    def recv(self, timeout):
        self.s.settimeout(timeout)
        try:
            d, _ = self.s.recvfrom(2048)
            return d
        except socket.timeout:
            return None

    def wait(self, ptype, match, timeout):
        end = time.monotonic() + timeout
        while True:
            left = end - time.monotonic()
            if left <= 0:
                return None
            d = self.recv(left)
            if d is None:
                return None
            if len(d) >= 6 and d[:4] == b"LMIM" and d[4] == ptype and match(d):
                return d
            r = parse(d)
            if r:
                self.pending.append(r)

    def out_arm(self, delay, n):
        for _ in range(8):
            self.send(CMD_OUT_ARM, struct.pack(">IH", delay, n))
            if self.wait(PKT_DDR_ACK, lambda d: d[5] == CMD_OUT_ARM, 0.2):
                return True
        return False

    def out_read(self, n):
        words = np.zeros(n, np.uint32)
        for a in range(0, n, 350):
            m = min(350, n - a)
            for _ in range(8):
                self.send(CMD_OUT_READ, struct.pack(">HH", a, m))
                d = self.wait(PKT_OUT_DATA, lambda d, a=a: struct.unpack_from(">H", d, 6)[0] == a, 0.2)
                if d:
                    words[a:a + m] = np.frombuffer(d[10:10 + 4 * m], "<u4")
                    break
            else:
                return None
        i = (words >> 16).astype(np.uint16).view(np.int16).astype(float)
        q = (words & 0xFFFF).astype(np.uint16).view(np.int16).astype(float)
        return i + 1j * q


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("window", type=Path, help="int8 Nx2 .npy packet window (rf_to_fpga --save-iq)")
    ap.add_argument("--hours", type=float, default=3.0)
    ap.add_argument("--gap", type=int, default=32770)
    ap.add_argument("--out-every", type=int, default=200, help="output check every N passes (0 = off)")
    ap.add_argument("--no-steer", action="store_true", help="do not steer a training window onto the wrap")
    ap.add_argument("--sf", type=int, default=7)
    ap.add_argument("--bw", type=int, choices=(125, 250), default=250)
    ap.add_argument("--hits", type=int, default=2, help="SC_HITS_REQ (reset 2)")
    ap.add_argument("--tacc-syms", type=int, default=5, help="training window in symbols (N_ACC+1 = syms*M)")
    ap.add_argument("--host", default="192.168.10.2")
    ap.add_argument("--log", type=Path, default=Path("long_soak.jsonl"))
    a = ap.parse_args()

    iq = np.load(a.window).astype(np.int8)
    xin = iq[:, 0].astype(float) + 1j * iq[:, 1]
    C = len(iq)
    M = 1 << (a.sf + (1 if a.bw == 250 else 2))
    L_nom = C + a.gap
    WM = a.tacc_syms * M
    TR_OFF = (a.hits + 1) * M - 1            # lock_snap - timing_ref

    link = Link(a.host)
    link.send(CMD_LOOP_STOP); time.sleep(0.05)
    chip_cfg(link.s, a.host, a.sf, a.bw)
    upload(link.s, a.host, iq)
    configure(link.s, a.host, C, 1, 0.0, 0.0, 0)
    time.sleep(0.01)

    def set_gap(g):
        link.send(CMD_LOOP_CONFIG, struct.pack(">IB", g, 0x7))   # LOOP_EN|RESEED|MOD_SYNC

    set_gap(a.gap); time.sleep(0.01)
    drain(link.s)
    link.send(CMD_LOOP_START)
    t0 = time.monotonic()
    end = t0 + a.hours * 3600
    log = a.log.open("w")
    log.write(json.dumps(dict(event="start", window=str(a.window), C=C, gap=a.gap, M=M,
                              hours=a.hours, out_every=a.out_every, wall=time.time())) + "\n")

    passes = {}                 # loop_count -> dict
    pass_len = {}               # loop_count -> programmed length (assumed applied to that pass)
    cur_len = L_nom
    prev_lock = None            # (loop_count, lock_snap)
    z_hash, w_hash, nacc = Counter(), Counter(), Counter()
    anomalies = []
    resid = Counter()
    steer = dict(done=False, target=None, restored=False)
    out_pending = None          # loop_count whose next pass is being captured
    out_stats = dict(checks=0, bad=0, lags=Counter())
    last_prog = t0
    n_done = 0

    def note(kind, lc, **kw):
        anomalies.append(dict(kind=kind, loop=lc, **kw))
        log.write(json.dumps(dict(event="anomaly", kind=kind, loop=lc, **kw)) + "\n")
        log.flush()
        print(f"[{(time.monotonic() - t0) / 60:7.1f} min] ANOMALY {kind} pass {lc} {kw}", flush=True)

    def handle(r):
        nonlocal prev_lock, cur_len, out_pending, n_done
        lc = r["loop_count"]
        p = passes.setdefault(lc, dict(loop=lc))
        irq = r["irq"]
        if irq & IRQ_CORR_LOCK:
            lock = r["sc_lock_snap"]
            p["lock"] = lock; p["first_hit"] = r["sc_first_hit"]
            pass_len.setdefault(lc, cur_len)
            if prev_lock is not None:
                plc, plock = prev_lock
                pred = plock + sum(pass_len.get(k, cur_len) for k in range(plc, lc))
                p["resid"] = sdiff(lock, pred)
                resid[p["resid"]] += 1
                if abs(p["resid"]) >= M // 2:
                    note("lock_residual", lc, resid=p["resid"])
            prev_lock = (lc, lock)
            p["timing_ref"] = (lock - TR_OFF) % W32
            # --- #87 steering: centre a later pass's window on 2^32 ---
            if not a.no_steer and not steer["done"]:
                x = (W32 - (p["timing_ref"] + WM // 2)) % W32    # samples to the wrap from this window centre
                if 0 < x <= 2.2 * L_nom and x >= 0.6 * L_nom:
                    i = max(1, int(round(x / L_nom)))
                    Lp = int(round(x / i))
                    Lp += ((L_nom - Lp) % M + M // 2) % M - M // 2   # same residue mod M as L_nom
                    gap = Lp - C
                    if gap > 8192:
                        set_gap(gap)
                        cur_len = Lp
                        for k in range(lc, lc + i):
                            pass_len[k] = Lp
                        steer.update(done=True, target=lc + i, at=lc, gap=gap, x=x, i=i)
                        log.write(json.dumps(dict(event="steer", **steer)) + "\n"); log.flush()
                        print(f"steer: pass {lc} gap -> {gap} (x={x}), target pass {lc + i}", flush=True)
            elif steer["done"] and not steer["restored"] and lc > steer["target"]:
                set_gap(a.gap); cur_len = L_nom; pass_len[lc] = L_nom
                steer["restored"] = True
            # --- periodic output check: arm now, capture fires at next pass start ---
            if a.out_every and out_pending is None and lc % a.out_every == 0 and lc > 0:
                if link.out_arm(3, 16384):
                    out_pending = lc
        if irq & IRQ_TRAINING_DONE:
            p["n_acc"] = r["n_acc"]; nacc[r["n_acc"]] += 1
            h = hashlib.sha1(r["z"].encode()).hexdigest()[:10]
            p["z"] = h
            if z_hash and h not in z_hash:
                note("new_z", lc, z=h)
            z_hash[h] += 1
        if irq & IRQ_PACKET_DONE:
            p["status"] = r["packet_status"]
            h = hashlib.sha1(r["w_bank"].encode()).hexdigest()[:10]
            p["w"] = h
            if w_hash and h not in w_hash:
                note("new_w", lc, w=h)
            w_hash[h] += 1
            if "n_acc" not in p:
                note("no_training", lc, status=p["status"], timing_ref=p.get("timing_ref"),
                     steer_target=(lc == steer["target"]))
            if p["status"] & 0x80:
                note("w_missed", lc, status=p["status"])
            log.write(json.dumps(dict(event="pass", **p)) + "\n")
            n_done += 1
            passes.pop(lc - 3, None)

    try:
        while time.monotonic() < end:
            while link.pending:
                handle(link.pending.pop(0))
            d = link.recv(0.5)
            if d is not None:
                r = parse(d)
                if r:
                    handle(r)
            # output readback: capture spans 16384 samples from the next pass start
            if out_pending is not None and out_pending + 1 in passes and \
                    passes[out_pending + 1].get("status") is not None:
                xo = link.out_read(16384)
                lc = out_pending + 1
                out_pending = None
                out_stats["checks"] += 1
                if xo is None:
                    note("out_read_failed", lc)
                else:
                    c = lora_sym.compare(xin, xo, a.sf, a.bw * 1e3)
                    row = {k: c.get(k) for k in ("ok", "error", "lag", "gain_db", "n_sym", "gross",
                                                 "mismatches", "residual_snr_db")}
                    out_stats["lags"][row["lag"]] += 1
                    log.write(json.dumps(dict(event="out", loop=lc, **row)) + "\n"); log.flush()
                    if not c.get("ok") or c.get("gross") or (out_stats["lags"] and
                                                             len(out_stats["lags"]) > 1 and
                                                             out_stats["lags"][row["lag"]] == 1):
                        out_stats["bad"] += 1
                        note("output_check", lc, **{k: v for k, v in row.items() if v is not None})
            if time.monotonic() - last_prog > 60:
                last_prog = time.monotonic()
                el = (last_prog - t0) / 60
                lr = prev_lock[1] if prev_lock else 0
                print(f"[{el:7.1f} min] passes {n_done}  Z {len(z_hash)}  W {len(w_hash)}  "
                      f"N_ACC {dict(nacc)}  resid {dict(resid.most_common(3))}  "
                      f"out {out_stats['checks']} ({out_stats['bad']} bad) lags {dict(out_stats['lags'])}  "
                      f"lock_snap 0x{lr:08x}  anomalies {len(anomalies)}", flush=True)
                log.flush()
    finally:
        link.send(CMD_LOOP_STOP)
        summ = dict(event="end", passes=n_done, minutes=round((time.monotonic() - t0) / 60, 1),
                    z_hashes=dict(z_hash), w_hashes=dict(w_hash), n_acc=dict(nacc),
                    residuals=dict(resid), out_checks=out_stats["checks"], out_bad=out_stats["bad"],
                    out_lags=dict(out_stats["lags"]), steer=steer,
                    anomalies=Counter(x["kind"] for x in anomalies))
        log.write(json.dumps(summ, default=str) + "\n"); log.close()
        print(json.dumps(summ, indent=1, default=str))


if __name__ == "__main__":
    main()
