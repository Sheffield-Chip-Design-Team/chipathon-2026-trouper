# Risk #84: registered write-phase refinement

The registered-phase implementation preserves the range-gated draft's
capture and status timing while removing its long subcycle-dependent exit
decode. It passes functional and formal verification and full P&R. It is
the preferred version of the fix on the draft PR, with overall SS timing
still open.

## Implementation and behavioral equivalence

`packet_end_pending` still remembers the packet-end pulse. A second bit,
`replay_write_phase`, is pre-armed while the engine is idle and cleared at
the replay capture-write commit (subcycle 25). The phase tag is meaningful
while replay is busy; outside that interval it need not encode a live write.

The shared exit predicate is now:

```verilog
(packet_end || packet_end_pending) &&
(!qpi_busy || !replay_write_phase)
```

The binary `sub >= 26` test is absent from that shared gating path. Write
completion updates the phase tag, and the pending end exits replay on the
following clock, exactly as in the reviewed draft. A simultaneous idle
`iq_valid` is still captured in `S_WRITE`.

Pre-arming during idle matters: `S_WRITE` can launch a capture on the same
edge that enters `S_REPLAY`. Setting the tag only in the replay launch branch
would miss that transaction. The regression explicitly exercises this edge
and ends that very first write at +3 clocks, checking captured bytes and
observable status timing rather than the internal tag.

Formal assertion `a_replay_exit_predicate_equiv` proves that, in replay,
`!qpi_busy || !replay_write_phase` exactly equals the previous
`!qpi_busy || sub >= 26` condition. Existing assumptions are unchanged.

## Verification

- **9653:** all 116 functional tests pass across the 11 PSRAM suites. The full
  formal base case and k-induction pass in 1,164 seconds, including the new
  exit-predicate equivalence assertion and existing safety properties.
- **9669:** after strengthening the entry-edge test to terminate its first
  write, all 65 capture cases pass again. This includes the 64 packet-end
  phases and the simultaneous replay-entry/capture-launch case. Metadata
  exit timing, pointer progression, all eight stored bytes, and exact SC
  delayed sample IDs are checked. Controller RTL was unchanged for this rerun.
- **9654:** full canonical FD-cell A40 P&R completes, exit 0, in 29m 27s.

The P&R source manifest matches the current controller. The original control
and range-gated trial are reused as matched comparisons; the configuration
hash is identical in all three runs. Each runs the same 31.25 ns clock,
1675×1110 µm die, density 65%, padding 2 and existing SDC/PDN.
P&R ran on `gaming-pc` with 10 CPUs and the `chipathon26` image. The refinement
reserved 8 GiB rather than the earlier 12 GiB; previous measured process RSS
peaked around 2.5 GiB. No timing/placement configuration changed. The snapshots carry the same SC
comment edits in every variant; those unrelated comments are excluded from
the PR. Only controller RTL differs between the physical comparisons.

## Extracted comparison

| Metric | Original control 9647 | Range-gated draft 9648 | Registered phase 9654 |
|---|---:|---:|---:|
| Mapped flip-flops | 5,601 | 5,602 | 5,603 |
| Placed standard-cell area, µm² | 1,288,680 | 1,297,120 | 1,294,230 |
| Area increase versus control | — | +0.655% | +0.431% |
| Standard-cell utilization | 72.6834% | 73.1594% | 72.9961% |
| TT setup worst slack, ns | +5.1901 | +5.4949 | +5.5203 |
| FF setup worst slack, ns | +8.3116 | +8.5170 | +8.5344 |
| SS setup worst slack, ns | −18.3000 | −16.0909 | −16.9614 |
| SS setup TNS, ns | −2055.5111 | −2220.5462 | −1164.8306 |
| SS setup violating endpoints | 341 | 553 | 309 |
| Named `u_psram.*` SS reg-reg violations | 25 | 155 | 52 |
| Worst `sub` feedback slack, ns | −3.9557 | −11.3848 | −4.1231 |
| Max slew / cap violations, TT | 4 / 2 | 2 / 0 | 0 / 0 |
| Max slew / cap violations, FF | 4 / 3 | 2 / 0 | 0 / 0 |
| Max slew / cap violations, SS | 8 / 4 | 14 / 6 | 5 / 2 |
| Hold WNS, TT / SS / FF, ns | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |
| Magic DRC / routing DRC errors | 0 / 0 | 0 / 0 | 0 / 0 |
| LVS / GDS XOR errors | 0 / 0 | 0 / 0 | 0 / 0 |
| Antenna violating nets / pins | 0 / 0 | 0 / 0 | 0 / 0 |

The extra phase register reduces the range-gated draft's standard-cell area
by 2,890 µm² through the full-top mapping/buffering/placement result. It does
not imply that the register itself has negative area. Area excludes fillers.
These are single full-top trials; unrelated paths can shift with placement.

The critical induced `sub` loop is restored close to the original control's
timing. The remaining named PSRAM violations include read-pointer increment
and buffer-base arithmetic. For example, the refinement's worst named PSRAM
path is `lat_iq_sample_cnt_bb[1] → buf_base[22]` at −13.8887 ns; the original
control's worst buffer-base path was −11.1608 ns. Thus PSRAM is not fully
SS-clean, and its 52 named violations remain above the control's 25.

Overall SS TNS and violation counts improve versus both comparisons, while
the single worst SS slack is slightly worse than the range-gated draft and
better than the original control. SS setup and SS slew/cap violations remain;
this is not a full SS timing-signoff pass. KLayout DRC is disabled by the
unchanged canonical configuration; the DRC result above is Magic plus the
router's checks.

## Artifacts and scope

The source remains isolated in the attached `codex/risk84-trial` worktree;
the original checkout's controller and the legacy RTL mirror are unchanged.
The draft PR is updated with this refinement and is not merged.

- [Comparison and provenance](../reports/risk84-phase-tag-2026-12-07/summary.json)
- [Endpoint analysis](../reports/risk84-phase-tag-2026-12-07/ss-endpoint-analysis.json)
- [Raw final metrics](../reports/risk84-phase-tag-2026-12-07/refined-final-metrics.json)
- [Formal summary](../reports/risk84-phase-tag-2026-12-07/formal-summary.txt)
- P&R: `/srv/eda/runs/timothyn-dev/lora-mimo/9654/risk84_fixed/run/`
- Full regression/formal: `/srv/eda/runs/timothyn-dev/lora-mimo/9653/risk84_checks/`
- Strengthened capture rerun: `/srv/eda/runs/timothyn-dev/lora-mimo/9669/capture_entry_early/`
- Inputs: `/srv/eda/designs/timothyn-dev/lora-mimo/risk84_trial_20261207_phaseflag_v2/`

To rerun the current 65-case capture suite inside the simulation image, use
`make DESIGN_ROOT=/path/to/checkout` from `cocotb/packet_end_capture`.
