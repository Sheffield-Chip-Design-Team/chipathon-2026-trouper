# Verification gap review, December 2026

Independent review of the signed-off `final/` layout (GDS md5 as in `final/README.md`) and of
the verification behind it. This branch adds tests, proofs and check scripts only. No file
under `src/` or `final/` is changed.

## What this branch adds

| Path | What it is | How to run |
|---|---|---|
| `cocotb/gap_ctrl`, `gap_psram_pins`, `gap_psram_trim`, `gap_sc`, `gap_tacc`, `gap_dec`, `gap_remod` | Tests for behaviour no existing test checked. Each was written to catch a planted RTL bug that survived the whole existing regression. All pass on the current RTL | `cocotb/run_gap_local.sh <suite>` or `make` in the suite folder |
| `cocotb/e2e_flow`, `e2e_extra`, `e2e_limits`, `e2e_headroom` | Firmware-flow tests on a new bench (`cocotb/hdl/tb_e2e.v`): a real LoRa packet on the IQ pins of four antennas, Z read over SPI, weights computed and committed, replay compared sample by sample. Reset-value detector settings (`SC_HITS_REQ=2`), SF7 to SF12, 125 and 250 kHz | same |
| `cocotb/gap_issues`, `gap_issues_sc` | Contract tests for the open issues below. Marked `expect_fail`: they fail on the current RTL and report an unexpected pass once fixed | same |
| `cocotb/hdl/psram_model_pins.v` | PSRAM model driven only by the chip's pins and the APS6404L datasheet. The existing `psram_model.v` takes its clock enable from inside the chip, so a dead `PSRAM_SCK` pad, wrong reset opcodes or an extra clock after a write all pass it | used by `gap_psram_pins` |
| `formal/review/` | Ten new proofs, two expected-fail proofs tied to issue 8, and one negative control. Three of the proofs (`mcp_*`) show which multicycle paths really are 3-clock. Properties over internal signals are pasted into a generated copy of the RTL by `gen.py`, so `src/` stays untouched | `formal/review/run.sh` |
| `formal/packet_ctrl_fsm_formal.sv` | +19 lines: every FSM state exits when its counter expires (no deadlock) | `formal/run_formal_both.sh` as before |
| `tools/signoff_checks/` | OpenSTA scripts: single-cycle paths hidden under the blanket multicycle exception, the re-modulator feedback loop, and a structural clock-domain-crossing list | `tools/signoff_checks/run.sh` (needs the routed `.odb` and `.spef`) |

`expect_fail` tests and `xfail` proofs each belong to one issue in the table below. When an
issue is fixed, drop the marker and move the test into a normal suite.

## Open issues

Severity is the risk to working silicon from the current `final/` layout.

| # | Severity | Issue | Evidence in this branch |
|---|---|---|---|
| 1 | Blocker | Layout is 1675 x 1110 um; the organisers' ACV block has been 1620 x 1110 um since 2026-11-06 | organisers' pad-ring tool run on this repo |
| 2 | High | The sign-off SDC gives a 3-clock budget to paths that are 1-clock in the RTL. Real typical slack on the decimator CIC comb is +1.77 ns, not the reported +3.05 ns; it fails by 29.7 ns at SS 125 C and 11.6 ns at SS -40 C | `tools/signoff_checks/sta_mcp_single_cycle.tcl`; `formal/review/mcp_*` prove the data operands are genuinely 3-clock, so only control and capture paths are affected |
| 3 | High | VSS Metal4 ring and its Via4 stack carry about 2.5x the DC current-density limit when current enters only at the six real pad landings; IR drop is 49 mV (VDD) + 44 mV (VSS), comparable to the remaining typical timing margin of issue 2 | PDN solve on the routed grid (not in this branch) |
| 4 | High | 32 MHz is not met at either slow corner. First path exercised after reset: the re-modulator's one-clock feedback loop, -13.4 ns at SS 125 C | `tools/signoff_checks/sta_remod_loop.tcl` |
| 5 | High (board) | `SPI_MISO_OE` is tied high, but System Architecture puts Trouper and the SX1302 on the same SPI0 bus (CS1 and CS0) | `src/top/trouper_top.v:379`, `planning/System Architecture.md` host SPI rows |
| 6 | Medium | `RESETB` reaches 5,008 core flops asynchronously with no synchroniser; release timing relative to `IQ_CLK` becomes a board requirement | `tools/signoff_checks/cdc_structural.tcl` |
| 7 | Medium | A `W_COMMIT` outside its packet (late host, or firmware reacting to the `TRAINING_DONE` of a noise window) write-locks the weight shadow: the next packet is combined with stale weights and `W_MISSED` stays 0 | `gap_issues`: `issue_idle_commit_must_not_lock_out_next_packet` |
| 8 | Medium | Both PSRAM proofs assume `buf_active` implies `packet_active`. The top-level glue breaks that for 2 clocks at every packet end, and a repo assertion fails once the real timing is modelled | `formal/review`: `glue_buf_active`, `psram_real_packet_end` |
| 9 | Low | `PACKET_STATUS.W_PENDING` stays 1 after an accepted commit and in IDLE | `gap_issues`: `issue_w_pending_clears_after_commit` |
| 10 | Low | `NOISE_READY` is raised although a lock pre-empted the noise window (`N_ACC` = 45 instead of 2048) when the lock lands 69 to 72 clocks after the drain starts | `gap_issues`: `issue_noise_ready_only_on_full_measurement` |
| 11 | Low | SPI burst address holds at 0x76 and 0x79 in both directions, so a config burst 0x77..0x7B never writes `PSRAM_RD_TRIM` or `REPLAY_BACKDATE` | `gap_issues`: `issue_burst_address_exemptions_are_directional` |
| 12 | Low | One captured sample is lost at the end of every replayed packet with `SAMPLE_SKIP` = 0 | `gap_issues`: `issue_no_capture_lost_at_packet_end` |
| 13 | Low | `PSRAM_RD_TRIM` 5 and 6 overrun the sample slot; Register Map and the `reg_bank` comment say 7 and up | `gap_issues`: `issue_rd_trim_5_and_6_as_documented`, `rd_trim_4_replays_cleanly` |
| 14 | Low | `SF_CFG` is stored unclamped (0 to 15); `SC_THR` bits 15:12 are ignored, so 0x1000 acts as threshold 0 | `gap_issues`: `issue_sf_cfg_out_of_range_rejected`; `gap_issues_sc` |
| 15 | Low | SPI read data crosses from the core clock to `SPI_SCK` with no synchroniser, and multi-byte values have no snapshot | `tools/signoff_checks/cdc_structural.tcl` (8 `iq2spi` endpoints) |
| 16 | Low | Detector and replay limits found by the firmware-flow tests: overlapping packets, `REPLAY_BACKDATE=3` on back-to-back packets, single-symbol false hits on noise with `SC_FILT=1` or near the level guard, late `timing_ref` with `SC_ANT_SEL=2` | `e2e_*` tests registered through `e2e_lib.known_fail` |
| 17 | Doc | Documentation errors (bring-up guide never releases `RX_HOLD`; weight formula in TRPR-WGN-005; BRINGUP register addresses; `W_VALID` and `PSRAM_STATUS[5]` descriptions; TRPR-SYS-015 vs the SDC) | by reading |

## Weaknesses in the existing verification (no single RTL defect)

- The `mcp_*_settle` suites for decimator, combiner, detector and accumulator restate the RTL enable; they cannot fail on a wrong multicycle exception (issue 2).
- `formal/spi_slave.sby` runs to depth 45; the first delivered transaction is at step 58, so its delivery assertions are vacuous at that bound. `formal/review/spi_e2e.sby` is unbounded.
- `cocotb/hdl/psram_model.v` is clocked from inside the chip and is 64 KB, so the SF11/SF12 lock scenarios alias the delay line to zero.
- Chip-level tests used `SC_HITS_REQ=0`, full combining only at SF7/250 kHz, and never computed weights from Z read over SPI.
- No functional test runs on the netlist in the repo flow.

## Results on this branch (macOS, Icarus 14, Verilator 5.054, cocotb 2.0.1, Yosys 0.62)

| Run | Result |
|---|---|
| `gap_*` suites (7) | 28 of 28 pass |
| `gap_issues`, `gap_issues_sc` | 8 fail as expected, 1 control passes |
| `formal/review/run.sh` | 10 pass, 2 fail as expected, negative control fails as it must |
| `formal/packet_ctrl_fsm` with the added properties | pass |
| `e2e_flow` | 113 tests: 107 pass, 6 known-limit tests fail as expected |
| `e2e_extra` | 49 tests: 47 pass, 2 fail as expected |
| `e2e_limits` | 36 tests: 31 pass, 5 fail as expected |
| `e2e_headroom` | 1 of 1 pass |
