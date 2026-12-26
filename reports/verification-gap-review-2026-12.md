# Verification gap review, December 2026

Independent review of the taped-out A40 silicon (job 9813, taped out 2026-12-21; `main` at
95803ec) and of the verification behind it. This branch adds tests, proofs and check scripts
only. No file under `src/` or `final/` is changed.

The review started on the previous `main` (job 10571, not taped out) and every check was then
re-run on job 9813. All numbers below are for job 9813. Since the chip is fabricated, the open
issues are bring-up rules, firmware workarounds and input for a future revision.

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
| 1 | Withdrawn | Layout width versus the ACV block. Wrong: A40 stayed on the original 1675 um allocation and fits with 10 um clearance (issue #67, closed) | Taped-out GDS equals a streamout of `final/def` plus the twelve power bridges only; nothing outside the boundary |
| 2 | Low at typical, sets the slow-corner limit | The sign-off SDC gives a 3-clock budget to paths that are 1-clock in the RTL (the `int3` exclusion matches no net). With a 1-clock budget every one of them meets at typical with nominal wiring: worst +0.38 ns (`training_acc` arm `acc_start` -> `n_acc`, rare), decimator comb +4.37 ns. At typical with max-RC wiring the arm path is -0.80 ns (decimator comb +3.33 ns); the signed-off figure at that corner is +0.66 ns. An independent re-derivation reproduced all 18 numbers. Further single-cycle paths into the `Zpair*/Zdiag*` accumulators stay hidden behind the separate `tacc_accumulate` exception; all are positive at typical, worst -9.26 ns at SS 125 C. At SS 125 C the decimator comb is -23.98 ns and at SS -40 C -7.45 ns | `tools/signoff_checks/sta_mcp_single_cycle.tcl`; `formal/review/mcp_*` prove the data operands are genuinely 3-clock |
| 3 | High (lifetime) | VSS Metal4 ring carries 8.5 mA in a 5 um segment (2.54x the DC limit) and its Via4 stack 2.42x; VDD Via4 1.26x. IR drop with current entering at the real pad landings is 49 mV (VDD) + 45 mV (VSS); 89 mW, 27 mA at typical | PDN solve on the routed grid with activity from the taped-out netlist (not in this branch) |
| 4 | Known, accepted by the team | 32 MHz is not met at SS 3.0 V: flow WNS -29.37 ns at 125 C. The re-modulator loop is -6.37 ns at SS 125 C and meets at SS -40 C (+5.15 ns). Typical +1.75 ns, hold met at all corners. The team plans a raised rail for slow parts | `tools/signoff_checks/sta_remod_loop.tcl` |
| 5 | High (board) | `SPI_MISO_OE` is tied high, but System Architecture puts Trouper and the SX1302 on the same SPI0 bus (CS1 and CS0) | `src/top/trouper_top.v:379`, `planning/System Architecture.md` host SPI rows |
| 6 | Medium | `RESETB` reaches 5,038 core flops asynchronously (5,627 pins in all) with no synchroniser; release timing relative to `IQ_CLK` becomes a board requirement | `tools/signoff_checks/cdc_structural.tcl` |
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

## Results on job 9813 (macOS, Icarus 14, Verilator 5.054, cocotb 2.0.1, Yosys 0.62, OpenROAD, Magic, Netgen)

| Run | Result |
|---|---|
| Repo core regression on the taped-out RTL | 63 suites pass, clean |
| `gap_*` suites (7) | 27 of 27 pass |
| `gap_issues`, `gap_issues_sc` | 8 fail as expected, 1 control passes |
| `e2e_flow` / `e2e_extra` / `e2e_limits` / `e2e_headroom` | 113 / 49 / 36 / 1 tests, all as marked: 185 pass, 14 known-limit tests fail as expected |
| `formal/review/run.sh` | 10 pass, 2 fail as expected, negative control fails as it must |
| `formal/packet_ctrl_fsm` with the added properties | pass |
| Taped-out netlist in lockstep with the RTL, 32 suites x 2 start-up states | 73.0 million clocks. 58 runs with 0 mismatches. `bypass_e2e`, `psram_en_glitch` and `w_missed` differ because the test writes a register inside the RTL copy only |
| Logic equivalence, taped-out netlist vs RTL on `main` | equivalent, 5,667 flops paired (5 renamed: `u_sio_antN.a`, `active_mode`); gate, swapped-pin and RTL faults all caught |
| Sign-off steps re-run from `final/def` | Magic DRC 0, LVS 0 errors, XOR 0, antenna 0; typical setup +1.75 ns, hold +0.11 ns worst |
| Taped-out GDS vs streamout of `final/def` | identical except the twelve power bridges |
| Host SPI bench on the taped-out netlist with routed delays | 16 of 16 at typical, fast -40 C and slow 125 C |
| Whole packet replayed pin-for-pin into the taped-out netlist with routed delays (986,157 clocks, flops start random, every output compared with the RTL on every clock) | typical and fast -40 C: 0 mismatches, 0 of 5,568 SPI read bits wrong, 0 timing-check messages. Slow 125 C: 789,169 mismatches, 1,032 SPI read bits wrong, 153,838 timing-check messages (the 32 MHz slow-corner failure, #70). One SF/BW setting, one packet |
| Full KLayout rule deck on the taped-out GDS, 769 rule categories | five metal-density minimums on the stand-alone block, nothing else |
| Organisers' pad-ring and audit tool on the taped-out data | no errors, all 159 pins match by name |
| Code coverage of the core regression | line 97.1 %, branch 96.8 %, expression 97.8 %, toggle 94.1 % |

## Planted-bug campaign on the taped-out RTL

152 single-line bugs, each on the same statement as in the earlier campaign on job 10571 (a 153rd targeted the QPI-exit step, which the silicon does not have).

| Tests | Caught |
|---|---|
| Existing repo regression | 113 of 152 (74 %) |
| With the `gap_*` and `e2e_*` suites and `formal/review` proofs | 144 of 152 (95 %) |

The eight left:

- 304 (`reg_we` stretch), 306 (strobe chip-select gate), 518 (SCK gate when the host owns the bus): judged equivalent or unreachable in this design.
- 514 (`OVERFLOW` never set): the flag cannot fire, by argument rather than proof.
- 109 (noise drain wait), 110 (`sigma2_valid` at a simultaneous lock): change the point from which a lock spoils a noise window.
- 127 (SPI write on the enable phase), 133 (peer lock without idle-line check): change timing only, in ways no requirement covers.

Bug 516 (an extra PSRAM clock pulse per write) was only visible in a counter printed by the pin model; `t_write_burst_length` in `gap_psram_pins` now asserts on it.

Eleven further bugs were planted against the repo's own proofs. The proofs catch five. A simulation suite catches five of the other six. The last, `bringup_src` starting its tone divider at 1 instead of 0, is caught by nothing; it shifts the debug tone by one clock.

## Corrections (25 December 2026)

A second review of this report, on updated tools, found these statements wrong or too broad. The first three are
corrected in the text above.

| Statement | Correction |
|---|---|
| Core regression: 64 suites | 63 |
| `gap_*` suites: 28 tests | 27 |
| `RESETB` reaches 5,008 core flops | 5,038 with an asynchronous reset pin, 5,627 pins in all, on job 9813 |
| Planted bugs 109 and 110 are timing only | They change behaviour: the point from which a lock spoils a noise window |
| The existing regression catches 113 of 152 planted bugs | At least 113. The bugs were run against a subset of the suites |
| Gate-level replay covers one packet | Two packets, at one SF and bandwidth. The bench aligns all inputs to the core clock, so it does not test asynchronous crossings or PSRAM read timing |
| Known-limit tests "fail as expected" | They accepted any failure. Each now has to fail with its own recorded message (`cocotb/tests/known_issue.py`, `formal/review/run.sh`) |
| Accumulator check: discard Z at the rail | Not enough: a clamped cross term can come back into range. Discard if any diagonal is at or above `0x7FFFFF` |
