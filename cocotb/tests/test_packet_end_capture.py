"""Risk #84: packet_end must preserve the continuous live capture stream.

Sweep the entire 64-clock sample slot, including trouper_top's normal +3
phase. Use the real controller, PSRAM model and falling-edge pad stage.
Each sample carries a unique 16-bit ID in antenna 0, plus distinct other
lanes. Check completed writes against the input stream, not DUT-derived
alignment, and check every SC delay read through N samples after packet end.

This asserts the intended contract, with no expected-failure decorator.
Before the fix, phases 0..26 fail and phases 27..63 pass. With the write-drain
fix all 64 phases must pass; the suite is registered in the core group.
"""

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge, Timer


N = 256  # SF7 / 250 kHz
END_SAMPLE = 340


def sample_word(k):
    return (k << 48) | ((k ^ 0xFFFF) << 32) | ((k ^ 0x5A5A) << 16) | (k ^ 0xA5A5)


def stored_word(mem, byte_addr):
    word = 0
    for j in range(16):
        word = (word << 4) | int(mem[byte_addr * 2 + j].value)
    return word


async def _capture_continuity(dut, pe_offset, entry_on_iq=False):
    cocotb.start_soon(Clock(dut.clk, 31.25, unit="ns").start())

    async def cycle(**inputs):
        # Drive halfway before the controller's sampling edge; inspect after
        # nonblocking assignments. No posedge stimulus/monitor races.
        await FallingEdge(dut.clk)
        for name, value in inputs.items():
            getattr(dut, name).value = value
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

    await cycle(rst_n=0, init_start=0, sc_lock=0, training_done=0,
                W_commit=0, packet_end=0, packet_active=0, iq_valid=0,
                sample_word=0, iq_cnt=0, timing_ref=0, replay_delay=0 if entry_on_iq else 4)
    for _ in range(5):
        await cycle()
    await cycle(rst_n=1)
    await cycle(init_start=1)
    await cycle(init_start=0)
    for _ in range(2000):
        if int(dut.qe_init_done.value):
            break
        await cycle()
    assert int(dut.qe_init_done.value), "QE init timed out"

    problems = []
    lost = delay_bad = writes = delay_checks = replay_samples = 0
    old_wr = 0
    # More than N post-end samples: observe both the one-symbol disturbance
    # and return to exact N-sample delay once the gap has aged out.
    end_sample = 317 if entry_on_iq else END_SAMPLE
    total_samples = end_sample + N + 4
    end_t = (end_sample - 1) * 64 + pe_offset
    # The reviewed range-gated draft exits at slot phase 27 for a pending
    # write, or immediately for idle/read-phase packet end. Preserve this
    # exact metadata timing while replacing the range decode with a flop.
    exit_t = (end_sample - 1) * 64 + (27 if 1 <= pe_offset <= 26 else pe_offset)
    for t in range(total_samples * 64):
        k, phase = t // 64 + 1, t % 64
        ending = k == end_sample and phase == pe_offset
        inputs = dict(iq_valid=int(phase == 0), iq_cnt=k,
                      sample_word=sample_word(k), packet_end=int(ending))
        if k == 300 and phase == 10:
            inputs.update(sc_lock=1, packet_active=1, timing_ref=260)
        if k == 316 and phase == (63 if entry_on_iq else 10):
            inputs.update(training_done=1)
        if ending:
            assert int(dut.replay_active.value), "packet_end did not exercise replay"
            inputs.update(sc_lock=0, training_done=0, packet_active=0)
        if phase == 0:
            old_wr = int(dut.dut.wr_ptr.value)
        await cycle(**inputs)
        replay_samples += int(dut.rpl_valid.value)
        if entry_on_iq and k == 317 and phase == 0:
            assert int(dut.dut.state.value) == 3, "replay entry did not coincide with IQ launch"
            assert int(dut.dut.qpi_busy.value) == 1
            assert int(dut.dut.sub.value) == 0
        if end_t <= t <= exit_t + 1:
            draining = t < exit_t
            assert bool(dut.replay_active.value) == draining, f"phase {pe_offset}: replay_active exit timing at t={t-end_t}"
            assert bool(dut.buf_active.value) == draining, f"phase {pe_offset}: buf_active exit timing at t={t-end_t}"
            assert int(dut.dut.state.value) == (3 if draining else 2), f"phase {pe_offset}: FSM exit timing at t={t-end_t}"

        # Ignore startup reads until a full N-sample input history exists.
        if k > N and int(dut.del_valid.value):
            delay_checks += 1
            actual = (int(dut.del_i0.value) & 0xFF) << 8 | (int(dut.del_q0.value) & 0xFF)
            if actual != k - N:
                delay_bad += 1
                if len(problems) < 4:
                    problems.append(f"SC delay at sample {k}: got ID {actual}, expected {k-N}")

        # Both transaction modes have completed their write by phase 62.
        # Compare every byte on the bus-facing model as well as wr_ptr: a
        # premature pointer advance cannot hide a truncated write.
        if phase == 62:
            new_wr = int(dut.dut.wr_ptr.value)
            if new_wr != old_wr + 8:
                lost += 1
                if len(problems) < 4:
                    problems.append(f"sample {k}: wr_ptr advanced {new_wr-old_wr}, "
                                    f"sample_skip={int(dut.sample_skip.value)}")
            else:
                actual = stored_word(dut.u_psram_model.mem, old_wr)
                assert actual == sample_word(k), f"sample {k}: truncated/corrupt capture {actual:016x}"
                writes += 1

    if not entry_on_iq:
        assert replay_samples > 10, "vacuous test: no sustained replay before packet_end"
    assert delay_checks > N, "vacuous test: insufficient SC delay reads"
    assert int(dut.state_dbg.value) == 2, "did not return to S_WRITE"
    assert not int(dut.sample_skip.value), "unexpected sample_skip at supported sample rate"
    dut._log.info("phase=%d writes=%d lost=%d delay_checks=%d delay_bad=%d",
                  pe_offset, writes, lost, delay_checks, delay_bad)
    assert not problems, f"packet_end +{pe_offset}: " + "; ".join(problems)


@cocotb.test()
@cocotb.parametrize(pe_offset=range(64))
async def test_capture_continuity(dut, pe_offset):
    await _capture_continuity(dut, pe_offset)


@cocotb.test()
async def test_replay_entry_on_iq_launch(dut):
    """End the first entry-edge write at +3; check stored bytes and status timing."""
    await _capture_continuity(dut, 3, entry_on_iq=True)
