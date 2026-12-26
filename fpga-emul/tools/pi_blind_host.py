#!/usr/bin/env python3
"""Raspberry Pi as the blind-combining host (BLIND_EN) on the Arty bench.

Runs ON THE PI, with a40_bringup.py beside it. Needs numpy + spidev; gpiod (v1 or
v2) for the IRQ pin, else --poll spi busy-polls IRQ_STATUS over SPI.

Wiring for A40: "docs/System and Integration Guide.md" section 4.1. For the Arty
(fpga-emul/HARDWARE_SETUP.md section 6.3), SW0 UP = Pi owns the chip's host SPI:
    Pi CE0  GPIO8  (pin 24) -> Arty ck_ss   C1
    Pi SCLK GPIO11 (pin 23) -> Arty ck_sck  F1
    Pi MOSI GPIO10 (pin 19) -> Arty ck_mosi H1
    Pi MISO GPIO9  (pin 21) <- Arty ck_miso G1
    Pi GPIO25      (pin 22) <- Arty ck_io30 R11  (IRQ, level high)
    GND (pin 20/25)         -- Arty header GND
Boot the Arty with SW0 DOWN (the firmware enables PSRAM at boot), then flip
SW0 UP before starting this script.

Per block IRQ (the same loop as sw/main.c blind_service):
  lag 2: write last block's W, then read N_ACC + Z (0x40-0x6F) in the gap;
  lag 1: read Z, compute, write W, all in the gap;
then TRAINING_STATUS (0x20) bit 0, which is 1 only during the gap: 0 means
the deadline was missed. W = principal eigenvector of the sum of the last K
blocks' Z (default K=4, noise-whitened: wshift8) by power iteration on Z - min(diag)*I, written to
0x30-0x3F as conj, Q1.15, no W_COMMIT. Bound the quantised weights to
avoid clipping. The default is the taped-out A40 at 2 MHz: cold-start the PSRAM
with the chip if you can; after a RESETB alone the memory check decides (errata, "PSRAM reset"). Use --target arty for the bench
(8 MHz). At 2 MHz the gap is too short at SF7/250 kHz on a Pi 3: the program
measures the cost of a transfer and refuses settings that cannot work.
Leaves RX_HOLD asserted and blind mode off on exit.

The w* methods take each antenna's noise from its quietest block of the last --nf-blocks. If none of
them is free of signal (a generator or a recording that never pauses), weak antennas are turned up too
far: 4 to 10 dB lost in calculation. Use --method shift8 for such a signal.

On the PC, while this runs: tools/blind_snr_sweep.py --ext-host (same
--sf/--bw/--win/--k/--lag) drives the stimulus and measures symbol errors.
"""
import argparse, json, signal, sys, time
from contextlib import contextmanager
import numpy as np

FS = 500_000
REG = dict(CHIP_ID=0x00, IRQ_STATUS=0x02, IRQ_CLEAR=0x03, MIMO_CTRL=0x08, SF=0x09, BW=0x0A,
           SC_THR=0x0C, COMB_CFG=0x0F, RX_HOLD=0x1A, PACKET=0x1C, TSTAT=0x20, N_ACC=0x21, TACC_CFG=0x27, W=0x30, Z=0x40,
           PSRAM_CTRL=0x70, PSRAM_STATUS=0x71, DLY_LO=0x77, DLY_HI=0x78, TRIM=0x7A)
IRQ_TRAINING_DONE = 0x02
# PKT_TIMEOUT_SYMS (planning/Firmware Spec.md 0b): the reset value of 80 cuts SF7 payloads above about 26 bytes.
TIMEOUT_SYMS = {125: (255, 255, 180, 100, 110, 100), 250: (255, 255, 255, 255, 250, 255)}
# SPI transfers and bytes in the gap at lag 2: status poll, gap check twice, W, Z, status with N_ACC, status again
BLOCK_COST = 7, 2 + 2 + 2 + 17 + 49 + 5 + 2


def stop_on_signals():
    """Make kill, timeout, systemd and a dropped SSH session run the cleanup, as Ctrl-C does. Only the first counts:
    another one must not cut the cleanup short."""
    def stop(*_):
        for s in (signal.SIGTERM, signal.SIGHUP):
            signal.signal(s, signal.SIG_IGN)
        raise KeyboardInterrupt
    for s in (signal.SIGTERM, signal.SIGHUP):
        if signal.getsignal(s) != signal.SIG_IGN:           # nohup: keep going when the session closes
            signal.signal(s, stop)


def spi_overhead(chip, hz, reads=1000):
    """Median and longest time one transfer takes on top of its bits on the wire, in seconds."""
    took = []
    for _ in range(reads):
        start = time.monotonic_ns()
        value = chip.rd(REG["CHIP_ID"])[0]
        took.append((time.monotonic_ns() - start) / 1e9 - 16 / hz)
        if value != 0xA7:
            raise IOError(f"read 0x{value:02X} from 0x00 instead of 0xA7 after {len(took)} reads: SPI is unreliable")
    return sorted(took)[len(took) // 2], max(took)


def service_time(cost, hz, overhead):
    return cost[0] * overhead + cost[1] * 8 / hz


def realtime():
    """SCHED_FIFO 80 on the isolated CPU (or the last one), memory locked. Needs root."""
    import os
    try:                                           # prefer an isolcpus core
        iso = open("/sys/devices/system/cpu/isolated").read().strip()
        cpu = int(iso.split(",")[-1].split("-")[-1]) if iso else max(os.sched_getaffinity(0))
    except (OSError, ValueError):
        cpu = max(os.sched_getaffinity(0))
    os.sched_setaffinity(0, {cpu})
    os.sched_setscheduler(0, os.SCHED_FIFO, os.sched_param(80))
    try:
        import ctypes
        ctypes.CDLL("libc.so.6", use_errno=True).mlockall(3)   # MCL_CURRENT | MCL_FUTURE
    except OSError:
        pass
    print(f"RT: SCHED_FIFO 80 on CPU {cpu}", file=sys.stderr, flush=True)
    try:
        limit = int(open("/proc/sys/kernel/sched_rt_runtime_us").read())
    except (OSError, ValueError):
        return
    if limit != -1:
        print(f"RT: Linux may stop a busy real-time program for part of every second (sched_rt_runtime_us = {limit}). "
              "If blocks or commits are missed about once a second, set it to -1", file=sys.stderr, flush=True)


class Chip:
    def __init__(self, hz, bus=0, cs=0):
        import spidev
        self.spi = spidev.SpiDev()
        self.spi.open(bus, cs)
        self.spi.mode = 0
        self.spi.max_speed_hz = int(hz)

    @staticmethod
    def _chunks(addr, n):
        # #76: both ports stop address increment in BOTH directions.
        # This API is linear. Repeated FIFO accesses need separate commands.
        end = addr + n
        if not (0 <= addr < end <= 128):
            raise ValueError("invalid SPI register range")
        for limit in (0x77, 0x7A, 0x80):
            if addr < limit:
                count = min(limit, end) - addr
                yield addr, count
                addr += count
                if addr == end:
                    return

    def wr(self, addr, *data):
        # This host never needs a packet commit, noise trigger or PSRAM
        # debug transaction. Reject even if embedded in a larger burst.
        for port, mask in ((0x1E, 1), (0x1F, 1), (0x75, 5)):
            if addr <= port < addr + len(data) and data[port - addr] & mask:
                raise ValueError(f"unsupported trigger at 0x{port:02X} in blind host")
        for reg, lo, hi in ((0x09, 7, 12), (0x0C, 0, 15), (0x0E, 1, 3), (0x7A, 0, 4)):
            if addr <= reg < addr + len(data) and not lo <= data[reg - addr] <= hi:
                raise ValueError(f"unsafe value for register 0x{reg:02X}")
        for reg, count in self._chunks(addr, len(data)):
            i = reg - addr
            self.spi.xfer2([reg, *data[i:i + count]])

    def rd(self, addr, n=1):
        # Keep status polling and the covariance/weight bursts allocation-light.
        if 0 <= addr < addr + n <= 0x77:
            return bytes(self.spi.xfer2([0x80 | addr] + [0] * n)[1:])
        result = bytearray()
        for reg, count in self._chunks(addr, n):
            result.extend(self.spi.xfer2([0x80 | reg] + [0] * count)[1:])
        return bytes(result)

    def confirmed(self, addr):
        # TRPR-SPS-012: each xfer2 releases CS. Never retry a FIFO pop.
        if addr == 0x76:
            raise ValueError("cannot confirm a destructive read")
        for _ in range(4):
            first = self.rd(addr)
            if first == self.rd(addr):
                return first[0]
        raise IOError(f"unstable SPI read at 0x{addr:02X}")

    def verify(self, addr, *data):
        if self.rd(addr, len(data)) != bytes(data):
            raise IOError(f"SPI readback mismatch at 0x{addr:02X}")

    def configure(self, addr, *data):
        self.wr(addr, *data)
        self.verify(addr, *data)

    def packet_seconds(self):
        """Longest time a packet can still last: RX_HOLD does not end it, only PKT_TIMEOUT_SYMS does."""
        sf, bw, timeout = self.rd(REG["SF"], 3)
        window = self.rd(REG["TACC_CFG"])[0] & 15
        return (timeout + window + 5 << min(max(sf, 5), 12) + 1 + (bw & 1)) / FS

    def wait_idle(self):
        end = None
        while end is None or time.monotonic() < end:
            status = self.confirmed(REG["PSRAM_STATUS"])
            # DBG_BUSY also reads high throughout cold start.
            if not (status & 0x90 or self.confirmed(REG["PACKET"]) & 1):
                if not status & 8 or not self.confirmed(0x75) & 0x80:
                    return
            if end is None:
                end = time.monotonic() + self.packet_seconds() + 0.5
            time.sleep(0.001)
        raise TimeoutError("packet, replay or PSRAM debug still active under RX_HOLD, longer than any packet. "
                           "BLIND_EN set (0x27[4]), DBG_BUSY stuck (errata #74) or IQ_CLK stopped")

    @contextmanager
    def blind(self, a, units):
        # RX_HOLD alone neither drains a packet nor exits blind replay.
        self.wr(REG["RX_HOLD"], 3)  # hold and clear sticky CFG_WR_REJECTED
        self.verify(REG["RX_HOLD"], 1)
        if self.rd(REG["PSRAM_CTRL"])[0] & 8:
            raise IOError("release external QSPI ownership before starting blind mode")
        if self.confirmed(REG["PACKET"]) & 1:
            self.wait_idle()
        blind_off(self)                # BLIND_EN off alone, filter unchanged
        self.wait_idle()
        old_gain = self.rd(REG["COMB_CFG"])[0]
        old_delay = self.rd(REG["DLY_LO"], 2)
        if self.confirmed(REG["TSTAT"]) & 2:
            raise IOError("training still armed, finish the noise window before blind entry")
        if a.trim is not None:
            self.configure(REG["TRIM"], a.trim)
        if self.rd(REG["TRIM"])[0] > 4:
            raise ValueError("unsafe PSRAM_RD_TRIM, specify --trim 0..4")
        if a.sc_thr is not None:
            self.configure(REG["SC_THR"], a.sc_thr >> 8, a.sc_thr & 255)
        if not self.rd(REG["PSRAM_CTRL"])[0] & 1:
            time.sleep(0.000150)
            self.configure(REG["PSRAM_CTRL"], 1)
        if not self.confirmed(REG["PSRAM_STATUS"]) & 8:
            time.sleep(0.05)
            if not self.confirmed(REG["PSRAM_STATUS"]) & 8:
                raise IOError("PSRAM init failed, power-cycle PSRAM and chip together")
        # Threshold 0 locks on anything. SC_ANT_SEL, SC_HITS_REQ and REPLAY_BACKDATE
        # have settings A40 cannot use (errata #80): do not inherit them.
        if not int.from_bytes(self.rd(REG["SC_THR"], 2), "big"):
            raise ValueError("SC_THR is 0, specify --sc-thr")
        self.configure(0x0E, 2)
        self.configure(0x1B, 0)
        self.configure(0x7B, 1)
        filt = 0 if a.no_filt else 0x20
        self.configure(REG["TACC_CFG"], a.win | filt)
        self.configure(REG["MIMO_CTRL"], 0xF0)
        self.configure(REG["SF"], a.sf, int(a.bw == 125), TIMEOUT_SYMS[a.bw][a.sf - 7])
        try:
            self.configure(REG["COMB_CFG"], 0x10)  # post gain 0, remod backoff 1
            self.configure(REG["DLY_LO"], units & 255, units >> 8)
            self.wr(REG["IRQ_CLEAR"], 0xFF)
            self.configure(REG["TACC_CFG"], a.win | filt | 0x10)
            self.verify(REG["RX_HOLD"], 1)
            self.configure(REG["RX_HOLD"], 0)
            yield
        finally:                                           # the receiver stays held: nobody serves it from here on
            self.wr(REG["RX_HOLD"], 1)
            blind_off(self)                                # BLIND_EN off first
            self.verify(REG["RX_HOLD"], 1)
            self.configure(REG["TACC_CFG"], a.win)         # then the filter
            self.wait_idle()
            self.configure(REG["DLY_LO"], *old_delay)
            self.configure(REG["COMB_CFG"], old_gain)


def s24(b):
    v = (b[0] << 16) | (b[1] << 8) | b[2]
    return v - (1 << 24) if v & 0x800000 else v


def z_matrix(raw):
    """0x40-0x6F window -> 4x4 Hermitian (Z[k,l] = r + jq for k < l)."""
    Z = np.zeros((4, 4), complex)
    pairs = [(0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3)]
    for i, (k, l) in enumerate(pairs):
        Z[k, l] = s24(raw[6 * i:6 * i + 3]) + 1j * s24(raw[6 * i + 3:6 * i + 6])
        Z[l, k] = np.conj(Z[k, l])
    for k in range(4):
        b = raw[0x24 + 3 * k:0x27 + 3 * k]
        Z[k, k] = (b[0] << 16) | (b[1] << 8) | b[2]
    return Z


def eigvec(S, method, d=None):
    if method.startswith("w") and d is None:            # no floor estimate yet
        method = method[1:]
    if method.startswith("w"):
        # noise-whitened (unequal front-end noise): eigenvector u of
        # D^-1/2 S D^-1/2, weights conj(D^-1/2 u), with d_k the per-antenna floor
        r = [1 / max(dk, 1.0) ** 0.5 for dk in d]
        Sl = S.tolist()
        Sw = [[Sl[i][j] * r[i] * r[j] for j in range(4)] for i in range(4)]
        u = _eigvec_raw(Sw, method[1:])
        return _to_w([ri * ui for ri, ui in zip(r, u)])
    return _to_w(_eigvec_raw(S, method))


def _eigvec_raw(S, method):
    if method == "eigh":
        _, V = np.linalg.eigh(S)
        v = V[:, -1]
        v = v * np.exp(-1j * np.angle(v[0]))          # antenna-0 phase reference, like the firmware
    else:                                             # "shift<n>": power iteration on S - min(diag) I
        # plain Python: numpy's per-call overhead dominates 4x4 maths on a Pi 3
        n = int(method[5:] or 8)
        A = S.tolist() if hasattr(S, "tolist") else [row[:] for row in S]
        d = min(A[k][k].real for k in range(4))
        for k in range(4):
            A[k][k] -= d
        # Start on the antenna that has most in common with the others (the strongest if none has): one that hears
        # only its own noise, antenna 0 included, would never lead to the signal.
        k = max(range(4), key=lambda i: (sum(abs(A[i][j]) ** 2 for j in range(4) if j != i), A[i][i].real))
        v = [complex(i == k) for i in range(4)]
        for _ in range(n):
            v = [A[r][0] * v[0] + A[r][1] * v[1] + A[r][2] * v[2] + A[r][3] * v[3] for r in range(4)]
            mx = max(abs(c) for c in v) + 1e-30
            v = [c / mx for c in v]
        if abs(v[0]) > 1e-12:                         # antenna-0 phase reference, as when starting there
            v = [c * v[0].conjugate() / abs(v[0]) for c in v]
    return list(v)


def _to_w(v):
    m = max(max(abs(c.real), abs(c.imag)) for c in v) + 1e-30
    # At post gain 0 each output is sum(w8*x8) >> 8. Keep the sum
    # of the absolute high bytes <= 254 even with eight floor roundings.
    norm = sum(abs(c.real) + abs(c.imag) for c in v)
    gain = min(32767 / m, 246 * 256 / (norm + 1e-30))
    w = [c.conjugate() * gain for c in v]
    out = []
    for c in w:
        re, im = int(round(c.real)) & 0xFFFF, int(round(c.imag)) & 0xFFFF
        out += [re >> 8, re & 0xFF, im >> 8, im & 0xFF]
    return out


class Irq:
    """Wait for the IRQ pin (gpiod v2 / v1) or busy-poll IRQ_STATUS."""
    def __init__(self, chip, mode, gpio):
        self.chip, self.mode, self.req = chip, mode, None
        if mode == "gpio":
            import gpiod
            if hasattr(gpiod, "request_lines"):           # v2
                from gpiod.line import Edge
                self.req = gpiod.request_lines("/dev/gpiochip0", consumer="blind",
                                               config={gpio: gpiod.LineSettings(edge_detection=Edge.RISING)})
                self.v2, self.gpio = True, gpio
            else:                                          # v1
                c = gpiod.Chip("gpiochip0")
                self.line = c.get_line(gpio)
                self.line.request(consumer="blind", type=gpiod.LINE_REQ_EV_RISING_EDGE)
                self.v2 = False

    def level(self):
        if self.mode != "gpio":
            # One read: the bit is sticky, and in_gap() confirms before anything is written.
            return bool(self.chip.rd(REG["IRQ_STATUS"])[0] & IRQ_TRAINING_DONE)
        if self.v2:
            from gpiod.line import Value
            return self.req.get_value(self.gpio) == Value.ACTIVE
        return bool(self.line.get_value())

    def wait(self, timeout=1.0):
        """Returns perf_counter_ns at detection, or None on timeout."""
        if self.mode != "gpio":
            end = time.perf_counter() + timeout
            while time.perf_counter() < end:
                if self.level():
                    return time.perf_counter_ns()
            return None
        if self.level():                                   # already high (missed edge)
            return time.perf_counter_ns()
        if self.v2:
            if self.req.wait_edge_events(timeout):
                self.req.read_edge_events()
                return time.perf_counter_ns()
            return None
        if self.line.event_wait(sec=int(timeout), nsec=int((timeout % 1) * 1e9)):
            self.line.event_read()
            return time.perf_counter_ns()
        return None


def blind_off(chip):
    """Clear BLIND_EN without touching TACC_FILT, then wait for the training
    accumulator to drain (<= ~51 clocks; 2 us = 64 clocks at 32 MHz) before
    the caller changes TACC_FILT or BW (Firmware Spec 3a). Needs RX_HOLD set."""
    cfg = chip.rd(REG["TACC_CFG"])[0]
    chip.wr(REG["TACC_CFG"], cfg & ~0x10)
    time.sleep(2e-6)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--sf", type=int, choices=range(7, 13), default=7)
    ap.add_argument("--trim", type=int, choices=range(5), help="PSRAM read trim (default: retain if safe)")
    ap.add_argument("--sc-thr", type=lambda v: int(v, 0), help="optional 12-bit detector threshold")
    ap.add_argument("--bw", type=int, choices=(125, 250), default=250)
    ap.add_argument("--win", type=int, choices=range(8, 16), default=8)
    ap.add_argument("--k", type=int, default=4)
    ap.add_argument("--lag", type=int, choices=(1, 2), default=2)
    ap.add_argument("--no-filt", action="store_true")
    ap.add_argument("--method", default="wshift8",
                    help="shift<n> (firmware-equivalent), eigh, or w<method> (noise-whitened, e.g. wshift8). "
                         "Use shift8 for a signal that never pauses")
    ap.add_argument("--nf-blocks", type=int, default=64, help="noise-floor window (blocks), w* methods: one of them must be free of signal")
    ap.add_argument("--target", choices=("a40", "arty"), default="a40",
                    help="taped-out A40 (default, bus 1, max 2 MHz) or Arty bench (bus 0, 8 MHz)")
    ap.add_argument("--bus", type=int, help="SPI bus (default: 1 on a40, which cannot share a bus, else 0)")
    ap.add_argument("--cs", type=int, default=0, help="SPI chip select")
    ap.add_argument("--spi-hz", type=float, help="SPI clock override, Hz")
    ap.add_argument("--poll", choices=("gpio", "spi"), default="gpio")
    ap.add_argument("--irq-gpio", type=int, default=25)
    ap.add_argument("--seconds", type=float, default=0, help="0 = until Ctrl-C")
    ap.add_argument("--log", default="pi_blind_host.jsonl")
    ap.add_argument("--rt", action="store_true",
                    help="SCHED_FIFO 80 + pin to the last CPU (needs root; best with isolcpus)")
    a = ap.parse_args()

    if a.sc_thr is not None and not 1 <= a.sc_thr <= 0xFFF:
        ap.error("--sc-thr must be in 1..0xFFF")
    if a.k < 1 or a.nf_blocks < 1:
        ap.error("--k and --nf-blocks must be positive")
    if a.spi_hz is None:
        a.spi_hz = 2e6 if a.target == "a40" else 8e6
    max_hz = 2e6 if a.target == "a40" else 10e6
    if not 1 <= a.spi_hz <= max_hz:
        ap.error(f"--spi-hz must be in 1..{max_hz:g} on {a.target}")
    M = (1 << a.sf) * (FS // (a.bw * 1000))
    P = (a.win + 1) * M
    units = a.lag * P // 64
    gap_us = M / FS * 1e6
    if service_time(BLOCK_COST, a.spi_hz, 0) * 1e6 >= gap_us:
        ap.error("SPI transfers alone exceed the one-symbol gap at this SF/BW")
    if a.rt:
        realtime()
    from a40_bringup import park, startup_checks           # here: it imports this module
    stop_on_signals()
    chip = Chip(a.spi_hz, int(a.target == "a40") if a.bus is None else a.bus, a.cs)
    try:
        cid = chip.rd(REG["CHIP_ID"])[0]
        if cid != 0xA7:
            sys.exit(f"CHIP_ID 0x{cid:02X} != 0xA7: check wiring, chip select, supply and that RESETB is high"
                     + (", and SW0 up" if a.target == "arty" else ""))
        startup_checks(chip, a.trim)
        typical, worst = spi_overhead(chip, a.spi_hz)
        need = service_time(BLOCK_COST, a.spi_hz, typical) * 1e6
        print(f"SPI: {typical * 1e6:.0f} us per transfer on top of the wire (longest {worst * 1e6:.0f}). "
              f"A block needs {need:.0f} us of the {gap_us:.0f} us gap", flush=True)
        if need >= gap_us:
            sys.exit("this Pi cannot serve the gap at these settings: use a higher SF or 125 kHz")
        with open(a.log, "w") as log, chip.blind(a, units):
            used = run(chip, a, M, P, units, gap_us, log)
    finally:
        try:
            park(chip)
        finally:
            chip.spi.close()
    if not used:
        sys.exit("no block could be used: nothing was combined")


def saturated(raw):
    # A cross term that clamps can come back into range, so its final value proves nothing.
    # |Z[k,l]|^2 <= Z[k,k]*Z[l,l] at every sample and the diagonals only grow: with every
    # diagonal below 2^31 no cross term can have clamped. SPI exposes bits 31:8.
    # A cross term at the rail with small diagonals is impossible, so it is a corrupted read.
    return (any(int.from_bytes(raw[i:i+3], "big") >= 0x7FFFFF for i in range(36, 48, 3))
            or any(raw[i:i+3] in (b"\x7f\xff\xff", b"\x80\x00\x00") for i in range(0, 36, 3)))


def in_gap(chip, deadline):
    return bool(chip.confirmed(REG["TSTAT"]) & 1) and time.perf_counter_ns() < deadline


def run(chip, a, M, P, units, gap_us, log):
    rb = chip.rd(REG["TACC_CFG"])[0]
    print(f"blind on: SF{a.sf}/BW{a.bw} M={M} W={a.win} P={P} lag={a.lag} delay={units}x64 "
          f"K={a.k} method={a.method} 0x27=0x{rb:02X}; gap {gap_us:.0f} us; SPI {a.spi_hz / 1e6:.1f} MHz; "
          f"IRQ via {a.poll}", flush=True)

    for _ in range(20):                                    # warm up before the first IRQ
        eigvec(np.eye(4, dtype=complex) * 1000, a.method, [1000.0] * 4)
    irq = Irq(chip, a.poll, a.irq_gpio)
    ring, pend = [], None
    stop = [False]
    signal.signal(signal.SIGINT, lambda *_: stop.__setitem__(0, True))
    t_end = time.monotonic() + a.seconds if a.seconds else float("inf")
    lat, misses, comp, n, timeouts, silent = [], 0, [], 0, 0, 0
    t_prev, gaps_late = None, 0
    # N_ACC counts boxcar dumps when filtering, raw samples otherwise.
    nacc_nom = a.win * (M if a.no_filt else 1 << a.sf)
    gap_ns = int(gap_us * 1000)
    period_ns = P * 1_000_000_000 // FS
    write_ns = int(17 * 8 * 1e9 / a.spi_hz)
    nf = []                                                # recent good blocks' Z diag (noise floor)
    dropped = 0
    t_rep = time.monotonic() + 10
    try:
        while not stop[0] and time.monotonic() < t_end:
            t0 = irq.wait(1.0)
            if t0 is None:
                timeouts += 1
                silent += 1
                pend = None
                ring.clear()
                if silent == 3:                            # blocks never pause: a block is at most 0.6 s
                    if a.poll == "gpio" and chip.confirmed(REG["IRQ_STATUS"]) & IRQ_TRAINING_DONE:
                        raise IOError(f"blocks arrive, but GPIO {a.irq_gpio} never rises: IRQ_OUT is not wired to it. "
                                      "Use --poll spi or --irq-gpio")
                    raise IOError("no block in 3 s: IQ_CLK stopped or blind mode lost")
                continue
            silent = 0
            # GPIO is shared by all sticky interrupts. Ignore stale GPIO
            # edges and refuse to service a different IRQ as a blind block.
            if a.poll == "gpio":
                status = chip.rd(REG["IRQ_STATUS"])[0]
                if status != IRQ_TRAINING_DONE:
                    status = chip.confirmed(REG["IRQ_STATUS"])
                if not status & IRQ_TRAINING_DONE:
                    if status:
                        raise IOError(f"unexpected sticky IRQ in blind mode: 0x{status:02X}")
                    continue
            skipped = t_prev is not None and t0 - t_prev > 1.5 * period_ns
            if skipped:
                gaps_late += 1
                ring.clear()
                pend = None
            t_prev = t0
            deadline = t0 + gap_ns   # upper bound only, IRQ delivery can be late
            tw = written = nacc = zr = None
            ingap = in_gap(chip, deadline)
            if ingap and a.lag == 2 and pend is not None:
                if time.perf_counter_ns() + write_ns < deadline:
                    chip.wr(REG["W"], *pend)
                    written = pend
                    tw = time.perf_counter_ns()
                else:
                    ingap = False
            pend = None
            if ingap:
                zr = chip.rd(REG["Z"], 48)
                status, *nacc = chip.rd(REG["TSTAT"], 4)   # N_ACC follows the status, so one burst reads both
                nacc = int.from_bytes(nacc, "big")
                ingap = bool(status & chip.rd(REG["TSTAT"])[0] & 1) and time.perf_counter_ns() < deadline
            t1 = time.perf_counter_ns()
            chip.wr(REG["IRQ_CLEAR"], IRQ_TRAINING_DONE)
            clipped = zr is not None and saturated(zr)
            good = ingap and nacc == nacc_nom and not clipped
            dropped += not good
            zb = z_matrix(zr) if good else None
            ring.append(zb)
            ring = ring[-a.k:]
            if zb is not None and a.method.startswith("w"):
                nf.append([zb[k, k].real for k in range(4)])
                nf = nf[-a.nf_blocks:]
            zs = [z for z in ring if z is not None]
            tc = time.perf_counter_ns()
            d = [min(c) for c in zip(*nf)] if nf else None
            w = eigvec(sum(zs), a.method, d) if good else None
            tc = time.perf_counter_ns() - tc
            ingap_w = None
            if a.lag == 1 and w is not None:
                ingap_w = False
                if in_gap(chip, deadline - write_ns):
                    chip.wr(REG["W"], *w)
                    written = w
                    tw = time.perf_counter_ns()
                    ingap_w = in_gap(chip, deadline)
                t1 = time.perf_counter_ns()
            elif a.lag == 2:
                pend = w
            # Read back off the critical path. W_WR_REJECTED is unreliable
            # in blind mode and the shadow is live without W_COMMIT.
            if written is not None:
                chip.verify(REG["W"], *written)
            n += 1
            ok = bool(ingap) and (ingap_w is None or bool(ingap_w))
            misses += not ok
            lat.append((t1 - t0) / 1e3); comp.append(tc / 1e3)
            log.write(json.dumps(dict(n=n, t_ns=t0, crit_us=round(lat[-1], 1), compute_us=round(comp[-1], 1),
                                      in_gap=ok, used=good, n_acc=nacc, saturated=clipped,
                                      w_us=None if tw is None else round((tw - t0) / 1e3, 1))) + "\n")
            if time.monotonic() > t_rep:                   # counters only: no stall in the loop
                print(f"{n} blocks: deadline misses {misses}, dropped {dropped}, skipped {gaps_late}", flush=True)
                t_rep = time.monotonic() + 10
    finally:
        if lat:
            l = np.array(lat)
            print(f"DONE {n} blocks, {misses} deadline misses ({100 * misses / n:.3f} %), {dropped} dropped "
                  f"(N_ACC nominal {nacc_nom}), {gaps_late} skipped, "
                  f"{timeouts} IRQ timeouts; crit p50/p99/p99.9/max "
                  f"{np.median(l):.0f}/{np.percentile(l, 99):.0f}/{np.percentile(l, 99.9):.0f}/{l.max():.0f} us "
                  f"vs gap {gap_us:.0f} us; compute p50/max {np.median(comp):.0f}/{max(comp):.0f} us -> {a.log}")
        else:
            print(f"DONE 0 blocks, {timeouts} IRQ timeouts")
    return n - dropped


if __name__ == "__main__":
    main()
