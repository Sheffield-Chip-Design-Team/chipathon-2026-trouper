# Risk #84 matched trial P&R — 2026-12-07

**Update:** the registered-phase refinement and its improved control timing
are documented in [the follow-up trial](risk84-phase-tag-refinement-2026-12-07.md).
The measurements below describe the earlier range-gated implementation.

Both full P&R flows completed successfully, with clean Magic DRC, LVS,
GDS XOR, routing DRC and antenna checks. The fix costs 0.65% more placed
standard-cell area. Worst setup slack improves, but SS total negative slack
and violation counts worsen, including a new PSRAM subcycle-control hotspot.
This is a successful physical trial, not an SS timing-signoff pass or an
adoption of the implementation.

## Runs and isolation

| Variant | Scheduler job | Outcome | Runtime |
|---|---|---|---|
| Current RTL control | 9647 | DONE, exit 0 | 26m 33s |
| Risk #84 write-drain fix | 9648 | DONE, exit 0 | 27m 34s |

Both ran on `gaming-pc` with 10 CPUs / 12 GiB and
`hpretl/iic-osic-tools:chipathon26`. The user-confirmed canonical configuration
was unchanged: `src/config/trouper_top.json`, FD cells, 31.25 ns clock period,
1675×1110 µm die, density 65%, padding 2, existing SDC and PDN.

Both variants include the current working SC-detector changes. Source
manifests confirm that their `src` trees differ only in
`control/psram_buf_ctrl.v`; configuration hashes match. Each job copied its
staged source into its own output directory and validated SHA-256 hashes
before LibreLane started. The shared live source mirror was not used.

The fix is isolated on `codex/risk84-trial` in the attached worktree:
`/home/timothyjabez/.codex/worktrees/risk84-trial/chipathon-2026-trouper`.
The original checkout's production RTL is unchanged. The legacy
`rtl-test/rtl` controller has an older write schedule and was retained
unchanged; this trial compiles canonical `src/` RTL.

## Physical and timing results

| Metric | Control 9647 | Fixed 9648 |
|---|---:|---:|
| Mapped flip-flops | 5,601 | 5,602 |
| Inferred latches | 0 | 0 |
| Placed standard cells, excluding fillers | 52,911 | 52,765 |
| Standard-cell area, µm² | 1,288,680 | 1,297,120 |
| Standard-cell utilization | 72.6834% | 73.1594% |
| Setup worst slack, TT, ns | +5.1901 | +5.4949 |
| Setup worst slack, FF, ns | +8.3116 | +8.5170 |
| Setup worst slack, SS, ns | −18.3000 | −16.0909 |
| SS setup TNS, ns | −2055.5111 | −2220.5462 |
| SS setup violating endpoints | 341 | 553 |
| Hold WNS, TT / SS / FF, ns | 0 / 0 / 0 | 0 / 0 / 0 |
| Max-slew / max-cap violations, TT | 4 / 2 | 2 / 0 |
| Max-slew / max-cap violations, FF | 4 / 3 | 2 / 0 |
| Max-slew / max-cap violations, SS | 8 / 4 | 14 / 6 |
| Routing DRC / Magic DRC errors | 0 / 0 | 0 / 0 |
| LVS / GDS XOR errors | 0 / 0 | 0 / 0 |
| Antenna violating nets / pins | 0 / 0 | 0 / 0 |
| Critical disconnected pins | 0 | 0 |

Area increases by **8,440 µm² (+0.6549%)**. The one extra register is expected;
full-top mapping, buffering and placement changes explain why physical area
does not track the net cell-count reduction. The reported area excludes
fillers: counting them would make both designs appear to fill the same core.

These are extracted post-P&R results at `nom_tt_025C_3v30`,
`max_ff_n40C_3v60` and `max_ss_125C_3v00`. The canonical configuration disables
KLayout DRC; the clean DRC result above is Magic DRC plus the router's checks.
Both flows finish with SS setup and slew/cap warnings. Neither meets full
SS timing/DRV signoff.

## SS regression hidden by improved worst slack

The global worst SS path remains in the re-modulator: control
`u_remod.term_step[3] → u_remod.interp_i[6]`, fixed
`u_remod.term_step[1] → u_remod.interp_i[3]`. Its improved worst slack does
not mean every block improved.

Mapping the signoff violator list back to flop Q-net names shows **25 → 155
reg-reg violations ending on named `u_psram.*` registers**. This count excludes
PSRAM-related top-level aliases such as `rpl_i`/`rpl_q`. In the fixed run,
`u_psram.sub[2] → u_psram.sub[4]` has −11.3848 ns slack; several other
subcycle feedback paths are around −10.5 to −10.9 ns. The control's worst
named PSRAM path is instead the existing buffer-base arithmetic,
`lat_timing_ref_bb[0] → buf_base[22]`, at −11.1608 ns.

The pending-end implementation is functionally correct and physically
routable, but its subcycle-dependent exit gating exposes a control-timing
cost at SS. Refine that control structure before treating this particular
implementation as ready to adopt. A future refinement must preserve both
the in-flight write and the coincident idle sample, and retain bounded exit
and status-clear behavior. No second implementation or P&R run is included
in this trial.

## Functional and formal checks

Verification job **9646** passed all **115/115 tests** across 11 suites:
`packet_end_capture`, `replay_delay`, `replay_data`, `psram_ops`, `qspi_owner`,
`sc_ant_sel`, `noise_trig`, `reg_reset_sweep`, `trouper_top`, `bypass_e2e` and
measured-capture `trouper_capture`. All 64 packet-end phases preserve every
capture byte and exact SC delay. The passing `packet_end_capture` suite is
registered in the core regression group on this branch.

The revised `formal/psram_buf_ctrl.sby` proof passed base case and induction
in 815 seconds. The immediate-clear checks were adapted to prove pending-end
scope, write progress, write commit and prompt exit after write completion;
the new assertions are present in the generated SMT model. The existing
unrelated properties and environment assumptions remain in place.

## Artifacts

Machine-readable comparison and raw final metrics:
[`summary.json`](../reports/risk84-pnr-2026-12-07/summary.json),
[`SS endpoint analysis`](../reports/risk84-pnr-2026-12-07/ss-endpoint-analysis.json).

- Control output: `/srv/eda/runs/timothyn-dev/lora-mimo/9647/risk84_baseline/run/`
- Fixed output: `/srv/eda/runs/timothyn-dev/lora-mimo/9648/risk84_fixed/run/`
- Verification: `/srv/eda/runs/timothyn-dev/lora-mimo/9646/risk84_checks/`
- Staged inputs/scripts: `/srv/eda/designs/timothyn-dev/lora-mimo/risk84_trial_20261207/`

Each P&R output retains its copied inputs, source manifest, full flow log,
extracted timing reports and final GDS/netlists. The trial worktree also
contains the implementation, updated formal checker and submission scripts.
