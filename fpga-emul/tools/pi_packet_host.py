#!/usr/bin/env python3
"""Packet-triggered MRC over SPI0 CE0, with the Pi as the sole register master.

Use SW0 up on the Arty. The default profile matches the job 9813 SF7/BW250
replay loop. Start from cold reset on silicon. Leaves RX_HOLD asserted on exit.
"""
import argparse
import json
import time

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


def commit(chip, lock, last_training_ns, symbol_samples):
    """Only accept the transition observed from phase 1 on this same lock."""
    # FSM expires at window + 5 symbols. Replay starts 1500 samples after
    # training. Use the last pre-completion observation, even if Linux stalled.
    budget = min(5 * symbol_samples, 1500) * 1_000_000_000 // FS
    deadline = last_training_ns + budget - GUARD_NS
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
    weights = reference_weights(chip.rd(REG["Z"], 18), chip.rd(0x64, 3))
    if weights is None:
        return skip("empty or saturated reference")
    if (chip.rd(LOCK_SNAP, 4) != lock or
            chip.confirmed(REG["PACKET"]) & STATUS_MASK != WAITING or
            time.monotonic_ns() >= deadline):
        return skip("late or stale before write")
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


def receive(chip, symbol_samples, seconds):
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
                result = commit(chip, lock, last_training_ns, symbol_samples)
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
    args = parser.parse_args()
    if args.seconds <= 0:
        parser.error("--seconds must be positive")
    samples = (1 << args.sf) * (FS // (args.bw * 1000))
    chip = Chip(2_000_000)
    total = commits = replay = 0
    try:
        chip.verify(REG["CHIP_ID"], 0xA7)
        configure(chip, args.sf, args.bw)
        try:
            for row in receive(chip, samples, args.seconds):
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
