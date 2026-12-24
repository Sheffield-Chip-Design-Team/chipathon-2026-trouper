#!/usr/bin/env python3
"""Packet-triggered MRC over SPI0 CE0, with the Pi as the sole register master.

Use SW0 up on the Arty. The default profile matches the job 9813 SF7/BW250
replay loop. Start from cold reset on silicon. Leaves RX_HOLD asserted on exit.
"""
import argparse
import ctypes
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from pi_blind_host import Chip, REG, FS, _to_w, s24

LOCK_SNAP = 0x2C
WGT_CTRL = 0x1E
# PACKET_STATUS phase, active, done, valid and missed. Ignore stale W_PENDING.
STATUS_MASK = 0xDF
TRAINING, WAITING, APPLIED = 0x03, 0x15, 0x57
GUARD_NS = 150_000  # 8 us commit on the wire at 2 MHz plus host/CDC margin


def configure(chip, sf, bw):
    if not 7 <= sf <= 12 or bw not in (125, 250):
        raise ValueError("unsupported SF or bandwidth")
    if chip.rd(REG["TACC_CFG"])[0] & 0x10:
        raise IOError("stop the blind host before entering packet mode")
    if chip.rd(REG["PSRAM_CTRL"])[0] & 8:
        raise IOError("external QSPI owner active")
    chip.wr(REG["RX_HOLD"], 3)
    chip.verify(REG["RX_HOLD"], 1)
    chip.wait_idle()
    if chip.confirmed(REG["PACKET"]) & 0x40:
        raise IOError("stale W_VALID in idle, cold-reset the bench")
    if chip.confirmed(REG["TSTAT"]) & 2:
        raise IOError("noise training is active")
    if chip.rd(REG["TRIM"])[0] > 4:
        raise IOError("unsafe PSRAM trim")
    if not chip.rd(REG["PSRAM_CTRL"])[0] & 1:
        time.sleep(0.000150)
        chip.configure(REG["PSRAM_CTRL"], 1)
        time.sleep(0.05)
    if not chip.confirmed(REG["PSRAM_STATUS"]) & 8:
        raise IOError("PSRAM failed to initialise")
    chip.configure(REG["MIMO_CTRL"], 0xF0)
    chip.configure(REG["SF"], sf, int(bw == 125), 80)  # timeout in symbols
    chip.configure(REG["SC_THR"], 1, 0, 2)  # threshold 256, two hits
    chip.configure(REG["COMB_CFG"], 0x10)
    chip.configure(REG["TACC_CFG"], 8)  # packet mode, eight symbols, unfiltered
    chip.configure(REG["DLY_LO"], 0xDC, 5)  # 1500 samples = 3 ms
    chip.configure(0x7B, 1)
    chip.wr(REG["PSRAM_CTRL"], 3)  # keep enabled, clear sticky errors
    chip.wr(WGT_CTRL, 0x20)  # W1C W_WR_REJECTED
    chip.wr(REG["IRQ_CLEAR"], 0x1F)
    chip.verify(REG["RX_HOLD"], 1)
    chip.configure(REG["RX_HOLD"], 0)


def ready_to_commit(chip, lock):
    if chip.rd(LOCK_SNAP, 4) != lock or chip.confirmed(REG["PSRAM_STATUS"]) & 0xFC != 0x88:
        return False
    # Confirm packet phase and weight flags together in two independent bursts.
    status = chip.rd(REG["PACKET"], 3)
    return (status == chip.rd(REG["PACKET"], 3)
            and status[0] & STATUS_MASK == WAITING and not status[2] & 0x38)


def reference_weights(row, diag):
    """Z[0,k] = x0 * conj(xk) already has the combiner's required phase."""
    energy = int.from_bytes(diag, "big")
    parts = [s24(row[i:i+3]) for i in range(0, 18, 3)]
    if energy in (0, 0xFFFFFF) or any(v in (-0x800000, 0x7FFFFF) for v in parts):
        return None
    # _to_w conjugates its input for the direct complex multiplier.
    return _to_w([complex(energy)] + [complex(i, -q) for i, q in zip(parts[::2], parts[1::2])])


def eigen_weights(raw):
    """Principal eigenvector of Z from the 0x40-0x6F window (Z[k,l] = x_k*conj(x_l)).

    Plain Python: NumPy's per-call overhead dominates 4x4 maths on a Pi 3.
    Returns None for an empty or saturated matrix.
    """
    rail = (0x7FFFFF, -0x800000)
    off = [int.from_bytes(raw[i:i+3], "big", signed=True) for i in range(0, 36, 3)]
    d0, d1, d2, d3 = diag = [int.from_bytes(raw[i:i+3], "big") for i in range(36, 48, 3)]
    if not any(diag) or 0xFFFFFF in diag or any(v in rail for v in off):
        return None
    b, c, d, e, f, g = [complex(off[i], off[i+1]) for i in range(0, 12, 2)]
    bc, cc, dc = b.conjugate(), c.conjugate(), d.conjugate()
    ec, fc, gc = e.conjugate(), f.conjugate(), g.conjugate()
    # Start on the strongest antenna's column, so a faded antenna costs nothing.
    w, x, y, z = ((d0, bc, cc, dc), (b, d1, ec, fc),
                  (c, e, d2, gc), (d, f, g, d3))[diag.index(max(diag))]
    m = min(diag)  # shift by min(diag): removes the common noise floor
    d0, d1, d2, d3 = d0 - m, d1 - m, d2 - m, d3 - m
    # No rescaling needed: 7 steps of 24-bit values stay far inside a float.
    for _ in range(7):
        w, x, y, z = (d0*w + b*x + c*y + d*z, bc*w + d1*x + e*y + f*z,
                      cc*w + ec*x + d2*y + g*z, dc*w + fc*x + gc*y + d3*z)
    return _to_w([w, x, y, z])


def build_eigen(src=Path(__file__).with_name("eig4.c"), lib=None):
    """Compile eig4.c (if stale) and return a drop-in for eigen_weights()."""
    lib = lib or src.with_suffix(".so")
    if not lib.exists() or lib.stat().st_mtime < src.stat().st_mtime:
        subprocess.run(["gcc", "-O2", "-shared", "-fPIC", "-o", str(lib), str(src), "-lm"],
                       check=True)
    fn = ctypes.CDLL(str(lib.resolve())).eig4_weights
    out = (ctypes.c_uint8 * 16)()
    return lambda raw: list(out) if fn(raw, out) else None


SKIPS = (None, "late or stale at entry", "invalid count", "empty or saturated covariance",
         "late before write", "rejected or stale before commit", "late before commit")
FAULTS = {-1: "SPI transfer failed", -2: "SPI readback mismatch at 0x30",
          -3: "unstable SPI read", -4: "commit verification failed"}
XFER = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.POINTER(ctypes.c_uint8), ctypes.c_int)


class CommitResult(ctypes.Structure):
    _fields_ = [("done_ns", ctypes.c_uint64), ("n_acc", ctypes.c_uint32),
                ("w", ctypes.c_uint8 * 16), ("status", ctypes.c_uint8),
                ("flags", ctypes.c_uint8)]


def build_commit(src=Path(__file__).with_name("commit4.c"), lib=None, transfer=None):
    """Compile commit4.c and return a drop-in for commit() (eigenvector only).

    transfer replaces the spidev ioctl in tests: a function like spidev.xfer2.
    """
    lib = lib or src.with_suffix(".so")
    srcs = [src, src.with_name("eig4.c")]
    if not lib.exists() or lib.stat().st_mtime < max(f.stat().st_mtime for f in srcs):
        subprocess.run(["gcc", "-O2", "-shared", "-fPIC", "-o", str(lib),
                        *map(str, srcs), "-lm"], check=True)
    fn = ctypes.CDLL(str(lib.resolve())).commit4
    fn.argtypes = [ctypes.c_int, ctypes.c_uint32, ctypes.c_char_p, ctypes.c_uint64,
                   ctypes.c_uint32, ctypes.POINTER(CommitResult), XFER]

    def hook(buf, n):
        try:  # ctypes swallows exceptions: turn one into a failed transfer
            rx = transfer([buf[i] for i in range(n)])
            for i, value in enumerate(rx):  # test models may return less for writes
                buf[i] = value
            return 0
        except Exception:
            return 1

    test = XFER(hook) if transfer else XFER()

    def run(chip, lock, last_training_ns, symbol_samples):
        out = CommitResult()
        fd, hz = (-1, 0) if transfer else (chip.spi.fileno(), chip.spi.max_speed_hz)
        code = fn(fd, hz, bytes(lock), commit_deadline(last_training_ns, symbol_samples),
                  8 * symbol_samples, ctypes.byref(out), test)
        result = dict(lock=int.from_bytes(lock, "big"), committed=code == 0, n_acc=out.n_acc)
        if code > 0:
            result.update(skipped=SKIPS[code],
                          elapsed_us=(time.monotonic_ns() - last_training_ns) // 1000)
            return result
        result.update(weights=bytes(out.w).hex(), status=out.status, flags=out.flags)
        if code:
            raise IOError(f"{FAULTS[code]}: {result}")
        result["service_us"] = (out.done_ns - last_training_ns) // 1000
        return result

    return run


def commit_deadline(last_training_ns, symbol_samples):
    # FSM expires at window + 5 symbols. Replay starts 1500 samples after
    # training. Use the last pre-completion observation, even if Linux stalled.
    budget = min(5 * symbol_samples, 1500) * 1_000_000_000 // FS
    return last_training_ns + budget - GUARD_NS


def read_weights(chip, method, solve=None):
    if method == "eigvec":
        return (solve or eigen_weights)(chip.rd(REG["Z"], 48))
    return reference_weights(chip.rd(REG["Z"], 18), chip.rd(0x64, 3))


def commit(chip, lock, last_training_ns, symbol_samples, method="eigvec", solve=None):
    """Only accept the transition observed from phase 1 on this same lock."""
    deadline = commit_deadline(last_training_ns, symbol_samples)
    result = dict(lock=int.from_bytes(lock, "big"), committed=False)

    def skip(reason):
        result.update(skipped=reason, elapsed_us=(time.monotonic_ns() - last_training_ns) // 1000)
        return result

    # receive() just confirmed phase 2, active and TRAINING_DONE.
    if time.monotonic_ns() >= deadline:
        return skip("late or stale at entry")
    n = int.from_bytes(chip.rd(REG["N_ACC"], 3), "big")
    result["n_acc"] = n
    if not 0 < n <= 8 * symbol_samples:
        return skip("invalid count")
    weights = read_weights(chip, method, solve)
    if weights is None:
        return skip("empty or saturated covariance")
    if time.monotonic_ns() >= deadline:
        return skip("late before write")
    # Shadow bytes do nothing until W_COMMIT, so the lock and packet state are
    # checked once, after the write, immediately before the pulse.
    chip.wr(REG["W"], *weights)
    chip.verify(REG["W"], *weights)
    if not ready_to_commit(chip, lock):
        return skip("rejected or stale before commit")
    if time.monotonic_ns() >= deadline:
        return skip("late before commit")
    # Only this guarded packet path may issue the pulse. Generic writes
    # reject W_COMMIT, including bursts reaching it by accident.
    chip.spi.xfer2([WGT_CTRL, 1])
    result["service_us"] = (time.monotonic_ns() - last_training_ns) // 1000
    result["weights"] = bytes(weights).hex()
    status = chip.confirmed(REG["PACKET"])
    flags = chip.confirmed(WGT_CTRL)
    result.update(status=status, flags=flags)
    if (status & STATUS_MASK != APPLIED or flags & 0x38 or
            chip.rd(LOCK_SNAP, 4) != lock):
        raise IOError(f"commit verification failed: {result}")
    result["committed"] = True
    return result


def receive(chip, symbol_samples, seconds, method="eigvec", solve=None, fast=None):
    end = time.monotonic() + seconds
    lock = None
    while time.monotonic() < end:
        before = time.monotonic_ns()
        state = chip.confirmed(REG["PACKET"]) & STATUS_MASK
        if state == TRAINING:
            if lock is None:
                lock = chip.rd(LOCK_SNAP, 4)
            last_training_ns = before
        elif lock is not None:
            if state == WAITING:
                result = (fast(chip, lock, last_training_ns, symbol_samples) if fast else
                          commit(chip, lock, last_training_ns, symbol_samples, method, solve))
            else:
                result = dict(lock=int.from_bytes(lock, "big"), committed=False, status=state)
            if result["committed"]:
                time.sleep(0.0035)
                psram = chip.confirmed(REG["PSRAM_STATUS"])
                result["psram"] = psram
                result["replay"] = (psram & 0xFC == 0x98 and chip.rd(LOCK_SNAP, 4) == lock)
            yield result
            lock = None
        elif not state & 1:
            if state & 0x40:
                raise IOError("W_VALID stuck in idle")
            time.sleep(0.0002)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=float, default=5)
    parser.add_argument("--sf", type=int, choices=range(7, 13), default=7)
    parser.add_argument("--bw", type=int, choices=(125, 250), default=250)
    parser.add_argument("--method", choices=("eigvec", "row"), default="eigvec",
                        help="weights from the eigenvector of Z, or from antenna 0's row (faster)")
    parser.add_argument("--commit", choices=("c", "python"), default="c",
                        help="commit path for the eigenvector method: commit4.c, or the "
                             "Python reference (easier to modify, slower)")
    parser.add_argument("--cpu", type=int, help="CPU to run on (default: the isolated one, if any)")
    args = parser.parse_args()
    if args.seconds <= 0:
        parser.error("--seconds must be positive")
    samples = (1 << args.sf) * (FS // (args.bw * 1000))
    cpu = args.cpu
    if cpu is None:
        try:
            with open("/sys/devices/system/cpu/isolated") as f:
                cpu = int(f.read().replace("-", ",").split(",")[0])
        except (OSError, ValueError):
            pass
    if cpu is not None:
        os.sched_setaffinity(0, {cpu})
    solve = fast = None
    if args.method == "eigvec":
        try:
            solve = build_eigen()
            if args.commit == "c":
                fast = build_commit()
        except (OSError, subprocess.SubprocessError) as error:
            print(f"C not built ({error}): using Python, expect missed commits at SF7",
                  file=sys.stderr)
    chip = Chip(2_000_000)
    total = commits = replay = 0
    try:
        chip.verify(REG["CHIP_ID"], 0xA7)
        configure(chip, args.sf, args.bw)
        try:
            for row in receive(chip, samples, args.seconds, args.method, solve, fast):
                print(json.dumps(row), flush=True)
                total += 1
                commits += row["committed"]
                replay += row.get("replay", False)
        finally:
            chip.configure(REG["RX_HOLD"], 1)
            chip.wait_idle()
            chip.wr(REG["IRQ_CLEAR"], 0x1F)
    finally:
        chip.spi.close()
    print(json.dumps(dict(observed=total, committed=commits, replay=replay)))
    if not replay or commits != replay:
        raise SystemExit("packet replay verification failed")


if __name__ == "__main__":
    main()
