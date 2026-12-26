"""Hardware-independent errata tests for the Pi blind host."""
import io
import json
import shutil
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

import pi_blind_host as host


class Spi:
    def __init__(self):
        self.mem = bytearray(128)
        self.calls = []
        self.responses = {}

    def xfer2(self, tx):
        self.calls.append(tx)
        addr = tx[0] & 127
        result = [0]
        for val in tx[1:]:
            if tx[0] & 128:
                seq = self.responses.get(addr)
                result.append(seq.pop(0) if seq else self.mem[addr])
            else:
                self.mem[addr] = val & 1 if addr == 0x1A else val
                if addr == 0x70 and val == 1:
                    self.mem[0x71] = 8
                    self.mem[0x75] = 0
            if addr not in (0x76, 0x79):
                addr += 1
        return result


@pytest.fixture
def chip():
    c = host.Chip.__new__(host.Chip)
    c.spi = Spi()
    return c


def options(**kwargs):
    values = dict(sf=7, bw=250, win=8, no_filt=False, lag=2, k=4,
                  method="wshift8", nf_blocks=64, poll="spi", irq_gpio=25,
                  log="memory", spi_hz=2e6, seconds=0, trim=4, sc_thr=0xFFF)
    return SimpleNamespace(**{**values, **kwargs})


def test_split_ports(chip):
    data = [0, 0, 1, 2, 3, 4, 1]
    chip.wr(0x75, *data)
    assert chip.spi.calls == [[0x75, 0, 0], [0x77, 1, 2, 3], [0x7A, 4, 1]]
    assert chip.rd(0x75, 7) == bytes(data)
    assert [tx[0] for tx in chip.spi.calls[3:]] == [0xF5, 0xF7, 0xFA]
    with pytest.raises(ValueError):
        chip.rd(127, 2)


@pytest.mark.parametrize("reg,trigger", [(0x1E, 1), (0x1F, 1), (0x75, 1), (0x75, 4)])
def test_no_packet_noise_or_debug_trigger(chip, reg, trigger):
    with pytest.raises(ValueError):
        chip.wr(reg - 1, 0, trigger)
    assert not chip.spi.calls


def test_confirm(chip):
    chip.spi.responses[2] = [0, 2, 2, 2]
    assert chip.confirmed(2) == 2
    assert chip.spi.calls == [[0x82, 0]] * 4
    chip.spi.responses[2] = [0, 2] * 4
    with pytest.raises(IOError):
        chip.confirmed(2)
    assert len(chip.spi.calls) == 12
    with pytest.raises(ValueError):
        chip.confirmed(0x76)


@pytest.mark.parametrize("flag,val", [("--sf", 6), ("--sf", 13), ("--win", 7),
                                     ("--win", 16), ("--trim", 5), ("--sc-thr", 4096)])
def test_invalid_cli(monkeypatch, flag, val):
    monkeypatch.setattr(sys, "argv", ["host", flag, str(val)])
    with pytest.raises(SystemExit) as e:
        host.main()
    assert e.value.code == 2


def test_config_and_cleanup(chip, monkeypatch):
    delays = []
    monkeypatch.setattr(host.time, "sleep", delays.append)
    chip.spi.mem[0x75] = 128  # DBG_BUSY until INIT_DONE
    chip.spi.mem[0x77:0x79] = b"ab"
    with pytest.raises(RuntimeError):
        with chip.blind(options(), 72):
            assert chip.rd(0x77, 2) == bytes([72, 0])
            assert chip.rd(0x0C, 2) == bytes([15, 255])
            assert chip.rd(0x7A) == bytes([4])
            assert chip.rd(0x27) == bytes([0x38])
            assert chip.rd(0x0F) == bytes([0x10])
            assert chip.rd(0x1A) == bytes([0])
            raise RuntimeError
    assert delays == [2e-6, 0.00015, 2e-6]  # drain, PSRAM tPU, drain
    # Firmware Spec 3a: TACC_FILT never changes in the same write as BLIND_EN.
    cfg = [tx[1] for tx in chip.spi.calls if tx[0] == 0x27]
    for old, new in zip([0] + cfg, cfg):
        assert not (old ^ new) & 0x10 or not (old ^ new) & 0x20, cfg
    assert chip.rd(0x77, 2) == b"ab"
    assert chip.rd(0x27) == bytes([8])
    assert chip.rd(0x0F) == bytes([0])
    calls = chip.spi.calls
    assert calls.index([0x1A, 3]) < calls.index([0x0C, 15, 255]) < calls.index([0x1A, 0])


def test_unsafe_existing_trim(chip):
    chip.spi.mem[0x7A] = 5
    with pytest.raises(ValueError):
        with chip.blind(options(trim=None), 72):
            pytest.fail("unsafe trim enabled")
    assert chip.spi.mem[0x1A] == 1


def test_headroom_and_phase():
    rng = np.random.default_rng(12)
    for v in rng.normal(size=(300, 4)) + 1j * rng.normal(size=(300, 4)):
        w = host._to_w(v)
        assert sum(abs(int(x)) for x in np.frombuffer(bytes(w[::2]), dtype=np.int8)) <= 254
    w = host._to_w([1, 1j, -1, -1j])
    a, b, c, d = np.frombuffer(bytes(w), dtype=">i2").reshape(4, 2)
    assert a[0] == -b[1] == -c[0] == d[1] > 0


def service(monkeypatch, chip, counts, **kw):
    args = options(**kw)
    times = iter(counts)
    clock = 0

    def wait(self, timeout):
        nonlocal clock
        try:
            count = next(times)
        except StopIteration:
            raise StopIteration("done")
        clock += 4_608_000
        chip.spi.mem[0x21:0x24] = count.to_bytes(3, "big")
        return clock

    monkeypatch.setattr(host.Irq, "wait", wait)
    monkeypatch.setattr(host.time, "perf_counter_ns", lambda: clock)
    monkeypatch.setattr(host.signal, "signal", lambda *args: None)
    chip.spi.mem[0x20] = 3
    chip.spi.mem[0x64] = 1
    log = io.StringIO()
    with pytest.raises(StopIteration, match="done"):
        host.run(chip, args, 256, 2304, 72, 512, log)
    return [json.loads(row) for row in log.getvalue().splitlines()]


def test_lag1_partial_blocks(monkeypatch, chip):
    blocks = service(monkeypatch, chip, [45, 45, 1024], lag=1)
    assert [b["used"] for b in blocks] == [False, False, True]
    assert [b["w_us"] for b in blocks] == [None, None, 0]
    assert len([tx for tx in chip.spi.calls if tx[0] == 0x30]) == 1
    assert [tx[0] for tx in chip.spi.calls][-1] == 0xB0


def test_lag2_gap_closes(monkeypatch, chip):
    chip.spi.responses[0x20] = [3, 3, 3, 3, 0, 0, 3, 3, 0, 0]
    blocks = service(monkeypatch, chip, [2048] * 3, no_filt=True)
    assert [b["used"] for b in blocks] == [True, False, False]
    assert not any(tx[0] == 0x30 for tx in chip.spi.calls)


def test_bad_shadow(monkeypatch, chip):
    chip.spi.responses[0x30] = [0xFE]
    with pytest.raises(IOError, match="0x30"):
        service(monkeypatch, chip, [1024, 1024])


def test_saturated_block(monkeypatch, chip):
    chip.spi.mem[0x40:0x43] = bytes.fromhex("800000")
    block, = service(monkeypatch, chip, [1024], lag=1)
    assert block["saturated"] and not block["used"] and block["w_us"] is None


@pytest.mark.parametrize("argv", [
    ["--target", "a40", "--spi-hz", "8000000"],
    ["--spi-hz", "1000000", "--sf", "7", "--bw", "250"],
])
def test_spi_limits(monkeypatch, argv):
    monkeypatch.setattr(sys, "argv", ["host", *argv])
    with pytest.raises(SystemExit) as e:
        host.main()
    assert e.value.code == 2


def test_reject_before_partial_write(chip):
    with pytest.raises(ValueError):
        chip.wr(0x77, 1, 2, 3, 5)
    assert not chip.spi.calls


def test_wait_for_packet_and_buffer_tail(chip, monkeypatch):
    sleeps = []
    monkeypatch.setattr(host.time, "sleep", sleeps.append)
    chip.spi.responses[0x1C] = [1, 1, 0, 0]
    chip.spi.responses[0x71] = [0x88, 0x88, 8, 8]
    with chip.blind(options(), 72):
        assert 0.001 in sleeps
    assert chip.spi.calls.index([0xF1, 0]) < chip.spi.calls.index([0x27, 8])


def test_noise_in_progress(chip):
    chip.spi.mem[0x20] = 2
    with pytest.raises(IOError, match="training still armed"):
        with chip.blind(options(), 72):
            pytest.fail("entered blind mode during a noise measurement")


def test_lag1_deadline(monkeypatch, chip):
    # The first two checks bracket the frozen data, then the gap closes.
    chip.spi.responses[0x20] = [3, 3, 3, 3, 0, 0]
    block, = service(monkeypatch, chip, [1024], lag=1)
    assert block["used"] and not block["in_gap"] and block["w_us"] is None


def test_packet_reference_phase():
    import pi_packet_host as packet
    # x0=1, x1=j. The register already contains -j.
    row = bytes.fromhex("000000 ffffff") + bytes(12)
    w = packet.reference_weights(row, bytes.fromhex("000001"))
    assert w[0] > 0 and w[6] >= 128
    assert packet.reference_weights(row, bytes(3)) is None
    assert packet.reference_weights(bytes.fromhex("7fffff") + bytes(15), bytes([0, 0, 1])) is None


ENGINES = ["python", pytest.param("c", marks=pytest.mark.skipif(
    not shutil.which("gcc"), reason="needs gcc"))]


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize("fault", ["late", "new_lock", "idle", "replay", "rejected", "empty", "unconfirmed", "none"])
def test_packet_commit(chip, monkeypatch, tmp_path, fault, engine):
    import pi_packet_host as packet
    spi = chip.spi
    spi.mem[0x1C] = 0x35
    spi.mem[0x71] = 0x88
    spi.mem[0x64] = 1
    spi.mem[0x22] = 4
    spi.mem[0x2C] = 1
    lock = chip.rd(0x2C, 4)
    if fault == "new_lock":
        spi.responses[0x2C] = [2]
    if fault == "idle":
        spi.responses[0x1C] = [0x30, 0x30]
    if fault == "replay":
        spi.mem[0x71] = 0x9B
    if fault == "rejected":
        spi.mem[0x1E] = 0x20
    if fault == "empty":
        spi.mem[0x22] = 0
    clock = iter([0, 0, 2_500_000 if fault == "late" else 0, 2_550_000, 2_550_000])
    monkeypatch.setattr(packet.time, "monotonic_ns", lambda: next(clock))
    transfer = spi.xfer2

    def emulate(tx):
        rx = transfer(tx)
        if tx == [0x1E, 1] and fault != "unconfirmed":
            spi.mem[0x1C] = 0x77
            spi.mem[0x1E] = 6
        return rx

    spi.xfer2 = emulate
    if engine == "c":
        # C reads the real clock: put the deadline well ahead, or long past.
        monkeypatch.undo()
        monkeypatch.setattr(packet, "GUARD_NS", -10**9)
        run = packet.build_commit(lib=tmp_path / "commit4.so", transfer=emulate)
        row = run(chip, lock, 0 if fault == "late" else time.monotonic_ns(), 256)
    else:
        row = packet.commit(chip, lock, 0, 256)
    assert row["committed"] == (fault == "none")
    assert spi.calls.count([0x1E, 1]) == int(fault in ("none", "unconfirmed"))
    assert fault != "unconfirmed" or row["skipped"] == packet.UNCONFIRMED


def z_window(z):
    out = b""
    for k, l in ((0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3)):
        out += b"".join(int(round(v)).to_bytes(3, "big", signed=True)
                        for v in (z[k, l].real, z[k, l].imag))
    return out + b"".join(int(round(z[k, k].real)).to_bytes(3, "big") for k in range(4))


def weights_as_complex(w):
    a = np.frombuffer(bytes(w), dtype=">i2").reshape(4, 2)
    return a[:, 0] + 1j * a[:, 1]


@pytest.mark.parametrize("fade", [1.0, 0.01])
def test_packet_eigenvector(fade):
    import pi_packet_host as packet
    rng = np.random.default_rng(3)
    for _ in range(100):
        h = rng.normal(size=4) + 1j * rng.normal(size=4)
        h[0] *= fade  # antenna 0 deep fade
        z = 2e5 * np.outer(h, h.conj()) + 1e3 * np.eye(4)
        w = weights_as_complex(packet.eigen_weights(z_window(z)))
        # Combiner computes sum(w*x): perfect MRC gives |w.h| = |w||h|.
        assert abs(np.dot(w, h)) / (np.linalg.norm(w) * np.linalg.norm(h)) > 0.999
    assert packet.eigen_weights(bytes(48)) is None
    assert packet.eigen_weights(bytes.fromhex("7fffff") + bytes(41) + bytes([1, 0, 0, 1])[:4]) is None


@pytest.mark.skipif(not shutil.which("gcc"), reason="needs gcc")
def test_c_matches_python(tmp_path):
    import pi_packet_host as packet
    solve = packet.build_eigen(lib=tmp_path / "eig4.so")
    rng = np.random.default_rng(5)
    for _ in range(500):
        h = rng.normal(size=(4, 2)) @ [1, 1j]
        h[0] *= rng.choice([1, 0.01])
        n = rng.normal(size=(4, 4, 2)) @ [1, 1j]
        z = 10 ** rng.uniform(2, 5) * (np.outer(h, h.conj()) + 0.1 * n @ n.conj().T)
        raw = z_window(np.clip(z.real, -8e6, 8e6) + 1j * np.clip(z.imag, -8e6, 8e6))
        a = weights_as_complex(solve(raw))
        b = weights_as_complex(packet.eigen_weights(raw))
        assert np.max(np.abs(a - b)) <= 1.5
    for bad in (bytes(48), bytes.fromhex("800000") + bytes(45), bytes(45) + b"\xff" * 3):
        assert solve(bad) is None and packet.eigen_weights(bad) is None


@pytest.mark.skipif(not shutil.which("gcc"), reason="needs gcc")
def test_c_commit_same_transactions(tmp_path, monkeypatch):
    import pi_packet_host as packet
    monkeypatch.setattr(packet, "GUARD_NS", -10**9)
    run = None
    logs, rows = [], []
    for engine in ("python", "c"):
        c = host.Chip.__new__(host.Chip)
        c.spi = spi = Spi()
        spi.mem[0x1C], spi.mem[0x71], spi.mem[0x22], spi.mem[0x2C] = 0x35, 0x88, 4, 1
        spi.mem[0x40:0x70] = z_window(np.outer([1, 1j, .5, -.5], [1, -1j, .5, -.5]) * 1000)
        transfer = spi.xfer2

        def emulate(tx, spi=spi, transfer=transfer):
            rx = transfer(tx)
            if tx == [0x1E, 1]:
                spi.mem[0x1C], spi.mem[0x1E] = 0x77, 6
            return rx

        spi.xfer2 = emulate
        lock = bytes([1, 0, 0, 0])
        if engine == "c":
            run = packet.build_commit(lib=tmp_path / "commit4.so", transfer=emulate)
            rows.append(run(c, lock, time.monotonic_ns(), 256))
        else:
            rows.append(packet.commit(c, lock, time.monotonic_ns(), 256))
        logs.append(spi.calls)
    assert logs[0] == logs[1]
    for key in ("committed", "n_acc", "weights", "status", "flags"):
        assert rows[0][key] == rows[1][key]

    # a shadow byte that does not read back stops before the commit pulse
    spi.calls.clear()
    spi.mem[0x1C] = 0x35
    spi.responses[0x30] = [0xFE]
    with pytest.raises(IOError, match="0x30"):
        run(c, lock, time.monotonic_ns(), 256)
    assert [0x1E, 1] not in spi.calls


def test_spi_bus_and_first_checks(monkeypatch):
    """A40 sits on its own SPI bus (#71) and both hosts run the start-up checks before configuring."""
    import a40_bringup
    import pi_packet_host as packet
    opened = []

    def fake(hz, bus=0, cs=0):
        opened.append((hz, bus, cs))
        return SimpleNamespace(spi=SimpleNamespace(close=lambda: None), rd=lambda *a: b"\xa7", wr=lambda *a: None)

    class Stop(Exception):
        pass

    def stop(*a):
        raise Stop
    monkeypatch.setattr(a40_bringup, "startup_checks", stop)
    monkeypatch.setattr(packet, "startup_checks", stop)
    monkeypatch.setattr(packet, "build_eigen", lambda: None)
    monkeypatch.setattr(packet, "build_commit", lambda: None)
    monkeypatch.setattr(host, "Chip", fake)
    monkeypatch.setattr(packet, "Chip", fake)
    for module, argv in ((host, ["--target", "a40"]), (host, ["--target", "arty"]), (host, []),
                         (host, ["--target", "arty", "--bus", "2", "--cs", "1"]),
                         (packet, ["--target", "a40"]), (packet, ["--target", "arty"]), (packet, []), (packet, ["--bus", "2"])):
        monkeypatch.setattr(sys, "argv", ["host", "--sf", "9", *argv])
        with pytest.raises(Stop):
            module.main()
    assert opened == [(2e6, 1, 0), (8e6, 0, 0), (2e6, 1, 0), (8e6, 2, 1), (2e6, 1, 0), (2e6, 0, 0), (2e6, 1, 0), (2e6, 2, 0)]


def test_detector_settings_not_inherited(chip, monkeypatch):
    """Threshold 0 locks on anything, and #80 rules out some SC_ANT_SEL / SC_HITS_REQ / REPLAY_BACKDATE values."""
    monkeypatch.setattr(host.time, "sleep", lambda _: None)
    chip.spi.mem[0x0E], chip.spi.mem[0x1B], chip.spi.mem[0x7B] = 1, 6, 3
    with chip.blind(options(), 72):
        assert (chip.rd(0x0E), chip.rd(0x1B), chip.rd(0x7B)) == (b"\x02", b"\x00", b"\x01")
    chip.spi.mem[0x0C:0x0E] = bytes(2)
    with pytest.raises(ValueError, match="SC_THR"):
        with chip.blind(options(sc_thr=None), 72):
            pass


def test_packet_host_sets_the_safe_detector_values(chip, monkeypatch):
    """The packet host must not inherit a threshold of 0 or the settings errata #80 rules out either."""
    import pi_packet_host as packet
    monkeypatch.setattr(packet.time, "sleep", lambda s: None)
    mem = chip.spi.mem
    mem[0x71], mem[0x0C:0x0F], mem[0x1B], mem[0x7B] = 8, bytes(3), 6, 3
    packet.configure(chip, 7, 250, antenna=3)
    assert (bytes(mem[0x0C:0x0F]), mem[0x1B], mem[0x7B], mem[0x1A]) == (b"\x01\x00\x02", 3, 1, 0)


def test_threshold_zero_refused(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["host", "--sc-thr", "0"])
    with pytest.raises(SystemExit) as error:
        host.main()
    assert error.value.code == 2


@pytest.mark.parametrize("stage", ["noise", "lock"])
def test_bringup_reports_wrong_sample_count(chip, monkeypatch, stage):
    """The #68 arm path failing would show as a wrong N_ACC."""
    import a40_bringup as bringup
    monkeypatch.setattr(host.time, "sleep", lambda _: None)
    mem = chip.spi.mem
    mem[0x09], mem[0x27], mem[0x02], mem[0x0C] = 7, 8, 0x1A, 1
    for count, failed in ((2048, None), (2047, "noise" if stage == "noise" else None), (1024, stage), (0, stage)):
        mem[0x21:0x24] = count.to_bytes(3, "big")
        transfer = Spi.xfer2

        def sticky(tx, spi=chip.spi):
            rx = transfer(spi, tx)
            if tx[0] == 3:
                mem[3], mem[2] = 0, 0x1A
            return rx
        monkeypatch.setattr(chip.spi, "xfer2", sticky, raising=False)
        assert bringup.run(chip, [stage], out=lambda _: None) == failed


@pytest.mark.parametrize("antenna", range(4))
def test_saturation_bound(antenna, tmp_path):
    """Any diagonal at or above 2^31 is refused by all three solvers, just below is accepted."""
    import pi_packet_host as packet
    solvers = [packet.eigen_weights]
    if shutil.which("gcc"):
        solvers.append(packet.build_eigen(lib=tmp_path / "eig4.so"))
    raw = bytearray(b"\x00\x10\x00" * 16)
    for value, bad in ((0x7FFFFE, False), (0x7FFFFF, True), (0xFFFFFF, True)):
        raw[36 + 3 * antenna:39 + 3 * antenna] = value.to_bytes(3, "big")
        assert host.saturated(raw) == bad
        assert all((solve(bytes(raw)) is None) == bad for solve in solvers)


def test_hidden_clamp_is_refused():
    """Full-scale SF12/BW125 window: antenna 1 flips phase after the cross term has clamped. The final Z looks
    ordinary and has the wrong size, so only the diagonal gives it away."""
    clamp = lambda v: max(-2**31, min(2**31 - 1, v))
    cross = diag = 0
    for step in (32258,) * 90_000 + (-32258,) * 30_000:
        cross, diag = clamp(cross + step), min(2**32 - 1, diag + 32258)
    assert cross != 32258 * 60_000 and abs(cross) < 2**30.99    # wrong, and not at the rail
    raw = bytearray(48)
    raw[0:3] = (cross >> 8).to_bytes(3, "big", signed=True)
    raw[36:39] = raw[39:42] = (diag >> 8).to_bytes(3, "big")
    assert host.saturated(raw)


def test_row_method_bound():
    import pi_packet_host as packet
    row = b"\x00\x10\x00" * 6
    assert packet.reference_weights(row, (0x3FFFFE).to_bytes(3, "big"))
    assert packet.reference_weights(row, (0x3FFFFF).to_bytes(3, "big")) is None


def test_gap_uses_the_done_bit(chip):
    """TRAINING_STATUS bit 0 is done (in the gap), bit 1 is armed (the next window has started)."""
    late = time.perf_counter_ns() + 10**10
    for value, expected in ((1, True), (2, False), (0, False)):
        chip.spi.mem[0x20] = value
        assert host.in_gap(chip, late) == expected


def test_row_method_registers(chip):
    """Antenna 0's row at 0x40 goes with antenna 0's energy at 0x64."""
    import pi_packet_host as packet
    chip.spi.mem[0x40:0x70] = z_window(np.outer([2, 1j, 1, -1], [2, -1j, 1, -1]) * 1000)
    w = weights_as_complex(packet.read_weights(chip, "row"))
    h = np.array([2, 1j, 1, -1])
    assert abs(w @ h) / (np.linalg.norm(w) * np.linalg.norm(h)) > 0.999


def sampled_z(rng, h, noise, n=1279, other=None):
    """Z of n samples of a constant-envelope signal through h, noise of the given power per antenna, maybe a second
    transmitter through `other`."""
    x = np.outer(h, np.exp(2j * np.pi * rng.random(n)))
    if other is not None:
        x += np.outer(other, np.exp(2j * np.pi * rng.random(n)))
    x += np.sqrt(np.asarray(noise) / 2)[:, None] * (rng.normal(size=(4, n, 2)) @ [1, 1j])
    z = x @ x.conj().T
    return z * 4e6 / np.diag(z).real.max()


def packet_solvers(tmp_path):
    import pi_packet_host as packet
    return [packet.eigen_weights] + ([packet.build_eigen(lib=tmp_path / "eig4.so")] if shutil.which("gcc") else [])


def test_eigenvector_converges(tmp_path):
    """The same weights from an exact eigenvector, also with a second transmitter 10 dB down. Too few steps show here."""
    rng, worst, fallback = np.random.default_rng(0), 1, 0
    for i in range(300):
        h, g = rng.normal(size=(2, 4, 2)) @ [1, 1j]
        z = sampled_z(rng, h, 10 ** rng.uniform(-1, 0.5, 4), other=0.3 * g if i % 2 else None)
        d, a = np.diag(z).real, abs(z) ** 2
        signal = np.empty(4)
        for k in range(4):
            pairs = [(l, m) for l in range(4) for m in range(l + 1, 4) if k not in (l, m)]
            prior = sum(d[l] * d[m] for l, m in pairs) / 256 + d.sum() ** 2 * 1e-6
            num = sum((z[k, l] * z[l, m] * z[m, k]).real for l, m in pairs) + prior * (d[k] - d.min())
            signal[k] = np.clip(num / (sum(a[l, m] for l, m in pairs) + prior), 0, d[k])
        lam, u = np.linalg.eigh(z - np.diag(d - signal))
        lam, u = lam[-1], u[:, -1]
        s, up = np.minimum(lam * abs(u) ** 2, d), np.triu_indices(4, 1)
        ratio = (np.sum(abs(z - lam * np.outer(u, u.conj()))[up] ** 2)
                 / (np.sum((np.outer(d, d) - np.outer(s, s))[up]) / 320 + d.sum() ** 2 * 4e-9))
        if 0.95 < ratio < 1.05:
            continue                                            # rounding decides which weights are used
        fallback += ratio > 1
        u = np.linalg.eigh(z)[1][:, -1] if ratio > 1 else u / np.maximum(d - signal, d.sum() / 64)
        for solve in packet_solvers(tmp_path):
            w = weights_as_complex(solve(z_window(z)))
            worst = min(worst, abs(w @ u) / np.linalg.norm(w) / np.linalg.norm(u))
    assert worst > 0.9999 and 20 < fallback < 150, (worst, fallback)


@pytest.mark.parametrize("snr,extra,limit", [(-5, 0, 0.1), (-5, 3, 0.2), (-5, 6, 0.3), (0, 3, 0.1), (10, 0, 0.1), (10, 6, 0.1), (30, 0, 0.05)])
def test_unequal_noise(tmp_path, snr, extra, limit):
    """Four equal antennas, one with `extra` dB more noise. Output SNR against the best possible (the sum of the SNRs).
    Taking the plain eigenvector of Z loses 2.4 dB at -5 dB SNR with 3 dB extra, and 8.4 dB with 6 dB."""
    rng = np.random.default_rng(7)
    for solve in packet_solvers(tmp_path):
        loss = []
        for i in range(200):
            h = np.exp(2j * np.pi * rng.random(4))
            noise = np.full(4, 10 ** (-snr / 10))
            noise[i % 4] *= 10 ** (extra / 10)
            w = weights_as_complex(solve(z_window(sampled_z(rng, h, noise)))) / 256
            w = np.floor(w.real) + 1j * np.floor(w.imag)        # the combiner uses the high bytes
            loss.append(10 * np.log10(np.sum(1 / noise) * np.sum(abs(w) ** 2 * noise) / abs(w @ h) ** 2))
        assert np.quantile(loss, 0.95) < limit, (np.mean(loss), np.max(loss))


@pytest.mark.parametrize("alive", [(0,), (2,), (0, 1), (1, 3), (0, 2, 3)])
def test_antennas_missing(tmp_path, alive):
    """Fewer than three antennas: the cross terms cannot show the noise. An exact zero row must not upset the result."""
    rng = np.random.default_rng(8)
    for solve in packet_solvers(tmp_path):
        for _ in range(50):
            h, noise = np.zeros(4, complex), np.zeros(4)
            h[list(alive)], noise[list(alive)] = np.exp(2j * np.pi * rng.random(len(alive))), 0.1
            w = weights_as_complex(solve(z_window(sampled_z(rng, h, noise))))
            assert abs(w @ h) / np.linalg.norm(w[list(alive)]) / np.linalg.norm(h) > 0.995


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize("count,ok", [(2048, True), (2049, False), (0x10000 + 2048, False)])
def test_sample_count_limit(chip, monkeypatch, tmp_path, engine, count, ok):
    import pi_packet_host as packet
    monkeypatch.setattr(packet, "GUARD_NS", -10**9)
    spi = chip.spi
    spi.mem[0x1C], spi.mem[0x71], spi.mem[0x64] = 0x35, 0x88, 1
    spi.mem[0x21:0x24] = count.to_bytes(3, "big")
    transfer = spi.xfer2

    def emulate(tx):
        rx = transfer(tx)
        if tx == [0x1E, 1]:
            spi.mem[0x1C], spi.mem[0x1E] = 0x77, 6
        return rx
    spi.xfer2 = emulate
    run = packet.build_commit(lib=tmp_path / "commit4.so", transfer=emulate) if engine == "c" else packet.commit
    row = run(chip, chip.rd(0x2C, 4), time.monotonic_ns(), 256)
    assert row["committed"] == ok and ok or row["skipped"] == "invalid count"


@pytest.mark.parametrize("method", ["shift8", "wshift8", "eigh"])
def test_blind_weights_with_antenna_0_missing(method):
    # A radio that is not fitted gives an exact zero row, which power iteration from antenna 0 cannot leave.
    h = np.array([0, 1, 1j, -1])
    w = weights_as_complex(host.eigvec(1e5 * np.outer(h, h.conj()) + np.diag([0, 1e3, 1e3, 1e3]), method, [1e3] * 4))
    assert abs(np.dot(w, h)) / (np.linalg.norm(w) * np.linalg.norm(h)) > 0.999


def test_packet_timeout_follows_the_firmware_spec():
    import re
    import pi_packet_host as packet
    text = (Path(packet.__file__).parents[2] / "firmware/picorv32/asic_regs.h").read_text()
    for bw in (125, 250):
        row = re.search(rf"t{bw}\[6\] = \{{([^}}]*)\}}", text).group(1)
        assert packet.TIMEOUT_SYMS[bw] == tuple(int(x) for x in row.split(","))


def test_bringup_source_off_after_interrupt(monkeypatch):
    import a40_bringup as bringup
    calls, chip = [], SimpleNamespace(wr=lambda *a: None, rd=lambda *a: b"\xa7", spi=SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(bringup, "Chip", lambda *a: chip)
    monkeypatch.setattr(bringup, "run", lambda *a: None)
    monkeypatch.setattr(bringup, "remod_dc", lambda c, a: calls.append(a))
    monkeypatch.setattr(sys, "argv", ["a40_bringup.py", "--remod", "32"])

    def stop(_):
        raise KeyboardInterrupt
    monkeypatch.setattr("builtins.input", stop)
    with pytest.raises(KeyboardInterrupt):
        bringup.main()
    assert calls == [32, 0]


@pytest.mark.parametrize("stop", [KeyboardInterrupt, IOError])
def test_configure_holds_the_receiver_when_stopped(chip, monkeypatch, stop):
    """Ctrl-C or a bad readback right after RX_HOLD is released must not leave the receiver running."""
    import pi_packet_host as packet
    monkeypatch.setattr(packet.time, "sleep", lambda s: None)
    chip.spi.mem[0x71] = 8
    real = chip.verify

    def verify(addr, *data):
        if addr == host.REG["RX_HOLD"] and data == (0,):
            raise stop
        real(addr, *data)
    monkeypatch.setattr(chip, "verify", verify)
    with pytest.raises(stop):
        packet.configure(chip, 7, 250)
    writes = [c for c in chip.spi.calls if c[0] == host.REG["RX_HOLD"]]
    assert writes[-2:] == [[0x1A, 0], [0x1A, 1]]


def test_sx1257_set_up_follows_the_datasheet():
    """main.c used 0x01 as the mode register and the TX frequency registers for RX (datasheet rev 1.2, section 5)."""
    import re
    text = (Path(host.__file__).parents[1] / "sw/main.c").read_text()
    names = {k: int(v, 16) for k, v in re.findall(r"#define (SX1257_\w+)\s+(0x\w+)", text)}
    body = re.search(r"void sx1257_init_chip\(u8 chip\) \{(.*?)\n\}", text, re.S).group(1)
    writes = [(names[r], names[v] if v in names else int(v, 16))
              for r, v in re.findall(r"sx1257_write\(chip, (\w+),\s*(\w+)\)", body)]
    regs = dict(writes)
    assert writes[0] == (0, 1) and writes[-1] == (0, 3)     # standby first, then standby + receive
    frf = regs[1] << 16 | regs[2] << 8 | regs[3]
    assert frf * 32e6 / 2 ** 19 == 868e6
    assert regs[0x0D] >> 2 & 7 == 0b110                     # ADC trim for a 32 MHz reference
    assert not {4, 5, 6} & set(regs)


def test_backdate_refused_mid_packet(chip):
    """A packet that begins just before the write refuses it: the sticky flag is cleared and the receiver stays on."""
    import pi_packet_host as packet
    chip.spi.mem[0x1A] = 0
    chip.spi.responses[0x1A] = [2]
    chip.spi.calls.clear()
    packet.set_backdate(chip, 0)
    assert [c for c in chip.spi.calls if not c[0] & 0x80] == [[0x7B, 0], [0x1A, 2]] and chip.rd(0x1A) == b"\x00"


def output_sinr(w, h, g, noise):
    w = np.floor(w.real / 256) + 1j * np.floor(w.imag / 256)    # the combiner uses the high bytes
    return 10 * np.log10(abs(w @ h) ** 2 / (abs(w @ g) ** 2 + np.sum(abs(w) ** 2 * noise)))


def test_weights_with_a_second_transmitter(tmp_path):
    """Another packet on the air during training: the cross terms do not fit one source, and splitting them into signal
    and noise anyway can suppress the wanted signal. Compared with the plain eigenvector (packet host before #L42)."""
    h = np.array([0.05808641-0.16620991j, -0.90024998+2.42104704j, 0.2676992-0.14070239j, 0.26145266-0.27923425j])
    g = np.array([-0.42239311-0.56794815j, -0.97093922-0.53824156j, 0.68589736-0.98494352j, -0.68624697-1.75108333j])
    g = g * 0.2 ** 0.5                                          # 7 dB weaker in total; cost 19.6 dB
    raw = z_window(1e4 * (np.outer(h, h.conj()) + np.outer(g, g.conj()) + 0.1 * np.eye(4)))
    solvers = packet_solvers(tmp_path)
    for solve in solvers:
        assert output_sinr(weights_as_complex(solve(raw)), h, g, 0.1) > 14
    rng = np.random.default_rng(3)
    for solve in solvers:
        lost = 0
        for _ in range(400):                                    # 20 dB SNR, 10 dB weaker on average
            h, g = rng.normal(size=(2, 4, 2)) @ [1, 1j] * [[1], [0.1 ** 0.5]] / 2 ** 0.5
            z = sampled_z(rng, h, [0.01] * 4, other=g)
            plain = np.linalg.eigh(z)[1][:, -1].conj() * 32767 / 2
            lost += output_sinr(weights_as_complex(solve(z_window(z))), h, g, 0.01) < output_sinr(plain, h, g, 0.01) - 3
        assert lost <= 12, lost                                 # 3 %; about 20 % without the check


@pytest.mark.parametrize("noisy", range(4))
@pytest.mark.parametrize("method", ["shift8", "wshift8", "eigh"])
def test_blind_weights_with_an_isolated_antenna(method, noisy):
    """An antenna that hears only its own noise shares nothing with the others: starting on it finds no signal."""
    h = np.insert(np.array([1, 1j, 0]), noisy, 0)
    diag = np.insert(np.array([100., 100., 0.]), noisy, 100)
    z = 1e5 * np.outer(h, h.conj()) + np.diag(diag)
    w = weights_as_complex(host.eigvec(z, method, np.maximum(diag, 1)))
    assert abs(w @ h) / (np.linalg.norm(w) * np.linalg.norm(h)) > 0.999


def test_blind_phase_reference_is_antenna_0():
    """The output phase must not jump between blocks when another antenna becomes the strongest."""
    rng = np.random.default_rng(4)
    for _ in range(200):
        h = rng.normal(size=(4, 2)) @ [1, 1j]
        w = weights_as_complex(host.eigvec(1e5 * np.outer(h, h.conj()) + 1e3 * np.eye(4), "shift8"))
        assert abs(np.angle(w[0])) < 0.05 or abs(w[0]) < 200


def test_row_bound_needs_the_packet_window():
    """Largest |Z[0,k]| for antenna 0 just below the limit and the other antenna at full scale throughout."""
    import inspect
    import math
    import pi_packet_host as packet
    energy0, sample = (0x3FFFFE << 8) + 255, 2 * 128 ** 2
    assert math.isqrt(energy0 * 8 * 2 ** 14 * sample) < 2 ** 31 - 1
    assert math.isqrt(energy0 * 15 * 2 ** 14 * sample) > 2 ** 31    # why no longer window is allowed
    assert 'configure(REG["TACC_CFG"], 8)' in inspect.getsource(packet.configure)


@pytest.mark.parametrize("stop", [KeyboardInterrupt, IOError])
@pytest.mark.parametrize("stage", ["recover_idle_w_valid", "check_noise", "check_forced_lock"])
def test_bringup_steps_interrupted_anywhere(monkeypatch, stage, stop):
    """Stop at every single transfer in turn: the receiver must end up held and the changed setting restored."""
    import a40_bringup as bringup
    for at in range(1, 200):
        mem, calls, holds, done = bytearray(128), [0], [0], []
        mem[0x0B], mem[0x0C], mem[0x0D], mem[0x1A], mem[0x09], mem[0x27] = 80, 1, 0, 1, 7, 8
        mem[0x21:0x24] = (2048).to_bytes(3, "big")

        def xfer(tx):
            calls[0] += 1
            holds[0] += tx == [0x1A, 3]                         # the second one starts the cleanup
            if calls[0] == at:
                done.append(tx)
                raise stop
            addr = tx[0] & 127
            if tx[0] & 128:
                mem[0x02] = 0x10 if stage == "check_noise" else 0x1F
                return [0, *mem[addr:addr + len(tx) - 1]]
            for i, v in enumerate(tx[1:]):
                mem[addr + i] = v & 1 if addr + i == 0x1A else v if addr + i not in (0x03, 0x19, 0x1E, 0x1F) else 0
            return [0] * len(tx)
        c = object.__new__(host.Chip)
        c.spi = SimpleNamespace(xfer2=xfer)
        try:
            getattr(bringup, stage)(c)
        except stop:
            pass
        if not done:
            break
        if done[0][0] != 0x1A or done[0][1] == 0:               # a lost hold write is repeated by main()
            assert mem[0x1A] & 1, (at, done)
        if holds[0] < 2:
            assert (mem[0x0B], mem[0x0C], mem[0x0D]) == (80, 1, 0), (at, done)
    assert at > 5


def test_xfail_checker_sees_everything(tmp_path):
    sys.path.insert(0, str(Path(host.__file__).parents[2] / "cocotb"))
    import check_xfail
    name = "test_qpi_busy_probe_stuck_after_init"
    good = ('<failure message="never read 0 over 40000 cycles while the real qpi_busy was low on 12345 of them. '
            'Open Risk #67"/>')
    case = lambda inner: f'<testcase name="{name}">{inner}</testcase>'
    for body, ok in ((case(good), True), (case(good + '<error message="simulator died"/>'), False),
                     (case(good + good), False), (case(good) + case(""), False), (case(""), False)):
        path = tmp_path / "r.xml"
        path.write_text(f"<testsuite>{body}</testsuite>")
        assert (check_xfail.check("dbg_qpi_busy", path) == []) == ok, body


PROGRAMS = {"a40_bringup": [], "pi_packet_host": ["--method", "row"], "pi_blind_host": ["--sf", "9", "--poll", "spi"]}


def stopped_program(monkeypatch, module, chip_id=0xA7, tacc=0x38, stop=KeyboardInterrupt):
    """Run one program's main() and stop it at its first step. Returns every transfer, then "closed"."""
    import a40_bringup
    program, spi = __import__(module), Spi()
    spi.mem[0x00], spi.mem[0x27] = chip_id, tacc
    spi.close = lambda: spi.calls.append("closed")
    chip = host.Chip.__new__(host.Chip)
    chip.spi = spi
    monkeypatch.setattr(program, "Chip", lambda *a: chip)

    def stopper(*_):
        if isinstance(stop, int):
            import os
            os.kill(os.getpid(), stop)
            time.sleep(1)
        raise stop
    monkeypatch.setattr(program, "run" if module == "a40_bringup" else "startup_checks", stopper, raising=False)
    monkeypatch.setattr(a40_bringup, "startup_checks", stopper)
    monkeypatch.setattr(sys, "argv", [module, *PROGRAMS[module]])
    with pytest.raises((KeyboardInterrupt, SystemExit)):
        program.main()
    return spi.calls


@pytest.mark.parametrize("module", PROGRAMS)
def test_receiver_held_on_every_exit(monkeypatch, tmp_path, module):
    """Held, and out of blind mode: a chip left with BLIND_EN=1 never reads idle again."""
    monkeypatch.chdir(tmp_path)
    calls = stopped_program(monkeypatch, module)
    writes = [c for c in calls if c != "closed" and not c[0] & 0x80]
    assert writes[-3:] == [[0x1A, 3], [0x27, 0x28], [0x27, 8]] and calls[-1] == "closed"


@pytest.mark.parametrize("module", PROGRAMS)
def test_nothing_written_to_another_device(monkeypatch, tmp_path, module):
    """The wrong --bus reaches the SX1302: no program may write before or after the ID check fails."""
    monkeypatch.chdir(tmp_path)
    calls = stopped_program(monkeypatch, module, chip_id=0x12)
    assert all(c == "closed" or c[0] & 0x80 for c in calls), calls


@pytest.mark.parametrize("signum", ["SIGTERM", "SIGHUP"])
@pytest.mark.parametrize("module", PROGRAMS)
def test_killed_program_cleans_up(tmp_path, module, signum):
    """kill, timeout, systemd and a dropped SSH session send these. By default they end Python without its cleanup."""
    import subprocess
    code = f"""
import signal, sys
sys.path.insert(0, {str(Path(host.__file__).parent)!r})
import pytest, test_pi_host as t
m = pytest.MonkeyPatch()
calls = t.stopped_program(m, {module!r}, stop=int(signal.{signum}))
assert [0x1A, 3] in calls and calls[-1] == "closed", calls
print("cleaned up")
"""
    done = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert "cleaned up" in done.stdout, (done.returncode, done.stderr[-600:])


def test_start_after_a_killed_blind_host(monkeypatch):
    """BLIND_EN=1 keeps REPLAY_ACTIVE set for ever. The start-up checks must leave blind mode before they wait."""
    import a40_bringup as bringup
    c = host.Chip.__new__(host.Chip)
    c.spi = spi = Spi()
    clock = [0.0]
    monkeypatch.setattr(host.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))
    monkeypatch.setattr(host.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(bringup, "check_psram", lambda chip: None)
    real = spi.xfer2

    def xfer2(tx):
        spi.mem[0x00], spi.mem[0x70], spi.mem[0x75] = 0xA7, 1, 0
        spi.mem[0x71] = 0x1F if spi.mem[0x27] & 0x10 else 0x8 if spi.mem[0x1A] & 1 else 0x9F
        return real(tx)
    spi.xfer2 = xfer2
    spi.mem[0x27] = 0x38
    bringup.startup_checks(c)
    assert spi.mem[0x27] == 8 and spi.mem[0x1A] & 1


def test_start_during_a_packet(monkeypatch):
    """RX_HOLD does not end a packet: wait for it, instead of stopping with 'a packet is active'."""
    import a40_bringup as bringup
    c = host.Chip.__new__(host.Chip)
    c.spi = spi = Spi()
    clock = [0.0]
    monkeypatch.setattr(host.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))
    monkeypatch.setattr(host.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(bringup, "check_psram", lambda chip: None)
    real = spi.xfer2

    def xfer2(tx):
        spi.mem[0x00], spi.mem[0x70], spi.mem[0x71], spi.mem[0x75] = 0xA7, 1, 8, 0
        spi.mem[0x1C] = int(clock[0] < 0.1)
        return real(tx)
    spi.xfer2 = xfer2
    spi.mem[0x0B] = 255
    bringup.startup_checks(c)
    assert clock[0] >= 0.1


@pytest.mark.parametrize("sf,bw", [(sf, bw) for sf in range(7, 13) for bw in (125, 250)])
def test_wait_idle_outlasts_the_longest_packet(chip, monkeypatch, sf, bw):
    """A packet lasts PKT_TIMEOUT_SYMS symbols: 4.18 s at SF12/250 kHz. The old limit was 2 s."""
    clock = [0.0]
    monkeypatch.setattr(host.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))
    monkeypatch.setattr(host.time, "monotonic", lambda: clock[0])
    symbol = 2 ** sf / (bw * 1000)
    chip.spi.mem[0x09:0x0C] = bytes([sf, int(bw == 125), host.TIMEOUT_SYMS[bw][sf - 7]])
    chip.spi.mem[0x27] = 8
    length, real = host.TIMEOUT_SYMS[bw][sf - 7] * symbol, chip.spi.xfer2

    def xfer2(tx):
        chip.spi.mem[0x1C] = int(clock[0] < length)
        return real(tx)
    chip.spi.xfer2 = xfer2
    chip.wait_idle()
    chip.spi.xfer2 = real
    chip.spi.mem[0x1C], start = 1, clock[0]
    with pytest.raises(TimeoutError):
        chip.wait_idle()
    assert clock[0] - start < length + 14 * symbol + 1


def test_blind_host_sets_every_register_it_depends_on(chip, monkeypatch):
    """Branch enables and packet timeout were whatever the last program left. The receiver stays held at the end."""
    monkeypatch.setattr(host.time, "sleep", lambda _: None)
    chip.spi.mem[0x08], chip.spi.mem[0x0B] = 0x10, 1
    with chip.blind(options(sf=9, bw=125), 72):
        assert chip.rd(0x08) == b"\xf0" and chip.rd(0x0B)[0] == host.TIMEOUT_SYMS[125][2]
        assert chip.rd(0x1A) == b"\x00"
    assert chip.spi.mem[0x1A] == 1


def test_blind_cleanup_goes_on_after_a_bad_readback(chip, monkeypatch):
    monkeypatch.setattr(host.time, "sleep", lambda _: None)
    with pytest.raises(IOError):
        with chip.blind(options(), 72):
            chip.spi.responses[0x1A] = [0xFE]
    assert not chip.spi.mem[0x27] & 0x10 and chip.spi.mem[0x1A] & 1


class PacketModel(Spi):
    """Packet status against time, in ms: (lock value, lock time). Training 2.5 ms, end 10 ms after the lock."""

    def __init__(self, clock, packets):
        super().__init__()
        self.clock, self.packets, self.committed, self.ended = clock, packets, set(), set()

    def xfer2(self, tx):
        self.clock[0] += 50_000
        now, status, snap = self.clock[0] / 1e6, 0, 0
        for lock, at in self.packets:
            if now >= at + 10 and lock not in self.ended:
                self.ended.add(lock)
                self.mem[2] |= 8
        if tx[0] == 3:
            self.mem[2] &= ~tx[1]
        for lock, at in self.packets:
            if now >= at:
                snap = lock
                status = 0 if now >= at + 10 else 0x03 if now < at + 2.5 else 0x57 if lock in self.committed else 0x15
        self.mem[0x1C], self.mem[0x2C:0x30] = status, snap.to_bytes(4, "big")
        self.mem[0x71] = 0x98 if status == 0x57 else 0x88
        self.mem[0x1E] = 6 if status == 0x57 else 0
        self.mem[0x21:0x24] = (2048).to_bytes(3, "big")
        if tx == [0x1E, 1] and status == 0x15:
            self.committed.add(snap)
        return super().xfer2(tx)


@pytest.mark.parametrize("packets,away,skipped", [
    ([(100, 2), (200, 20)], [], []),
    ([(100, 1), (200, 20)], [(0, 5)], [100]),          # away while the first one trains
    ([(100, 1), (200, 30)], [(0, 15)], [100]),         # away for the whole of the first one
    ([(100, 2), (200, 20), (300, 40)], [(13, 25)], [200]),
    ([(100, 1), (200, 12)], [(0, 13)], [100]),         # back while the next one trains
    ([(100, 2), (200, 13), (300, 24)], [(9, 13.5)], []),   # only the end of a reported packet was missed
])
def test_every_packet_is_reported(monkeypatch, packets, away, skipped):
    """A packet whose training was not seen gave no row, so the acceptance check never knew about it."""
    import pi_packet_host as packet
    clock = [0]
    c = host.Chip.__new__(host.Chip)
    c.spi = PacketModel(clock, packets)
    c.spi.mem[0x40:0x70] = z_window(np.outer([1, 1j, .5, -.5], [1, -1j, .5, -.5]) * 1000)
    away = list(away)

    def sleep(s):
        clock[0] += int(s * 1e9)
    monkeypatch.setattr(packet, "time", SimpleNamespace(
        sleep=sleep, monotonic=lambda: clock[0] / 1e9, monotonic_ns=lambda: clock[0]))
    real = c.confirmed

    def confirmed(addr):
        if away and addr == 0x1C and clock[0] / 1e6 >= away[0][0]:
            clock[0] = int(away.pop(0)[1] * 1e6)       # Linux runs something else
        return real(addr)
    c.confirmed = confirmed
    rows = list(packet.receive(c, 256, 0.06))
    unseen = [r.get("skipped") == packet.UNSEEN for r in rows]
    assert [r["lock"] or packets[i][0] for i, r in enumerate(rows)] == [lock for lock, _ in packets], rows
    assert unseen == [lock in skipped for lock, _ in packets], rows
    assert all(r["committed"] != u for r, u in zip(rows, unseen)), rows


def packet_main(monkeypatch, rows, argv=()):
    import pi_packet_host as packet
    c = host.Chip.__new__(host.Chip)
    c.spi = Spi()
    c.spi.mem[0] = 0xA7
    c.spi.close = lambda: None
    monkeypatch.setattr(packet, "Chip", lambda *a: c)
    monkeypatch.setattr(packet, "startup_checks", lambda *a: None)
    monkeypatch.setattr(packet, "configure", lambda *a, **k: None)
    monkeypatch.setattr(packet, "receive", lambda *a, **k: iter(rows))
    monkeypatch.setattr(sys, "argv", ["packet", "--method", "row", *argv])
    return packet, c


def test_summary_and_exit(monkeypatch, capsys):
    good = dict(lock=1, committed=True, replay=True)
    packet, c = packet_main(monkeypatch, [good, dict(lock=2, committed=False, skipped="training not observed")])
    packet.main()
    assert json.loads(capsys.readouterr().out.splitlines()[-1]) == dict(observed=2, committed=1, replay=1, unseen=1)
    packet, c = packet_main(monkeypatch, [])
    with pytest.raises(SystemExit, match="no packet"):
        packet.main()
    packet, c = packet_main(monkeypatch, [dict(good, replay=False)])
    with pytest.raises(SystemExit, match="verification failed"):
        packet.main()
    # the summary does not depend on the cleanup going well
    packet, c = packet_main(monkeypatch, [good])

    def stuck():
        raise TimeoutError("still active")
    c.wait_idle = stuck
    capsys.readouterr()
    with pytest.raises(TimeoutError):
        packet.main()
    assert '"observed": 1' in capsys.readouterr().out


def test_timeout_for_a_payload():
    import pi_packet_host as packet
    for (sf, bw), size in {(7, 125): 152, (7, 250): 148, (8, 125): 174, (9, 250): 197, (10, 250): 219}.items():
        assert packet.timeout_syms(sf, bw, size) <= 255
    assert packet.timeout_syms(7, 250, 12) < 80 < packet.timeout_syms(7, 250, 40)
    assert packet.timeout_syms(12, 125, 64) <= 100
    # Worked by hand for SF12/250 kHz with low-data-rate optimisation: 200 bytes are 208 payload symbols
    assert packet.timeout_syms(12, 250, 200) == int(8 + 4.25 + 208 + 9 + 0.19) + 3
    assert packet.timeout_syms(11, 250, 200) == int(8 + 4.25 + 193 + 9 + 0.38) + 3
    assert packet.timeout_syms(12, 250, 220) <= 255
    with pytest.raises(ValueError, match="255"):
        packet.timeout_syms(12, 250, 235)
    with pytest.raises(ValueError, match="255"):
        packet.timeout_syms(7, 250, 200)


def test_spi_cost_counts_match_the_code(chip, monkeypatch):
    """The margin printed at the start uses these counts of transfers and bytes."""
    import pi_packet_host as packet
    spi = chip.spi
    spi.mem[0x1C], spi.mem[0x71], spi.mem[0x22], spi.mem[0x2C] = 0x35, 0x88, 4, 1
    spi.mem[0x40:0x70] = z_window(np.outer([1, 1j, .5, -.5], [1, -1j, .5, -.5]) * 1000)
    packet.commit(chip, bytes([1, 0, 0, 0]), time.monotonic_ns(), 256)
    sent = spi.calls[:spi.calls.index([0x1E, 1]) + 1]
    polls = 4                                              # the last poll in training and the first after it, twice each
    assert packet.COMMIT_COST == (len(sent) + polls, sum(map(len, sent)) + 2 * polls)
    spi.calls.clear()
    service(monkeypatch, chip, [1024, 1024])
    clear = [i for i, c in enumerate(spi.calls) if c[0] == 3]
    block = spi.calls[clear[0] + 1:clear[1]]
    assert any(c[0] == 0x30 for c in block)
    assert host.BLOCK_COST == (len(block) + 1, sum(map(len, block)) + 2)     # plus the poll that found it


def test_spi_speed_measured(chip, monkeypatch):
    """Each transfer costs Linux time on top of the wire. 60 us rules out blind mode at SF7/250 kHz and 2 MHz."""
    clock = [0]
    monkeypatch.setattr(host.time, "monotonic_ns", lambda: clock[0])
    chip.spi.mem[0], real, cost = 0xA7, chip.spi.xfer2, [60_000]

    def xfer2(tx):
        clock[0] += len(tx) * 4000 + cost[0]
        return real(tx)
    chip.spi.xfer2 = xfer2
    overhead, worst = host.spi_overhead(chip, 2e6)
    assert abs(overhead - 60e-6) < 1e-6 and abs(worst - 60e-6) < 1e-6
    assert host.service_time(host.BLOCK_COST, 2e6, overhead) > 512e-6
    assert host.service_time(host.BLOCK_COST, 2e6, overhead) < 1024e-6
    chip.spi.mem[0] = 0xA6
    with pytest.raises(IOError, match="0x00"):
        host.spi_overhead(chip, 2e6)


@pytest.mark.parametrize("bw,ok", [(250, False), (125, True)])
def test_blind_host_refuses_a_gap_it_cannot_meet(monkeypatch, tmp_path, bw, ok):
    import a40_bringup
    monkeypatch.chdir(tmp_path)
    c = host.Chip.__new__(host.Chip)
    c.spi = Spi()
    c.spi.mem[0] = 0xA7
    c.spi.close = lambda: None
    started = []
    monkeypatch.setattr(host, "Chip", lambda *a: c)
    monkeypatch.setattr(a40_bringup, "startup_checks", lambda *a: None)
    monkeypatch.setattr(host, "spi_overhead", lambda *a: (60e-6, 90e-6))
    monkeypatch.setattr(c, "blind", lambda *a: started.append(1) or (_ for _ in ()).throw(KeyboardInterrupt), raising=False)
    monkeypatch.setattr(sys, "argv", ["host", "--target", "a40", "--sf", "7", "--bw", str(bw), "--poll", "spi"])
    with pytest.raises(KeyboardInterrupt if ok else SystemExit) as stop:
        host.main()
    assert bool(started) == ok
    assert ok or "gap" in str(stop.value)


def test_library_built_per_machine(monkeypatch, tmp_path):
    """A macOS eig4.so copied to the Pi was newer than the source, so it was not rebuilt and did not load."""
    import platform
    import pi_packet_host as packet
    src = tmp_path / "eig4.c"
    src.write_text("int a;")
    here = packet.library(src)
    monkeypatch.setattr(platform, "machine", lambda: "other")
    assert packet.library(src) != here and here.suffix == ".so"


def test_library_follows_the_source_not_its_date(tmp_path):
    """rsync -a and scp -p keep the date, so a newer source can look older than the library built from the last one."""
    import os
    import pi_packet_host as packet
    text = "#include <stdint.h>\nint eig4_weights(const uint8_t *z, uint8_t *w) { w[0] = %d; return 1; }\n"
    src = tmp_path / "eig4.c"
    src.write_text(text % 1)
    assert packet.build_eigen(src)(bytes(48))[0] == 1
    src.write_text(text % 2)
    os.utime(src, (1, 1))
    assert packet.build_eigen(src)(bytes(48))[0] == 2


@pytest.mark.parametrize("scale,quiet", [(1100, []), (900, [0, 1, 2, 3]), (0, [])])
def test_bringup_reports_the_input_level(chip, monkeypatch, scale, quiet):
    """Below 32 codes rms (|x|^2 = 1024) the detector threshold is wrong, below 19 it never locks."""
    import a40_bringup as bringup
    monkeypatch.setattr(host.time, "sleep", lambda _: None)
    z = bytes(36) + (scale * 2048 >> 8).to_bytes(3, "big") * 4
    monkeypatch.setattr(bringup, "noise_window", lambda c, *a: (2048, z))
    chip.spi.mem[0x09], chip.spi.mem[0x27] = 7, 8
    row = bringup.check_noise(chip)
    assert row["too_quiet"] == quiet and row["silent_antennas"] == ([] if scale else [0, 1, 2, 3])
    assert all(abs(r - scale ** .5) < .2 for r in row["rms_codes"])


@pytest.mark.parametrize("locks", [0, 3])
def test_bringup_listens_for_false_locks(chip, monkeypatch, locks):
    """A steady carrier near the centre frequency looks like a preamble to the detector."""
    import a40_bringup as bringup
    clock, left, real = [0.0], [locks], chip.spi.xfer2
    monkeypatch.setattr(host.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))
    monkeypatch.setattr(host.time, "monotonic", lambda: clock[0])

    def xfer2(tx):
        if tx == [3, 0xFF]:
            chip.spi.mem[2] = 0x1F if left[0] else 0
            left[0] -= left[0] > 0
        return real(tx)
    chip.spi.xfer2 = xfer2
    chip.spi.mem[0x0C], chip.spi.mem[0x0B], chip.spi.mem[0x0E] = 1, 80, 2
    if locks:
        with pytest.raises(bringup.CheckFailed, match="lock"):
            bringup.listen(chip, 1, 0)
    else:
        assert bringup.listen(chip, 1, 0) == dict(antenna=0, locks=0)
    assert chip.spi.mem[0x1A] & 1 and chip.spi.mem[0x0B] == 80


class Radio:
    """SX1257: bit 7 of the first byte is write. Lock appears only when receiving with a frequency written."""

    def __init__(self, dead=False):
        self.mem, self.log, self.dead = bytearray(128), [], dead
        self.mem[0x0C:0x11] = bytes([0x3F, 0xFD, 6, 0, 2])

    def xfer2(self, tx):
        addr = tx[0] & 127
        if self.dead:
            return [0xFF] * len(tx)
        if tx[0] & 128:
            self.log.append((addr, tx[1]))
            self.mem[addr] = tx[1]
        self.mem[0x11] = 2 if self.mem[0] & 3 == 3 else 0
        return [0, self.mem[addr]]


def test_radio_set_up(monkeypatch):
    """Datasheet rev 1.2, tables 5-1 to 5-7."""
    import sx1257_setup as radio
    monkeypatch.setattr(radio.time, "sleep", lambda _: None)
    r = Radio()
    assert radio.setup(r, 868.1e6, clock=True) == dict(mhz=868.1, gain="0x3F", clk_out=True, pll_lock=True)
    regs = dict(r.log)
    assert r.log[0] == (0, 1) and r.log[-1] == (0, 3)
    assert abs((regs[1] << 16 | regs[2] << 8 | regs[3]) * 32e6 / 2 ** 19 - 868.1e6) < 62
    assert [a for a, _ in r.log if a in (1, 2, 3)] == [1, 2, 3]        # the LSB write loads all three
    assert regs[0x0D] >> 2 & 7 == 0b110 and not {4, 5, 6} & set(regs)
    r = Radio()
    radio.setup(r, 915e6, lna=3, baseband=7, zin=50, clock=False)
    assert r.mem[0x0C] == 3 << 5 | 7 << 1 and r.mem[0x10] == 0
    with pytest.raises(IOError, match="read"):
        radio.setup(Radio(dead=True), 868e6)
    r = Radio()
    real = r.xfer2
    r.xfer2 = lambda tx: [0, 0] if tx[0] == 0x11 else real(tx)
    with pytest.raises(IOError, match="PLL"):
        radio.setup(r, 868e6)


# ----- 26 December 2026 review: faults that no test noticed ----------------------------------------------------------


@pytest.mark.parametrize("sf,bw,antenna,timeout", [(7, 250, 0, None), (9, 125, 3, None), (12, 250, 1, 40)])
def test_packet_host_profile(chip, sf, bw, antenna, timeout):
    """Every register of the packet profile, from planning/Firmware Spec.md, before the receiver is switched on."""
    import pi_packet_host as packet
    chip.spi.mem[0x0C] = 1
    packet.configure(chip, sf, bw, antenna, timeout)
    mem = chip.spi.mem
    spec = {125: (255, 255, 180, 100, 110, 100), 250: (255, 255, 255, 255, 250, 255)}
    assert (mem[0x08], mem[0x09], mem[0x0A], mem[0x0B]) == (0xF0, sf, bw == 125, timeout or spec[bw][sf - 7])
    assert (mem[0x0C], mem[0x0D], mem[0x0E], mem[0x0F], mem[0x1B]) == (1, 0, 2, 0x10, antenna)
    assert (mem[0x27], mem[0x77] | mem[0x78] << 8, mem[0x7B]) == (8, 1500, 1)
    calls = chip.spi.calls
    on = calls.index([0x1A, 0])
    assert [0x70, 3] in calls[:on] and [0x1E, 0x20] in calls[:on]
    assert not [c for c in calls[on:] if c[0] < 128 and c[0] != 0x1A]


def test_packet_host_refuses_a_bad_state(chip, monkeypatch):
    import pi_packet_host as packet
    chip.spi.mem[0x7A] = 5
    with pytest.raises(IOError, match="trim"):
        packet.configure(chip, 7, 250)
    chip.spi.mem[0x7A] = 0
    chip.spi.mem[0x70] = 1                                  # enabled, but INIT_DONE missing
    with pytest.raises(IOError, match="initialise"):
        packet.configure(chip, 7, 250)
    chip.spi.mem[0x71], chip.spi.mem[0x1C] = 8, 0x40        # W_VALID left over: errata #73
    recovered = []
    monkeypatch.setattr(packet, "recover_idle_w_valid", recovered.append)
    packet.configure(chip, 7, 250)
    assert recovered == [chip]


def test_commit_deadline_is_the_earlier_limit():
    """Weights expire 5 symbols after training; replay starts 1500 samples after it (3 ms)."""
    import pi_packet_host as packet
    assert packet.commit_deadline(0, 256) == 5 * 256 * 2000 - packet.GUARD_NS
    assert packet.commit_deadline(0, 512) == 3_000_000 - packet.GUARD_NS


@pytest.mark.parametrize("psram,flags,names", [
    (0x40, 0, ["OVERFLOW"]), (0x20, 0, ["REPLAY_MISSED"]), (0x04, 0, ["SAMPLE_SKIP"]),
    (0, 0x10, ["W_COMMIT_LATE"]), (0, 0x20, ["W_WR_REJECTED"])])
def test_sticky_errors_named_and_cleared(chip, psram, flags, names):
    import pi_packet_host as packet
    chip.spi.mem[0x71], chip.spi.mem[0x1E] = 8 | psram, flags
    assert packet.clear_sticky(chip) == names
    assert ([0x70, 3] in chip.spi.calls) == (flags != 0x20) and ([0x1E, 0x20] in chip.spi.calls) == (flags == 0x20)


@pytest.mark.parametrize("engine", ["python", "c"])
@pytest.mark.parametrize("fault,skipped,pulses", [
    ("slow Z read", "late before write", 0), ("slow status read", "late before commit", 0),
    ("overflow", "rejected or stale before commit", 0), ("status changes", "rejected or stale before commit", 0),
    ("flag after the pulse", "commit not confirmed", 1), (None, None, 1)])
def test_commit_checks(chip, monkeypatch, tmp_path, engine, fault, skipped, pulses):
    """Every check of the commit path, one at a time, in the Python reference and in commit4.c, the default on the Pi."""
    import pi_packet_host as packet
    spi, transfer, seen = chip.spi, chip.spi.xfer2, {}
    spi.mem[0x1C], spi.mem[0x71], spi.mem[0x22], spi.mem[0x2C] = 0x35, 0x88, 4, 1
    spi.mem[0x40:0x70] = z_window(np.outer([1, 1j, .5, -.5], [1, -1j, .5, -.5]) * 1000)
    if fault == "overflow":
        spi.mem[0x71] |= 0x40

    def emulate(tx):
        seen[tx[0]] = seen.get(tx[0], 0) + 1
        if (fault, tx[0], seen[tx[0]]) in (("slow Z read", 0xC0, 1), ("slow status read", 0x9C, 2)):
            time.sleep(0.4)
        if fault == "status changes" and tx[0] == 0x9C:     # the second of the two reads differs in a byte nobody decodes
            spi.mem[0x1D] = seen[0x9C]
        rx = transfer(tx)
        if tx == [0x1E, 1]:
            spi.mem[0x1C], spi.mem[0x1E] = 0x77, 6 | (0x20 if fault == "flag after the pulse" else 0)
        return rx

    spi.xfer2 = emulate
    monkeypatch.setattr(packet, "GUARD_NS", 2_560_000 - 300_000_000)      # the deadline is 0.3 s away
    run = packet.commit if engine == "python" else packet.build_commit(lib=tmp_path / "c.so", transfer=emulate)
    row = run(chip, bytes([1, 0, 0, 0]), time.monotonic_ns(), 256)
    assert row.get("skipped") == skipped and row["committed"] == (fault is None)
    assert spi.calls.count([0x1E, 1]) == pulses


def test_c_commit_passes_the_spi_clock(tmp_path):
    """The kernel call itself, which the transfer hook of the other tests replaces."""
    import ctypes
    import subprocess
    import pi_packet_host as packet
    here = Path(packet.__file__).parent
    (tmp_path / "shim.c").write_text("""#include <linux/spi/spidev.h>
#include <stdarg.h>
unsigned speed, bits, count;
int fake_ioctl(int fd, unsigned long request, ...) {
    va_list a; va_start(a, request);
    struct spi_ioc_transfer *t = va_arg(a, struct spi_ioc_transfer *);
    va_end(a); speed = t->speed_hz; bits = t->bits_per_word; count++; return t->len; }
""")
    lib = tmp_path / "speed.so"
    subprocess.run(["gcc", "-Dioctl=fake_ioctl", "-shared", "-fPIC", "-o", lib, tmp_path / "shim.c", here / "commit4.c",
                    here / "eig4.c", "-lm"], check=True)
    c, out = ctypes.CDLL(str(lib)), packet.CommitResult()
    c.commit4.argtypes = [ctypes.c_int, ctypes.c_uint32, ctypes.c_char_p, ctypes.c_uint64, ctypes.c_uint32,
                          ctypes.POINTER(packet.CommitResult), packet.XFER]
    c.commit4(3, 1_500_000, bytes(4), time.monotonic_ns() + 10**9, 2048, ctypes.byref(out), packet.XFER())
    assert [ctypes.c_uint.in_dll(c, n).value for n in ("speed", "bits")] == [1_500_000, 8]
    assert ctypes.c_uint.in_dll(c, "count").value


class Spidev:
    """Stands in for the spidev module: every device opened, and what was sent to it."""
    def __init__(self, monkeypatch):
        self.opened = []
        monkeypatch.setitem(sys.modules, "spidev", SimpleNamespace(SpiDev=self.device))

    def device(self):
        d = Spi()
        d.mode = d.max_speed_hz = None
        d.open = lambda *where: self.opened.append((where, d))
        d.close = lambda: None
        return d


def test_spi_mode_and_speed(monkeypatch):
    devices = Spidev(monkeypatch)
    host.Chip(1.5e6, 1, 0)
    (where, d), = devices.opened
    assert (where, d.mode, d.max_speed_hz) == ((1, 0), 0, 1_500_000)


@pytest.mark.parametrize("extra,gain,clock", [([], 0x3F, 2), (["--no-clock"], 0x3F, 0),
                                              (["--lna", "3", "--baseband", "5", "--zin", "50"], 0x6A, 2)])
def test_radio_command_line(monkeypatch, capsys, extra, gain, clock):
    """What reaches the SX1257 for a command line. Gain register: LNA in bits 7:5, baseband in 4:1, 200 ohm in bit 0."""
    import sx1257_setup as radio
    devices = Spidev(monkeypatch)
    monkeypatch.setattr(radio.time, "sleep", lambda s: None)
    monkeypatch.setattr(sys, "argv", ["sx", "--bus", "0", "--cs", "1", "--mhz", "868", *extra])
    make = devices.device

    def locked():
        d = make()
        transfer = d.xfer2
        d.mem[0x11] = 2

        def xfer2(tx):                                      # the SX1257's write bit is the opposite of Trouper's
            return transfer([tx[0] ^ 0x80, *tx[1:]])
        d.xfer2 = xfer2
        return d
    monkeypatch.setitem(sys.modules, "spidev", SimpleNamespace(SpiDev=locked))
    radio.main()
    (where, d), = devices.opened
    assert (where, d.mode, d.max_speed_hz) == ((0, 1), 0, 1_000_000)
    assert (d.mem[0x0C], d.mem[0x10], bytes(d.mem[1:4]), d.mem[0]) == (gain, clock, b"\xd9\x00\x00", 3)


class Memory(Spi):
    """Trouper's debug port with a PSRAM behind it. delay: the PSRAM_RD_TRIM this board needs; anything else shifts the
    data by 4 bits a step. broken: addresses that lose what is written, each `broken[addr]` times."""
    def __init__(self, delay=0, broken=None):
        super().__init__()
        self.delay, self.broken = delay, dict(broken or {})
        self.data, self.fifo, self.line, self.tested = {}, [], b"", []
        self.mem[0:2] = b"\xa7\x01"

    def xfer2(self, tx):
        addr = tx[0] & 127
        if tx[0] & 128:
            if addr == 0x76:
                byte, self.line = self.line[:1], self.line[1:]
                return [0, *byte]
            return super().xfer2(tx)
        if addr == 0x79:
            self.fifo.append(tx[1])
        elif addr == 0x75:
            at = int.from_bytes(self.mem[0x72:0x75], "little")
            if tx[1] & 4:
                self.tested.append(at)
                bad = self.broken.get(at, 0)
                self.broken[at] = bad - 1
                self.data[at] = bytes(self.fifo) if bad <= 0 else bytes(8)
                self.fifo = []
            else:
                raw = int.from_bytes(self.data.get(at, bytes(8)), "big")
                off = 4 * (self.delay - self.mem[0x7A])
                self.line = (raw >> off if off >= 0 else raw << -off & (1 << 64) - 1).to_bytes(8, "big")
        else:
            return super().xfer2(tx)
        return [0, 0]


def with_memory(chip, **kw):
    chip.spi = Memory(**kw)
    chip.spi.mem[0x70:0x72] = b"\x01\x08"
    return chip


@pytest.mark.parametrize("delay", range(6))
def test_bringup_finds_the_read_trim(chip, delay):
    """A board with a long way to the PSRAM. 5 cannot be used on A40 (#77), so such a board must fail."""
    import a40_bringup as bringup
    with_memory(chip, delay=delay)
    if delay == 5:
        with pytest.raises(bringup.CheckFailed, match="No PSRAM_RD_TRIM"):
            bringup.stage_psram(chip)
        assert chip.spi.mem[0x7A] == 0
        return
    assert bringup.stage_psram(chip) == dict(trim=delay, retried=[]) and chip.spi.mem[0x7A] == delay
    chip.spi.mem[0x7A] = 0                                  # after a reset: --trim before the first memory check
    if delay:
        with pytest.raises(bringup.CheckFailed, match="a40_bringup.py"):
            bringup.startup_checks(chip)
    bringup.startup_checks(chip, delay)
    assert chip.spi.mem[0x7A] == delay


@pytest.mark.parametrize("module", ["pi_blind_host", "pi_packet_host"])
def test_trim_option_reaches_the_first_memory_check(monkeypatch, tmp_path, module):
    import importlib
    import a40_bringup as bringup
    program, given = importlib.import_module(module), []
    monkeypatch.chdir(tmp_path)

    class Stop(Exception):
        pass

    def checks(chip, trim=None):
        given.append(trim)
        raise Stop
    c = host.Chip.__new__(host.Chip)
    c.spi = Memory()
    c.spi.close = lambda: None
    monkeypatch.setattr(program, "Chip", lambda *a: c)
    monkeypatch.setattr(bringup, "startup_checks", checks)
    monkeypatch.setattr(program, "startup_checks", checks, raising=False)
    for name in ("build_eigen", "build_commit"):
        monkeypatch.setattr(program, name, lambda: None, raising=False)
    monkeypatch.setattr(sys, "argv", [module, "--sf", "9", "--trim", "2"])
    with pytest.raises(Stop):
        program.main()
    assert given == [2]


@pytest.mark.parametrize("line", [0, 1])
def test_memory_check_uses_both_lines_and_one_retry(chip, line):
    import a40_bringup as bringup
    addr = bringup.LINES[line][0]
    bringup.check_psram(with_memory(chip, broken={addr: 1}))      # the free-running capture may pass once
    assert addr + 0x1000 in chip.spi.data
    with pytest.raises(bringup.CheckFailed):
        bringup.check_psram(with_memory(chip, broken={addr: 9, addr + 0x1000: 9}))


def test_unreliable_memory_fails(chip):
    """One bad line of 64 may be the capture and is reported. Two are not."""
    import a40_bringup as bringup
    check = bringup.check_more_lines
    assert check(with_memory(chip)) == []
    lines = list(chip.spi.tested)
    assert len(set(lines)) == 64 and max(lines) - min(lines) > 1 << 22 and not any(a & 7 for a in lines)
    assert check(with_memory(chip, broken={lines[5]: 1})) == [hex(lines[5])]
    for broken in ({lines[5]: 1, lines[40]: 1}, {lines[63]: 1, lines[63] ^ 0x400000: 1}):
        with pytest.raises(bringup.CheckFailed, match="unreliable"):
            check(with_memory(chip, broken=broken))


@pytest.mark.parametrize("ident,text", [(b"\x00\x00", "RESETB"), (b"\xff\xff", "bus"), (b"\xa7\x02", "a702")])
def test_wrong_identity(chip, ident, text):
    import a40_bringup as bringup
    chip.spi.mem[0:2] = ident
    with pytest.raises(bringup.CheckFailed, match=text):
        bringup.stage_id(chip)


def test_dead_clock_and_used_chip(chip):
    import a40_bringup as bringup
    transfer = chip.spi.xfer2
    bringup.check_clock(chip)
    chip.spi.xfer2 = lambda tx: transfer(tx) if tx[0] & 128 else [0] * len(tx)     # writes need the clock
    chip.spi.mem[0x77:0x79] = b"\xdc\x05"
    with pytest.raises(bringup.CheckFailed, match="IQ_CLK"):
        bringup.check_clock(chip)
    documented = {0x08: 0xF0, 0x09: 7, 0x0B: 0x50, 0x0C: 1, 0x0E: 2, 0x0F: 0x10, 0x1A: 1, 0x27: 8, 0x77: 0xDC, 0x78: 5, 0x7B: 1}
    for addr, value in documented.items():
        chip.spi.mem[addr] = value
    bringup.check_reset_values(chip)
    chip.spi.mem[0x70] = 1                                  # the second run of the same command
    with pytest.raises(bringup.CheckFailed, match="--no-reset"):
        bringup.check_reset_values(chip)


def test_noise_stage_silences_the_detector(chip, monkeypatch):
    import a40_bringup as bringup
    seen = []

    def window(chip, *a):
        seen.append((bytes(chip.spi.mem[0x0C:0x0E]), chip.spi.mem[0x1A]))
        return 8 << 8, bytes(36) + b"\x00\x40\x00" * 4
    chip.spi.mem[0x09], chip.spi.mem[0x27], chip.spi.mem[0x0C] = 7, 8, 1
    monkeypatch.setattr(bringup, "noise_window", window)
    bringup.check_noise(chip)
    assert seen == [(b"\x0f\xff", 0)] and chip.spi.mem[0x0C:0x0E] == b"\x01\x00" and chip.spi.mem[0x1A] == 1


def test_bringup_command_line(monkeypatch, capsys):
    """Bus 1 at 1 MHz unless told otherwise, and --listen on every antenna the detector may use."""
    import a40_bringup as bringup
    opened, heard = [], []
    c = host.Chip.__new__(host.Chip)
    c.spi = Memory()
    c.spi.mem[0x0E] = 2
    c.spi.close = lambda: None
    monkeypatch.setattr(bringup, "Chip", lambda *a: opened.append(a) or c)
    monkeypatch.setattr(bringup, "run", lambda *a: None)
    listen = bringup.listen

    def spy(chip, seconds, antenna):
        monkeypatch.setattr(bringup.time, "sleep", lambda s: heard.append((antenna, chip.spi.mem[0x1B])))
        return listen(chip, 0.01, antenna)
    monkeypatch.setattr(bringup, "listen", spy)
    monkeypatch.setattr(sys, "argv", ["bringup", "--listen", "1"])
    bringup.main()
    assert opened == [(1e6, 1, 0)] and {a for a, _ in heard} == {0, 1, 3} and all(a == b for a, b in heard)


def test_test_source_level(chip):
    import a40_bringup as bringup
    for level, regs in ((40, (3, 40)), (-40, (3, 216)), (0, (0, 0))):
        bringup.remod_dc(chip, level)
        assert (chip.spi.mem[0x10], chip.spi.mem[0x11]) == regs


@pytest.mark.parametrize("sf,bw,lag,units", [(7, 250, 2, 72), (9, 250, 2, 288), (12, 125, 2, 4608), (9, 250, 1, 144)])
def test_blind_replay_delay(monkeypatch, tmp_path, sf, bw, lag, units):
    """Weights from a block are used `lag` block periods later, in units of 64 samples. Above SF7 it needs the high byte."""
    import a40_bringup as bringup
    monkeypatch.chdir(tmp_path)
    c = host.Chip.__new__(host.Chip)
    c.spi = Memory()
    c.spi.mem[0x0C] = 1
    c.spi.close = lambda: None
    seen = []
    monkeypatch.setattr(host, "Chip", lambda *a: c)
    monkeypatch.setattr(bringup, "startup_checks", lambda *a: None)
    monkeypatch.setattr(host, "spi_overhead", lambda *a: (0, 0))
    monkeypatch.setattr(host, "run", lambda chip, *a: seen.append(bytes(chip.spi.mem[0x77:0x79]) + chip.spi.mem[0x09:0x0B]) or 1)
    monkeypatch.setattr(sys, "argv", ["host", "--sf", str(sf), "--bw", str(bw), "--lag", str(lag), "--poll", "spi"])
    host.main()
    assert seen == [bytes([units & 255, units >> 8, sf, bw == 125])]


def test_blind_weights_use_the_last_k_blocks(monkeypatch, chip):
    """Three blocks from three directions with K=2: the weights written follow the last two, summed."""
    zs = [z_window(np.outer(h, np.conj(h)) * 1000) for h in ([1, 1, 0, 0], [0, 0, 1, 1], [1, 0, 0, 1])]
    todo = list(zs)
    transfer = chip.spi.xfer2

    def xfer2(tx):
        if tx[0] == 0xC0:
            chip.spi.mem[0x40:0x70] = todo.pop(0)
        return transfer(tx)
    chip.spi.xfer2 = xfer2
    service(monkeypatch, chip, [1024] * 3, lag=1, k=2, method="shift8")
    wrote = [tx[1:] for tx in chip.spi.calls if tx[0] == 0x30]
    z = [host.z_matrix(raw) for raw in zs]
    assert wrote == [host.eigvec(z[0], "shift8"), host.eigvec(z[0] + z[1], "shift8"), host.eigvec(z[1] + z[2], "shift8")]


@pytest.mark.parametrize("poll,flag,text", [("gpio", 2, "not wired"), ("gpio", 0, "no block"), ("spi", 0, "no block")])
def test_blind_host_says_when_nothing_arrives(monkeypatch, chip, capsys, poll, flag, text):
    monkeypatch.setattr(host.Irq, "__init__", lambda self, *a: None)
    monkeypatch.setattr(host.Irq, "wait", lambda self, timeout: None)
    monkeypatch.setattr(host.signal, "signal", lambda *a: None)
    chip.spi.mem[2] = flag
    with pytest.raises(IOError, match=text):
        host.run(chip, options(poll=poll), 256, 2304, 72, 512, io.StringIO())
    assert "DONE 0 blocks, 3 IRQ timeouts" in capsys.readouterr().out


@pytest.mark.parametrize("used", [0, 5])
def test_blind_host_exit_status(monkeypatch, tmp_path, used):
    import a40_bringup as bringup
    monkeypatch.chdir(tmp_path)
    c = host.Chip.__new__(host.Chip)
    c.spi = Memory()
    c.spi.mem[0x0C] = 1
    c.spi.close = lambda: None
    monkeypatch.setattr(host, "Chip", lambda *a: c)
    monkeypatch.setattr(bringup, "startup_checks", lambda *a: None)
    monkeypatch.setattr(host, "spi_overhead", lambda *a: (0, 0))
    monkeypatch.setattr(host, "run", lambda *a: used)
    monkeypatch.setattr(sys, "argv", ["host", "--sf", "9", "--poll", "spi"])
    if used:
        host.main()
    else:
        with pytest.raises(SystemExit, match="nothing was combined"):
            host.main()


@pytest.mark.parametrize("version", [1, 2])
def test_interrupt_pin(monkeypatch, version):
    """gpiod in both versions: a rising edge on the pin asked for, and its level."""
    asked, level = [], [0]
    value = SimpleNamespace(ACTIVE=1, INACTIVE=0)
    edge = SimpleNamespace(RISING="rising", FALLING="falling")
    line = SimpleNamespace(request=lambda **k: asked.append(k["type"]), get_value=lambda *a: level[0],
                           wait_edge_events=lambda t: False, event_wait=lambda **k: False)
    if version == 2:
        def request(path, consumer, config):
            asked.append({pin: s for pin, s in config.items()})
            return line
        mod = SimpleNamespace(request_lines=request, LineSettings=lambda edge_detection: edge_detection)
        monkeypatch.setitem(sys.modules, "gpiod.line", SimpleNamespace(Value=value, Edge=edge))
    else:
        mod = SimpleNamespace(Chip=lambda name: SimpleNamespace(get_line=lambda pin: asked.append(pin) or line),
                              LINE_REQ_EV_RISING_EDGE="rising")
    monkeypatch.setitem(sys.modules, "gpiod", mod)
    irq = host.Irq(None, "gpio", 25)
    assert asked == ([{25: "rising"}] if version == 2 else [25, "rising"])
    assert not irq.level() and irq.wait(0.01) is None
    level[0] = 1
    assert irq.level() and irq.wait(0.01) is not None


def test_nohup_is_respected(monkeypatch):
    import signal
    old = signal.getsignal(signal.SIGHUP), signal.getsignal(signal.SIGTERM)
    try:
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
        host.stop_on_signals()
        assert signal.getsignal(signal.SIGHUP) == signal.SIG_IGN and callable(signal.getsignal(signal.SIGTERM))
        signal.signal(signal.SIGHUP, signal.SIG_DFL)
        host.stop_on_signals()
        assert callable(signal.getsignal(signal.SIGHUP))
    finally:
        signal.signal(signal.SIGHUP, old[0])
        signal.signal(signal.SIGTERM, old[1])


@pytest.mark.parametrize("sf,bw,value,ok", [(7, 250, 13, 0), (7, 250, 15, 0), (7, 250, 16, 1), (12, 125, 13, 1)])
def test_timeout_that_cannot_replay_is_refused(monkeypatch, sf, bw, value, ok):
    import pi_packet_host as packet

    class Opened(Exception):
        pass

    def opened(*a):
        raise Opened
    monkeypatch.setattr(packet, "Chip", opened)
    monkeypatch.setattr(sys, "argv", ["host", "--sf", str(sf), "--bw", str(bw), "--timeout-syms", str(value), "--method", "row"])
    with pytest.raises(Opened if ok else SystemExit):
        packet.main()


def test_real_time_request(monkeypatch, capsys):
    import os
    import pi_packet_host as packet
    asked = []
    for name, value in (("sched_getaffinity", lambda pid: {0, 3}), ("sched_setaffinity", lambda pid, cpus: asked.append(cpus)),
                        ("sched_setscheduler", lambda pid, policy, param: asked.append((policy, param))),
                        ("SCHED_FIFO", "fifo"), ("sched_param", lambda p: p)):
        monkeypatch.setattr(os, name, value, raising=False)
    host.realtime()
    assert asked == [{3}, ("fifo", 80)]
    monkeypatch.setattr(packet, "realtime", lambda: (_ for _ in ()).throw(KeyError))
    monkeypatch.setattr(sys, "argv", ["host", "--rt"])
    with pytest.raises(KeyError):
        packet.main()


def test_longest_packet_time(chip):
    """8 + 5 symbols of training and waiting on top of the timeout, at 1024 samples a symbol."""
    chip.spi.mem[0x09:0x0C] = bytes([8, 1, 100])
    chip.spi.mem[0x27] = 8
    assert chip.packet_seconds() == pytest.approx((100 + 8 + 5) * 1024 / 500e3)
