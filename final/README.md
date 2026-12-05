# trouper_top — Final P&R Outputs

Curated P&R outputs from **SGE job 8671**
(`pnr_a40_scclr_fix`, 2026-11-21), produced from the canonical
`src/config/trouper_top.json` (`CTS_APPLY_NDR=none`, `MAX_WIRE_LENGTH` 450,
signoff SDC v33) on the 1675 × 1110 µm A40 die. They supersede the job-5861
collateral.

The run's `src/config/` is byte-identical to `main`, and so is its RTL apart
from comments: `sc_detector.v` matches exactly, and the other four differing
files (`training_acc.v`, `psram_buf_ctrl.v`, `sd_remod.v`, `trouper_top.v`)
differ only in the comment cleanup of `5d5f455`, which landed after the run.
Since 5861 it adds one RTL change: `sc_detector` keeps `iq_inc_pending` across
`sc_clr` (`bc6c73d`, PR #59), which fixes `timing_ref` drifting by one sample
count per packet.

All out-of-flow gates below ran on `hpretl/iic-osic-tools:chipathon26`
(asserted per job in its `manifest.json` `tool_image`).

## PDN-bridge routing keepout (`src/config/pdn_cfg.tcl`)

Two `create_obstruction` boxes on **Metal2 + Metal3 only** (`-except_pg`),
guarded on `DIE_AREA`, over the north-VDD and west-VSS A40 PDN-bridge landing
zones (`x[1330,1405] y[1094,1110]`, `x[0,8] y[4,82]` µm).

`tools/build_a40_pdn_bridges.py` inserts the 12 bridges into the GDS by fixed
absolute coordinates with no awareness of the routed result. On job 5650 the
router had run three long/high-fanout **signal** nets (`_20360_`, `_20338_`,
`_18690_`) through the north bridge via-enclosure band → 12× M3.2a + 4× V2.1
in the guarded 63-table KLayout DRC (job 5653).

Two earlier keepout attempts failed and are recorded so they are not retried:

- **M2–M5 obstruction** (job 5674): blocks PG routing too, which **cut
  Trouper's own PDN** where the bridges tap in — the VDD M5 north ring lost
  `x[1329.5,1405.5]` and the VSS M4 west ring `y[4,82.3]`, leaving the
  post-flow bridges electrically floating. LVS runs on the base streamout,
  not the bridged GDS, so it never caught it.
- **M2–M5 obstruction + `-except_pg`** (job 5681): the signal router honours
  except-pg, but the PDN generator (`add_pdn_ring` / `add_pdn_stripe`) carves
  around **any** obstruction regardless of the flag — ring still cut.

**M2/M3-only** (unchanged since job 5682) evicts signal M3/via2 from the
bridge zones while leaving M4/M5 free for the core ring. **Re-verified on job
8671's routed DEF:** VDD M5 north ring one continuous segment
`x[8.12, 1666.84]`, VSS M4 west ring one segment `y[1.68, 1107.68]`, and
**zero signal M2–M5 wires in either bridge zone**. As a negative control, the
same parser run on a mid-die box of the same size finds signal M2/M3/M4 wires.

## GDS

`gds/trouper_top.gds` is the job-8671 flow streamout with the 12 A40 power
bridges inserted (`tools/build_a40_pdn_bridges.py`, unchanged; SGE job 9489).
Adds geometry only — every standard-cell/macro coordinate is preserved. Layer
deltas top-cell: M2 +24, Via2 +1152, M3 +24, Via3 +1152, M4 +18, Via4 +576,
M5 +6 (identical to every previous promote).

**md5 of `gds/trouper_top.gds`: `f02069fde1e7613d2a2aa305069709b7`**
(streamout `d09ec38fa3794d828e55f268229adfad`).

## KLayout 63-table DRC — job 9492

Full guarded run (`rtl-test/scripts/klayout_drc_guarded.sh`, per-job copy)
against the exact bridged GDS above (md5 `f02069fd…`, staged and checked before
submit). **63/63 tables ran, 0 violations** — `reports missing 0`,
`truncated 0`, `exceptions 0`, `RESULT: PASS`, guard exit 0.

Every pnr-post job for this promote (9489–9493) was submitted with
`--image chipathon26`. `run_mcp_audit.sh` calls `hqsub` itself without that
flag, so it ran behind a PATH shim that adds it.

## Signoff summary

| Check | Result |
|---|---:|
| Antenna violations | 0 nets / 0 pins |
| Route DRC | 0 |
| Magic DRC | 0 |
| LVS (flow, base streamout / DEF) | 0 errors; circuits match uniquely |
| XOR (GDS vs flow) | 0 differences |
| PDN power-grid violations | 0 (VDD, VSS); worst IR drop 1.76 mV (0.05 %) |
| KLayout 63-table DRC (bridged GDS, job 9492) | 63/63 ran, 0 violations |
| Hold (flow STA corners) | MET (WNS 0, TNS 0); worst slack +0.123 ns at `max_ff` |
| MCP scoped-exception audit (synth 9490 + route 9493) | PASS — 14 groups each; baseline re-approved (see below) |
| Host-SPI post-route GLS/SDF (nom_tt, job 9491) | PASS |

**MCP baseline re-approval.** Both stages first failed "resolved MCP object
set changed". I reviewed this before running `--update-baseline`. In all 14
groups, in both stages, the setup/hold multipliers, `-through` object lists
and endpoint counts match the job-5861 baseline exactly (`sc_quasi_static`:
6 throughs, 289 endpoints, unchanged). Every anonymised `_NNNNN_` endpoint
moved by the same −126. That is netlist renumbering; no arc was added or
dropped. The baseline was re-approved from the exact evidence reviewed.

**GLS (job 9491)** — netlist md5 `6ed30f00…`, nom_tt SDF `cf4726d9…`: reset
release, CHIP_ID `0xA7` / CHIP_REV `0x01`, MISO low after read, min-CS-hold
write + readback, min CS-high gap, 8-byte W-bank burst + auto-inc readback,
read-byte snapshot stability — all pass, 0 failures.

## Post-P&R timing

| Corner | Setup WNS | Setup TNS | Hold WS |
|---|---:|---:|---:|
| `nom_tt_025C_3v30` | +4.969 ns | 0 | +0.601 ns |
| `max_ff_n40C_3v60` | +8.115 ns | 0 | +0.123 ns |
| `max_ss_125C_3v00` | **−15.882 ns** | −1181.5 ns | +1.774 ns |

The `max_ss_125C_3v00` corner is the FD 5 V-cell voltage problem (#1/#40),
pursued as a waiver — not a closure claim. The worst SS path is still in
`u_remod` (CIFF3): `u_remod.term_step[3]` → `u_remod.interp_q[5]`.

## Extended checks (re-run on job 8671)

These four checks were last run on job 5682 and owed since. All were re-run
on 8671 with the same recipes (5732/5733, 5719, 5687, 5742), adapted only for
paths, all on `chipathon26`:

| Check | Job | Result |
|---|---|---|
| **Bridged-GDS LVS**: Magic extraction from the bridged GDS (md5 `f02069fd…`), std cells LEF-abstracted, netgen `-blackbox` vs `pnl/trouper_top.pnl.v` | 9494 | **Circuits match uniquely**, 40962 devices / 40968 nets on both sides |
| …negative control: same recipe on a copy with an M1 VDD↔VSS short injected at x=800 µm, y[500,545] | 9495 | Fails as it must: "Ports VSS and VDD are electrically shorted", net-count mismatch, "Netlists do not match" |
| **A40 tile seam trace**: swap the bridged A40 into `SSCS_2026_01` (snapshot `2026-09-07T1200Z`, newer than the v6 tile 5719 used), XOR, then KLayout connectivity trace | 9496 | XOR: 0 polygons changed outside the A40 halo on any layer (cont…m5). Trace: all 12 checks pass, and the report is field-for-field identical to 5719. Core VDD/VSS reach chip `A40_VDD`/shared VSS, VDD ≠ VSS, no foreign labels on either rail, all 12 bridge stacks on-net, 25 signal pads checked with no rail short |
| **Standalone `min_ff` hold STA**: `ff_n40C_3v60` liberty + min-RC SPEF + ODB, plus host-SPI GLS at that SDF (`MINIMUM`) | 9497 | Hold worst slack **+0.12 ns**, TNS 0 (5682: +0.12 ns). GLS at min_ff: PASS, all markers |
| **SS at the raised rail**: `honest_sta.tcl` with max SPEF + signoff SDC v25_b6 | 9498 | `ss_125C_3v00`: WNS −15.72 ns / TNS −1165.3 ns. **`ss_125C_4v50`: WNS +1.30 ns, TNS 0**, hold +0.91 ns. 5682 had +3.39 ns, so margin at 4.5 V is down 2.1 ns |

The tile seam trace's two hard-coded single-point pad probes
(`dvdd_pad_probe`/`dvss_pad_probe`) land on the opposite rail. That is the
same probe-placement artifact as in 5719, documented in the SSCS_2026
`a40_lvs_selfcheck/SEAM_RESULT.md`. The authoritative short test is the
net-identity check, which passes.

Assembled-die device LVS of the full tile is still integrator scope (Open
Risk #53).

## Known gaps (carried, not signed off)

- **SS setup WNS/TNS** at `max_ss_125C_3v00`: −15.88 ns / −1181.5 ns,
  **better than 5861's −19.06 ns / −1199.1 ns** but still short of 5682's
  −12.90 ns. The `sc_detector` change is tiny, so treat the +3.2 ns as P&R
  run-to-run variation, not an RTL win. The worst path is `u_remod`. The #1/#40
  voltage waiver applies, and SS closes at 4.5 V with +1.30 ns (job 9498),
  less margin than 5682's +3.39 ns.
- **Max slew / max cap**, flow STA (violating pins):

  | Corner | Max slew | Max cap |
  |---|---:|---:|
  | `nom_tt_025C_3v30` | 4 | 1 |
  | `max_ff_n40C_3v60` | 4 | 2 |
  | `max_ss_125C_3v00` | 10 | 4 |

  Same class as on 5861, but the worst slew is now worse. The worst offenders
  are still the `reg_bank` SPI read mux feeding `u_spi.miso_shreg`: an
  `aoi222_1` into `miso_shreg[6]` and a `nor4_1` into `miso_shreg[3]`. Worst
  slew is −3.48 ns at nom_tt and −11.42 ns at SS, up from −1.06 / −6.13 ns on
  5861. At SS only, there are also a `nor3_1`/`aoi22_1` pair into
  `miso_shreg[1]` (−1.04 / −0.50 ns) and an `xor3_1` in the `training_acc`
  `Zpair_i[*][6]` accumulator cone (−1.29 ns, in the `tacc_accumulate` MCP
  group). Every violator has fanout 1, so these are long-wire slews. This is
  Open Risk #82. The read mux is a 2 MHz SPI-domain path with ample setup
  margin, but the DRV is not waived.

## Contents

| Path | Contents |
|---|---|
| `gds/`, `def/`, `lef/` | Final layout (bridged GDS), routed DEF, abstract view |
| `nl/`, `pnl/`, `spice/`, `vh/`, `json_h/` | Post-layout netlist views |
| `sdc/trouper_top.sdc` | Flow-emitted SDC, including the 2 MHz SPI clock |
| `lib/<corner>/` | Per-corner timing libraries |
| `reports/sta/` | Post-P&R STA reports for all three corners |
| `reports/drc/`, `reports/lvs/`, `reports/irdrop/` | Flow signoff reports (base streamout / DEF) |
| `metrics.json`, `metrics.csv` | Full flow metrics |
| `render/trouper_top.png` | Layout render |

Regenerable `spef/`, `sdf/`, `odb/`, `mag/`, `mag_gds/`, `klayout_gds/`
outputs stay with the P&R run on NFS. `gds/` and `def/` are ordinary Git
blobs, not Git LFS objects.
