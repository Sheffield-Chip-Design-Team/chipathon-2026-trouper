"""Host side of the DDR sample store (DDR_REPLAY bitstreams).

Firmware commands on UDP 5008 (see sw/main.c CMD_DDR_*); every write/config
is acknowledged with a PKT_DDR_ACK on 5006, so uploads run stop-and-wait and
a lost datagram is retried instead of silently leaving a hole in the capture.
The caller's socket must be bound to 5006.

Sample k of a capture at byte offset B is the little-endian halfword at
B + 2k, {I[15:8], Q[7:0]}.
"""
import socket, struct, time
import numpy as np

MAGIC = b"CTLR"
CMD_DDR_WRITE, CMD_DDR_CONFIG, CMD_DDR_READ, CMD_DDR_STATUS = 19, 20, 21, 22
PKT_DDR_ACK, PKT_DDR_DATA = 4, 5
DDR_MAX_WR = 700                      # samples per CMD_DDR_WRITE
DDR_SIZE = 256 << 20
ERRS = {1: "bad args", 2: "DDR not calibrated"}


def _send(sock, host, cmd, body=b""):
    sock.sendto(MAGIC + bytes([cmd]) + body, (host, 5008))


def _wait(sock, want_type, match, timeout):
    end = time.monotonic() + timeout
    sock.settimeout(timeout)
    while True:
        left = end - time.monotonic()
        if left <= 0:
            return None
        sock.settimeout(left)
        try:
            data, _ = sock.recvfrom(2048)
        except socket.timeout:
            return None
        if len(data) >= 6 and data[:4] == b"LMIM" and data[4] == want_type and match(data):
            return data


def _cmd_ack(sock, host, cmd, body, off, timeout=0.2, retries=8):
    for _ in range(retries):
        _send(sock, host, cmd, body)
        d = _wait(sock, PKT_DDR_ACK,
                  lambda d: d[5] == cmd and struct.unpack_from(">I", d, 6)[0] == off, timeout)
        if d is None:
            continue
        status, err = struct.unpack_from(">IH", d, 10)
        if err:
            raise RuntimeError(f"DDR cmd {cmd} @0x{off:x}: {ERRS.get(err, err)} (status 0x{status:08x})")
        return status
    raise TimeoutError(f"DDR cmd {cmd} @0x{off:x}: no ack after {retries} tries")


def status(sock, host):
    """(DDR_STATUS word, samples fetched since ARM)."""
    for _ in range(8):
        _send(sock, host, CMD_DDR_STATUS)
        d = _wait(sock, PKT_DDR_ACK, lambda d: d[5] == CMD_DDR_STATUS, 0.2)
        if d:
            fetched, st = struct.unpack_from(">II", d, 6)
            return st, fetched
    raise TimeoutError("no DDR status ack")


def upload(sock, host, iq, off=0, progress=True):
    """Write an Nx2 int8 {I,Q} array at byte offset off (4-aligned)."""
    if off & 3:
        raise ValueError("offset must be 4-byte aligned")
    raw = np.ascontiguousarray(iq, dtype=np.int8).view(np.uint8).reshape(-1)
    n = len(iq)
    if off + 2 * n > DDR_SIZE:
        raise ValueError("capture does not fit in DDR")
    t0 = time.monotonic()
    for k in range(0, n, DDR_MAX_WR):
        m = min(DDR_MAX_WR, n - k)
        o = off + 2 * k
        _cmd_ack(sock, host, CMD_DDR_WRITE, struct.pack(">IH", o, m) + raw[2*k:2*(k+m)].tobytes(), o)
        if progress and k and k % (DDR_MAX_WR * 200) == 0:
            print(f"  ddr upload {k}/{n} samples", flush=True)
    dt = time.monotonic() - t0
    if progress:
        print(f"ddr upload: {n} samples ({2*n/1e6:.2f} MB) in {dt:.2f} s, {2*n/dt/1e6:.2f} MB/s")


def read(sock, host, off, nbytes):
    for _ in range(8):
        _send(sock, host, CMD_DDR_READ, struct.pack(">IH", off, nbytes))
        d = _wait(sock, PKT_DDR_DATA, lambda d: struct.unpack_from(">I", d, 6)[0] == off, 0.2)
        if d:
            n = struct.unpack_from(">H", d, 10)[0]
            return d[12:12+n]
    raise TimeoutError(f"no DDR read reply @0x{off:x}")


def verify(sock, host, iq, off=0, windows=16, seed=0):
    """Read back `windows` random 1 KB windows (plus first/last) and compare."""
    raw = np.ascontiguousarray(iq, dtype=np.int8).view(np.uint8).reshape(-1)
    # DDR holds LE halfwords {I<<8|Q}: byte order Q, I per sample.
    want = raw.reshape(-1, 2)[:, ::-1].reshape(-1).tobytes()
    rng = np.random.default_rng(seed)
    starts = {0, max(0, (len(want) - 1024) & ~3)}
    starts |= {int(x) & ~3 for x in rng.integers(0, max(1, len(want) - 1024), windows)}
    for s in sorted(starts):
        n = min(1024, len(want) - s)
        got = read(sock, host, off + s, n)
        if got != want[s:s+n]:
            bad = next(i for i in range(n) if got[i] != want[s+i])
            raise RuntimeError(f"DDR verify mismatch at byte {s+bad}")
    return len(starts)


def config(sock, host, length, off=0, ring=0, src=True, stream=False, quad=False):
    """Point the injector at a DDR capture (DDR_SRC) or back at BRAM.

    quad: four independent streams; length is in sample times and the DDR
    holds 4*length interleaved {I,Q} halfwords (antenna 0..3 per time)."""
    fl = (1 if src else 0) | (4 if stream else 0) | (8 if quad else 0)
    return _cmd_ack(sock, host, CMD_DDR_CONFIG, struct.pack(">IIIB", off, length, ring, fl), off)
