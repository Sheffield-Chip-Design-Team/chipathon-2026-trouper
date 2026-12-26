#!/usr/bin/env python3
"""Packet-triggered MRC over SPI (--bus, --cs), with the Pi as the sole register master.

The default is the taped-out A40 on SPI bus 1: run a40_bringup.py first. For the Arty use --target arty
and SW0 up; the default profile matches its job 9813 SF7/BW250 replay loop. Leaves RX_HOLD asserted on exit.
"""
import argparse
import ctypes
import hashlib
import json
import os
import platform
import subprocess
import sys
import time
from pathlib import Path

from a40_bringup import PACKET_DONE, park, recover_idle_w_valid, startup_checks
from pi_blind_host import (Chip, REG, FS, TIMEOUT_SYMS, _to_w, realtime, s24, service_time, spi_overhead,
                           stop_on_signals)

LOCK_SNAP = 0x2C
WGT_CTRL = 0x1E
BACKDATE = 0x7B
# PACKET_STATUS phase, active, done, valid and missed. Ignore stale W_PENDING.
STATUS_MASK = 0xDF
TRAINING, WAITING, APPLIED = 0x03, 0x15, 0x57
GUARD_NS = 150_000  # 8 us commit on the wire at 2 MHz plus host/CDC margin


# SPI transfers and bytes from the last training poll to the W_COMMIT pulse, eigenvector method
COMMIT_COST = 14, 114
UNSEEN = "training not observed"


def timeout_syms(sf, bw, size):
    """PKT_TIMEOUT_SYMS that lets a payload of this many bytes out in full (planning/Firmware Spec.md 0b), for an
    8-symbol preamble, explicit header, CRC and coding rate 4/5. The chip is deaf for this long after every lock."""
    slow = (1 << sf) / bw > 16                    # low-data-rate optimisation, as the SX1302 driver sets it (SET_PPM_ON)
    payload = 8 + max(-(-(8 * size - 4 * sf + 44) // (4 * (sf - 2 * slow))) * 5, 0)
    need = int(8 + 4.25 + payload + 9 + 1516 * bw / 500 / (1 << sf)) + 3
    if need > 255:
        raise ValueError(f"{size} bytes need {need} symbols at SF{sf}/{bw} kHz, the chip's limit is 255")
    return need


def least_timeout(sf, bw):
    """Below this the packet ends before its replay can be seen: training, 1516 samples, then a margin."""
    return max(13, int(8 + 1516 * bw / 500 / (1 << sf)) + 3)


def configure(chip, sf, bw, antenna=0, timeout=None):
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
        recover_idle_w_valid(chip)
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
    chip.configure(REG["SF"], sf, int(bw == 125), timeout or TIMEOUT_SYMS[bw][sf - 7])
    chip.configure(REG["SC_THR"], 1, 0, 2)  # threshold 256, two hits
    chip.configure(0x1B, antenna)  # the detector hears this antenna only, no prefilter
    chip.configure(REG["COMB_CFG"], 0x10)
    chip.configure(REG["TACC_CFG"], 8)  # packet mode, eight symbols, unfiltered
    chip.configure(REG["DLY_LO"], 0xDC, 5)  # 1500 samples = 3 ms
    chip.configure(BACKDATE, 1)
    chip.wr(REG["PSRAM_CTRL"], 3)  # keep enabled, clear sticky errors
    chip.wr(WGT_CTRL, 0x20)  # W1C W_WR_REJECTED
    chip.wr(REG["IRQ_CLEAR"], 0x1F)
    chip.verify(REG["RX_HOLD"], 1)
    try:
        chip.configure(REG["RX_HOLD"], 0)
    except BaseException:  # Ctrl-C or a bad readback: do not leave the receiver running unattended
        chip.wr(REG["RX_HOLD"], 1)
        raise


def clear_sticky(chip):
    """Report and clear errors that would otherwise block every later commit."""
    psram = chip.confirmed(REG["PSRAM_STATUS"]) & 0x64
    flags = chip.confirmed(WGT_CTRL) & 0x30
    if psram:
        chip.wr(REG["PSRAM_CTRL"], 3)
    if flags & 0x10 and not psram:
        chip.wr(REG["PSRAM_CTRL"], 3)  # PSRAM_CLR_ERR also clears W_COMMIT_LATE
    if flags & 0x20:
        chip.wr(WGT_CTRL, 0x20)
    names = {0x40: "OVERFLOW", 0x20: "REPLAY_MISSED", 0x04: "SAMPLE_SKIP"}
    return ([n for bit, n in names.items() if psram & bit]
            + ["W_COMMIT_LATE"] * bool(flags & 0x10) + ["W_WR_REJECTED"] * bool(flags & 0x20))


def ready_to_commit(chip, lock):
    if chip.rd(LOCK_SNAP, 4) != lock or chip.confirmed(REG["PSRAM_STATUS"]) & 0xFC != 0x88:
        return False
    # Confirm packet phase and weight flags together in two independent bursts.
    status = chip.rd(REG["PACKET"], 3)
    return (status == chip.rd(REG["PACKET"], 3)
            and status[0] & STATUS_MASK == WAITING and not status[2] & 0x38)


RAIL = (0x7FFFFF, -0x800000)    # a cross term here with small energies is a corrupted read


def reference_weights(row, diag):
    """Z[0,k] = x0 * conj(xk) already has the combiner's required phase."""
    energy = int.from_bytes(diag, "big")
    parts = [s24(row[i:i+3]) for i in range(0, 18, 3)]
    # Only antenna 0's energy is read. The others reach at most 2^32 in the 8 * 2^14 samples that configure() and the
    # count check allow, so below 2^30 no Z[0,k] can have clamped. A longer window needs a lower limit (15 symbols:
    # 0x222222). See saturated() in pi_blind_host.py.
    if not 0 < energy < 0x3FFFFF or any(v in RAIL for v in parts):
        return None
    # _to_w conjugates its input for the direct complex multiplier.
    return _to_w([complex(energy)] + [complex(i, -q) for i, q in zip(parts[::2], parts[1::2])])


def eigen_weights(raw):
    """Noise-weighted MRC weights from the 0x40-0x6F window (Z[k,l] = x_k*conj(x_l)).

    Z = signal * h*h^H + noise on the diagonal only. Each antenna's signal energy follows from the cross terms:
    Z[k,l]*Z[l,m]*Z[m,k] / |Z[l,m]|^2 = |h_k|^2, averaged over the three pairs l,m. The rest of the diagonal is noise.
    Where the cross terms are too weak to tell (fewer than three antennas receive), it falls back to removing the
    noise that all antennas share. The weights are the eigenvector of the signal part, divided by the noise.

    All this assumes one transmitter. If the cross terms do not fit one (another packet was on the air), the split is
    wrong and could suppress the wanted signal, so the plain eigenvector of Z is used instead.

    Plain Python: NumPy's per-call overhead dominates 4x4 maths on a Pi 3.
    Returns None for an empty or saturated matrix.
    """
    off = [int.from_bytes(raw[i:i+3], "big", signed=True) for i in range(0, 36, 3)]
    d0, d1, d2, d3 = diag = [int.from_bytes(raw[i:i+3], "big") for i in range(36, 48, 3)]
    # At 2^31 or above a cross term may have clamped: see saturated() in pi_blind_host.py.
    if not 0 < max(diag) < 0x7FFFFF or any(v in RAIL for v in off):
        return None
    b, c, d, e, f, g = [complex(off[i], off[i+1]) for i in range(0, 12, 2)]
    bc, cc, dc = b.conjugate(), c.conjugate(), d.conjugate()
    ec, fc, gc = e.conjugate(), f.conjugate(), g.conjugate()
    low, total = min(diag), sum(diag)
    b2, c2, d2_, e2, f2, g2 = [abs(q) ** 2 for q in (b, c, d, e, f, g)]
    # Re(Z[k,l]*Z[l,m]*Z[m,k]) of the four triangles
    t012, t013, t023, t123 = (b*e*cc).real, (b*f*dc).real, (c*g*dc).real, (e*g*fc).real
    signal = []
    for k, num, den, (p, q, r) in ((0, t012 + t013 + t023, e2 + f2 + g2, (1, 2, 3)),
                                   (1, t012 + t013 + t123, c2 + d2_ + g2, (0, 2, 3)),
                                   (2, t012 + t023 + t123, b2 + d2_ + f2, (0, 1, 3)),
                                   (3, t013 + t023 + t123, b2 + c2 + e2, (0, 1, 2))):
        # sampling error of the cross terms (at least 256 samples' worth)
        prior = ((diag[p] * diag[q] + diag[p] * diag[r] + diag[q] * diag[r]) / 256 + total * total * 1e-6)
        signal.append(min(max((num + prior * (diag[k] - low)) / (den + prior), 0), diag[k]))
    d0, d1, d2, d3 = signal
    # Start on the strongest antenna's column, so a faded antenna costs nothing.
    w, x, y, z = ((d0, bc, cc, dc), (b, d1, ec, fc),
                  (c, e, d2, gc), (d, f, g, d3))[signal.index(max(signal))]
    # No rescaling needed: 7 steps of 24-bit values stay far inside a float.
    for _ in range(7):
        w, x, y, z = (d0*w + b*x + c*y + d*z, bc*w + d1*x + e*y + f*z,
                      cc*w + ec*x + d2*y + g*z, dc*w + fc*x + gc*y + d3*z)
    # What is left of the cross terms after one transmitter, against four times its sampling error at SF7 (the largest)
    top = (w.conjugate() * (d0*w + b*x + c*y + d*z) + x.conjugate() * (bc*w + d1*x + e*y + f*z)
           + y.conjugate() * (cc*w + ec*x + d2*y + g*z) + z.conjugate() * (dc*w + fc*x + gc*y + d3*z)).real
    size = abs(w)**2 + abs(x)**2 + abs(y)**2 + abs(z)**2
    lam = top / (size * size) if size else 0
    misfit = sum(abs(q - lam * p * r.conjugate()) ** 2 for q, p, r in
                 ((b, w, x), (c, w, y), (d, w, z), (e, x, y), (f, x, z), (g, y, z)))
    s0, s1, s2, s3 = [min(lam * abs(q) ** 2, p) for q, p in zip((w, x, y, z), diag)]
    p0, p1, p2, p3 = diag
    error = (p0*p1 + p0*p2 + p0*p3 + p1*p2 + p1*p3 + p2*p3
             - s0*s1 - s0*s2 - s0*s3 - s1*s2 - s1*s3 - s2*s3)
    if misfit > error / 320 + total * total * 4e-9:
        d0, d1, d2, d3 = [p - low for p in diag]
        w, x, y, z = ((d0, bc, cc, dc), (b, d1, ec, fc),
                      (c, e, d2, gc), (d, f, g, d3))[diag.index(max(diag))]
        for _ in range(7):
            w, x, y, z = (d0*w + b*x + c*y + d*z, bc*w + d1*x + e*y + f*z,
                          cc*w + ec*x + d2*y + g*z, dc*w + fc*x + gc*y + d3*z)
        return _to_w([w, x, y, z])
    floor = total / 64  # at high SNR the noise cannot be told apart: weight equally
    return _to_w([v / max(s - p, floor) for v, s, p in zip((w, x, y, z), diag, signal)])


def library(*srcs):
    """One file per machine and source text: file dates say nothing after a copy with rsync -a or scp -p."""
    text = hashlib.sha256(b"".join(src.read_bytes() for src in srcs)).hexdigest()[:12]
    return srcs[0].with_name(f"{srcs[0].stem}-{platform.system()}-{platform.machine()}-{text}.so")


def build_eigen(src=Path(__file__).with_name("eig4.c"), lib=None):
    """Compile eig4.c (if needed) and return a drop-in for eigen_weights()."""
    lib = lib or library(src)
    if not lib.exists():
        subprocess.run(["gcc", "-O2", "-shared", "-fPIC", "-o", str(lib), str(src), "-lm"],
                       check=True)
    fn = ctypes.CDLL(str(lib.resolve())).eig4_weights
    out = (ctypes.c_uint8 * 16)()
    return lambda raw: list(out) if fn(raw, out) else None


SKIPS = (None, "late or stale at entry", "invalid count", "empty or saturated covariance",
         "late before write", "rejected or stale before commit", "late before commit")
FAULTS = {-1: "SPI transfer failed", -2: "SPI readback mismatch at 0x30",
          -3: "unstable SPI read"}
# The pulse went out, but late (the Pi stalled after the last check): receive() clears up and goes on.
E_VERIFY, UNCONFIRMED = -4, "commit not confirmed"
XFER = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.POINTER(ctypes.c_uint8), ctypes.c_int)


class CommitResult(ctypes.Structure):
    _fields_ = [("done_ns", ctypes.c_uint64), ("n_acc", ctypes.c_uint32),
                ("w", ctypes.c_uint8 * 16), ("status", ctypes.c_uint8),
                ("flags", ctypes.c_uint8)]


def build_commit(src=Path(__file__).with_name("commit4.c"), lib=None, transfer=None):
    """Compile commit4.c and return a drop-in for commit() (eigenvector only).

    transfer replaces the spidev ioctl in tests: a function like spidev.xfer2.
    """
    srcs = [src, src.with_name("eig4.c")]
    lib = lib or library(*srcs)
    if not lib.exists():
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
        if code == E_VERIFY:
            return dict(result, skipped=UNCONFIRMED,
                        elapsed_us=(time.monotonic_ns() - last_training_ns) // 1000)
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
        return skip(UNCONFIRMED)
    result["committed"] = True
    return result


def set_backdate(chip, symbols):
    """Start the next replay this many symbols before timing_ref. Refused, with a sticky flag, if a packet just began."""
    chip.wr(BACKDATE, symbols)
    if chip.rd(REG["RX_HOLD"])[0] & 2:
        chip.wr(REG["RX_HOLD"], 2)      # clears CFG_WR_REJECTED, receiver stays on


def lock_snapshot(chip):
    for _ in range(4):
        snap = chip.rd(LOCK_SNAP, 4)
        if snap == chip.rd(LOCK_SNAP, 4):
            return snap
    raise IOError("unstable SPI read at 0x2C")


def receive(chip, symbol_samples, seconds, method="eigvec", solve=None, fast=None):
    """The chip drops one sample when a replayed packet ends (#77). A packet that was already on the air then locks three
    symbols later, and a replay that starts one symbol before timing_ref would cross that gap. So the backdate is 0 until
    that lock can no longer happen. The wait is counted from when the end was seen, so it is never too short.

    SC_LOCK_SNAP changes with every lock. A packet that locked while Linux ran something else went out uncombined: it is
    reported too, as UNSEEN. If the next one is already training, only PACKET_DONE tells: then its lock is not known.
    Several that came and went in one stall count as one."""
    end = time.monotonic() + seconds
    lock, busy, restore = None, False, None
    seen = lock_snapshot(chip)
    if chip.confirmed(REG["PACKET"]) & 1:
        seen = None
    reported = False                    # the next PACKET_DONE belongs to a packet that was already reported
    while time.monotonic() < end:
        before = time.monotonic_ns()
        state = chip.confirmed(REG["PACKET"]) & STATUS_MASK
        busy_before, busy = busy, bool(state & 1)
        if busy_before and not busy:
            set_backdate(chip, 0)
            chip.wr(REG["IRQ_CLEAR"], PACKET_DONE)
            reported = False
            restore = time.monotonic() + 3.2 * symbol_samples / FS
        elif restore and not busy and time.monotonic() >= restore:
            set_backdate(chip, 1)
            restore = None
        if state == TRAINING:
            if lock is None:
                lock = chip.rd(LOCK_SNAP, 4)
                if chip.confirmed(REG["IRQ_STATUS"]) & PACKET_DONE:
                    chip.wr(REG["IRQ_CLEAR"], PACKET_DONE)
                    if not reported:
                        yield dict(lock=None, committed=False, skipped=UNSEEN)
                reported = True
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
            errors = clear_sticky(chip)
            if errors:
                result["cleared"] = errors
            yield result
            seen, lock = lock, None
        else:
            snap = lock_snapshot(chip)
            # Idle: the lock may have come since the status was read. Then training is still to be seen.
            if snap != seen and (state & 4 or not state & 1 and not chip.confirmed(REG["PACKET"]) & 1):
                seen, reported = snap, bool(state & 1)
                if not reported:
                    chip.wr(REG["IRQ_CLEAR"], PACKET_DONE)
                result = dict(lock=int.from_bytes(snap, "big"), committed=False, skipped=UNSEEN, status=state)
                errors = clear_sticky(chip)
                if errors:
                    result["cleared"] = errors
                yield result
            if not state & 1:
                if state & 0x40:
                    recover_idle_w_valid(chip)
                    seen = lock_snapshot(chip)
                    chip.configure(REG["RX_HOLD"], 0)
                    yield dict(committed=False, recovered="W_VALID stuck in idle")
                time.sleep(0.0002)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=float, default=5)
    parser.add_argument("--sf", type=int, choices=range(7, 13), default=7)
    parser.add_argument("--bw", type=int, choices=(125, 250), default=250)
    parser.add_argument("--target", choices=("a40", "arty"), default="a40",
                        help="taped-out A40 (default, bus 1: it cannot share a bus) or Arty bench (bus 0)")
    parser.add_argument("--bus", type=int, help="SPI bus, if not the target's")
    parser.add_argument("--cs", type=int, default=0)
    parser.add_argument("--detect-antenna", type=int, choices=(0, 1, 3), default=0,
                        help="antenna the packet detector listens to: pick one that receives well "
                             "(2 is not offered, errata #80)")
    parser.add_argument("--method", choices=("eigvec", "row"), default="eigvec",
                        help="weights from the eigenvector of Z, or from antenna 0's row (faster)")
    parser.add_argument("--commit", choices=("c", "python"), default="c",
                        help="commit path for the eigenvector method: commit4.c, or the "
                             "Python reference (easier to modify, slower)")
    size = parser.add_mutually_exclusive_group()
    size.add_argument("--max-payload", type=int, metavar="BYTES",
                      help="longest payload expected. After every lock, a false one included, the chip hears nothing "
                           "new until the packet timeout. The default suits the longest payloads (0.13 s at SF7/250 "
                           "kHz, 4.2 s at SF12/250 kHz)")
    size.add_argument("--timeout-syms", type=int, choices=range(13, 256), metavar="13..255",
                      help="the packet timeout itself, in symbols")
    parser.add_argument("--trim", type=int, choices=range(5),
                        help="PSRAM_RD_TRIM found by a40_bringup.py (default: leave it)")
    parser.add_argument("--spi-hz", type=float, default=2e6, help="SPI clock, at most 2e6 (default)")
    parser.add_argument("--rt", action="store_true", help="real-time scheduling (needs root; best with isolcpus)")
    parser.add_argument("--cpu", type=int, help="CPU to run on (default: the isolated one, if any)")
    args = parser.parse_args()
    if args.seconds <= 0:
        parser.error("--seconds must be positive")
    if not 1 <= args.spi_hz <= 2e6:
        parser.error("--spi-hz must be at most 2e6")
    timeout = args.timeout_syms
    if timeout is not None and timeout < least_timeout(args.sf, args.bw):
        parser.error(f"--timeout-syms must be at least {least_timeout(args.sf, args.bw)} at SF{args.sf}/{args.bw} kHz: "
                     "below that nothing is replayed")
    if args.max_payload is not None:
        try:
            timeout = timeout_syms(args.sf, args.bw, args.max_payload)
        except ValueError as error:
            parser.error(str(error))
    samples = (1 << args.sf) * (FS // (args.bw * 1000))
    if args.rt:
        realtime()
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
    stop_on_signals()
    chip = Chip(args.spi_hz, int(args.target == "a40") if args.bus is None else args.bus, args.cs)
    total = commits = replay = unseen = 0
    try:
        startup_checks(chip, args.trim)
        typical, worst = spi_overhead(chip, args.spi_hz)
        need, limit = service_time(COMMIT_COST, args.spi_hz, typical), commit_deadline(0, samples) / 1e9
        print(f"SPI: {typical * 1e6:.0f} us per transfer on top of the wire (longest {worst * 1e6:.0f}). A commit needs "
              f"{need * 1e3:.2f} ms plus the solver, the limit is {limit * 1e3:.2f} ms"
              + (": EXPECT MISSED COMMITS" if need > 0.8 * limit else ""), file=sys.stderr)
        configure(chip, args.sf, args.bw, args.detect_antenna, timeout)
        try:
            for row in receive(chip, samples, args.seconds, args.method, solve, fast):
                print(json.dumps(row), flush=True)
                total += "lock" in row
                unseen += row.get("skipped") == UNSEEN
                commits += row["committed"]
                replay += row.get("replay", False)
        finally:
            print(json.dumps(dict(observed=total, committed=commits, replay=replay, unseen=unseen)), flush=True)
            chip.configure(REG["RX_HOLD"], 1)
            chip.wait_idle()
            chip.wr(REG["IRQ_CLEAR"], 0x1F)
    finally:
        try:
            park(chip)  # once more, in case Ctrl-C hit the cleanup above
        finally:
            chip.spi.close()
    if not total:
        raise SystemExit("no packet was received")
    if not replay or commits != replay:
        raise SystemExit("packet replay verification failed")


if __name__ == "__main__":
    main()
