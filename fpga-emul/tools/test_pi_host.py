"""Hardware-independent errata tests for the Pi blind host."""
import io
import json
import shutil
import sys
import time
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
@pytest.mark.parametrize("fault", ["late", "new_lock", "idle", "replay", "rejected", "empty", "none"])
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
    clock = iter([0, 0, 2_500_000 if fault == "late" else 0, 2_550_000])
    monkeypatch.setattr(packet.time, "monotonic_ns", lambda: next(clock))
    transfer = spi.xfer2

    def emulate(tx):
        rx = transfer(tx)
        if tx == [0x1E, 1]:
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
    assert spi.calls.count([0x1E, 1]) == int(fault == "none")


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
