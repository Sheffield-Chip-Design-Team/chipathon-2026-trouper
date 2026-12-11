# Open Risk #84: packet-end capture continuity

Assessment date: 2026-12-07. Production RTL is unchanged. The existing
acceptance decision in `Open Risks.md` remains in force pending a new decision.

## Regression contract

`cocotb/packet_end_capture` directly instantiates `src/control/psram_buf_ctrl.v`,
the falling-edge PSRAM pad stage used by `trouper_top`, and the existing PSRAM
model. It drives one uniquely numbered eight-byte sample every 64 clocks,
warms capture beyond N=256 samples, enters replay, and ends the packet at
each of the 64 possible phases relative to the sample tick. Phase +3 is the
normal integrated timing. Each case runs through N+4 further sample slots.

The checks require:

- Every input sample advances the capture pointer by exactly eight bytes.
- Every completed write stores all eight input bytes in the bus-facing model.
- Every returned SC delay sample, after a full input history exists, has
  exactly the input ID k−N. No offset calibration is permitted.
- Sustained replay actually occurred before packet end, SC reads resume,
  `sample_skip` stays clear at the supported input rate, and the controller
  returns to `S_WRITE`.

These are normal assertions, without an expected-failure decorator. The suite
belongs to `SUITES_XFAIL` in `cocotb/run_toplevel_regression_sge.sh`, alongside
other open-risk reproductions; it exits nonzero while the intended contract
is broken. Move it into `SUITES_CORE` after a fix passes all 64 phases.

Run inside `hpretl/iic-osic-tools:chipathon26` with the repository mounted at
`/foss/designs/lora-mimo`:

```bash
cd /foss/designs/lora-mimo/cocotb/packet_end_capture
make
```

To isolate normal integration timing, use `make COCOTB_TEST_FILTER=pe_offset=3$`.
The test requires cocotb 2's parameterization support and defaults to Icarus.

The model's `CE_HOLD_CYCLES` approximation is disabled in this harness: it
keeps launching read nibbles while CE# is low and reports normal termination
as a hold violation. The pad stage and byte-for-byte checks remain enabled.
This test establishes digital capture/data continuity, not PSRAM electrical
timing. Startup delay reads before N samples exist are outside its comparisons.

## Measured results

Local `chipathon26` container, Icarus 14.0 (devel), cocotb 2.0.1,
600 input samples per phase, SF7/250 kHz, read trim 0:

| RTL | Passing phases | Failing phases | Observation |
|---|---|---|---|
| Current `src/control/psram_buf_ctrl.v` | 27–63 (37 cases) | 0–26 (27 cases) | Every failing phase loses exactly one capture, leaves `sample_skip=0`, and returns 256 SC delay reads with the wrong sample ID. Phase +3 has 599 completed writes out of 600 inputs. |
| Temporary pending-end/write-drain candidate | 0–63 (64 cases) | None | All 600 captures are stored bit-exact in every phase, with no SC delay mismatches and no `sample_skip`. |

Raw baseline results are `/tmp/risk84-sweep.xml` and
`/tmp/risk84-sweep.log`; candidate results are `/tmp/risk84-candidate.xml` and
`/tmp/risk84-candidate.log` on the development host. These are local run
artifacts, not committed fixtures. Only this directed suite was run against
the candidate; full block regression, formal and P&R remain outstanding.

## Why existing checks missed it

The replay tests compare selected payload windows, check replay status at
packet end, and prove a later packet can re-lock. They do not account for
each live capture across the transition. The bit-exact replay comparison also
allows a calibrated offset of ±3 samples. The top-level sample-loss check
trusts `sample_skip`, which this abort does not set. The formal
`a_sample_skip_cause` property constrains a raised flag's cause; it does not
prove all lost samples raise a flag.

## Impact and value of fixing

The dropped sample represents 2 µs of input time at 500 kS/s. The observable
effect persists longer: delayed reads span N+1 input samples until the gap
ages out of the N-sample delay line. At supported symbol sizes, one symbol
is 0.512 ms (SF7/250 kHz) through 32.768 ms (SF12/125 kHz). The upper-end
duration is an analytical extrapolation of the delay-line mechanism, not an
SF12 simulation result from this regression.

This is systematic at normal packet-end timing and silent in status. It can
disturb acquisition of a preamble already underway when the detector re-arms.
The [subsequent paired waveform study](risk84-degradation-assessment-2026-12-07.md)
found no additional missed SC locks in the tested packets starting at or after
packet end, but substantial degradation for some overlapping weak preambles.
Only the first post-re-arm decision window changes; a newly starting packet's
first full repeated-symbol pair normally arrives after the gap has aged out.
The capture regression itself uses IDs rather than RF waveforms. Neither it
nor the waveform acquisition study establishes decoder PER, aggregate
throughput, or cumulative timing drift across repeated packets.

Setting `sample_skip` alone would improve observability, but would leave the
capture gap and temporary delay error: `del_rdy` re-arms on
`capture_missed_now`, not on the sticky flag. There are two behavioral options:

- Preserve the in-flight write to avoid the gap (the prototype's approach).
- Explicitly reset/re-arm `del_rdy` and `del_cnt` on the aborted capture. This
  suppresses discontinuous SC reads until fresh history is available, but
  still loses the sample and creates an SC delay-output warm-up interval.

The regression asserts uninterrupted capture, so the second option would
require a separate contract/test for suppression and correct re-arming; it
would not make the existing continuity assertions pass.

There is also a distinct idle collision at phase +0:
`packet_end && iq_valid && !qpi_busy` skips launch entirely. Finishing an
in-flight write cannot cover it because no write exists yet. This is
unreachable with today's top-level +3-clock packet-end timing. The full
phase sweep covers it as a guard against future integration changes, and the
prototype explicitly launches that simultaneous capture in `S_WRITE`.

## Candidate and validation gate

A small candidate is evaluated on a temporary RTL copy, outside `src/`.
The reviewable prototype is saved in
[`risk84-packet-end-capture-candidate.patch`](risk84-packet-end-capture-candidate.patch);
it has not been applied to production RTL. Its approach is:
remember packet end in one new pending bit while a write is in progress,
continue the existing `S_REPLAY` write sub-FSM unchanged, then leave replay
once `wr_ptr` has advanced (subcycle 26). If packet end coincides with a new
idle sample tick, explicitly latch and launch that capture in `S_WRITE`.
If the write already finished, keep the existing replay-read abort behavior.

The pending bit avoids losing the one-clock packet-end pulse. Draining the
write can defer `replay_active`/`buf_active` clearing and the state transition
by up to 26 clocks (0.8125 µs at 32 MHz). Existing formal assertions that require
those flags to clear immediately after packet end must be revised to prove
bounded write completion and prompt exit, rather than simply removed. No
extra sample buffer is needed. There is one additional flop plus control
logic; no area or timing neutrality is claimed without synthesis and P&R.

The regression rejected an earlier transfer-between-states prototype: the
capture pointer advanced, but skipping the active subcycle repeated a nibble
on the bus and corrupted stored data at 17 phases. The revised drain approach
preserves that subcycle dispatch. This is why byte checks accompany pointer
checks in the new test.

Before adopting a candidate, require the 64-phase regression, the full PSRAM
block regression and formal checks, integrated two-packet coverage, and
fresh physical timing/signoff evidence for the changed netlist. Ownership
handoff, debug access, reset, and supported read-trim settings must remain
safe. Keep the `rtl-test/rtl/psram_buf_ctrl.v` mirror synchronized if the
candidate is adopted. The directed SF7/trim=0 sweep alone is not signoff.

**Recommendation:** fix at the next planned RTL/P&R revision. The failure is
repeatable and silent, and a bounded repair is plausible. If GDS is already
frozen, the evidence here alone does not justify reopening physical signoff:
first measure closely spaced packet acquisition near threshold, or include
the repair with another necessary respin. Until then, retain the explicit
accepted-risk status and the failing regression.
