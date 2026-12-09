#!/usr/bin/env python3
"""A/B test: does the PSRAM state at packet end move the SC symbol grid?

Hypothesis (3 h soak, pass 93,065 locked 1 sample early after a W_MISSED
packet): sc_detector's symbol grid (sym_cnt) is restarted by sc_clr at packet
end and advances only on PSRAM-processed samples (del_valid). When the packet
ends while psram_buf_ctrl is in S_REPLAY, Open Risk #84 drops the in-flight
capture, so that sample is never processed and the next grid starts one
sample later. With no replay running at packet end (no TRAINING_DONE, or
replay held off), the sample is processed and the grid starts one earlier.
Packet length is timed from timing_ref, so the shift persists.

Method: loop one window with MOD_SYNC; phases A (replay normal), B (replay
held off: REPLAY_DELAY 0x77/0x78 = 0xFFFF), A again. Register writes are sent
right after PACKET_DONE so they land in the gap (write-gated !packet_active).
Prediction: lock residual -1 at the first lock after A->B takes effect, +1
after B->A, 0 elsewhere.
"""
import argparse, hashlib, json, struct, sys, time
from collections import Counter
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from long_soak import Link, sdiff  # noqa: E402
from rf_to_fpga import (chip_cfg, upload, configure, drain, parse,  # noqa: E402
                        CMD_LOOP_CONFIG, CMD_LOOP_START, CMD_LOOP_STOP,
                        IRQ_CORR_LOCK, IRQ_TRAINING_DONE, IRQ_PACKET_DONE)

CMD_REG_WRITE = 12
DEFAULT_DELAY = 1500


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("window", type=Path)
    ap.add_argument("--per-phase", type=int, default=100)
    ap.add_argument("--gap", type=int, default=32770)
    ap.add_argument("--host", default="192.168.10.2")
    ap.add_argument("--log", type=Path, default=Path("replay_grid_ab.jsonl"))
    a = ap.parse_args()

    iq = np.load(a.window).astype(np.int8)
    L = len(iq) + a.gap
    link = Link(a.host)
    link.send(CMD_LOOP_STOP); time.sleep(0.05)
    chip_cfg(link.s, a.host, 7, 250)

    def set_delay(v):
        for _ in range(2):
            link.send(CMD_REG_WRITE, bytes([0x77, v & 0xFF]))
            link.send(CMD_REG_WRITE, bytes([0x78, (v >> 8) & 0xFF]))

    set_delay(DEFAULT_DELAY)
    upload(link.s, a.host, iq)
    configure(link.s, a.host, len(iq), 1, 0.0, 0.0, 0)
    time.sleep(0.01)
    link.send(CMD_LOOP_CONFIG, struct.pack(">IB", a.gap, 0x7)); time.sleep(0.01)
    drain(link.s)
    link.send(CMD_LOOP_START)

    plan = [("A", DEFAULT_DELAY), ("B", 0xFFFF), ("A2", DEFAULT_DELAY)]
    phase_i, phase_start = 0, None
    switched_at = {}             # phase name -> loop_count whose packet end used it first
    prev = None
    rows = {}
    log = a.log.open("w")
    end = time.monotonic() + 3 * a.per_phase * L / 500e3 + 30
    while time.monotonic() < end:
        d = link.pending.pop(0) if link.pending else None
        if d is None:
            raw = link.recv(0.5)
            d = parse(raw) if raw else None
        if not d:
            continue
        lc, irq = d["loop_count"], d["irq"]
        p = rows.setdefault(lc, dict(loop=lc, phase=plan[phase_i][0]))
        if irq & IRQ_CORR_LOCK:
            p["lock"] = d["sc_lock_snap"]
            if prev is not None:
                p["resid"] = sdiff(p["lock"], prev[1] + (lc - prev[0]) * L)
            prev = (lc, p["lock"])
        if irq & IRQ_TRAINING_DONE:
            p["n_acc"] = d["n_acc"]
            p["z"] = hashlib.sha1(d["z"].encode()).hexdigest()[:10]
        if irq & IRQ_PACKET_DONE:
            p["status"] = d["packet_status"]
            log.write(json.dumps(p) + "\n"); log.flush()
            if phase_start is None:
                phase_start = lc
            if lc - phase_start + 1 >= a.per_phase:
                phase_i += 1
                if phase_i >= len(plan):
                    break
                set_delay(plan[phase_i][1])      # lands in this pass's gap
                switched_at[plan[phase_i][0]] = lc + 1
                phase_start = lc + 1
                print(f"pass {lc}: -> phase {plan[phase_i][0]} (REPLAY_DELAY {plan[phase_i][1]})", flush=True)
    link.send(CMD_LOOP_STOP)
    time.sleep(0.2)   # let the in-flight packet time out: 0x77/0x78 drop writes while PACKET_ACTIVE (#89)
    set_delay(DEFAULT_DELAY)

    res = Counter(); nz = Counter()
    for lc in sorted(rows):
        r = rows[lc]
        if r.get("resid", 0) != 0:
            print(f"pass {lc} phase {r['phase']}: resid {r['resid']}  n_acc {r.get('n_acc')}  z {r.get('z')}")
        res[(r["phase"], r.get("resid"))] += 1
        nz[(r["phase"], r.get("n_acc"), r.get("z"))] += 1
    print("switches (first pass whose packet end used the new setting):", switched_at)
    print("residuals by phase:", dict(res))
    print("n_acc/z by phase:", dict(nz))


if __name__ == "__main__":
    main()
