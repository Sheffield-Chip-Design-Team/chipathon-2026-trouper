# PSRAM reset recovery and final promotion

Status: physical validation in progress; `final/` has not been replaced.
Draft PR: https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/pull/65

## Implementation and source

Implementation commit `8858eaa`, based on current main `0180f4f`.
Production RTL differs only in `psram_buf_ctrl.v`: quad QPI Exit (`0xF5`)
precedes serial `0x66`, `0x99`, the reset wait, and `0x35` QPI entry. Spare
counter encodings are reused; there are no new state registers or host commands.
`source_manifest.sha256` matches every `src/` file at `8858eaa` exactly.
Staging preceded that commit, so the run provenance records base `0180f4f`;
the manifest pins the actual implementation input.

## Physical candidate

Canonical full P&R: job **10539**, unchanged `src/config/trouper_top.json`,
1675 × 1110 µm die, FD cells, `chipathon26`. Its extracted TT electrical
limits did not pass (24 slew / 6 capacitance violations), so it is not promoted.

Current sizing ECO: job **10571**, from the canonical pre-detail-route
checkpoint. Twenty-two existing drivers change to stronger masters of the same
function, adding **270.0096 µm²** (about 0.021% of standard-cell area).
Signal pin-to-net bindings are asserted unchanged. Other cells are temporarily
locked during detailed placement and restored before routing. The independent
DEF comparison in `local_placement_review.json` confirms exactly those twenty-two
components changed among 53,584; all other components retain master, status,
position and orientation. No source RTL, SDC, padding, density or die changes.

The additional sizing choices come from the full-net extracted TT audit in
job 10570 on predecessor 10567. `margin_selection.json` records every driver
at ≥80% of its cap/slew limit and the chosen same-function stronger master.
One already-maximum-drive `nor4_4` is retained with 15.3% capacitance margin;
it is nonviolating. `recipes/margins` reproduces that audit. The final candidate
must independently pass all extracted limits; the margin selection is not a waiver.


The accepted timing target for this test chip is **32 MHz at typical
`nom_tt_025C_3v30`**. SS is diagnostic. The post-flow controller requires TT
setup/hold to pass and TT slew/cap counts to be zero before submitting checks.
Extracted STA on job 10571 passes: TT setup +3.052 ns, hold +0.628 ns,
zero TT slew/cap violations. Flow FF setup +6.795 ns / hold +0.142 ns;
SS setup −24.882 ns / hold +1.833 ns (diagnostic). Full physical checks
and the new final artifacts remain pending. See `timing_summary.json`.

## Regression

Job **10540**: **17/17 pass** (startup 6, config settle 4, blind-operand
settle 2, QSPI ownership 1, PSRAM operations 4). Pin-level recovery passes
at divisors 1/2/4, including cold SPI, powered QPI across chip reset,
interrupted writes, and 38/76/152 initialization reset points.
See `regression/summary.json`, XML results and `pins.log`.

Only the current-main six MCP groups are retained. The blind-operand proof
requires Firmware Specification 3a: disable and drain blind mode before filter
changes, and never combine filter change with blind enable. RX_HOLD alone is
not sufficient. The current regression includes that protocol test.
Firmware owns the ≥150 µs PSRAM startup wait and quiescent debug procedure.
The real-device reset recovery and actual ASIC-board I/O margins still need
bench confirmation; the pin model and internal STA do not measure board delay.

## Reproduction and evidence

Host NFS paths (container roots are `/foss/designs` and `/foss/runs` under
`hqsub --project lora-mimo --image chipathon26`):

- Original input: `/srv/eda/designs/timothyn-dev/lora-mimo/psram_reset_main_20261216`.
- Base run: `/srv/eda/runs/timothyn-dev/lora-mimo/10539/pnr_psram_reset_main`.
- ECO seed and script: `/srv/eda/designs/timothyn-dev/lora-mimo/psram_reset_eco22_10539`.
- Candidate run: `/srv/eda/runs/timothyn-dev/lora-mimo/10571/eco_run`.
- Post-check input: `/srv/eda/designs/timothyn-dev/lora-mimo/pd/pnr_post_10571`.

`recipes/eco` records the exact seed hashes, initial state, environment and
repair scripts. The seed is the referenced base-run files mirrored at their
original relative paths plus the hashed source snapshot; large ODB/SPEF/SDF
files remain on NFS. Use the **LibreLane OpenROAD build**
(`/foss/tools/openroad-librelane/bin`) for both repair and resumed flow; the
image's generic OpenROAD writes an incompatible newer database schema.
`recipes/post` records the per-candidate bridge, guarded DRC, GLS/LVS,
negative-control, tile XOR/seam, MCP and min-FF scripts. The unchanged
reference tile is snapshot `2026-09-07T1200Z`. These are task-specific recipes;
when reproducing, assign new input/output directories and job IDs. The host
controller `rtl-test/scripts/run_psram_reset_main_post_host.py` stages fresh
candidate views and records all submitted IDs. It never promotes automatically.

Earlier job **10472** used a stale branch and is superseded. None of its
artifacts or passing checks is used for this current-main promotion. Failed
or electrically incomplete ECO candidates likewise cannot sign off `final/`.

## Result (job 10571)

TT setup +3.052 ns / hold +0.628 ns, zero TT slew/cap. Full guarded DRC (10578)
63/63, 0 violations; bridged LVS match + negative control, tile XOR 0 outside
A40, seam 12/12, nom_tt GLS 16/16 (10579); MCP audit PASS (10577, baseline
re-approved after logical-endpoint review); min_ff hold +0.13 ns and GLS 16/16
(10580). `final/` now holds the 10571 views with bridged GDS md5
`f1bff44a608315b3b68472da73d436d0`. Known gaps: FF 3 cap violations, SS 12 slew /
7 cap, SS setup -24.88 ns (diagnostic).
