# trouper_top — Final P&R Outputs

> **This is the taped-out A40 silicon: job 9813, taped out 21 December 2026.**
> - `gds/trouper_top.gds` is the organiser's taped-out copy, from
>   [sscs-chipathon-2026#101](https://github.com/sscs-ose/sscs-chipathon-2026/issues/101)
>   (`A40.final.tgz`, 2026-12-18). The organiser edited our GDS to pass their
>   audit, DRC and LVS. Its md5 is `ea6adee5e0c4bc91bf17c253a541b28b`; the GDS md5 further down
>   is our flow streamout. Everything else here is from our job 9813 run, and
>   the gate counts, hashes and check results below describe that run.
> - The netlist was built from `b049ddd`; tag `tapeout-a40-9813` marks the
>   commit that recorded it.
> - `src/config/` was edited after this netlist was built (blind-mode operand
>   constraint in the two SDC files).
> - **No PSRAM reset recovery.** After a chip-only reset with the PSRAM still
>   powered, power-cycle the PSRAM (simplest: the whole board), release chip
>   reset, wait at least 150 µs, then set `PSRAM_EN`.
> - The PSRAM fix and job 10571 are on branch `post-tapeout`.

Curated P&R outputs from **SGE job 9813**
(`pnr_a40_moderate_v2c_pin`, 2026-12-10), on the 1675 × 1110 µm A40 die:
128 355 instances, 74.3 % utilisation, 1.317 mm² standard-cell area. They
supersede the job-8671 collateral.

**Source.** RTL and `src/config/` at `b049ddd` on `fix/moderate-risks-b`.
Since 8671 that adds blind block combining (`BLIND_EN`/`TACC_FILT`,
`f7cb444`/`22e97a7`), the exploratory SC_FILT prefilter (`b59d728`), the
moderate Open Risks RTL fixes #85/#86/#87/#76/#77 (`884a955`, `7704b42`),
and four pad-pinned `buf_4` antenna buffers on the PSRAM SIO outputs
(`b049ddd`, antenna 0). The later commit `5b9cac2` instantiates those
buffers directly instead of through a wrapper; this netlist still has the
wrapper names (`\u_sio_antN.antsplit`). Logic is identical.

All out-of-flow gates below ran on `hpretl/iic-osic-tools:chipathon26`.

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
9813's routed DEF** (see Extended checks): VDD M5 north ring one continuous segment
`x[8.12, 1666.84]`, VSS M4 west ring one segment `y[1.68, 1107.68]`, and
**zero signal M2–M5 wires in either bridge zone**. As a negative control, the
same parser run on a mid-die box of the same size finds signal M2/M3/M4 wires.

## GDS

`gds/trouper_top.gds` is the job-9813 flow streamout (md5
`9d3833c41ca6183a3c567a825042755b`) with the 12 A40 power bridges inserted
(`tools/build_a40_pdn_bridges.py`, unchanged; SGE job 9815). Adds geometry
only. Layer deltas top-cell: M2 +24, Via2 +1152, M3 +24, Via3 +1152, M4 +18,
Via4 +576, M5 +6 (identical to every previous promote).

**md5 of `gds/trouper_top.gds`: `5e92a3db2723b1a4e3a0404c688dab4c`**

From this promote on, `gds/`, `def/`, `nl/`, `pnl/` and `spice/` are stored
in Git LFS (`.gitattributes`); earlier `final/` versions are plain Git blobs.

## KLayout 63-table DRC — job 9819

Full guarded run (`rtl-test/scripts/klayout_drc_guarded.sh`, per-job copy)
against the exact bridged GDS above. **63/63 tables ran, 0 violations** —
`reports missing 0`, `truncated 0`, `exceptions 0`, `RESULT: PASS`, guard
exit 0.

## Signoff summary

Signoff target is TT setup + hold at all corners; SS is context only
(Open Risks #1/#40).

| Check | Result |
|---|---:|
| Antenna violations | 0 nets / 0 pins |
| Route DRC | 0 |
| Magic DRC | 0 |
| LVS (flow, base streamout / DEF) | 0 errors |
| XOR (GDS vs flow) | 0 differences |
| PDN power-grid violations | 0 (VDD, VSS); worst IR drop 1.81 mV (0.05 %) |
| KLayout 63-table DRC (bridged GDS, job 9819) | 63/63 ran, 0 violations |
| Hold (flow STA corners) | MET (TNS 0); worst slack +0.108 ns at `max_ff` |
| TT setup, signoff SDC v34 (9 corners, job 9835) | MET; nom/min/max-RC TT +1.75 / +2.67 / +0.66 ns |
| MCP scoped-exception audit (synth 9837 + route 9838) | PASS — 6 groups each; baseline re-approved |
| Host-SPI post-route GLS/SDF (job 9822) | PASS at nom_tt and max_ff, 16/16 checks each |

**Signoff SDC v34.** The signoff SDC now keeps only the six multicycle
groups TT needs (`paced_dsp`, `tacc_accumulate`, `timing_ref_hits`,
`timing_ref_config`, `training_operand`, `pcfsm_quasi_static`); the other
ten are checked single-cycle. The flow STA in `metrics.json` and
`reports/sta/` ran with the earlier full-exception SDC (v33); the v34
numbers come from the 9-corner re-run on this netlist and SPEFs. The needed
set is route-dependent, so re-run that check on any future promote (Open
Risks #43).

**GLS (job 9822).** Run on a copy of this netlist with the four escaped
`\u_sio_antN.antsplit` names renamed to `u_sio_antN_antsplit`, because
iverilog SDF annotation crashes on escaped dotted names (job 9817). The
rename was diffed to touch only those names. Netlist md5 `24172566…`, SDFs
nom_tt `049ed6c8…`, max_ff `3babf095…`. Reset release, CHIP_ID `0xA7` /
CHIP_REV `0x01`, MISO low after read, min-CS-hold write + readback, min
CS-high gap, 8-byte W-bank burst + auto-inc readback, read-byte snapshot
stability — all pass at both corners.

## Post-P&R timing (flow STA, SDC v33)

| Corner | Setup WNS | Setup TNS | Hold WS |
|---|---:|---:|---:|
| `nom_tt_025C_3v30` | +4.343 ns | 0 | +0.580 ns |
| `max_ff_n40C_3v60` | +7.696 ns | 0 | +0.108 ns |
| `max_ss_125C_3v00` | **−16.469 ns** | −720.9 ns | +1.735 ns |

8671 had +4.969 / +8.115 / −15.882 ns. The SS corner is the FD 5 V-cell
voltage problem (#1/#40), context only. The worst SS path is still in
`u_remod`: `u_remod.term_step[2]` → `u_remod.interp_i[4]`.

## Extended checks (re-run on job 9813)

Same recipes as the 8671 runs (jobs 9494–9498), adapted only for paths, all
on `chipathon26`:

| Check | Job | Result |
|---|---|---|
| **Bridged-GDS LVS**: Magic extraction from the bridged GDS (md5 `5e92a3db…`), std cells LEF-abstracted, netgen `-blackbox` vs `pnl/trouper_top.pnl.v` | 9839 | **Circuits match uniquely**, 41688 devices / 41692 nets on both sides |
| …negative control: same recipe on a copy with an M1 VDD↔VSS short injected at x=800 µm, y[500,545] | 9840 | Fails as it must: "Ports VSS and VDD are electrically shorted", "Netlists do not match" |
| **A40 tile seam trace**: swap the bridged A40 into `SSCS_2026_01` (snapshot `2026-09-07T1200Z`), XOR, then KLayout connectivity trace | 9841 | XOR: 0 polygons changed outside the A40 halo on any layer (cont…m5). Trace: all 12 checks pass, verdict PASS. Core VDD/VSS reach chip `A40_VDD`/shared VSS, VDD ≠ VSS, all 12 bridge stacks on-net, 25 signal pads checked with no rail short |
| **Standalone `min_ff` hold STA**: `ff_n40C_3v60` liberty + min-RC SPEF + ODB, plus host-SPI GLS at that SDF (`MINIMUM`) | 9842 | Hold worst slack **+0.11 ns**, TNS 0 (8671: +0.12 ns). GLS at min_ff: PASS, 16/16 (same renamed-instance copy as job 9822; the 130 SDF "could not find net" warnings match 8671's run exactly) |
| **SS at the raised rail**: `honest_sta.tcl` with max SPEF + signoff SDC v33 | 9844 | `ss_125C_3v00` control: WNS −16.43 ns / TNS −706.7 ns. **`ss_125C_4v50`: WNS +1.01 ns, TNS 0**, hold +0.89 ns (8671: +1.30 ns) |
| **Bridge keepout on the routed DEF** | — | Zero signal M2–M5 wires in either bridge zone (a same-size mid-die control box finds 207 segments). VDD M5 north ring one segment `x[8.12, 1666.84]`, VSS M4 west ring one segment `y[1.68, 1107.68]` — identical to 8671 |

Job 9842 prints `EXIT 1` because the script's last command `head`s a
`sdf_annotate.log` that the harness never writes; the 8671 run has the same
tail. Assembled-die device LVS of the full tile is integrator scope (Open
Risk #53).

## Known gaps (carried, not signed off)

- **SS setup** at `max_ss_125C_3v00`: −16.47 ns / −720.9 ns (8671:
  −15.88 / −1181.5 ns). Context only under the #1/#40 voltage waiver.
- **Max slew / max cap**, flow STA (violating pins):

  | Corner | Max slew | Max cap |
  |---|---:|---:|
  | `nom_tt_025C_3v30` | 0 | 0 |
  | `max_ff_n40C_3v60` | 0 | 1 |
  | `max_ss_125C_3v00` | 7 | 3 |

  TT is clean (8671 had 4 / 1). The worst offender is still the `reg_bank`
  SPI read mux: an `aoi211_1` on `Zpair_i[5][16]` readback, −0.0035 pF cap
  at FF and −2.29 ns slew / −0.024 pF at SS. Other SS violators are a
  `nor4_1` into `u_psram` state logic (−0.78 ns) and a `nor4_1` in the
  read mux (−0.16 ns). Open Risk #82; not waived.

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
outputs stay with the P&R run on NFS. `gds/`, `def/`, `nl/`, `pnl/` and
`spice/` are Git LFS objects.
