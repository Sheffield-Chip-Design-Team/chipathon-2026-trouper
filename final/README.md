# trouper_top — Final P&R Outputs

Curated outputs from **SGE job 10571**: canonical P&R **10539** on current
`main` (`0180f4f`) plus the QPI-Exit PSRAM reset-recovery RTL (`8858eaa`,
PR #65), followed by a **22-cell drive-strength sizing ECO** (10571) and the
out-of-flow signoff below. 1675 × 1110 µm A40 die, 53 606 std-cell instances,
73.5 % utilisation, 1.304 mm² std-cell area. Supersedes job 9813.

**Source.** Production RTL differs from `main` only in
`src/control/psram_buf_ctrl.v` (quad `0xF5` QPI Exit before serial `0x66`/`0x99`
reset and `0x35` QPI entry; no new state or registers). `src/config/` is
unchanged. The ECO changes only the drive strength of 22 existing cells
(+270.0 µm²); pin-to-net bindings are asserted unchanged, and a DEF diff shows
exactly those 22 of 53 584 components changed. Recipes, seed hashes and
selection data: `reports/psram-reset-final-2026-12-16/`. Job 10472 (stale
branch) is superseded and not used.

All out-of-flow gates ran on `hpretl/iic-osic-tools:chipathon26`.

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

`gds/trouper_top.gds` is the job-10571 streamout with the 12 A40 power bridges
inserted (`tools/build_a40_pdn_bridges.py`, SGE job 10586). The 12 Metal2
bridge fingers are clamped to `PR_bndry`: the cell bbox is exactly (0,0)-(1675,1110) um
and no layer has shapes outside the boundary (issue #101 review).

**md5 of `gds/trouper_top.gds`: `5a673fa9b711f85a73d2ae542dc23fa9`**

`gds/`, `def/`, `nl/`, `pnl/` and `spice/` are Git LFS objects.

## Signoff summary

Acceptance for this test chip is **32 MHz at typical (`nom_tt_025C_3v30`)**
plus hold; SS is diagnostic only (Open Risks #1/#40, #69).

| Check | Result |
|---|---:|
| Antenna violations | 0 nets / 0 pins |
| Route DRC / Magic DRC | 0 / 0 |
| LVS (flow) | 0 errors |
| XOR (GDS vs flow) | 0 differences |
| PDN power-grid violations | 0; worst IR drop 3.19 mV (0.10 %) |
| KLayout 63-table DRC (bridged GDS, job 10587) | 63/63 ran, 0 violations, guard PASS |
| TT setup / hold | **+3.052 ns / +0.628 ns**, TNS 0; TT slew/cap violations 0 / 0 |
| MCP scoped-exception audit (10577) | PASS, 6 groups synth + route; baseline re-approved |
| Host-SPI post-route GLS/SDF, nom_tt (10588) | PASS, 16/16 |
| Bridged-GDS LVS (10588) | Circuits match uniquely |
| …negative control (injected VDD↔VSS short) | Detected, as required |
| Tile XOR vs `SSCS_2026_01` `2026-09-07T1200Z` | 0 polygons changed outside A40 halo |
| Tile seam trace (10588) | 12/12 pass |
| `min_ff` hold STA + GLS (10580, diagnostic) | hold +0.13 ns; GLS PASS 16/16 |

**MCP baseline.** Synthesis renamed anonymous cells, so the endpoint names in
`mcp_audit_baseline.json` were re-approved after
`reports/psram-reset-final-2026-12-16/recipes/review_mcp_endpoints.py`
confirmed identical through-nets and logical register (Q-net) endpoints versus
the 9813 baseline for all six groups.

## Post-P&R timing (flow STA)

| Corner | Setup WNS | Setup TNS | Hold WS |
|---|---:|---:|---:|
| `nom_tt_025C_3v30` | +3.052 ns | 0 | +0.628 ns |
| `max_ff_n40C_3v60` | +6.795 ns | 0 | +0.142 ns |
| `max_ss_125C_3v00` | **−24.882 ns** | −4768.5 ns | +1.833 ns |

**SS note.** The −24.88 ns flow figure uses the trimmed signoff SDC
(`pnr_32m_scoped_v25_b6_signoff.sdc`, 6 multicycle groups; 20 exceptions are
commented out as `TRIM-TT` because typical does not need them). 9813's
−16.47 ns came from the older SDC with all exceptions, so the two flow numbers
are not comparable. Same-SDC A/B on the max-RC SPEF (jobs 10583/10584):

| SDC | Netlist | SS 3.0 V setup | SS 4.5 V setup | TT setup |
|---|---|---:|---:|---:|
| Trimmed signoff | 9813 | −29.37 ns | −7.36 ns | +0.66 ns |
| Trimmed signoff | **10571** | −24.88 ns | −4.57 ns | +2.64 ns |
| All 32 exceptions restored | 9813 | −16.43 ns | +1.01 ns | +6.78 ns |
| All 32 exceptions restored | **10571** | −17.64 ns | +0.48 ns | +5.60 ns |

Under the trimmed SDC 10571 is better than 9813 at every corner. With all
exceptions restored it is ~1.2 ns worse at SS 3.0 V (+0.48 vs +1.01 ns at
4.5 V) and SS TNS is ~3x worse (−2365 vs −707 ns), consistent with a fresh
placement; not traced. The worst trimmed-SDC SS path is `rb_sf_cfg[2]` → ~35-gate
shift/add cone → `u_tacc.blk_next[]`, a packet-active write-gated arc whose
exception (`tacc_qs`, SDC line 311) is one of the trimmed ones. Cell sizing
cannot close it. SS stays diagnostic under the TT-only target; recipe inputs
are in `pd/ss_recheck_10571/` on NFS.

## Known gaps (carried, not signed off)

- **SS setup** −24.88 ns / −4768.5 ns under the trimmed SDC (−17.64 ns with all exceptions restored; see SS note). Context only, #1/#40/#69.
- **Max slew / max cap**, flow STA (violating pins):

  | Corner | Max slew | Max cap |
  |---|---:|---:|
  | `nom_tt_025C_3v30` | 0 | 0 |
  | `max_ff_n40C_3v60` | 0 | 3 |
  | `max_ss_125C_3v00` | 12 | 7 |

  TT is clean. FF cap violations are small (worst −0.021 pF on `_46849_/ZN`,
  next −0.003 pF); they are in the PSRAM/readback logic. SS is worse than 9813
  (7/3 at SS, 1 at FF). Open Risk #82; not waived.
- Assembled-die device LVS is integrator scope (Open Risk #53). Real-PSRAM
  reset recovery and board I/O margins need bench confirmation.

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
