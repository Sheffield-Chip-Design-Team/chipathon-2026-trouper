#!/usr/bin/env python3
"""Real-RF packets into the Trouper FPGA emulator, one replay per packet.

Heltec V3 (lora_tx_ctl sketch) transmits LoRa through the conducted
attenuator path into the RTL-SDR Blog V4. rtl_sdr streams continuously at
2 MS/s, tuned 400 kHz below the carrier so the dongle's DC spike sits outside
the channel. Each block is mixed to baseband, low-pass filtered and decimated
by 4 to the chip's 500 kS/s, an energy detector cuts each burst out with
pre-roll, and the window is uploaded to the injector BRAM and replayed once
through the unmodified trouper_top chain (firmware soak mode with looping
off, so every IRQ comes back as a record). One CSV row per real packet.

All four chip branches get the same RTL-SDR signal (one receiver): this
exercises acquisition, timing and training on real RF impairments (CFO,
receiver noise, transmitter timing), not antenna diversity.

Live Ethernet streaming is not used: the injector's 256-sample FIFO and the
MicroBlaze copy rate cannot sustain 500 kS/s (fpga-emul/TODO.md).
"""
import argparse, csv, queue, socket, struct, subprocess, sys, threading, time
from pathlib import Path
import numpy as np
from scipy.signal import firwin, lfilter
import serial

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run_replay_sweep import send, upload, configure, drain, MAX_SAMPLES  # noqa: E402
from run_loop_soak import parse, CMD_LOOP_CONFIG, CMD_LOOP_START, CMD_LOOP_STOP  # noqa: E402

CMD_REG_WRITE = 12
IRQ_CORR_LOCK, IRQ_TRAINING_DONE, IRQ_PACKET_DONE = 1, 2, 8
REG_SF_CFG, REG_BW_CFG, REG_RX_HOLD = 0x09, 0x0A, 0x1A
HELTEC = "/dev/serial/by-id/usb-Silicon_Labs_CP2102_USB_to_UART_Bridge_Controller_0001-if00-port0"
FS_RTL, DECIM, OFFSET = 2_000_000, 4, 400_000
FS = FS_RTL // DECIM


class Rx:
    """Continuous rtl_sdr stream -> 500 kS/s complex baseband blocks."""
    def __init__(self, freq_hz, gain, serial_no):
        self.p = subprocess.Popen(
            ["rtl_sdr", "-d", serial_no, "-f", str(int(freq_hz - OFFSET)), "-s", str(FS_RTL),
             "-g", str(gain), "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
        self.q = queue.Queue()
        self.taps = firwin(129, 180e3, fs=FS_RTL)       # passes +-125 kHz, kills the shifted DC spike
        self.zi = np.zeros(len(self.taps) - 1, complex)
        self.n = 0                                      # input sample index (mixer phase)
        self.phase = 0                                  # decimation phase
        threading.Thread(target=self._reader, daemon=True).start()

    def _reader(self):
        while True:
            b = self.p.stdout.read(262144)
            if not b:
                break
            self.q.put(b)

    def blocks(self):
        while True:
            b = self.q.get()
            x = np.frombuffer(b, np.uint8).astype(np.float32) - 127.5
            iq = x[0::2] + 1j * x[1::2]
            k = self.n + np.arange(len(iq))
            iq = iq * np.exp(-2j * np.pi * OFFSET / FS_RTL * k)
            self.n += len(iq)
            y, self.zi = lfilter(self.taps, 1.0, iq, zi=self.zi)
            out = y[self.phase::DECIM]
            self.phase = (self.phase - len(y)) % DECIM
            yield out

    def stop(self):
        self.p.terminate()


class Detector:
    """Energy detector: emits fixed windows starting `pre` samples before each burst."""
    def __init__(self, win, pre, thr_db, avg=256):
        self.win, self.pre, self.avg = win, pre, avg
        self.thr = 10 ** (thr_db / 10)
        self.buf = np.zeros(0, complex)
        self.base = 0                    # absolute index of buf[0]
        self.pending = None              # absolute start of a window being filled
        self.nf = None
        self.holdoff = 0
        self.wait_quiet = False          # after a window: re-arm only once the burst has ended

    def feed(self, x):
        self.buf = np.concatenate((self.buf, x))
        out = []
        while True:
            if self.pending is None:
                p = np.abs(self.buf) ** 2
                if len(p) < self.avg * 4:
                    break
                e = np.convolve(p, np.ones(self.avg) / self.avg, "valid")
                # 10th percentile: a burst can fill most of the buffer, a median would track it
                low = np.percentile(e, 10)
                self.nf = low if self.nf is None else 0.9 * self.nf + 0.1 * low
                start = max(self.holdoff - self.base, 0)
                if self.wait_quiet:
                    # A burst longer than the window (e.g. BW125 payload) must not
                    # retrigger on its own tail: skip until energy falls back.
                    quiet = np.flatnonzero(e[start:] < self.thr * self.nf)
                    if len(quiet) == 0:
                        keep = self.avg * 4
                        drop = max(len(self.buf) - keep, 0)
                        self.buf, self.base = self.buf[drop:], self.base + drop
                        break
                    self.holdoff = self.base + start + quiet[0]
                    self.wait_quiet = False
                    continue
                hits = np.flatnonzero(e[start:] > self.thr * self.nf)
                if len(hits) == 0:
                    keep = self.win + self.pre
                    if len(self.buf) > keep:
                        drop = len(self.buf) - keep
                        self.buf, self.base = self.buf[drop:], self.base + drop
                    break
                onset = self.base + start + hits[0]
                self.pending = onset - self.pre
                self.burst_e = float(np.max(e[start + hits[0]:start + hits[0] + 4 * self.avg]))
            s = self.pending - self.base
            if s < 0:                    # pre-roll already discarded: pad with what we have
                s = 0
                self.pending = self.base
            if len(self.buf) - s < self.win:
                break
            w = self.buf[s:s + self.win].copy()
            snr_db = 10 * np.log10(max(self.burst_e / self.nf - 1, 1e-3))
            out.append((self.pending, w, snr_db))
            self.holdoff = self.pending + self.win
            self.wait_quiet = True
            self.pending = None
        return out


def inband_snr(w, pre, bw, fs=500_000):
    """(P_signal, in-band noise power, burst mask) of a detector window.

    Noise is measured on the pre-roll through a long low-pass at bw/2 (LoRa SNR
    is signal power over noise power in the channel bandwidth). The chirp is
    constant-envelope and all in-band, so signal power is the burst's
    full-band power minus the full-band noise power, the burst being where
    the smoothed power is 6 dB over that noise.
    """
    from scipy.signal import firwin, lfilter
    h = firwin(511, bw / 2, fs=fs)
    nb = lfilter(h, 1.0, w)
    q = slice(len(h), max(pre - 64, len(h) + 256))
    pn_band = float(np.mean(np.abs(nb[q]) ** 2))
    pn_full = float(np.mean(np.abs(w[q]) ** 2))
    e = np.convolve(np.abs(w) ** 2, np.ones(256) / 256, "same")
    mask = e > 4 * pn_full
    mask[:pre] = False
    if not mask.any():
        return 0.0, pn_band, mask
    return max(float(np.mean(np.abs(w[mask]) ** 2)) - pn_full, 0.0), pn_band, mask


def add_awgn(w, pre, bw, target_db, rng, fs=500_000):
    """Add white complex Gaussian noise so the in-band SNR becomes target_db.

    Returns (noisy window, measured SNR before, SNR after (estimated), capped).
    capped = target above the real SNR, window left as received.
    """
    ps, pn, _ = inband_snr(w, pre, bw, fs)
    meas = 10 * np.log10(max(ps / pn, 1e-6)) if pn > 0 else float("inf")
    need = ps / 10 ** (target_db / 10) - pn          # extra in-band noise power
    if need <= 0:
        return w, meas, meas, True
    sigma2 = need * fs / bw                           # white over fs -> in-band = sigma2*bw/fs
    n = rng.normal(scale=np.sqrt(sigma2 / 2), size=(len(w), 2))
    return w + (n[:, 0] + 1j * n[:, 1]), meas, float(target_db), False


def parse_snr(spec):
    """'-10' | '-12,-10,-8' | '-15:-5:1' (start:stop:step, stop inclusive)."""
    if spec is None:
        return None
    if ":" in spec:
        a, b, c = (float(x) for x in spec.split(":"))
        return list(np.round(np.arange(a, b + c / 2, c), 3))
    return [float(x) for x in spec.split(",")]


def to_int8(w, peak_target):
    peak = np.percentile(np.abs(w), 99.5)
    w = np.clip(w * (peak_target / peak), -127, 127)
    return np.stack((np.rint(w.real), np.rint(w.imag)), axis=1).astype(np.int8)


def chip_cfg(sock, host, sf, bw):
    """SF/BW writes are only accepted with RX_HOLD=1 and no packet active."""
    shift = 1 if bw == 250 else 2
    for a, v in ((REG_RX_HOLD, 1), (REG_SF_CFG, sf), (REG_BW_CFG, 0 if bw == 250 else 1),
                 (REG_RX_HOLD, 0)):
        send(sock, host, CMD_REG_WRITE, bytes((a, v)))
        time.sleep(0.01)
    return 1 << (sf + shift)


def replay_one(sock, host, iq, gap, noise, seed, timeout_s):
    upload(sock, host, iq)
    configure(sock, host, len(iq), seed, 0.0, 0.0, noise)
    time.sleep(0.003)
    send(sock, host, CMD_LOOP_CONFIG, struct.pack(">IB", gap, 0x2))   # one pass, no loop
    time.sleep(0.003)
    drain(sock)
    send(sock, host, CMD_LOOP_START)
    recs, end = [], time.monotonic() + timeout_s
    sock.settimeout(0.05)
    while time.monotonic() < end:
        try:
            data, _ = sock.recvfrom(2048)
        except socket.timeout:
            continue
        r = parse(data)
        if r:
            recs.append(r)
            if r["irq"] & IRQ_PACKET_DONE:
                break
    return recs


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--packets", type=int, default=50)
    ap.add_argument("--sf", type=int, default=7)
    ap.add_argument("--bw", type=int, choices=(125, 250), default=250)
    ap.add_argument("--pre", type=int, default=8)
    ap.add_argument("--power", type=int, default=-9, help="Heltec TX dBm (-9..22)")
    ap.add_argument("--freq", type=float, default=868.1e6)
    ap.add_argument("--gain", type=float, default=49.6,
                    help="RTL-SDR manual gain dB; keep it as high as the ADC allows -- lower gain "
                         "raises the receiver noise figure (measured: 20.7 dB -> 22 dB SNR, 49.6 dB -> 37 dB)")
    ap.add_argument("--interval-ms", type=int, default=400)
    ap.add_argument("--payload", type=int, default=8)
    ap.add_argument("--window", type=int, default=12288, help="samples per replay (<=16384)")
    ap.add_argument("--preroll", type=int, default=2048)
    ap.add_argument("--gap", type=int, default=32768,
                    help="noise-only samples after the window so the packet times out inside the pass")
    ap.add_argument("--noise", type=int, default=0, help="injector noise scale added on top of real RF")
    ap.add_argument("--snr", help="add calibrated AWGN to reach this in-band SNR (dB) before "
                    "replay: '-10', '-12,-10,-8' or '-15:-5:1'; packets cycle through the list")
    ap.add_argument("--seed", type=int, default=1, help="AWGN seed (per packet: seed + pkt)")
    ap.add_argument("--peak", type=float, default=64.0, help="int8 99.5th-percentile scaling target")
    ap.add_argument("--thr-db", type=float, default=10.0)
    ap.add_argument("--host", default="192.168.10.2")
    ap.add_argument("--rtl-serial", default="00000001")
    ap.add_argument("--save-iq", type=Path, help="directory to save each window as .npy")
    ap.add_argument("--csv", type=Path, default=Path("rf_to_fpga.csv"))
    a = ap.parse_args()
    snr_list = parse_snr(a.snr)
    if a.window + a.preroll > MAX_SAMPLES:
        ap.error("window too large for the replay BRAM")

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("0.0.0.0", 5006))
    send(sock, a.host, CMD_LOOP_STOP); time.sleep(0.02)
    M = chip_cfg(sock, a.host, a.sf, a.bw)

    tx = serial.Serial(HELTEC, 115200, timeout=0.3)
    tx.reset_input_buffer()
    tx.write(f"STOP\nCFG {a.sf} {a.bw} {a.pre} {a.power} {a.freq / 1e6:.4f}\n".encode())
    time.sleep(0.3)
    resp = tx.read(400).decode(errors="replace")
    if "CFG OK" not in resp:
        sys.exit(f"Heltec did not accept config: {resp!r}")
    print(resp.strip().splitlines()[-1])

    rx = Rx(a.freq, a.gain, a.rtl_serial)
    det = Detector(a.window, a.preroll, a.thr_db)
    if a.save_iq:
        a.save_iq.mkdir(parents=True, exist_ok=True)
    rows, started, t0 = [], False, time.monotonic()
    pass_s = (a.window + a.gap) / FS
    try:
        for blk in rx.blocks():
            if not started and time.monotonic() - t0 > 1.0:     # let the receiver settle
                tx.write(f"TX {a.packets} {a.interval_ms} {a.payload}\n".encode())
                started = True
            if not started:
                continue
            for onset, w, snr in det.feed(blk):
                tgt, meas, eff, capped = "", "", "", ""
                if snr_list:
                    tgt = snr_list[len(rows) % len(snr_list)]
                    w, meas, eff, capped = add_awgn(w, a.preroll, a.bw * 1e3, tgt,
                                                    np.random.default_rng(a.seed + len(rows)))
                    meas, eff = round(meas, 2), round(eff, 2)
                iq = to_int8(w, a.peak)
                recs = replay_one(sock, a.host, iq, a.gap, a.noise, len(rows) + 1, pass_s + 1.0)
                lk = next((r for r in recs if r["irq"] & IRQ_CORR_LOCK), None)
                tr = next((r for r in recs if r["irq"] & IRQ_TRAINING_DONE), None)
                dn = next((r for r in recs if r["irq"] & IRQ_PACKET_DONE), None)
                row = dict(pkt=len(rows), onset_s=round(onset / FS, 4), snr_db=round(snr, 1),
                           snr_rf_inband_db=meas, snr_target_db=tgt, snr_replayed_db=eff,
                           snr_capped=capped,
                           raw_rms=round(float(np.sqrt(np.mean(np.abs(w) ** 2))), 2),
                           lock=bool(lk), training_done=bool(tr), packet_done=bool(dn),
                           lock_minus_first_hit=(lk["sc_lock_snap"] - lk["sc_first_hit"]) if lk else "",
                           n_acc=tr["n_acc"] if tr else "", zdiag0=tr["z"][72:78] if tr else "",
                           packet_status=dn["packet_status"] if dn else "",
                           w_bank=dn["w_bank"] if dn else "", records=len(recs))
                rows.append(row)
                if a.save_iq:
                    np.save(a.save_iq / f"pkt{row['pkt']:04d}.npy", iq)
                snr_txt = (f"SNR~{row['snr_db']:5.1f} dB" if not snr_list else
                           f"RF {meas:5.1f} -> {eff:6.1f} dB{' (capped)' if capped else ''}")
                print(f"pkt {row['pkt']:4d}  t={row['onset_s']:7.2f}s  {snr_txt}  "
                      f"lock={'Y' if lk else 'N'}  N_ACC={row['n_acc']}  status=0x{row['packet_status'] or 0:02x}")
            if len(rows) >= a.packets:
                break
            if started and time.monotonic() - t0 > 3 + a.packets * (a.interval_ms / 1e3 + 0.6):
                print("timeout waiting for packets")
                break
    finally:
        rx.stop()
        tx.write(b"STOP\n")
        send(sock, a.host, CMD_LOOP_STOP)
    if rows:
        with a.csv.open("w", newline="") as f:
            wr = csv.DictWriter(f, fieldnames=rows[0].keys()); wr.writeheader(); wr.writerows(rows)
        locks = sum(r["lock"] for r in rows)
        print(f"{len(rows)} packets detected, {locks} SC locks ({100 * locks / len(rows):.1f}%), "
              f"M={M} -> {a.csv}")
        if snr_list:
            print("SNR(dB)  locks/packets")
            for t in snr_list:
                rs = [r for r in rows if r["snr_target_db"] == t]
                if rs:
                    print(f"{t:7.1f}  {sum(r['lock'] for r in rs)}/{len(rs)}"
                          f"{'  (some capped)' if any(r['snr_capped'] for r in rs) else ''}")


if __name__ == "__main__":
    main()
