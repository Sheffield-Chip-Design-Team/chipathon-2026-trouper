# Moderate Open Risks closure — 2026-12-10

Branch chain: `explore/sc-prefilter` → `fix/moderate-risks` → `fix/moderate-risks-b`
(the candidate). Signoff target is **nom_tt + hold at all corners**; SS is
context only (test chip).

## RTL fixes (all on `fix/moderate-risks-b`)

| Risk | Fix | Directed test (`cocotb/moderate_risks`) |
|---|---|---|
| #85 | `sc_clr \|= packet_active && !sc_lock` — no second lock after a mid-packet `RX_HOLD` release | `test_rx_hold_release_mid_packet_no_relock` |
| #86 | `del_rdy` re-arms on `!psram_en` | `test_psram_en_toggle_rearms_del_rdy` |
| #76 / #78a | `del_read_done_now` anchored on `sub==46 && qpi_step` | `test_first_del_valid_pair_is_real` |
| #77 | 0x7A write-gated `!packet_active`; mid-packet 0x77/0x78/0x7A/0x7B writes set `CFG_WR_REJECTED` | (reg_bank suites) |
| #87 | Window kept as `acc_start` + 18-bit `acc_len`; modular, wrap-safe offset test; no 32-bit end adder | `test_noise_window_across_counter_wrap`, `test_blind_blocks_across_counter_wrap` |

Every directed test fails on the pre-fix RTL (jobs 9788, 9804) and passes on
variant B (jobs 9805, 9798). Variant B: 63-suite regression (core + padring)
clean (job 9798); formal 5/5 PASS on the same fixes with the original #87
(job 9791 — `training_acc` has no formal harness, so #87's form does not
affect it).

## Why #87 cannot simply be rolled back

`test_blind_blocks_across_counter_wrap` (job 9804) on the rollback (variant A):
the blind block straddling the 2^32 wrap never sets `training_done`, so
`blk_rearm` (needs `!armed || training_done`) never fires and **blind combining
stalls permanently** until `BLIND_EN` is toggled. Blind blocks tile time
(8-symbol window + 1-symbol gap), so ~89 % of wraps (every 2.39 h) hit this.
In packet mode the same bug is transient: one packet per wrap at most degrades
to W_MISSED bypass. Variant A is therefore only acceptable with a host-side
watchdog (toggle `BLIND_EN` when no block completes) as a firmware waiver.

## P&R history (A40 1675 × 1110, FD cells)

| Job | RTL / config | Result |
|---|---|---|
| 9778 | baseline (prefilter + SC_THR 0x0100), no moderate fixes | clean; TT +4.88 / hold +0.59 ns |
| 9792 | all fixes, #87 as 32-bit modular compare | **GRT-0116** at post-GRT resizer (overflow 345) |
| 9794 | 9792 + `GRT_RESIZER_SETUP_MAX_BUFFER_PCT` 20 | GRT-0116 again |
| 9795 | 9792 + `GRT_ALLOW_CONGESTION` | routes, but TT **−4.95 ns**, slew/cap 26/14 — rejected |
| 9796 | **A**: #87 rolled back | clean; TT +4.51 / +0.56 ns, 0 antenna |
| 9797 | **B**: #87 as `acc_len` | DRC/LVS/XOR 0, TT +5.45 / +0.62 ns, area −18k µm², **1 antenna net** |
| 9800 | B + `DRT_ANTENNA_REPAIR_ITERS` 5 | same antenna net |
| 9801 | B + iters 5 + `DRT_ANTENNA_REPAIR_MARGIN` 20 | same antenna net |
| 9806 | B + `DRT_ANTENNA_REPAIR_JUMPER_ONLY` | worse: 5 antenna nets (worst 1.62×) |
| 9807 | B + `RUN_HEURISTIC_DIODE_INSERTION`, threshold 280 µm | **DPL-0036** (diodes fail to legalize) |
| 9810 | B + 2× don't-touch `buf_2` per SIO bit, unpinned | **RSZ-3006**: placer put the pair at opposite ends (460 µm middle net); don't-touch blocks wire-length repair |
| **9813** | **B + one `buf_4` per SIO bit pinned at the pad (`MANUAL_GLOBAL_PLACEMENTS`)** | **CANDIDATE**: DRC/LVS/XOR/antenna 0; TT +4.34 / hold +0.58 ns, TT slew/cap 0/0; worst hold +0.108 ns; util 74.3 % |

Synthesised size is not a predictor of routability here: A (#87 removed) is
**+390** cells vs 9778, B is **−473**, the failing 9792 was +127.

### Variant B's antenna net — FIXED in RTL (job 9813)

`psram_sio_out_c[2]` (u_psram `sio_out` flop → negedge pad-relaunch flop
`_70629_/D`) was routed as one ~255 µm Metal2 trunk straight onto the
`dffnrnq` D gate (0.614 µm²): Metal2 partial ratio **463 / 400 (1.16×)**. DRT's
diodes sat behind a Metal3 hop, so no repair setting could reach it
(9800/9801/9806/9807).

Fix (`trouper_top.v` `u_sio_ant0..3`, ASIC-only under `TROUPER_ASIC_CELLS`):
one `buf_4` (input gate 2.204 µm², 3.6×) per SIO bit, pinned ~37 µm below each
`PSRAM_SIO_n_OUT` pin, so the long core→pad net always ends on the larger gate.
Sims/FPGA/formal see a plain wire (smoke job 9811: moderate_risks,
padring_integration, psram_en_glitch, blind_mode all pass).
`Odb.ManualGlobalPlacement` runs *after* `RepairDesignPostGPL` (step 33) in
LibreLane 3.0.2, so wire-length repair can add its own buffers first; harmless.
No don't-touch on the cells (9810). TT setup −1.1 ns vs 9797 (still +4.34);
SS slew/cap 7/3 (context only); one FF max-cap −0.0035 pF on unrelated
`_39781_/ZN` (FF only, not TT).

## Waivers recorded (need user sign-off)

#77 trim ≥ 7 unclamped; #78(b,c) at `QPI_CLK_DIV > 1`; #79 placeholder board
delay on the PSRAM SIO hold check; #82 0.02 ns TT slew on one SPI read net.
#59 keep/remove decision owed. See the entries in `Open Risks.md`.

## Pre-existing observation (not from these changes)

`psram_model.v` reports `CE_HOLD_CYCLES VIOLATION` (CE# rises 0 cycles after
the last read nibble → modelled as a corrupted read) ~28.7k times per
`blind_mode` suite run, already present in job 9751. The suite still passes
bit-exact. Logged as Open Risks #90; check before the real-PSRAM bench.
