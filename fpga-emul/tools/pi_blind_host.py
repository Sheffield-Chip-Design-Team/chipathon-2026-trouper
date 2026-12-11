#!/usr/bin/env python3
"""Raspberry Pi as the blind-combining host (BLIND_EN) on the Arty bench.

Runs ON THE PI. Self-contained: needs numpy + spidev; gpiod (v1 or v2) for
the IRQ pin, else --poll spi busy-polls IRQ_STATUS over SPI.

Wiring (fpga-emul/HARDWARE_SETUP.md section 6.3), SW0 UP = Pi owns the chip's
host SPI:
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
0x30-0x3F as conj, Q1.15, no W_COMMIT.

On the PC, while this runs: tools/blind_snr_sweep.py --ext-host (same
--sf/--bw/--win/--k/--lag) drives the stimulus and measures symbol errors.
"""
import argparse, json, signal, sys, time
import numpy as np
import spidev

FS = 500_000
REG = dict(CHIP_ID=0x00, IRQ_STATUS=0x02, IRQ_CLEAR=0x03, MIMO_CTRL=0x08, SF=0x09, BW=0x0A,
           RX_HOLD=0x1A, TSTAT=0x20, N_ACC=0x21, TACC_CFG=0x27, W=0x30, Z=0x40,
           PSRAM_CTRL=0x70, PSRAM_STATUS=0x71, DLY_LO=0x77, DLY_HI=0x78)
IRQ_TRAINING_DONE = 0x02


class Chip:
    def __init__(self, hz):
        self.spi = spidev.SpiDev()
        self.spi.open(0, 0)
        self.spi.mode = 0
        self.spi.max_speed_hz = int(hz)

    def wr(self, addr, *data):
        self.spi.xfer2([addr & 0x7F, *data])

    def rd(self, addr, n=1):
        r = self.spi.xfer2([0x80 | (addr & 0x7F)] + [0] * n)
        return bytes(r[1:])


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
        v = [1 + 0j, 0j, 0j, 0j]
        for _ in range(n):
            v = [A[r][0] * v[0] + A[r][1] * v[1] + A[r][2] * v[2] + A[r][3] * v[3] for r in range(4)]
            mx = max(abs(c) for c in v) + 1e-30
            v = [c / mx for c in v]
    return list(v)


def _to_w(v):
    m = max(max(abs(c.real), abs(c.imag)) for c in v) + 1e-30
    w = [c.conjugate() / m * 32767 for c in v]        # combiner y = sum w x -> w = conj(u)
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
    ap.add_argument("--sf", type=int, default=7)
    ap.add_argument("--bw", type=int, choices=(125, 250), default=250)
    ap.add_argument("--win", type=int, default=8)
    ap.add_argument("--k", type=int, default=4)
    ap.add_argument("--lag", type=int, choices=(1, 2), default=2)
    ap.add_argument("--no-filt", action="store_true")
    ap.add_argument("--method", default="wshift8",
                    help="shift<n> (firmware-equivalent), eigh, or w<method> (noise-whitened, e.g. wshift8)")
    ap.add_argument("--nf-blocks", type=int, default=64, help="noise-floor min window (blocks), w* methods")
    ap.add_argument("--spi-hz", type=float, default=8e6)
    ap.add_argument("--poll", choices=("gpio", "spi"), default="gpio")
    ap.add_argument("--irq-gpio", type=int, default=25)
    ap.add_argument("--seconds", type=float, default=0, help="0 = until Ctrl-C")
    ap.add_argument("--log", default="pi_blind_host.jsonl")
    ap.add_argument("--rt", action="store_true",
                    help="SCHED_FIFO 80 + pin to the last CPU (needs root; best with isolcpus)")
    a = ap.parse_args()

    M = (1 << a.sf) * (FS // (a.bw * 1000))
    P = (a.win + 1) * M
    units = a.lag * P // 64
    gap_us = M / FS * 1e6
    if a.rt:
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
        print(f"RT: SCHED_FIFO 80 on CPU {cpu}", flush=True)
    chip = Chip(a.spi_hz)
    cid = chip.rd(REG["CHIP_ID"])[0]
    if cid != 0xA7:
        sys.exit(f"CHIP_ID 0x{cid:02X} != 0xA7: check wiring, SW0 up, SPI mode 0")
    st = chip.rd(REG["PSRAM_STATUS"])[0]
    if not st & 0x08:
        chip.wr(REG["PSRAM_CTRL"], 0x01)
        time.sleep(0.05)
        st = chip.rd(REG["PSRAM_STATUS"])[0]
        if not st & 0x08:
            sys.exit(f"PSRAM not initialised (status 0x{st:02X})")
    # configure: delay BEFORE BLIND_EN (latched on entry). TACC_FILT and BW feed
    # the training multiplier (3-cycle path in the signoff SDC) and RX_HOLD does
    # not stop the accumulator in blind mode, so: clear BLIND_EN alone, let the
    # accumulator drain, change filter/BW/SF, then set BLIND_EN alone
    # (Firmware Spec 3a).
    filt = 0 if a.no_filt else 0x20
    chip.wr(REG["RX_HOLD"], 1)
    blind_off(chip)                                        # leave blind first (re-entry re-latches)
    chip.wr(REG["TACC_CFG"], (a.win & 0x0F) | filt)
    chip.wr(REG["SF"], a.sf)
    chip.wr(REG["BW"], 0 if a.bw == 250 else 1)
    chip.wr(REG["DLY_LO"], units & 0xFF)
    chip.wr(REG["DLY_HI"], units >> 8)
    chip.wr(REG["TACC_CFG"], (a.win & 0x0F) | filt | 0x10)
    chip.wr(REG["RX_HOLD"], 0)
    chip.wr(REG["IRQ_CLEAR"], 0xFF)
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
    lat, misses, comp, n, timeouts = [], 0, [], 0, 0
    t_prev, gaps_late = None, 0
    nacc_nom = nacc_prev = None
    nf = []                                                # recent good blocks' Z diag (noise floor)
    dropped = 0
    log = open(a.log, "w")
    t_rep = time.monotonic() + 10
    try:
        while not stop[0] and time.monotonic() < t_end:
            t0 = irq.wait(1.0)
            if t0 is None:
                timeouts += 1
                continue
            tw = None
            if a.lag == 2 and pend is not None:
                chip.wr(REG["W"], *pend)
                tw = time.perf_counter_ns()
            zr = chip.rd(REG["Z"], 48)
            sa = chip.rd(REG["TSTAT"], 4)                  # 0x20 status + 0x21-0x23 N_ACC, one transfer
            ingap, raw = sa[0] & 1, sa[1:]
            t1 = time.perf_counter_ns()
            chip.wr(REG["IRQ_CLEAR"], IRQ_TRAINING_DONE)
            nacc = ((raw[0] & 3) << 16) | (raw[1] << 8) | raw[2]
            # Drop a block whose Z was read outside the gap (accumulator already
            # restarted -> partial/corrupt) or whose N_ACC is not the full-block
            # count (first block after BLIND_EN): its ring slot stays empty, so
            # the window keeps K block slots and W just uses the good ones.
            if nacc_nom is None and ingap and nacc == nacc_prev:
                nacc_nom = nacc
            nacc_prev = nacc if ingap else None
            good = bool(ingap) and nacc_nom is not None and nacc == nacc_nom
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
            w = eigvec(sum(zs), a.method, d) if zs else pend
            tc = time.perf_counter_ns() - tc
            ingap_w = None
            if a.lag == 1 and w is not None:               # no good block yet: leave W as is
                chip.wr(REG["W"], *w)
                tw = time.perf_counter_ns()
                ingap_w = chip.rd(REG["TSTAT"])[0] & 1
                t1 = time.perf_counter_ns()
            elif w is not None:
                pend = w
            n += 1
            ok = bool(ingap) and (ingap_w is None or bool(ingap_w))
            misses += not ok
            lat.append((t1 - t0) / 1e3); comp.append(tc / 1e3)
            if t_prev is not None and (t0 - t_prev) / 1e9 > 1.5 * P / FS:
                gaps_late += 1                               # an IRQ (block) was skipped
            t_prev = t0
            log.write(json.dumps(dict(n=n, t_ns=t0, crit_us=round(lat[-1], 1), compute_us=round(comp[-1], 1),
                                      in_gap=ok, used=good, n_acc=nacc,
                                      w_us=None if tw is None else round((tw - t0) / 1e3, 1))) + "\n")
            if time.monotonic() > t_rep:                   # counters only: no stall in the loop
                print(f"{n} blocks: deadline misses {misses}, dropped {dropped}, skipped {gaps_late}", flush=True)
                t_rep = time.monotonic() + 10
    finally:
        log.close()
        chip.wr(REG["RX_HOLD"], 1)
        blind_off(chip)                                    # BLIND_EN off first, filter unchanged
        chip.wr(REG["TACC_CFG"], a.win & 0x0F)             # then the filter
        chip.wr(REG["DLY_LO"], 0xDC); chip.wr(REG["DLY_HI"], 0x05)
        chip.wr(REG["RX_HOLD"], 0)
        if lat:
            l = np.array(lat)
            print(f"DONE {n} blocks, {misses} deadline misses ({100 * misses / n:.3f} %), {dropped} dropped "
                  f"(N_ACC nominal {nacc_nom}), {gaps_late} skipped, "
                  f"{timeouts} IRQ timeouts; crit p50/p99/p99.9/max "
                  f"{np.median(l):.0f}/{np.percentile(l, 99):.0f}/{np.percentile(l, 99.9):.0f}/{l.max():.0f} us "
                  f"vs gap {gap_us:.0f} us; compute p50/max {np.median(comp):.0f}/{max(comp):.0f} us -> {a.log}")


if __name__ == "__main__":
    main()
