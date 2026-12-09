#!/usr/bin/env python3
"""Mode A loop soak: replay one capture forever and check every pass repeats.

The capture is uploaded to the injector BRAM once, then axi_inj_ctrl loops
it in hardware: CAP_LENGTH capture samples followed by GAP_LEN noise-only
samples, with no idle slot between passes, so pass k starts exactly at input
sample k*L (L = CAP_LENGTH + GAP_LEN). The firmware (soak mode) sends one
record per IRQ event. With identical input every pass, the chip has no
legitimate reason to behave differently between passes, so after the first
pass this checks, with no reference model:

  * no accumulating drift: r(k) = SC_LOCK_SNAP(k) - SC_LOCK_SNAP(1) - (k-1)*L
    stays within one symbol M. Open Risks #74 lost one sample count at every
    packet end, so r(k) fell by one per pass without bound;
  * every step is congruent to the same value mod M, and SC_LOCK_SNAP -
    SC_FIRST_HIT never changes;
  * exactly one lock, one TRAINING_DONE and one PACKET_DONE per pass, in order;
  * when every step equals L exactly, N_ACC, Z, W and PACKET_STATUS repeat
    bit-for-bit.

Why steps need not equal L: sc_detector evaluates on a symbol grid that
sc_clr restarts at every packet end, so the next lock lands at
(packet end) + n*M. Unless L is congruent mod M to (lock -> packet end), the
lock slides against the signal by a few samples per pass and wraps back by
one symbol (a sawtooth averaging exactly L); Z then legitimately changes
because the training window slides with it. A pass length congruent to the
observed step mod M (the checker prints the gap to use) locks the grid to the
signal: every step is exactly L and the full bit-identical check applies.
The injector's UNDERRUN bit only means something in live-FIFO mode (every
replay pop sees the unused FIFO empty), so it is not checked.

Noise is off by default (the capture carries its own noise); --noise with the
per-pass reseed keeps the injected noise identical every pass too.
"""
import argparse, json, socket, struct, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ddr_io  # noqa: E402
from run_replay_sweep import (MAGIC, CMD_SET_DEBUG, MAX_SAMPLES, FS_REPLAY,  # noqa: E402
                              send, load_capture, upload, configure, drain)

CMD_LOOP_CONFIG, CMD_LOOP_START, CMD_LOOP_STOP = 16, 17, 18
IRQ_CORR_LOCK, IRQ_TRAINING_DONE, IRQ_W_MISSED, IRQ_PACKET_DONE = 1, 2, 4, 8
PKT_SOAK = 3
REC_FMT = "<III4B4s4s3sx48s16s"          # soak_rec_t, little-endian MicroBlaze
REC_LEN = struct.calcsize(REC_FMT)       # 92


def parse(data):
    if len(data) < 12 + REC_LEN or data[:4] != b"LMIM" or data[4] != PKT_SOAK:
        return None
    (seq, loops, samples, irq, pstat, scdbg, inj, first, snap, nacc, z, w
     ) = struct.unpack_from(REC_FMT, data, 12)
    return dict(seq=seq, loop_count=loops, sample_count=samples, irq=irq,
                packet_status=pstat, sc_dbg_flags=scdbg, inj_status=inj,
                sc_first_hit=int.from_bytes(first, "big"),
                sc_lock_snap=int.from_bytes(snap, "big"),
                n_acc=int.from_bytes(nacc, "big"), z=z.hex(), w_bank=w.hex())


def mod32(x):
    return x & 0xFFFFFFFF


def check(recs, L, M):
    """Return (packets, failures, notes)."""
    fails, notes = [], []
    seqs = [r["seq"] for r in recs]
    lost = sorted(set(range(seqs[0], seqs[-1] + 1)) - set(seqs)) if seqs else []
    if lost:
        notes.append(f"{len(lost)} soak records lost in transit (UDP), seq {lost[:10]}")

    # Group records into packets: a packet opens at CORR_LOCK and must see
    # TRAINING_DONE and PACKET_DONE before the next lock.
    pkts, cur = [], None
    for r in recs:
        if r["irq"] & IRQ_CORR_LOCK:
            if cur is not None:
                pkts.append(cur)
            cur = dict(lock=r, train=None, done=None, w_missed=False)
        if cur is None:
            notes.append(f"record {r['seq']} (irq=0x{r['irq']:02x}) before first lock ignored")
            continue
        if r["irq"] & IRQ_TRAINING_DONE:
            if cur["train"] is not None:
                fails.append(f"two TRAINING_DONE in one packet (record {r['seq']})")
            cur["train"] = r
        if r["irq"] & IRQ_W_MISSED:
            cur["w_missed"] = True
        if r["irq"] & IRQ_PACKET_DONE:
            if cur["done"] is not None:
                fails.append(f"two PACKET_DONE in one packet (record {r['seq']})")
            cur["done"] = r
    if cur is not None:
        pkts.append(cur)      # last one may be incomplete (stopped mid-pass)

    rows = []
    for i, p in enumerate(pkts):
        lk, tr, dn = p["lock"], p["train"], p["done"]
        rows.append(dict(
            packet=i, loop_count_at_lock=lk["loop_count"],
            sc_first_hit=lk["sc_first_hit"], sc_lock_snap=lk["sc_lock_snap"],
            d_first_hit=None if i == 0 else mod32(lk["sc_first_hit"] - pkts[i-1]["lock"]["sc_first_hit"]),
            d_lock_snap=None if i == 0 else mod32(lk["sc_lock_snap"] - pkts[i-1]["lock"]["sc_lock_snap"]),
            n_acc=tr and tr["n_acc"], z=tr and tr["z"],
            packet_status=dn and dn["packet_status"], w_bank=dn and dn["w_bank"],
            w_missed=p["w_missed"]))

    complete = [r for r in rows[:-1]]      # the last packet may be cut off
    if len(complete) < 3:
        fails.append(f"only {len(rows)} packets seen; need at least 4 to compare passes")
        return rows, fails, notes
    for r in complete:
        if r["n_acc"] is None:
            fails.append(f"packet {r['packet']}: no TRAINING_DONE before next lock")
        if r["packet_status"] is None:
            fails.append(f"packet {r['packet']}: no PACKET_DONE before next lock")
    # Pass 0 starts from an unknown chip state; compare passes 1.. only.
    ref = rows[1]
    for r in rows:
        r["residual"] = None if r["packet"] < 1 else \
            ((mod32(r["sc_lock_snap"] - ref["sc_lock_snap"] - (r["packet"] - 1) * L) + 2**31) % 2**32) - 2**31
    steps = [r["d_lock_snap"] for r in rows[2:]]
    res = [r["residual"] for r in rows[1:]]
    if len({st % M for st in steps}) != 1:
        fails.append(f"lock steps not congruent mod M={M}: {sorted({st % M for st in steps})}")
    if len({r["sc_lock_snap"] - r["sc_first_hit"] for r in rows}) != 1:
        fails.append("SC_LOCK_SNAP - SC_FIRST_HIT changes between packets")
    bad = [r for r in rows[1:] if abs(r["residual"]) >= M]
    if bad:
        fails.append(f"accumulating lock drift: residual reached {bad[0]['residual']} samples "
                     f"(>= one symbol) at packet {bad[0]['packet']}; final residual {res[-1]} "
                     f"after {len(res) - 1} passes")
    if steps and len(set(steps)) == 1 and steps[0] != L:
        fails.append(f"constant lock drift: every pass advanced {steps[0]} samples, "
                     f"{steps[0] - L:+d} per pass against L={L}")
    exact = all(st == L for st in steps)
    if exact:
        for r in complete[1:]:
            k = r["packet"]
            for f in ("n_acc", "z", "packet_status", "w_bank", "w_missed"):
                if r[f] != ref[f]:
                    fails.append(f"packet {k}: {f} differs from packet 1 ({r[f]!r} vs {ref[f]!r})")
    else:
        c = steps[0] % M if steps else 0
        notes.append(f"steps not all equal L (sawtooth: step mod M = {c}, L mod M = {L % M}); "
                     f"Z/W bit-identity not checked. For a grid-locked run use a pass length "
                     f"congruent to {c} mod {M}, e.g. --gap {(a_gap_hint(L, M, c))}")
        for r in complete[1:]:
            for f in ("n_acc", "packet_status", "w_missed"):
                if r[f] != ref[f]:
                    fails.append(f"packet {r['packet']}: {f} differs from packet 1 ({r[f]!r} vs {ref[f]!r})")
    return rows, fails, notes


def a_gap_hint(L, M, c):
    """Gap delta that makes the pass length congruent to c mod M."""
    return f"<current gap + {(c - L) % M}>"


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("capture", type=Path, help="complex .npy, or Nx2 / interleaved I/Q")
    p.add_argument("--host", default="192.168.10.2")
    p.add_argument("--samples", type=int, default=8192)
    p.add_argument("--source-rate", type=float, default=500_000)
    p.add_argument("--capture-start", type=int)
    p.add_argument("--gap", type=int, default=32768,
                   help="noise-only samples after the capture in each pass; pass length "
                        "must exceed lock + PKT_TIMEOUT_SYMS so each packet ends in its own pass")
    p.add_argument("--passes", type=int, default=200, help="stop after this many passes")
    p.add_argument("--noise", type=int, default=0, help="injector noise scale (0 = off)")
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--mod-sync", action="store_true",
                   help="clear the FPGA's injection sigma-delta modulators at the end of every "
                        "pass (stimulus only; the chip input stays uninterrupted) so each pass's "
                        "1-bit stream is bit-identical")
    p.add_argument("--debug0", type=lambda s: int(s, 0))
    p.add_argument("--debug1", type=lambda s: int(s, 0))
    p.add_argument("--sf", type=int, default=7)
    p.add_argument("--bw", type=int, choices=(125, 250), default=250,
                   help="only sets M for the checker; the firmware runs its defaults (SF7/BW250)")
    p.add_argument("--out", type=Path, default=Path("loop_soak.json"))
    p.add_argument("--ddr", action="store_true",
                   help="DDR_REPLAY bitstream: store the capture in DDR3, lifting the "
                        f"{MAX_SAMPLES}-sample BRAM limit on --samples")
    a = p.parse_args()
    if not 1 <= a.samples <= (ddr_io.DDR_SIZE // 2 if a.ddr else MAX_SAMPLES):
        p.error("--samples must fit replay BRAM (or use --ddr)")
    if a.gap < 0 or a.passes < 4:
        p.error("--gap must be >= 0 and --passes >= 4")
    iq, start = load_capture(a.capture, a.samples, a.source_rate, a.capture_start)
    L = len(iq) + a.gap

    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("0.0.0.0", 5006))
    send(s, a.host, CMD_LOOP_STOP); time.sleep(0.01)
    if a.debug0 is not None:
        send(s, a.host, CMD_SET_DEBUG, bytes((a.debug0, a.debug1 or 0))); time.sleep(0.005)
    if a.ddr:
        drain(s)
        ddr_io.upload(s, a.host, iq)
        print(f"ddr verify: {ddr_io.verify(s, a.host, iq)} windows OK")
        configure(s, a.host, 1, a.seed, 0.0, 0.0, a.noise)   # coeffs/noise; CAP_LENGTH unused
        time.sleep(0.005)
        ddr_io.config(s, a.host, len(iq))
    else:
        try:   # a DDR build left in DDR_SRC would ignore the BRAM upload
            ddr_io.config(s, a.host, 0, src=False)
        except (TimeoutError, RuntimeError):
            pass   # pre-DDR firmware: no ack, nothing to reset
        upload(s, a.host, iq)
        configure(s, a.host, len(iq), a.seed, 0.0, 0.0, a.noise)
    time.sleep(0.005)
    send(s, a.host, CMD_LOOP_CONFIG, struct.pack(">IB", a.gap, 0x3 | (0x4 if a.mod_sync else 0)))   # LOOP_EN|RESEED[|MOD_SYNC]
    time.sleep(0.005)
    drain(s)
    send(s, a.host, CMD_LOOP_START)

    duration = a.passes * L / FS_REPLAY
    print(f"looping {len(iq)} capture + {a.gap} gap = {L} samples/pass "
          f"({L / FS_REPLAY * 1e3:.1f} ms) for {a.passes} passes, ~{duration:.0f} s")
    recs, end = [], time.monotonic() + duration + 1.0
    s.settimeout(0.5)
    while time.monotonic() < end:
        try:
            data, _ = s.recvfrom(2048)
        except socket.timeout:
            continue
        r = parse(data)
        if r:
            recs.append(r)
    send(s, a.host, CMD_LOOP_STOP)
    if a.ddr:
        st, fetched = ddr_io.status(s, a.host)
        print(f"DDR_STATUS 0x{st:08x} (underrun={st >> 1 & 1}, axi_err={st >> 2 & 1}), fetched {fetched}")
        if st & 0x6:
            print("WARNING: DDR reader underrun / AXI error -- stimulus was not clean")

    M = 1 << (a.sf + (1 if a.bw == 250 else 2))
    rows, fails, notes = check(recs, L, M)
    result = dict(capture=str(a.capture), capture_start=start, samples=len(iq), gap=a.gap, mod_sync=a.mod_sync,
                  pass_len=L, passes_requested=a.passes, records=len(recs),
                  packets=len(rows), passed=not fails, failures=fails, notes=notes,
                  packet_rows=rows, raw_records=recs)
    a.out.write_text(json.dumps(result, indent=1))
    for n in notes:
        print("note:", n)
    snaps = [r["d_lock_snap"] for r in rows[2:]]
    if snaps:
        from collections import Counter
        res = [r["residual"] for r in rows[1:]]
        print(f"SC_LOCK_SNAP steps (L={L}): {dict(Counter(snaps).most_common(4))}; "
              f"residual range [{min(res)}, {max(res)}], final {res[-1]} after {len(res) - 1} passes")
    if fails:
        print(f"FAIL: {len(fails)} problems over {len(rows)} packets; first ones:")
        for f in fails[:15]:
            print("  ", f)
    else:
        print(f"PASS: {len(rows)} packets, every pass after the first identical")
    print(f"-> {a.out}")
    sys.exit(0 if not fails else 1)


if __name__ == "__main__":
    main()
