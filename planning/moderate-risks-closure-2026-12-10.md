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
| 9806 | B + `DRT_ANTENNA_REPAIR_JUMPER_ONLY` | running |
| 9807 | B + `RUN_HEURISTIC_DIODE_INSERTION`, threshold 280 µm | running |

Synthesised size is not a predictor of routability here: A (#87 removed) is
**+390** cells vs 9778, B is **−473**, the failing 9792 was +127.

### Variant B's antenna net

`psram_sio_out_c[2]` (u_psram → negedge pad-relaunch flop `_70629_/D`, 295 µm),
Metal2 partial ratio **463 / 400 (1.16×)**. DRT repair inserts a diode every
iteration but the violation is unchanged, i.e. the diode does not land on the
Metal2 segment charging the gate. Jobs 9806/9807 attack that segment directly.
If both fail: B with a single-net antenna waiver, or A + host watchdog.

## Waivers recorded (need user sign-off)

#77 trim ≥ 7 unclamped; #78(b,c) at `QPI_CLK_DIV > 1`; #79 placeholder board
delay on the PSRAM SIO hold check; #82 0.02 ns TT slew on one SPI read net.
#59 keep/remove decision owed. See the entries in `Open Risks.md`.

## Pre-existing observation (not from these changes)

`psram_model.v` reports `CE_HOLD_CYCLES VIOLATION` (CE# rises 0 cycles after
the last read nibble → modelled as a corrupted read) ~28.7k times per
`blind_mode` suite run, already present in job 9751. The suite still passes
bit-exact. Logged as Open Risks #90; check before the real-PSRAM bench.
