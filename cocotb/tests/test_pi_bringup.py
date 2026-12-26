"""a40_bringup.py and pi_packet_host.py, unmodified, driving the taped-out RTL over SPI at 2 MHz.

Each fault must stop the script at the stage that names it. Linux scheduling and spidev overhead are not modelled.
"""
import io
import json
import math
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import cocotb
import numpy as np
from cocotb.clock import Clock
from cocotb.task import bridge, resume
from cocotb.triggers import FallingEdge, RisingEdge, Timer
from cocotb.utils import get_sim_time

import test_trouper_top as bus
from channel import CHANNEL, sdm_channel

sys.path.insert(0, os.environ.get("HOST_TOOLS", str(Path(__file__).resolve().parents[2] / "fpga-emul" / "tools")))
import a40_bringup as bringup
import pi_blind_host as host
import pi_packet_host as packet

bringup.SPI_READS = 50                                      # 1000 on the Pi


def check_weights(raw, label):
    """The combiner forms sum(w*x), so its output is coherent only for w = conj(h) (up to a common factor)."""
    w = np.frombuffer(bytes(raw), dtype=">i2").reshape(4, 2) @ [1, 1j]
    h = np.array(CHANNEL)
    coherence = abs(w @ h) / (np.linalg.norm(w) * np.linalg.norm(h))
    gain_db = 20 * math.log10(coherence * np.linalg.norm(h) / abs(h[0]))
    cocotb.log.info(f"WEIGHTS {label}: coherence {coherence:.4f}, SNR gain over antenna 0 {gain_db:.2f} dB")
    assert coherence > 0.99, f"{label}: weights {bytes(raw).hex()} do not match the channel, coherence {coherence:.3f}"
    return abs(w @ h) / 65536                               # expected combiner amplitude at post gain 0


async def output_level(dut, samples=64):
    """RMS of the combiner output."""
    u, power = dut.u_dut, 0
    for _ in range(samples):
        await RisingEdge(u.comb_y_valid)
        await Timer(1, unit="ns")
        power += u.comb_y_i.value.to_signed() ** 2 + u.comb_y_q.value.to_signed() ** 2
    return math.sqrt(power / samples)


class Pi:
    """The Pi side: spidev and time.* mapped onto the simulation."""

    def __init__(self, dut):
        self.dut, self.calls = dut, []

        @resume
        async def xfer2(data):
            data = list(data)
            self.calls.append(data)
            dut.HOST_CS.value = 0
            await Timer(250, unit="ns")
            result = [await bus._spi_byte(dut, b) for b in data]
            await Timer(250, unit="ns")
            dut.HOST_CS.value = 1
            await Timer(500, unit="ns")
            return result

        @resume
        async def sleep(seconds):
            await Timer(max(1, round(seconds * 1e9)), unit="ns")

        @resume
        async def now():
            return int(get_sim_time(unit="ns"))

        self.time = SimpleNamespace(sleep=sleep, monotonic=lambda: now() / 1e9, monotonic_ns=now)
        self.chip = host.Chip.__new__(host.Chip)
        self.chip.spi = SimpleNamespace(xfer2=xfer2, max_speed_hz=2e6)

    async def run(self, fn, *args):
        with (patch.object(bus, "SCK_HALF", 250), patch.object(host, "time", self.time),
              patch.object(packet, "time", self.time), patch.object(bringup, "time", self.time)):
            return await bridge(fn)(self.chip, *args)


async def start(dut, clock=True, stimulus=False, **channel):
    dut.IQ_CLK.value = 0
    dut.HOST_CS.value = 1
    dut.SPI_SCK.value = dut.SPI_MOSI.value = 0
    dut.IQ_DATA_I.value = dut.IQ_DATA_Q.value = 0
    dut.RESETB.value = 1
    await Timer(50, unit="ns")
    dut.RESETB.value = 0
    dut.u_psram.ready.value = 1
    if clock:
        cocotb.start_soon(Clock(dut.IQ_CLK, bus.CLK_NS, unit="ns").start())
    await Timer(150, unit="ns")
    dut.RESETB.value = 1
    await Timer(500, unit="ns")
    if stimulus:
        cocotb.start_soon(sdm_channel(dut, **channel))
    return Pi(dut)


async def stages(dut, pi):
    lines = []
    failed = await pi.run(lambda chip: bringup.run(chip, out=lines.append))
    for line in lines:
        dut._log.info(f"BRINGUP {line}")
    return failed, [json.loads(line) for line in lines]


@cocotb.test()
async def good_chip(dut):
    pi = await start(dut)
    failed, rows = await stages(dut, pi)
    assert failed is None and [r["stage"] for r in rows] == list(bringup.STAGES)
    assert rows[-2]["n_acc"] == 2048 and rows[-1]["n_acc"] in (2047, 2048)
    # the chip is left idle, held and at its documented settings
    await pi.run(lambda chip: chip.wait_idle())
    config = {a: v for a, v in bringup.RESET_VALUES.items() if a not in (0x1C, 0x70)}   # status, PSRAM_EN
    left = await pi.run(lambda chip: {a: chip.rd(a)[0] for a in config})
    changed = {hex(a): hex(v) for a, v in left.items() if v != config[a]}
    assert not changed, changed

    # built-in source: mean of the 1-bit outputs
    await pi.run(lambda chip: bringup.remod_dc(chip, 32))
    await Timer(200, unit="us")
    ones = 0
    for _ in range(32768):
        await RisingEdge(dut.IQ_CLK)
        ones += int(dut.REMOD_A_I.value)
    mean = 2 * ones / 32768 - 1
    dut._log.info(f"BRINGUP remod mean {mean:.4f}, expected {32 / 127:.4f}")
    assert abs(mean - 32 / 127) < 0.01
    await pi.run(lambda chip: bringup.remod_dc(chip, 0))


@cocotb.test()
async def dead_clock(dut):
    """CHIP_ID and the reset values read back with IQ_CLK stopped. The clock stage must catch it."""
    failed, rows = await stages(dut, await start(dut, clock=False))
    assert failed == "clock", rows
    assert "IQ_CLK" in rows[-1]["error"]


def host_refuses(chip):
    try:
        packet.startup_checks(chip)
    except IOError as error:
        return str(error)
    return "startup_checks passed"


@cocotb.test()
async def dead_psram(dut):
    """The bring-up script and the hosts' own start-up checks both catch an absent PSRAM."""
    pi = await start(dut)
    dut.u_psram.ready.value = 0

    async def hold_dead():
        while True:
            await RisingEdge(dut.IQ_CLK)
            dut.u_psram.ready.value = 0
    task = cocotb.start_soon(hold_dead())
    failed, rows = await stages(dut, pi)
    refused = await pi.run(host_refuses)
    task.cancel()
    assert "PSRAM returned" in refused, refused
    assert failed == "psram" and "PSRAM returned" in rows[-1]["error"], rows


@cocotb.test()
async def used_chip(dut):
    """A chip that was not reset is reported at the reset stage."""
    pi = await start(dut)
    await pi.run(lambda chip: chip.configure(0x09, 9))
    failed, rows = await stages(dut, pi)
    assert failed == "reset" and "0x09" in rows[-1]["error"], rows


@cocotb.test()
async def noise_window_spoilt_by_lock(dut):
    """The helper discards a window that a packet locked into, even after that packet has ended."""
    pi = await start(dut)

    def spoil(chip):
        bringup.stage_psram(chip)
        chip.configure(0x0B, 12)
        chip.configure(0x18, 1)
        chip.wr(host.REG["RX_HOLD"], 0)
        good = bringup.noise_window(chip)
        rd = chip.rd

        def late(addr, n=1):                       # the lock arrives and the packet ends before the host reads Z
            if addr == host.REG["N_ACC"]:
                bringup.trigger(chip, 0x19, 1)
                bringup.time.sleep(0.02)
            return rd(addr, n)
        chip.rd = late
        try:
            bad = bringup.noise_window(chip)
        finally:
            chip.rd = rd
        return good, bad, chip.confirmed(host.REG["PACKET"]) & 1
    good, bad, active = await pi.run(spoil)
    assert good and good[0] == 2048 and not active
    assert bad is None


def first_rows(chip, count, symbol=256, seconds=0.2):
    rows = []
    for row in packet.receive(chip, symbol, seconds, "eigvec"):
        rows.append(row)
        if len(rows) == count:
            return rows
    return rows


@cocotb.test()
async def packet_host_recovers_from_stale_commit(dut):
    """W_VALID stuck in idle (#73) used to need a cold reset. Then packets are combined as normal."""
    pi = await start(dut, stimulus=True)

    def go(chip):
        packet.startup_checks(chip)
        chip.wr(0x30, *[0x11] * 16)
        bringup.trigger(chip, 0x1E, 1)            # commit with no packet
        assert chip.confirmed(host.REG["PACKET"]) & 0x40, "premise: W_VALID stuck"
        packet.configure(chip, 7, 250)
        return first_rows(chip, 2)
    rows = await pi.run(go)
    dut._log.info(f"PACKET {rows}")
    assert len(rows) == 2 and all(r["committed"] and r["replay"] for r in rows), rows
    assert not any(r.get("cleared") for r in rows), rows
    for r in rows:
        want = check_weights(bytes.fromhex(r["weights"]), "packet host")
    got = await output_level(dut)                            # replay of the second packet is still running
    dut._log.info(f"WEIGHTS combiner output {got:.1f} rms, expected {want:.1f}")
    assert int(dut.u_dut.W_valid.value) and abs(got / want - 1) < 0.1
    assert await pi.run(lambda chip: chip.rd(0x77, 2)) == b"\xdc\x05"


@cocotb.test()
async def packet_host_across_counter_wrap(dut):
    """The free-running 32-bit sample counter wraps after 2.4 hours. The packets around the wrap must combine."""
    pi = await start(dut, stimulus=True)

    @resume
    async def near_wrap():
        # all three copies count the same samples and must move together; wraps inside the first packet
        await RisingEdge(dut.u_dut.dcr_valid)
        await Timer(20 * bus.CLK_NS + 1, unit="ns")
        u = dut.u_dut
        jump = 2**32 - 2500 - int(u.iq_samp_cnt.value)
        for counter in (u.iq_samp_cnt, u.u_sc.sample_count, u.u_tacc.sample_count):
            counter.value = (int(counter.value) + jump) % 2**32

    def go(chip):
        packet.startup_checks(chip)
        near_wrap()
        packet.configure(chip, 7, 250)
        return first_rows(chip, 3)
    rows = await pi.run(go)
    dut._log.info(f"PACKET wrap {rows}")
    locks = [r["lock"] for r in rows]
    assert locks[0] > 2**31 > locks[-1], f"premise: no wrap between the locks {locks}"
    assert all(r["committed"] and r["replay"] and not r.get("cleared") for r in rows), rows
    for r in rows:
        check_weights(bytes.fromhex(r["weights"]), f"lock at {r['lock']}")


@cocotb.test()
@cocotb.parametrize(sf=[7, 8, 9, 10, 11, 12], bw=[125, 250])
async def packet_host_every_setting(dut, sf, bw):
    """One packet at each spreading factor and bandwidth: committed in time, replayed, and with the right weights."""
    pi = await start(dut, stimulus=True)
    symbol = 1 << (sf + (1 if bw == 250 else 2))

    def go(chip):
        packet.startup_checks(chip)
        packet.configure(chip, sf, bw)
        return first_rows(chip, 1, symbol, 60 * symbol / 500e3)
    rows = await pi.run(go)
    dut._log.info(f"PACKET SF{sf}/BW{bw} {rows}")
    assert len(rows) == 1 and rows[0]["committed"] and rows[0]["replay"], rows
    check_weights(bytes.fromhex(rows[0]["weights"]), f"SF{sf}/BW{bw}")


# Largest payload each PKT_TIMEOUT_SYMS value is meant to carry (planning/Firmware Spec.md 0b): the LoRaWAN EU868 maximum
# where the 8-bit register allows it, else the size the spec states. The spec gives no size for SF9 and SF10 at 250 kHz.
LONG_PAYLOAD = {(7, 125): 152, (7, 250): 148, (8, 125): 174, (8, 250): 174, (9, 125): 128, (10, 125): 64,
                (11, 125): 64, (12, 125): 64, (11, 250): 235, (12, 250): 220}
EARLIEST_LOCK = 2   # symbols into the preamble: the detector compares one symbol with the next


def payload_symbols(sf, bw, size):
    """Symbols after the sync word: explicit header, CRC, coding rate 4/5 (Semtech formula)."""
    slow = sf - 7 >= {125: 4, 250: 5}[bw]             # low-data-rate optimisation, loragw_sx1302.h SET_PPM_ON
    return 8 + max(-(-(8 * size - 4 * sf + 44) // (4 * (sf - 2 * slow))) * 5, 0)


async def long_payload(dut, sf, bw):
    """The chip must keep replaying until the end of the longest packet has come out. Measured here: when replay stops
    and how far it trails the input. Assumed: the detector locks no earlier than two symbols into the 8-symbol preamble."""
    pi = await start(dut, stimulus=True)
    symbol = 1 << (sf + (1 if bw == 250 else 2))
    timeout = packet.TIMEOUT_SYMS[bw][sf - 7]

    def go(chip):
        packet.startup_checks(chip)
        packet.configure(chip, sf, bw)
        return first_rows(chip, 1, symbol, 60 * symbol / 500e3)
    rows = await pi.run(go)
    assert rows and rows[0]["replay"], rows
    lock, top, lag = rows[0]["lock"], dut.u_dut, 0
    while int(top.packet_active.value) and int(top.psram_replay_active_w.value):
        lag = max(lag, (int(top.u_psram.wr_ptr.value) - int(top.u_psram.rd_ptr.value)) % (1 << 23) // 8)
        await Timer(symbol * 64 * bus.CLK_NS / 8, unit="ns")
    end = (int(top.iq_samp_cnt.value) - lock) / symbol      # replay stops, in symbols after lock
    out = end - lag / symbol                               # the last input symbol that came out
    room = out - (8 - EARLIEST_LOCK) - 4.25
    fits = max(n for n in range(1, 256) if payload_symbols(sf, bw, n) <= room)
    want = LONG_PAYLOAD.get((sf, bw))
    dut._log.info(f"LONGPAY sf={sf} bw={bw} timeout={timeout} replay_end={end:.2f} lag_samples={lag} "
                  f"lag_symbols={lag / symbol:.2f} last_input_symbol={out:.2f} fits_bytes={fits} wanted_bytes={want}")
    assert end >= timeout - 3.1, "replay stopped early"
    assert lag <= 9 * symbol + 1516 + 16, "replay trails further than the spec's formula assumes"
    assert want is None or fits >= want


@cocotb.test()
async def packet_host_keeps_a_long_payload(dut):
    """SF7/250 kHz, 148 bytes. With the reset timeout of 80 the replay stops after 77 symbols and this fails."""
    await long_payload(dut, 7, 250)


@cocotb.test(skip=not os.environ.get("LONG_PAYLOAD"))
@cocotb.parametrize(sf=[7, 8, 9, 10, 11, 12], bw=[125, 250])
async def packet_host_long_payload_every_setting(dut, sf, bw):
    """The same at every setting. SF12 simulates 4 s of radio time (about an hour): run with LONG_PAYLOAD=1."""
    await long_payload(dut, sf, bw)


@cocotb.test()
async def packet_host_survives_missed_packet(dut):
    """A host stall misses one packet, and a sticky PSRAM error appears with it. The next packet must still commit."""
    pi = await start(dut, stimulus=True)

    @resume
    async def psram_error():
        dut.u_dut.u_psram.replay_missed.value = 1

    def go(chip):
        packet.startup_checks(chip)
        packet.configure(chip, 7, 250)
        real = packet.commit
        stall = [True]

        def slow(*args, **kwargs):
            if stall.pop() if stall else False:
                packet.time.sleep(0.004)          # longer than the commit deadline
                psram_error()
            return real(*args, **kwargs)
        with patch.object(packet, "commit", slow):
            return first_rows(chip, 3)
    rows = await pi.run(go)
    dut._log.info(f"PACKET stall {rows}")
    assert not rows[0]["committed"] and rows[0]["skipped"].startswith("late"), rows
    assert rows[0]["cleared"] == ["REPLAY_MISSED"], rows
    assert all(r["committed"] and r["replay"] for r in rows[1:]), rows


@cocotb.test()
@cocotb.parametrize(sf=[7, 8], bw=[125, 250])
async def packet_host_replay_never_crosses_the_gap(dut, sf, bw):
    """The signal never stops, so each packet locks as early as it can after the last one, like overlapping packets.
    The sample dropped at the packet end (#77) must not be in the next replay. After silence the backdate is back at 1."""
    pi = await start(dut)
    signal = cocotb.start_soon(sdm_channel(dut))
    u, symbol, ends, starts = dut.u_dut, 1 << (sf + (1 if bw == 250 else 2)), [], []

    async def watch():
        while True:
            await RisingEdge(u.u_psram.buf_base_valid)
            await Timer(1, unit="ns")
            starts.append(int(u.u_psram.buf_base.value) // 8)
            await FallingEdge(u.packet_active)
            await Timer(1, unit="ns")
            ends.append(int(u.u_psram.wr_ptr.value) // 8)
    cocotb.start_soon(watch())

    def go(chip):
        packet.startup_checks(chip)
        with patch.object(packet, "TIMEOUT_SYMS", {b: (20,) * 6 for b in (125, 250)}):
            packet.configure(chip, sf, bw)
        rows, receiver = [], packet.receive(chip, symbol, 1000, "eigvec")
        for row in receiver:
            rows.append(row)
            if len(rows) == 4:
                break
        stop()
        until = packet.time.monotonic() + 45 * symbol / 500e3
        real = packet.time.monotonic
        packet.time.monotonic = lambda: 1e9 if (now := real()) > until else now      # ends the same receiver
        rows += list(receiver)
        packet.time.monotonic = real
        return rows, chip.rd(0x7B)[0], chip.rd(0x1A)[0]

    @resume
    async def stop():
        signal.cancel()
    rows, backdate, hold = await pi.run(go)
    gaps = [s - e for e, s in zip(ends, starts[1:])]
    dut._log.info(f"GAP sf={sf} bw={bw} replay starts this many samples after the lost one: {gaps}; "
                  f"backdate {backdate}, RX_HOLD {hold}, {rows}")
    assert len(gaps) >= 3 and all(0 <= g < symbol for g in gaps), gaps
    assert all(r["committed"] and r["replay"] for r in rows[:4]), rows
    assert (backdate, hold) == (1, 0)


@cocotb.test()
@cocotb.parametrize(stall_ms=[1, 2.5, 4, 5.5, 7, 8.5, 10, 11.5, 13])
async def packet_host_survives_stall_at_the_pulse(dut, stall_ms):
    """The Pi stalls after the last check, right before the W_COMMIT transfer, so the pulse lands late: in the replay,
    in the gap, or in the next packet. The host must neither stop nor lock itself out: later packets commit."""
    pi = await start(dut, stimulus=True)

    def go(chip):
        packet.startup_checks(chip)
        with patch.object(packet, "TIMEOUT_SYMS", {250: (20,)}):    # 10 ms packets, so the stalls reach the next one
            packet.configure(chip, 7, 250)
        real, stall, at = chip.spi.xfer2, [stall_ms / 1000], []

        def xfer2(data):
            if list(data) == [0x1E, 1] and stall:
                packet.time.sleep(stall.pop())
                at.append(None)
                rx = real(data)
                at[0] = hex(chip.confirmed(host.REG["PACKET"])), hex(chip.confirmed(0x1E))
                return rx
            return real(data)
        chip.spi.xfer2 = xfer2
        return at, first_rows(chip, 5, seconds=0.15)
    at, rows = await pi.run(go)
    dut._log.info(f"PULSE STALL {stall_ms} ms, status and flags after the pulse {at}: {rows}")
    good = [r["committed"] and r.get("replay", False) for r in rows]
    assert at and len(rows) == 5 and all(good[-2:]) and good.count(False) <= 2, rows


@cocotb.test()
async def packet_host_clears_sticky_errors(dut):
    """REPLAY_MISSED from an earlier packet blocks ready_to_commit() for good unless the host clears it."""
    pi = await start(dut, stimulus=False)

    def go(chip):
        packet.startup_checks(chip)
        chip.configure(0x0B, 1)
        chip.wr(host.REG["RX_HOLD"], 0)
        bringup.trigger(chip, 0x19, 1)
        bringup._wait_irq(chip, bringup.PACKET_DONE, 0.1, "empty packet")
        before = chip.confirmed(host.REG["PSRAM_STATUS"])
        cleared = packet.clear_sticky(chip)
        return before, cleared, chip.confirmed(host.REG["PSRAM_STATUS"])
    before, cleared, after = await pi.run(go)
    assert before & 0x20 and "REPLAY_MISSED" in cleared and not after & 0x64, (hex(before), cleared, hex(after))


@cocotb.test()
async def blind_host_combines(dut):
    """The blind host's weights match the channel, and only true gaps are used."""
    pi = await start(dut, stimulus=True)
    args = SimpleNamespace(sf=7, bw=250, win=8, no_filt=False, lag=2, k=4, method="shift8", nf_blocks=64, poll="spi",
                           irq_gpio=25, log="memory", spi_hz=2e6, seconds=0.018, trim=0, sc_thr=256)
    pi.time.perf_counter = pi.time.monotonic
    pi.time.perf_counter_ns = pi.time.monotonic_ns
    log = io.StringIO()

    def go(chip):
        bringup.startup_checks(chip)
        with patch.object(host, "signal"), chip.blind(args, 72):
            host.run(chip, args, 256, 2304, 72, 512, log)
    await pi.run(go)
    blocks = [json.loads(line) for line in log.getvalue().splitlines()]
    written = [c[1:] for c in pi.calls if c[0] == 0x30]
    assert len(blocks) >= 3 and all(b["used"] and b["in_gap"] for b in blocks), blocks
    assert len(written) >= 2
    for raw in written:
        check_weights(raw, "blind host")


BLIND = dict(sf=7, bw=250, win=8, no_filt=False, lag=2, k=4, method="shift8", nf_blocks=64, poll="spi",
             irq_gpio=25, log="memory", spi_hz=2e6, seconds=0.018, trim=0, sc_thr=256)


@cocotb.test()
@cocotb.parametrize(how=["killed", "clean_exit"], then=["packet", "blind", "bringup"])
async def any_program_starts_after_the_blind_host(dut, how, then):
    """kill -9 leaves BLIND_EN=1 and the receiver on, under a signal that never stops. Every program must start again
    without a reset. After a normal end the receiver is held and the chip is idle."""
    pi = await start(dut)
    signal = cocotb.start_soon(sdm_channel(dut))
    args = SimpleNamespace(**BLIND)

    @resume
    async def signal_off():
        signal.cancel()

    def go(chip):
        bringup.startup_checks(chip)
        first = chip.blind(args, 72)
        first.__enter__()
        packet.time.sleep(0.005)
        if how == "clean_exit":
            first.__exit__(None, None, None)
        packet.time.sleep(0.005)
        left = chip.confirmed(0x71), chip.rd(0x27)[0], chip.rd(0x1A)[0], chip.confirmed(0x1C) & 1
        if then == "packet":
            packet.startup_checks(chip)
            packet.configure(chip, 7, 250)
            return left, first_rows(chip, 1)[0]["committed"], first
        if then == "blind":
            bringup.startup_checks(chip)
            second = chip.blind(args, 72)
            second.__enter__()
            return left, chip.rd(0x27)[0] & 0x10 and not chip.rd(0x1A)[0], (first, second)
        signal_off()                               # a clean tone spoils every noise window, as it should
        lines = []
        failed = bringup.run(chip, [s for s in bringup.STAGES if s != "reset"], out=lines.append)
        dut._log.info(f"BRINGUP {lines}")
        return left, failed is None, first
    left, works, _ = await pi.run(go)
    dut._log.info(f"BLIND END {how}: PSRAM_STATUS 0x{left[0]:02X}, TACC_CFG 0x{left[1]:02X}, RX_HOLD {left[2]}, "
                  f"packet {left[3]}; {then} works: {works}")
    if how == "killed":
        assert left[0] & 0x10 and left[1] & 0x10 and not left[2], "premise: still blind"
    else:
        assert not left[0] & 0x90 and not left[1] & 0x10 and left[2] == 1 and not left[3]
    assert works


@cocotb.test()
@cocotb.parametrize(away_ms=[6, 14])
async def packet_host_reports_every_lock(dut, away_ms):
    """Linux runs something else while the first packet trains, or for the whole of it. That packet went out uncombined,
    and must be in the report. Every later one is combined."""
    pi = await start(dut, stimulus=True)
    locks = []

    async def count():
        while True:
            await RisingEdge(dut.u_dut.sc_lock)
            await Timer(1, unit="ns")
            locks.append(int(dut.u_dut.sc_lock_snap_dbg.value))
    cocotb.start_soon(count())

    def go(chip):
        packet.startup_checks(chip)
        with patch.object(packet, "TIMEOUT_SYMS", {250: (20,) * 6}):
            packet.configure(chip, 7, 250)
        real, away = chip.confirmed, [away_ms / 1000]

        def confirmed(addr):
            if addr == host.REG["PACKET"] and away:
                packet.time.sleep(away.pop())
            return real(addr)
        chip.confirmed = confirmed
        rows = first_rows(chip, 4)
        bringup.hold(chip)
        return rows
    rows = await pi.run(go)
    dut._log.info(f"LOCKS {locks}, reported {[(r['lock'], r['committed'], r.get('skipped')) for r in rows]}")
    unseen = [r.get("skipped") == packet.UNSEEN for r in rows]
    assert unseen == [True, False, False, False] and all(r["committed"] for r in rows[1:]), rows
    # after 14 ms the second packet is already training: the first is known only from PACKET_DONE
    assert [r["lock"] for r in rows] == [locks[0] if away_ms < 10 else None, *locks[1:4]], (locks, rows)


@cocotb.test()
async def level_and_false_locks(dut):
    """The input level that stage noise reports is the level at the detector. listen() catches a steady carrier and
    passes with nothing on the air."""
    pi = await start(dut)
    quiet = await pi.run(lambda chip: (bringup.stage_psram(chip), bringup.listen(chip, 0.02, 0))[1])
    signal = cocotb.start_soon(sdm_channel(dut, h=[0] * 4, noise=[60, 45, 30, 20]))
    await Timer(1, unit="ms")
    u, power = dut.u_dut, []

    async def measure():
        while True:
            await RisingEdge(u.dcr_valid)
            await Timer(1, unit="ns")
            power.append([u.dcr_i[k].value.to_signed() ** 2 + u.dcr_q[k].value.to_signed() ** 2 for k in range(4)])
    task = cocotb.start_soon(measure())
    noise = await pi.run(bringup.check_noise)
    task.cancel()
    signal.cancel()
    signal = cocotb.start_soon(sdm_channel(dut))

    def carrier(chip):
        try:
            return bringup.listen(chip, 0.03, 0)
        except bringup.CheckFailed as error:
            return str(error)
    loud = await pi.run(carrier)
    after = await pi.run(lambda chip: (chip.rd(0x0B)[0], chip.rd(0x0E)[0], chip.rd(0x1B)[0], chip.rd(0x1A)[0]))
    signal.cancel()
    rms = np.sqrt(np.mean(power, axis=0))
    dut._log.info(f"LEVEL reported {noise}, measured {rms.round(1)}; listen: {quiet}, {loud}")
    assert np.all(abs(np.array(noise["rms_codes"]) / rms - 1) < 0.05)
    assert noise["too_quiet"] == [k for k in range(4) if rms[k] < 32]
    assert quiet["locks"] == 0 and "locks in" in loud and after == (80, 2, 0, 1)


def tone_snr(x):
    """SNR of the period-8 tone in x, by projection."""
    x = np.array(x)
    tone = np.exp(2j * np.pi * np.arange(len(x)) / 8)
    a = np.vdot(tone, x) / len(x)
    return abs(a) ** 2 / np.mean(abs(x - a * tone - x.mean()) ** 2)


@cocotb.test()
@cocotb.parametrize((("noisy", "extra_db"), [(None, 0), *((k, x) for k in range(4) for x in (3, 6))]))
async def packet_host_gain_with_unequal_noise(dut, noisy, extra_db):
    """Four equal antennas near -5 dB SNR, one of them noisier. The chip accumulates Z, the host turns it into weights,
    and the replayed packet is combined. The SNR is measured on the chip: at the combiner's inputs and at its output.
    Ideal combining gives the sum of the four antennas' SNRs."""
    noise = np.full(4, 32.0)
    if noisy is not None:
        noise[noisy] *= 10 ** (extra_db / 20)
    h = 15 * np.exp(1j * np.radians([0, 75, 230, 160]))
    pi = await start(dut, stimulus=True, h=h, noise=noise)
    u, inputs, outputs = dut.u_dut, [], []

    async def record():
        while True:
            await RisingEdge(u.comb_y_valid)
            await Timer(1, unit="ns")
            if u.psram_replay_active_w.value and u.W_valid.value:
                inputs.append([complex(u.comb_xi[k].value.to_signed(), u.comb_xq[k].value.to_signed()) for k in range(4)])
                outputs.append(complex(u.comb_y_i.value.to_signed(), u.comb_y_q.value.to_signed()))
    cocotb.start_soon(record())

    def go(chip):
        packet.startup_checks(chip)
        with patch.object(packet, "TIMEOUT_SYMS", {250: (60,)}):
            packet.configure(chip, 7, 250, antenna=int(noisy == 0))   # a detector on the noisy antenna misses packets
        rows = first_rows(chip, 1, seconds=0.1)
        packet.time.sleep(0.016)
        return rows
    rows = await pi.run(go)
    assert rows and rows[0]["committed"], rows
    skip = 64
    x, y = np.array(inputs[skip:]), outputs[skip:]
    each = [tone_snr(x[:, k]) for k in range(4)]
    ideal, got = sum(each), tone_snr(y)
    db = lambda v: round(10 * math.log10(v), 2)
    dut._log.info(f"NOISE noisy={noisy} extra={extra_db} samples={len(y)} antennas={[db(e) for e in each]} dB, "
                  f"combined={db(got)} dB, ideal={db(ideal)} dB, loss={db(ideal / got)} dB, "
                  f"gain over their mean={db(got / np.mean(each))} dB")
    assert len(y) > 4000 and got > ideal / 10 ** 0.06, "more than 0.6 dB below ideal combining"
