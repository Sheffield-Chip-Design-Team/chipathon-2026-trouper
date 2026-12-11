#!/usr/bin/env python3
"""How much do Z and W move when the SC symbol grid moves?

The SC grid (and so timing_ref and the training window) re-anchors on events
such as a packet ending without replay (Open Risk #84), an RX_HOLD pulse or a
PSRAM_EN toggle. With replay held off (REPLAY_DELAY 0x77/0x78 = 0xFFFF) every
packet ends without replay, so the grid walks -1 sample per pass and a run of
>= M passes visits every grid offset. MOD_SYNC keeps the stimulus bit-identical,
so all Z/W variation is the chip's.

Per pass: raw Z (6 pairs + 4 diagonals, 24-bit [31:8]) and the firmware's W.
Reported against the replay-on baseline: relative Z change, and the combining
efficiency of each pass's W against (a) the baseline W and (b) the principal
eigenvector of the baseline Z, as a gain loss in dB.
"""
import argparse, json, struct, sys, time
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from long_soak import Link, sdiff  # noqa: E402
from rf_to_fpga import (chip_cfg, upload, configure, drain, parse,  # noqa: E402
                        CMD_LOOP_CONFIG, CMD_LOOP_START, CMD_LOOP_STOP,
                        IRQ_CORR_LOCK, IRQ_TRAINING_DONE, IRQ_PACKET_DONE)

CMD_REG_WRITE = 12


def s24(b):
    v = int.from_bytes(b, "big")
    return v - (1 << 24) if v & 0x800000 else v


def z_matrix(zhex):
    z = bytes.fromhex(zhex)
    R = np.zeros((4, 4), complex)
    pairs = [(0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3)]
    for i, (k, l) in enumerate(pairs):
        re, im = s24(z[6 * i:6 * i + 3]), s24(z[6 * i + 3:6 * i + 6])
        R[k, l] = re + 1j * im
        R[l, k] = np.conj(R[k, l])
    for k in range(4):
        R[k, k] = s24(z[36 + 3 * k:39 + 3 * k])
    return R


def w_vec(whex):
    w = bytes.fromhex(whex)
    v = [struct.unpack(">hh", w[4 * k:4 * k + 4]) for k in range(4)]
    return np.array([re + 1j * im for re, im in v])


def eff_db(w, ref):
    num = abs(np.vdot(w, ref)) ** 2
    den = np.vdot(w, w).real * np.vdot(ref, ref).real
    return 10 * np.log10(max(num / den, 1e-12)) if den > 0 else float("nan")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("window", type=Path)
    ap.add_argument("--base", type=int, default=30)
    ap.add_argument("--walk", type=int, default=300)
    ap.add_argument("--gap", type=int, default=32770)
    ap.add_argument("--host", default="192.168.10.2")
    ap.add_argument("--log", type=Path, default=Path("rf_results/z_grid_spread.jsonl"))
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

    set_delay(1500)
    upload(link.s, a.host, iq)
    configure(link.s, a.host, len(iq), 1, 0.0, 0.0, 0)
    time.sleep(0.01)
    link.send(CMD_LOOP_CONFIG, struct.pack(">IB", a.gap, 0x7)); time.sleep(0.01)
    drain(link.s)
    link.send(CMD_LOOP_START)

    rows, phase, switched = {}, "A", None
    log = a.log.open("w")
    end = time.monotonic() + (a.base + a.walk + 20) * L / 500e3 + 30
    while time.monotonic() < end:
        d = link.pending.pop(0) if link.pending else None
        if d is None:
            raw = link.recv(0.5)
            d = parse(raw) if raw else None
        if not d:
            continue
        lc, irq = d["loop_count"], d["irq"]
        p = rows.setdefault(lc, dict(loop=lc, phase=phase))
        if irq & IRQ_CORR_LOCK:
            p["lock"] = d["sc_lock_snap"]
        if irq & IRQ_TRAINING_DONE:
            p["z"] = d["z"]; p["n_acc"] = d["n_acc"]
        if irq & IRQ_PACKET_DONE:
            p["w"] = d["w_bank"]
            log.write(json.dumps(p) + "\n"); log.flush()
            if phase == "A" and lc >= a.base:
                set_delay(0xFFFF); phase = "B"; switched = lc + 1      # lands in this gap
            elif phase == "B" and lc >= switched + a.walk:
                break
    link.send(CMD_LOOP_STOP)
    time.sleep(0.2)   # let the in-flight packet time out: 0x77/0x78 drop writes while PACKET_ACTIVE (#89)
    set_delay(1500)

    A = [r for k, r in sorted(rows.items()) if r["phase"] == "A" and k >= 3 and "z" in r and "w" in r]
    B = [r for k, r in sorted(rows.items()) if r["phase"] == "B" and k > switched and "z" in r and "w" in r]
    R0 = z_matrix(A[-1]["z"]); w0 = w_vec(A[-1]["w"])
    ev = np.linalg.eigh(R0)[1][:, -1]
    lock0 = A[-1]["lock"]; k0 = A[-1]["loop"]
    out = []
    for r in A[-5:] + B:
        R = z_matrix(r["z"]); w = w_vec(r["w"])
        grid = sdiff(r["lock"], lock0 + (r["loop"] - k0) * L) if r.get("lock") is not None else None
        out.append(dict(loop=r["loop"], phase=r["phase"], grid=grid, n_acc=r["n_acc"],
                        dz=np.linalg.norm(R - R0) / np.linalg.norm(R0),
                        ddiag=float(np.max(np.abs(np.diag(R).real - np.diag(R0).real) / np.diag(R0).real)),
                        loss_vs_w0=-eff_db(w, w0), loss_vs_eig=-eff_db(np.conj(w), ev),
                        loss0_vs_eig=-eff_db(np.conj(w0), ev)))
    dz = np.array([o["dz"] for o in out if o["phase"] == "B"])
    lw = np.array([o["loss_vs_w0"] for o in out if o["phase"] == "B"])
    le = np.array([o["loss_vs_eig"] for o in out if o["phase"] == "B"])
    grids = sorted({o["grid"] for o in out if o["phase"] == "B" and o["grid"] is not None})
    print(f"baseline A: {len(A)} passes; walk B: {len(B)} passes, grid offsets {grids[0]}..{grids[-1]} "
          f"({len(grids)} distinct)")
    print(f"baseline W vs eigvec(Z0): loss {out[0]['loss0_vs_eig']:.4f} dB")
    print(f"relative Z change  ||R-R0||/||R0||: median {np.median(dz):.2e}  max {dz.max():.2e}")
    print(f"max diag change: {max(o['ddiag'] for o in out if o['phase'] == 'B'):.2e}")
    print(f"W vs baseline W    gain loss dB: median {np.median(lw):.4f}  max {lw.max():.4f}")
    print(f"W vs eigvec(Z0)    gain loss dB: median {np.median(le):.4f}  max {le.max():.4f}")
    print(f"distinct W: {len({r['w'] for r in B})}, distinct Z: {len({r['z'] for r in B})}, "
          f"N_ACC {sorted({r['n_acc'] for r in B})}")
    (a.log.with_suffix(".summary.json")).write_text(json.dumps(out, indent=0))


if __name__ == "__main__":
    main()
