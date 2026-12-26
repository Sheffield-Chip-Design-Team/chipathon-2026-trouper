#!/usr/bin/env python3
"""Staged first-silicon checks for the taped-out A40 chip, over SPI at up to 2 MHz.

Power chip and PSRAM up together with RESETB low, release it as docs/A40 Silicon Errata.md #72 says, then:

    ./sx1257_setup.py ...     once per radio: IQ_CLK is a radio's CLK_OUT, so stage clock fails without it
    ./a40_bringup.py --bus 1 --cs 0

Stages run in order and stop at the first failure, because each needs the ones before it:
  id      CHIP_ID and CHIP_REV. Proves SPI wiring only: these read back with the core clock dead.
  spi     1,000 reads of CHIP_ID: all must be right. Reports what one transfer costs on this Pi.
  reset   documented reset values (skip with --no-reset on a chip that has already been used).
  clock   a register written with two values and read back. Needs IQ_CLK.
  psram   enable, then write and read back 66 lines. INIT_DONE alone proves nothing: the chip sets it without looking
          at the PSRAM. If that fails it tries the other values of PSRAM_RD_TRIM (0 to 4), for a board with a long
          way to the PSRAM. The value found stays set until the next reset: after one, give it to the hosts (--trim).
  noise   one noise window. Exercises the training accumulator's rare "arm" path (#68). Reports the input level:
          set the radio gain for at least 32 codes rms. Below 19 the packet detector can never lock.
  lock    one forced lock and packet. Same path, and the packet state machine through to PACKET_DONE.
  listen  (--listen SECONDS) counts locks with no transmitter on, for each antenna the detector may use. A steady
          carrier close to the centre frequency looks like a preamble.
  remod   drives a DC level out of REMOD_A_I/Q until Enter. Measure the mean of the pins: +/- AMPL/127.
"""
import argparse
import json
import random
import sys
import time

from pi_blind_host import Chip, REG, blind_off, spi_overhead, stop_on_signals

NOISE_READY, TRAINING_DONE, PACKET_DONE, CORR_LOCK = 0x10, 0x02, 0x08, 0x01
RESET_VALUES = {0x08: 0xF0, 0x09: 7, 0x0A: 0, 0x0B: 0x50, 0x0C: 1, 0x0D: 0, 0x0E: 2, 0x0F: 0x10, 0x10: 0, 0x11: 0,
                0x18: 0, 0x1A: 1, 0x1B: 0, 0x1C: 0, 0x27: 8, 0x70: 0, 0x77: 0xDC, 0x78: 5, 0x7A: 0, 0x7B: 1}
MIN_POWER = 1024                                  # mean |x|^2 on the detector's antenna: 32 codes rms
LINES = (0x7C000, 0x5A), (0x47C008, 0xC3)
MORE_LINES = 64


class CheckFailed(IOError):
    pass


def trigger(chip, addr, value):
    """Write a register that Chip.wr() refuses because it starts something."""
    chip.spi.xfer2([addr, value])


def hold(chip):
    chip.wr(REG["RX_HOLD"], 3)                    # also clears CFG_WR_REJECTED


def leave_blind(chip):
    """A killed blind host leaves BLIND_EN on, and then the chip never reads idle. Its filter halves N_ACC."""
    cfg = chip.rd(REG["TACC_CFG"])[0]
    if cfg & 0x30:
        blind_off(chip)
        chip.wr(REG["TACC_CFG"], cfg & 15)        # a write of its own (Firmware Spec 3a)


def settle(chip):
    """Receiver held, blind mode off, last packet over."""
    hold(chip)
    leave_blind(chip)
    chip.wait_idle()


def park(chip):
    """The last thing every program does. Writes nothing if some other device answers on this bus."""
    if any(chip.rd(REG["CHIP_ID"])[0] == 0xA7 for _ in range(3)):
        hold(chip)
        leave_blind(chip)


def check_clock(chip):
    """SPI reads work without IQ_CLK, register writes do not."""
    if chip.confirmed(REG["PACKET"]) & 1:
        raise CheckFailed("a packet is active, so the replay-delay registers are locked: assert RX_HOLD and wait")
    old = chip.rd(REG["DLY_LO"], 2)
    for value in (b"\x5a\xa5", b"\xa5\x5a", old):
        chip.wr(REG["DLY_LO"], *value)
        got = chip.rd(REG["DLY_LO"], 2)
        if got != value:
            raise CheckFailed(f"wrote {value.hex()} to 0x77, read {got.hex()}: IQ_CLK is not running "
                              "(set up the clock radio first)")


def check_reset_values(chip):
    bad = {f"0x{a:02X}": f"0x{chip.confirmed(a):02X}, expected 0x{v:02X}"
           for a, v in RESET_VALUES.items() if chip.confirmed(a) != v}
    if bad:
        raise CheckFailed(f"not at reset values: {bad}. Normal if the chip has been used since its last reset: "
                          "then add --no-reset")


def _debug_wait(chip):
    end = time.monotonic() + 1
    while chip.confirmed(0x75) & 0x80:
        if time.monotonic() > end:
            raise CheckFailed("PSRAM debug port stuck busy (errata #74), RESETB needed")


def _debug_line(chip, addr, data=None):
    chip.wr(0x72, addr & 255, addr >> 8 & 255, addr >> 16)
    if data is not None:
        for byte in data:                         # 0x79 is a FIFO: one byte per transfer
            chip.spi.xfer2([0x79, byte])
    _debug_wait(chip)
    trigger(chip, 0x75, 1 if data is None else 4)
    _debug_wait(chip)
    if data is None:
        return bytes(chip.rd(0x76)[0] for _ in range(8))


def check_psram(chip):
    """Write two lines and read both back. Needs RX_HOLD, PSRAM enabled and no replay.

    The free-running capture passes any address once every 2.1 s, so one retry is allowed.
    """
    if not chip.confirmed(REG["PSRAM_STATUS"]) & 8:
        raise CheckFailed("PSRAM INIT_DONE not set")
    for attempt in range(2):
        want = [bytes((seed + 37 * i) & 255 for i in range(8)) for _, seed in LINES]
        for (addr, _), data in zip(LINES, want):
            _debug_line(chip, addr + 0x1000 * attempt, data)
        got = [_debug_line(chip, addr + 0x1000 * attempt) for addr, _ in LINES]
        if got == want:
            return
    raise CheckFailed(f"PSRAM returned {[g.hex() for g in got]}, wrote {[w.hex() for w in want]}: absent, "
                      "unpowered, wrong wiring or PSRAM_RD_TRIM (a40_bringup.py looks for a value that works)")


def find_trim(chip):
    """Keep PSRAM_RD_TRIM if the memory check passes with it, else find the first value that passes."""
    before = chip.rd(REG["TRIM"])[0]
    try:
        check_psram(chip)
        return before
    except CheckFailed as error:
        first = error
    for trim in range(5):                         # 5 and above overrun the sample slot (errata #77)
        chip.configure(REG["TRIM"], trim)
        try:
            check_psram(chip)
            return trim
        except CheckFailed:
            pass
    chip.configure(REG["TRIM"], 0)
    raise CheckFailed(f"{first}. No PSRAM_RD_TRIM from 0 to 4 works")


def check_more_lines(chip):
    """64 more lines all over the memory: two lines pass easily on a connection that drops a bit in a thousand.

    Each is read right after it is written, so the capture gets in between once in some hundred lines. One retry in all."""
    pattern, retried = random.Random(1), []
    for i in range(MORE_LINES):
        addr, data = (0x200000 + i * 0x1F3C8) & 0x7FFFF8, bytes(pattern.randrange(256) for _ in range(8))
        if _debug_line(chip, addr, data) or _debug_line(chip, addr) != data:
            retried.append(hex(addr))
            _debug_line(chip, addr ^ 0x400000, data)
            if len(retried) > 1 or _debug_line(chip, addr ^ 0x400000) != data:
                raise CheckFailed(f"PSRAM lines read back wrong at {retried}: unreliable connection or supply. "
                                  "Another PSRAM_RD_TRIM may help: write 0x7A and run again with --no-reset")
    return retried


def enable_psram(chip):
    if not chip.rd(REG["PSRAM_CTRL"])[0] & 1:
        time.sleep(0.000150)                      # tPU of the PSRAM
        chip.configure(REG["PSRAM_CTRL"], 1)
    end = time.monotonic() + 0.05
    while not chip.confirmed(REG["PSRAM_STATUS"]) & 8:
        if time.monotonic() > end:
            raise CheckFailed("PSRAM INIT_DONE never set")
        time.sleep(0.0001)


def startup_checks(chip, trim=None):
    """What every host does before configuring: it leaves RX_HOLD set and the PSRAM enabled."""
    chip.verify(REG["CHIP_ID"], 0xA7)
    settle(chip)
    check_clock(chip)
    enable_psram(chip)
    chip.wait_idle()
    if trim is not None:
        chip.configure(REG["TRIM"], trim)
    check_psram(chip)


def _wait_irq(chip, mask, seconds, what):
    end = time.monotonic() + seconds
    while True:
        irq = chip.confirmed(REG["IRQ_STATUS"])
        if irq & mask:
            return irq
        if time.monotonic() > end:
            raise CheckFailed(f"{what}: IRQ_STATUS 0x{irq:02X}")
        time.sleep(0.0001)


def recover_idle_w_valid(chip):
    """Clear a W_VALID left over from a commit outside a packet (errata #73) without a reset.

    W_VALID only clears when a packet ends, so run an empty one: shortest timeout, forced lock. Leaves RX_HOLD set.
    """
    hold(chip)
    chip.wait_idle()
    timeout = chip.rd(0x0B)[0]
    try:                                          # Ctrl-C anywhere in here must not leave the receiver on
        chip.configure(0x0B, 1)
        chip.wr(REG["IRQ_CLEAR"], 0xFF)
        chip.wr(REG["RX_HOLD"], 0)
        trigger(chip, 0x19, 1)
        _wait_irq(chip, PACKET_DONE, 3, "recovery packet never ended")
    finally:
        hold(chip)
        chip.wait_idle()
        chip.configure(0x0B, timeout)
    chip.wr(0x1E, 0x20)                           # W1C W_WR_REJECTED
    if chip.rd(REG["PSRAM_CTRL"])[0] & 1:
        chip.wr(REG["PSRAM_CTRL"], 3)             # the empty packet sets REPLAY_MISSED
    chip.wr(REG["IRQ_CLEAR"], 0xFF)
    if chip.confirmed(REG["PACKET"]) & 0x40:
        raise CheckFailed("W_VALID still set after an empty packet, cold-reset the chip")


def noise_window(chip, seconds=0.5):
    """One noise measurement by the errata #75 rule. Returns (n_acc, Z bytes), or None if a packet spoilt it.

    IRQ_STATUS is cleared first and read last. NOISE_READY alone, or with the live packet state, is not enough:
    a packet can lock, overwrite Z and end before the host looks.
    """
    chip.wr(REG["IRQ_CLEAR"], 0xFF)
    trigger(chip, 0x1F, 1)
    _wait_irq(chip, NOISE_READY | CORR_LOCK, seconds, "noise window gave no result")
    n = int.from_bytes(chip.rd(REG["N_ACC"], 3), "big")
    z = chip.rd(REG["Z"], 48)
    irq = chip.confirmed(REG["IRQ_STATUS"])
    return None if irq & CORR_LOCK or not irq & NOISE_READY else (n, z)


def check_noise(chip):
    threshold = chip.rd(REG["SC_THR"], 2)
    hold(chip)
    try:
        chip.configure(REG["SC_THR"], 0x0F, 0xFF)  # keep the detector quiet
        chip.wr(REG["RX_HOLD"], 0)
        for _ in range(4):
            result = noise_window(chip)
            if result:
                break
        else:
            raise CheckFailed("four noise windows in a row spoilt by a lock: disconnect the RF input")
    finally:
        hold(chip)
        chip.wait_idle()
        chip.configure(REG["SC_THR"], *threshold)
    n, z = result
    sf, bw = chip.rd(REG["SF"], 2)
    want = (chip.rd(REG["TACC_CFG"])[0] & 15) << sf + 1 + bw
    if n != want:
        raise CheckFailed(f"noise window accumulated {n} samples, expected {want}: arm path (errata #68)?")
    zdiag = [int.from_bytes(z[i:i + 3], "big") for i in range(36, 48, 3)]
    # A radio that is missing, unclocked or stuck gives exactly zero. Not an error: the radios may not be fitted yet.
    power = [d * 256 / n for d in zdiag]
    return dict(n_acc=n, zdiag=zdiag, rms_codes=[round(p ** 0.5, 1) for p in power],
                silent_antennas=[k for k in range(4) if not zdiag[k]],
                too_quiet=[k for k in range(4) if 0 < power[k] < MIN_POWER])


def listen(chip, seconds, antenna):
    """Count locks at the shipping detector settings. Nothing may be transmitting."""
    saved = chip.rd(0x0B, 3), chip.rd(0x0E)[0], chip.rd(0x1B)[0]
    hold(chip)
    locks = 0
    try:
        chip.wait_idle()
        chip.configure(0x0B, 12, 1, 0)            # short packets, threshold 256
        chip.configure(0x0E, 2)
        chip.configure(0x1B, antenna)
        chip.wr(REG["RX_HOLD"], 0)
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            chip.wr(REG["IRQ_CLEAR"], 0xFF)
            while time.monotonic() < end:
                if chip.confirmed(REG["IRQ_STATUS"]) & (CORR_LOCK | PACKET_DONE):
                    locks += 1
                    _wait_irq(chip, PACKET_DONE, 3, "packet never ended")
                    break
                time.sleep(0.001)
    finally:
        hold(chip)
        chip.wait_idle()
        chip.configure(0x0B, *saved[0])
        chip.configure(0x0E, saved[1])
        chip.configure(0x1B, saved[2])
        if chip.rd(REG["PSRAM_CTRL"])[0] & 1:
            chip.wr(REG["PSRAM_CTRL"], 3)
        chip.wr(REG["IRQ_CLEAR"], 0xFF)
    if locks:
        raise CheckFailed(f"{locks} locks in {seconds:g} s on antenna {antenna} with no transmitter: a carrier or a "
                          "spur near the centre frequency. Move the frequency, or raise SC_THR and check sensitivity")
    return dict(antenna=antenna, locks=0)


def check_forced_lock(chip):
    timeout = chip.rd(0x0B)[0]
    hold(chip)
    try:
        chip.configure(0x0B, 12)
        chip.wr(REG["IRQ_CLEAR"], 0xFF)
        chip.wr(REG["RX_HOLD"], 0)
        trigger(chip, 0x19, 1)
        _wait_irq(chip, TRAINING_DONE, 1.5, "forced lock: training never finished")
        n = int.from_bytes(chip.rd(REG["N_ACC"], 3), "big")
        _wait_irq(chip, PACKET_DONE, 3, "forced lock: packet never ended")
    finally:
        hold(chip)
        chip.wait_idle()
        chip.configure(0x0B, timeout)
        if chip.rd(REG["PSRAM_CTRL"])[0] & 1:
            chip.wr(REG["PSRAM_CTRL"], 3)
        chip.wr(REG["IRQ_CLEAR"], 0xFF)
    sf, bw = chip.rd(REG["SF"], 2)
    want = (chip.rd(REG["TACC_CFG"])[0] & 15) << sf + 1 + bw
    if n not in (want - 1, want):                 # the sample at the lock itself may not count
        raise CheckFailed(f"forced lock accumulated {n} samples, expected {want}: arm path (errata #68)?")
    return dict(n_acc=n)


def remod_dc(chip, amplitude):
    """Steady level on REMOD_A_I/Q from the built-in source. amplitude 0 switches it off."""
    if not -64 <= amplitude <= 64:
        raise ValueError("amplitude must be within +/-64")
    hold(chip)
    chip.wait_idle()
    chip.configure(0x11, amplitude & 255)
    chip.configure(0x10, 3 if amplitude else 0)


def stage_id(chip):
    got = chip.rd(REG["CHIP_ID"], 2)
    if got != b"\xa7\x01":
        why = {b"\x00\x00": "RESETB still low, chip not powered or SPI_MISO not connected",
               b"\xff\xff": "SPI_MISO not connected, or the wrong bus or chip select"}
        raise CheckFailed(f"CHIP_ID/REV {got.hex()}, expected a701: "
                          + why.get(got, "SPI_MOSI or SPI_SCK wiring, SPI mode 0, chip select"))


def stage_spi(chip):
    typical, worst = spi_overhead(chip, chip.spi.max_speed_hz, SPI_READS)
    return dict(transfer_overhead_us=round(typical * 1e6, 1), longest_us=round(worst * 1e6, 1))


def stage_clock(chip):
    settle(chip)
    check_clock(chip)


def stage_psram(chip):
    hold(chip)
    enable_psram(chip)
    chip.wait_idle()
    trim = find_trim(chip)
    return dict(trim=trim, retried=check_more_lines(chip))


SPI_READS = 1000
STAGES = dict(id=stage_id, spi=stage_spi, reset=check_reset_values, clock=stage_clock, psram=stage_psram, noise=check_noise,
              lock=check_forced_lock)


def run(chip, stages=STAGES, out=print):
    """Run stages in order. Returns the name of the failing stage, or None."""
    for name in stages:
        try:
            detail = STAGES[name](chip)
        except (IOError, TimeoutError) as error:
            out(json.dumps(dict(stage=name, ok=False, error=str(error))))
            return name
        out(json.dumps(dict(stage=name, ok=True, **(detail or {}))))
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--bus", type=int, default=1, help="SPI bus (default 1: A40 needs a bus of its own, #71)")
    parser.add_argument("--cs", type=int, default=0)
    parser.add_argument("--spi-hz", type=float, default=1e6,
                        help="default 1e6. Before using the hosts, pass once at their speed too: --no-reset --spi-hz 2e6")
    parser.add_argument("--no-reset", action="store_true", help="skip the reset-value stage")
    parser.add_argument("--listen", type=float, metavar="SECONDS", help="then count false locks, transmitters off")
    parser.add_argument("--remod", type=int, metavar="AMPL", help="then drive this DC level, -64 to 64")
    args = parser.parse_args()
    if not 1 <= args.spi_hz <= 2e6:
        parser.error("--spi-hz must be at most 2e6")
    if args.remod is not None and not 0 < abs(args.remod) <= 64:
        parser.error("--remod must be -64 to 64 and not 0")
    stop_on_signals()
    chip = Chip(args.spi_hz, args.bus, args.cs)
    try:
        failed = run(chip, [s for s in STAGES if s != "reset" or not args.no_reset])
        if failed:
            sys.exit(f"stopped at stage '{failed}'")
        for antenna in (0, 1, 3) if args.listen else ():   # 2 cannot be used (errata #80)
            print(json.dumps(dict(stage="listen", ok=True, **listen(chip, args.listen, antenna))))
        if args.remod is not None:
            try:
                remod_dc(chip, args.remod)
                input(f"REMOD_A_I/Q mean should be {args.remod / 127:+.3f} of full scale. Enter to stop: ")
            finally:  # also on Ctrl-C: never leave the source driving a radio
                remod_dc(chip, 0)
    finally:
        try:
            park(chip)  # once more, in case Ctrl-C hit the cleanup of a stage
        finally:
            chip.spi.close()


if __name__ == "__main__":
    main()
