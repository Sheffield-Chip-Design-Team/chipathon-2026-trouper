#!/usr/bin/env python3
"""Register-write fuzzing at chosen packet phases (Mode A loop, real trouper RTL).

Loops one saved packet window (MOD_SYNC, every pass bit-identical). For each
case (register, value, phase) the firmware's CMD_TIMED_OPS fires the write at
a sample offset inside pass k (timed off the injector counter, a few samples
of jitter), reads it back, restores the original value in pass k's gap, and
reads the sticky status registers after pass k+1. Then:

  effect   = pass k differs from baseline (lock, training, N_ACC, Z, W, status)
  recovery = pass k+1 is clean: PACKET_DONE, TRAINING_DONE, baseline N_ACC and
             status, lock on the baseline grid (residual 0, or -1 after a packet
             that ended without replay -- Open Risk #84), and the chip output
             of pass k+1 demodulates with 0 symbol errors at the baseline lag.

Outcome codes (most severe wins):
  H  hang: no records; loop restarted to recover
  G  gate leak: a write documented as rejected while PACKET_ACTIVE landed
  N  not recovered: pass k+1 not clean (firmware must restore / avoid)
  O  pass k+1 output symbols wrong
  P  affects pass k only (expected for most config; a firmware timing rule)
  r  write rejected (readback != value) and no effect
  .  no observable effect
Most P/N entries are firmware discipline, not RTL bugs; H and G are the
candidates for RTL issues.
"""
import argparse, hashlib, json, struct, sys, time
from collections import defaultdict
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from long_soak import Link, sdiff  # noqa: E402
from rf_to_fpga import (chip_cfg, upload, configure, drain, parse,  # noqa: E402
                        CMD_LOOP_CONFIG, CMD_LOOP_START, CMD_LOOP_STOP,
                        IRQ_CORR_LOCK, IRQ_TRAINING_DONE, IRQ_PACKET_DONE)
import lora_sym  # noqa: E402

CMD_TIMED_OPS, PKT_TW_ACK = 25, 7
OP_WRITE, OP_READ, OP_WONLY = 0, 1, 2
FS = 500_000

# storage bits for the "did the write land" readback check (default 0xFF)
MASK = {0x09: 0x0F, 0x0A: 0x01, 0x0E: 0x03, 0x0F: 0x37, 0x10: 0x07, 0x18: 0x01,
        0x1A: 0x01, 0x1B: 0x03, 0x27: 0x0F, 0x70: 0x09, 0x74: 0x7F, 0x7A: 0x0F,
        0x7B: 0x03}
# strobe / W1C / write-only / read-only / reserved: readback says nothing
NO_RB = {0x00, 0x1C, 0x2C, 0x07, 0x12, 0x7C, 0x7F, 0x19, 0x1E, 0x1F, 0x75, 0x79}
# documented: write ignored while PACKET_ACTIVE
GATED = {0x09, 0x0A, 0x19, 0x1B, 0x70, 0x77, 0x78, 0x7B}
HOLD_RESTORE = {0x09, 0x0A, 0x1B}       # restore under RX_HOLD=1
NO_RESTORE = NO_RB
STATUS_READS = (0x1E, 0x1F, 0x71)       # WGT_CTRL, TACC_NOISE_TRIG, PSRAM_STATUS

CASES = [
    (0x04, 0x80), (0x06, 0x80), (0x06, 0xFF),
    (0x08, 0xF1), (0x08, 0x10),
    (0x09, 0x08), (0x09, 0x0C), (0x0A, 0x01),
    (0x0B, 0x01), (0x0B, 0xFF),
    (0x0C, 0x0F), (0x0C, 0x00), (0x0D, 0x10),
    (0x0E, 0x00), (0x0E, 0x03),
    (0x0F, 0x00), (0x0F, 0x37),
    (0x10, 0x07), (0x11, 0x7F),
    (0x18, 0x01), (0x19, 0x01), (0x1A, 0x01), (0x1B, 0x01),
    (0x1E, 0x01), (0x1E, 0x20), (0x1F, 0x01), (0x1F, 0x02),
    (0x27, 0x08), (0x27, 0x0F),
    (0x30, 0x7F), (0x3F, 0x80),
    (0x70, 0x00), (0x70, 0x03), (0x70, 0x09),
    (0x74, 0x7F), (0x75, 0x81), (0x75, 0x84), (0x79, 0xAA),
    (0x77, 0xFF), (0x78, 0xFF), (0x7A, 0x0F), (0x7B, 0x00), (0x7B, 0x03),
    (0x00, 0x55), (0x1C, 0xFF), (0x2C, 0xFF), (0x07, 0xFF), (0x12, 0xFF),
    (0x7C, 0xFF), (0x7F, 0xFF),
]


class FLink(Link):
    """Link whose receive path stashes PKT_TW_ACK frames, so an ack that
    arrives while out_arm/out_read wait for their own replies is not lost."""
    def __init__(self, host):
        super().__init__(host)
        self.tw_raw = []

    def recv(self, timeout):
        d = super().recv(timeout)
        if d and d[:4] == b"LMIM" and len(d) > 5 and d[4] == PKT_TW_ACK:
            self.tw_raw.append(d)
            return b""
        return d


class Bench:
    def __init__(self, a):
        self.a = a
        self.iq = np.load(a.window).astype(np.int8)
        self.xin = self.iq[:, 0].astype(float) + 1j * self.iq[:, 1]
        self.L = len(self.iq) + a.gap
        self.M = 256
        self.link = FLink(a.host)
        self.passes = defaultdict(dict)     # loop -> record summary
        self.last_rx = time.monotonic()
        self.acks = []

    # ---- records ---------------------------------------------------------
    def _absorb(self, r):
        lc = r["loop_count"]; p = self.passes[lc]; irq = r["irq"]
        pos = r["sample_count"] - lc * self.L
        if irq & IRQ_CORR_LOCK:
            p["lock"] = r["sc_lock_snap"]; p["lock_pos"] = pos
        if irq & IRQ_TRAINING_DONE:
            p["td"] = True; p["td_pos"] = pos; p["n_acc"] = r["n_acc"]
            p["z"] = hashlib.sha1(r["z"].encode()).hexdigest()[:8]
        if irq & IRQ_PACKET_DONE:
            p["pd"] = True; p["pd_pos"] = pos; p["status"] = r["packet_status"]
            p["w"] = hashlib.sha1(r["w_bank"].encode()).hexdigest()[:8]
        if r["inj_status"] & 4:
            p["underrun"] = True
        self.last_rx = time.monotonic()
        self.cur = max(getattr(self, "cur", 0), lc)

    def pump(self, t):
        end = time.monotonic() + t
        while True:
            while self.link.pending:
                self._absorb(self.link.pending.pop(0))
            left = end - time.monotonic()
            if left <= 0:
                return
            d = self.link.recv(min(left, 0.05))
            while self.link.tw_raw:
                t = self.link.tw_raw.pop(0); n = t[5]
                self.acks.append([dict(zip(("target", "actual", "loop", "op", "addr", "data", "rb"),
                                           struct.unpack_from(">IIIBBBB", t, 8 + 16 * i)))
                                  for i in range(n)])
            if not d:
                continue
            if False:
                n = d[5]
                ops = []
                for i in range(n):
                    tg, ac, lp, op, ad, da, rb = struct.unpack_from(">IIIBBBB", d, 8 + 16 * i)
                    ops.append(dict(target=tg, actual=ac, loop=lp, op=op, addr=ad, data=da, rb=rb))
                self.acks.append(ops)
                continue
            r = parse(d)
            if r:
                self._absorb(r)

    def take_ack(self, ops):
        """Remove and return the ack whose entries match this op batch."""
        for i, ack in enumerate(self.acks):
            if len(ack) == len(ops) and all(e["target"] == o[0] and e["addr"] == (o[2] & 0x7F)
                                            for e, o in zip(ack, ops)):
                return self.acks.pop(i)
        return None

    def timed(self, ops, timeout=2.0):
        body = bytes([len(ops)]) + b"".join(struct.pack(">IBBB", t, o, ad, da) for t, o, ad, da in ops)
        self.link.send(CMD_TIMED_OPS, body)
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            ack = self.take_ack(ops)
            if ack:
                return ack
            self.pump(0.005)
        return None

    def now_count(self):
        """Injector sample count now (from a zero-delay read)."""
        ack = self.timed([(0, OP_READ, 0x00, 0)])
        return ack[0]["actual"] if ack else None

    # ---- loop control ----------------------------------------------------
    def start(self):
        a, link = self.a, self.link
        link.send(CMD_LOOP_STOP); time.sleep(0.05)
        chip_cfg(link.s, a.host, 7, 250)
        upload(link.s, a.host, self.iq)
        configure(link.s, a.host, len(self.iq), 1, 0.0, 0.0, 0)
        time.sleep(0.01)
        link.send(CMD_LOOP_CONFIG, struct.pack(">IB", a.gap, 0x7)); time.sleep(0.01)
        drain(link.s)
        self.passes.clear(); self.cur = 0
        link.send(CMD_LOOP_START)
        self.pump(12 * self.L / FS)

    def stop(self):
        self.link.send(CMD_LOOP_STOP); time.sleep(0.05)

    def wait_count(self, target, tmax=3.0):
        end = time.monotonic() + tmax
        while time.monotonic() < end:
            c = self.now_count()
            if c is not None and (c - target) % (1 << 32) < (1 << 31):
                return c
            self.pump(0.005)
        return None

    def capture(self):
        """Arm out_capture; returns the pass it will capture (next pass start)."""
        if not self.link.out_arm(3, 16384):
            return None
        c = self.now_count()
        return None if c is None else c // self.L + 1

    def read_capture(self, p):
        if self.wait_count(p * self.L + 16500) is None:
            return dict(ok=False, error="timeout")
        xout = self.link.out_read(16384)
        if xout is None:
            return dict(ok=False, error="read")
        c = lora_sym.compare(self.xin, xout, 7, 250e3)
        return dict(ok=bool(c.get("ok")), lag=c.get("lag"), gross=c.get("gross"),
                    error=c.get("error"), n_sym=c.get("n_sym"))


def sig(p):
    return {k: p.get(k) for k in ("td", "n_acc", "z", "w", "status", "pd")}


# readback-only status (non-sticky part compared for recovery)
STICKY = {0x1E: 0x20, 0x1A: 0x02, 0x1F: 0x02, 0x71: 0x64}   # W_WR_REJ, CFG_WR_REJ, NOISE_REJ, PSRAM skip/missed/ovf
CFG_GATED = {0x09, 0x0A, 0x0B, 0x0E, 0x10, 0x11, 0x18, 0x1B, 0x27}     # rx_hold && !packet_active
ACT_GATED = {0x04: 0xFF, 0x06: 0xFF, 0x70: 0x01, 0x77: 0xFF, 0x78: 0xFF, 0x7B: 0x03}  # !packet_active


def out_good(o, lag0):
    return bool(o and o.get("ok") and o.get("gross") == 0 and o.get("lag") is not None
                and abs(o["lag"] - lag0) <= 1)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("window", type=Path)
    ap.add_argument("--gap", type=int, default=32770)
    ap.add_argument("--host", default="192.168.10.2")
    ap.add_argument("--only", help="comma-separated hex addresses to fuzz")
    ap.add_argument("--phases", help="comma-separated phase names")
    ap.add_argument("--start", type=int, default=0, help="skip the first N (addr, value) pairs")
    ap.add_argument("--out-dir", type=Path, default=Path("rf_results/reg_fuzz"))
    a = ap.parse_args()
    a.out_dir.mkdir(parents=True, exist_ok=True)
    log = (a.out_dir / "cases.jsonl").open("a" if a.start else "w")

    b = Bench(a)
    b.start()
    base_passes = [b.passes[k] for k in sorted(b.passes) if k >= 3 and b.passes[k].get("pd")]
    if len(base_passes) < 4:
        sys.exit("baseline: too few complete passes")
    med = lambda key: int(np.median([p[key] for p in base_passes]))
    lock_pos, td_pos, pd_pos = med("lock_pos"), med("td_pos"), med("pd_pos")
    base = sig(base_passes[-1])
    M, L = b.M, b.L
    phase_def = {"pre": (None, 200), "preamble": ("lock_pos", -2 * M), "lock+": ("lock_pos", 40),
                 "train": ("lock_pos", M), "td+": ("td_pos", 20), "wpend": ("td_pos", 600),
                 "replay": ("td_pos", 4000), "pktend-": ("pd_pos", -400), "gap": ("pd_pos", 3000)}
    landmarks = dict(lock_pos=lock_pos, td_pos=td_pos, pd_pos=pd_pos)

    def latest_landmarks():
        for q in sorted(b.passes, reverse=True):
            p_ = b.passes[q]
            if all(p_.get(x) is not None for x in landmarks):
                return {x: p_[x] for x in landmarks}
        return landmarks

    def resolve(ph):
        anc, d = phase_def[ph]
        lm = latest_landmarks()
        return (d if anc is None else lm[anc] + d), lm
    phases = {k: None for k in phase_def}
    if a.phases:
        phases = {k: v for k, v in phases.items() if k in a.phases.split(",")}
    print(f"baseline: lock@{lock_pos} td@{td_pos} pd@{pd_pos} (samples into pass, L={L}) sig={base}")

    cases = CASES
    if a.only:
        sel = {int(x, 16) for x in a.only.split(",")}
        cases = [c for c in cases if c[0] in sel]
    orig = {}
    addrs = sorted({ad for ad, _ in cases} | {0x1A, 0x1E, 0x1F, 0x71})
    for i in range(0, len(addrs), 12):
        for o in b.timed([(0, OP_READ, ad, 0) for ad in addrs[i:i + 12]]) or []:
            orig[o["addr"]] = o["rb"]
    hold0 = orig[0x1A] & 1

    def run_case(addr, val, off, null=False, lm=None):
        lm = lm or landmarks
        pd_pos = lm["pd_pos"]
        c = b.now_count()
        k = c // L + 2
        cl = (k - 1) * L + pd_pos + 9000
        ops = [(cl, OP_WONLY, 0x1E, 0x20), (cl + 1, OP_WONLY, 0x1A, 0x02 | hold0),
               (cl + 2, OP_WONLY, 0x1F, 0x02)]
        ops.append((k * L + off, OP_READ if null else (OP_WONLY if addr in NO_RB else OP_WRITE), addr, val))
        ops.append((k * L + off, OP_READ, 0x1C, 0))     # PACKET_STATUS right after the write (ground truth)
        rt = k * L + pd_pos + 6000
        restore = (not null) and addr not in NO_RESTORE and addr in orig
        if restore:
            ops.append((rt, OP_WONLY, addr, orig[addr]))
        r1 = rt + 500
        ops += [(r1, OP_READ, 0x1E, 0), (r1 + 1, OP_READ, 0x1A, 0), (r1 + 2, OP_READ, 0x1F, 0)]
        if restore:
            ops.append((r1 + 3, OP_READ, addr, 0))
        r2 = (k + 1) * L + pd_pos + 6000
        ops += [(r2, OP_READ, 0x1E, 0), (r2 + 2, OP_READ, 0x71, 0)]
        ops.sort(key=lambda o: o[0])
        assert len(ops) <= 12, f"batch of {len(ops)} ops exceeds firmware TW_MAX"
        b.link.send(CMD_TIMED_OPS, bytes([len(ops)]) + b"".join(struct.pack(">IBBB", *o) for o in ops))
        # output of pass k (effect), then of the next pass we can catch (recovery)
        b.wait_count((k - 1) * L + 100)
        pk_cap = b.capture()
        out_k = b.read_capture(pk_cap) if pk_cap is not None else dict(ok=False, error="arm")
        pr = b.capture()
        out_r = b.read_capture(pr) if pr is not None else dict(ok=False, error="arm")
        hang, ack = False, None
        deadline = time.monotonic() + 6 * L / FS + 2.0
        while True:
            ack = ack or b.take_ack(ops)
            if ack and b.passes.get(k + 2, {}).get("lock") is not None:
                break
            b.pump(0.02)
            if time.monotonic() - b.last_rx > 1.5 or time.monotonic() > deadline:
                hang = True        # no records, or no lock on pass k+2 by the deadline
                break
        ack = ack or []
        tmark = k * L + off
        w = next((o for o in ack if o["target"] == tmark and o["addr"] == addr), None)
        pst = next((o["rb"] for o in ack if o["target"] == tmark and o["addr"] == 0x1C and o["op"] == OP_READ), None)
        rd1 = {o["addr"]: o["rb"] for o in ack if o["op"] == OP_READ and r1 <= o["target"] < r2}
        rd2 = {o["addr"]: o["rb"] for o in ack if o["op"] == OP_READ and o["target"] >= r2}
        pprev, pk, pn = b.passes.get(k - 1, {}), b.passes.get(k, {}), b.passes.get(k + 1, {})

        def resid(p, q):
            if p.get("lock") is None or pprev.get("lock") is None:
                return None
            return sdiff(p["lock"], pprev["lock"] + (q - (k - 1)) * L)
        return dict(k=k, off=off, w=w, late=(w["actual"] - w["target"]) if w else None,
                    rd1=rd1, rd2=rd2, ref=sig(pprev), sk=sig(pk), sn=sig(pn),
                    rk=resid(pk, k), rn=resid(pn, k + 1), out_k=out_k, out_r=out_r,
                    pk_cap=pk_cap, pr_cap=pr, hang=hang, restore=restore,
                    active_after=None if pst is None else bool(pst & 1))

    # null cases: baseline status readbacks and output lag
    nulls = [run_case(0x00, 0, 200, null=True) for _ in range(3)]
    lag0 = int(np.median([n["out_k"]["lag"] for n in nulls if n["out_k"].get("lag") is not None]))
    st1 = nulls[-1]["rd1"]; st2 = nulls[-1]["rd2"]
    print(f"null cases: lag {lag0}, status after pass {st1}, after next {st2}, "
          f"out ok {[out_good(n['out_k'], lag0) for n in nulls]}")
    json.dump(dict(event="baseline", lock_pos=lock_pos, td_pos=td_pos, pd_pos=pd_pos, L=L, lag0=lag0,
                   sig=base, st1=st1, st2=st2, orig={f"{k:02X}": v for k, v in orig.items()}), log)
    log.write("\n")

    results = {}
    t0 = time.monotonic()
    run_cases = cases[a.start:]
    act_lo, act_hi = 0, 0
    for (addr, val) in run_cases:
        for ph in phases:
            off, lm = resolve(ph)
            r = run_case(addr, val, off, lm=lm)
            w = r["w"]
            landed = None
            if w and addr not in NO_RB:
                m = MASK.get(addr, 0xFF)
                landed = (w["rb"] & m) == (val & m)
            changed = landed and (orig.get(addr, -1) & MASK.get(addr, 0xFF)) != (val & MASK.get(addr, 0xFF))
            # effect on pass k
            eff_rec = r["sk"] != r["ref"] or r["rk"] not in (0, -1)
            eff_out = not out_good(r["out_k"], lag0)
            flags = {f"{ad:02X}": v & STICKY.get(ad, 0) for ad, v in r["rd1"].items()
                     if v & STICKY.get(ad, 0) and not (st1.get(ad, 0) & STICKY.get(ad, 0))}
            # recovery: pass k+1 records + recovery-pass output + restore confirmed
            pn = r["sn"]
            rec_rec = bool(pn.get("pd") and pn.get("td") and pn.get("n_acc") == base["n_acc"]
                           and pn.get("status") == base["status"]
                           and r["rn"] is not None and abs(r["rn"]) < M // 2)
            rec_out = out_good(r["out_r"], lag0)
            rst_ok = True
            if r["restore"] and addr in r["rd1"]:
                m = MASK.get(addr, 0xFF)
                rst_ok = (r["rd1"][addr] & m) == (orig[addr] & m)
            nonsticky_ok = all((r["rd2"].get(ad, 0) & ~STICKY.get(ad, 0)) == (st2.get(ad, 0) & ~STICKY.get(ad, 0))
                               for ad in st2)
            leak = False
            if changed and addr in CFG_GATED and hold0 == 0:
                leak = True
            if addr in ACT_GATED and r["active_after"] and w:
                gm = ACT_GATED[addr]
                leak = leak or ((w["rb"] & gm) == (val & gm) and (orig.get(addr, 0) & gm) != (val & gm))
            code = "."
            if landed is False:
                code = "r"
            if flags:
                code = "F"
            if eff_rec or eff_out:
                code = "P"
            if not (rec_rec and rec_out and rst_ok and nonsticky_ok):
                code = "N"
            if leak:
                code = "G"
            if r["hang"]:
                code = "H"
            rec = dict(addr=f"0x{addr:02X}", val=f"0x{val:02X}", phase=ph, code=code, lm=lm, landed=landed,
                       flags=flags, eff_rec=eff_rec, eff_out=eff_out, rec_rec=rec_rec, rec_out=rec_out,
                       rst_ok=rst_ok, nonsticky_ok=nonsticky_ok,
                       **{k_: v_ for k_, v_ in r.items() if k_ != "w"}, rb=w["rb"] if w else None)
            log.write(json.dumps(rec) + "\n"); log.flush()
            results[(addr, val, ph)] = code
            if code not in ".r":
                dk = {x: y for x, y in r["sk"].items() if r["ref"].get(x) != y}
                dn = {x: y for x, y in pn.items() if r["ref"].get(x) != y and x not in ("z", "w")}
                print(f"0x{addr:02X}<=0x{val:02X} @{ph:8s} {code} late {r['late']} resid {r['rk']}/{r['rn']} "
                      f"k{dk} k+1{dn} flags{flags} out_k {r['out_k'].get('gross')}/{r['out_k'].get('lag')} "
                      f"out_r {r['out_r'].get('gross')}/{r['out_r'].get('lag')} rst {rst_ok} st2 {r['rd2']}",
                      flush=True)
            if r["hang"]:
                b.stop()
                b.timed([(0, OP_WONLY, 0x1A, 1)] + [(0, OP_WONLY, ad, v) for ad, v in orig.items()
                                                     if ad not in NO_RB and ad != 0x1A][:10])
                b.timed([(0, OP_WONLY, 0x1A, hold0)])
                b.start()
    b.stop()

    phs = list(phases)
    lines = ["# Register-write fuzz results", "",
             f"Baseline: lock at {lock_pos}, TRAINING_DONE at {td_pos}, PACKET_DONE at {pd_pos} "
             f"samples into a {L}-sample pass (SF7/BW250, M=256), output lag {lag0}. "
             f"Runtime {(time.monotonic() - t0) / 60:.1f} min.", "",
             "Codes: `H` hang, `G` gated write landed, `N` next packet not clean, "
             "`P` this packet affected (records or output), `F` rejected or flagged via a sticky "
             "status bit, `r` rejected silently, `.` no effect.", "",
             "| reg | value | orig | " + " | ".join(phs) + " |",
             "|---|---|---|" + "---|" * len(phs)]
    for addr, val in cases:
        lines.append(f"| 0x{addr:02X} | 0x{val:02X} | " +
                     (f"0x{orig[addr]:02X}" if addr in orig else "—") + " | " +
                     " | ".join(results.get((addr, val, p_), "") for p_ in phs) + " |")
    (a.out_dir / "summary.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
