#!/usr/bin/env python3
"""Open Risk #85 bench test: release RX_HOLD mid-packet, look for a second lock.

In pass k, RX_HOLD is set 40 samples after the natural lock (packet active)
and released d samples later, still inside the packet. #85 predicts that the
natural lock path can then fire again inside the same packet (packet_ctrl_fsm
ignores it). The second sc_lock re-arms training_acc (Z zeroed, TRAINING_DONE
cleared) and, in psram S_WRITE, re-snapshots buf_base. Small d models the
firmware asic_cfg_begin()/asic_cfg_commit() bracket around a reconfiguration.

Per d: CORR_LOCK / TRAINING_DONE / PACKET_DONE events in pass k (with the
second lock's position), N_ACC/Z, PACKET_STATUS, the decoded output of pass k
and of the next pass, and whether pass k+1 is clean. --hits 0 uses the
diagnostic one-hit mode (re-lock needs only one repeated symbol).
"""
import argparse, json, struct, sys, time
from collections import defaultdict
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from reg_fuzz import Bench, OP_WONLY, OP_READ, out_good, sig, FS  # noqa: E402
from long_soak import sdiff  # noqa: E402
from rf_to_fpga import IRQ_CORR_LOCK, IRQ_TRAINING_DONE, IRQ_PACKET_DONE  # noqa: E402


class EvBench(Bench):
    """Bench that also keeps every event per pass (a pass can lock twice)."""
    def __init__(self, a):
        super().__init__(a)
        self.events = defaultdict(list)

    def _absorb(self, r):
        lc = r["loop_count"]
        pos = r["sample_count"] - lc * self.L
        for bit, name in ((IRQ_CORR_LOCK, "lock"), (IRQ_TRAINING_DONE, "td"), (IRQ_PACKET_DONE, "pd")):
            if r["irq"] & bit:
                e = dict(ev=name, pos=pos)
                if name == "lock":
                    e["snap"] = r["sc_lock_snap"]; e["first_hit"] = r["sc_first_hit"]
                if name == "td":
                    e["n_acc"] = r["n_acc"]; e["z"] = r["z"][:16]
                if name == "pd":
                    e["status"] = r["packet_status"]
                self.events[lc].append(e)
        super()._absorb(r)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("window", type=Path)
    ap.add_argument("--gap", type=int, default=32770)
    ap.add_argument("--host", default="192.168.10.2")
    ap.add_argument("--hits", type=int, default=2, help="SC_HITS_REQ for the run (0 = one-hit mode)")
    ap.add_argument("--delays", default="2,20,100,256,512,768,1024,1536,2048,4000,8000,15000")
    ap.add_argument("--repeats", type=int, default=2)
    ap.add_argument("--log", type=Path, default=Path("rf_results/risk85.jsonl"))
    a = ap.parse_args()

    b = EvBench(a)
    b.start()
    if a.hits != 2:
        b.stop()
        b.timed([(0, OP_WONLY, 0x1A, 1), (0, OP_WONLY, 0x0E, a.hits), (0, OP_WONLY, 0x1A, 0)])
        b.link.send(17)                     # CMD_LOOP_START
        b.passes.clear(); b.events.clear(); b.cur = 0
        b.pump(12 * b.L / FS)
    L, M = b.L, b.M
    base_passes = [b.passes[k] for k in sorted(b.passes) if k >= 3 and b.passes[k].get("pd")]
    lock_pos = int(np.median([p["lock_pos"] for p in base_passes]))
    pd_pos = int(np.median([p["pd_pos"] for p in base_passes]))
    base = sig(base_passes[-1])
    print(f"hits_req={a.hits}  lock@{lock_pos} pd@{pd_pos}  base {base}")
    log = a.log.open("w")
    lag0 = None
    for d in [0] + [int(x) for x in a.delays.split(",")] * a.repeats:
        c = b.now_count(); k = c // L + 2
        lp = b.passes.get(max(b.passes), {}).get("lock_pos", lock_pos)
        t_set = k * L + lp + 40
        ops = [] if d == 0 else [(t_set, OP_WONLY, 0x1A, 1), (t_set, OP_READ, 0x1C, 0),
                                 (t_set + d, OP_WONLY, 0x1A, 0), (t_set + d, OP_READ, 0x1C, 0)]
        if ops:
            b.link.send(25, bytes([len(ops)]) + b"".join(struct.pack(">IBBB", *o) for o in ops))
        b.wait_count((k - 1) * L + 100)
        pk = b.capture(); out_k = b.read_capture(pk) if pk else {}
        pr = b.capture(); out_r = b.read_capture(pr) if pr else {}
        ack = None
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and not (b.passes.get(k + 2, {}).get("lock") is not None
                                                     and (ack or not ops)):
            ack = ack or (b.take_ack(ops) if ops else None)
            b.pump(0.02)
        if lag0 is None:
            lag0 = out_k.get("lag")
        ev = b.events.get(k, [])
        locks = [e for e in ev if e["ev"] == "lock"]
        st = [o["rb"] for o in (ack or []) if o["op"] == OP_READ]
        pn = b.passes.get(k + 1, {})
        prev = b.passes.get(k - 1, {})
        rn = sdiff(pn["lock"], prev["lock"] + 2 * L) if pn.get("lock") is not None and prev.get("lock") is not None else None
        rec = dict(d=d, k=k, n_locks=len(locks), events=ev, pstatus_at_set_release=st,
                   out_k=out_k, out_r=out_r, next_sig=sig(pn), next_resid=rn,
                   next_clean=bool(pn.get("td") and pn.get("n_acc") == base["n_acc"]
                                   and pn.get("status") == base["status"] and out_good(out_r, lag0)))
        log.write(json.dumps(rec) + "\n"); log.flush()
        evs = " ".join(f"{e['ev']}@{e['pos']}" + (f"(n_acc {e['n_acc']})" if e['ev'] == 'td' else "")
                       + (f"(st {e['status']})" if e['ev'] == 'pd' else "") for e in ev)
        print(f"d={d:5d}  locks={len(locks)}  [{evs}]  PACKET_STATUS set/rel {st}  "
              f"out_k gross {out_k.get('gross')} lag {out_k.get('lag')}  "
              f"next clean {rec['next_clean']} resid {rn}", flush=True)
    b.stop()
    if a.hits != 2:
        b.timed([(0, OP_WONLY, 0x1A, 1), (0, OP_WONLY, 0x0E, 2), (0, OP_WONLY, 0x1A, 0)])


if __name__ == "__main__":
    main()
