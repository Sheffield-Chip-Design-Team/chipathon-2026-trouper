# Issue #82: test-bench weaknesses (2026-12-24)

No RTL or constraint changes. The chip is taped out (A40, job 9813).

## Full regression

`SUITE_GROUPS="all xfail"` on this branch (job 12873): every suite passes except the three `xfail` benches, which fail with the same messages and counts on `origin/main` (job 12919).

## PSRAM model

- `psram_model.v` (and the pin and e2e copies) now default to the real 8 MB, not 64 KB. All lock scenarios, including SF11/125, SF12/250 and SF12/125, still pass, now reading a true one-symbol delay.
- Violations are now `$fatal`: SIO/CE#/OE changing while SCK is high, and CE# rising without hold on the last used read nibble.
- The old CE#-hold message fired on every read (Open Risks #90). `psram_buf_ctrl` launches two nibbles past the last used one (one in the pad capture flop, one spare); the model now fails only when the spare is missing.
- Negative control (job 12878): re-introducing the #72 pattern in a scratch RTL copy, raising `CE_HOLD_CYCLES` to 2, and inverting the SCK condition each fail `trouper_top` (Verilator) and `padring_integration` (Icarus).

## Netlist test

`cocotb/netlist_gls` (group `gls`, also in `all`) runs the SF7/BW250 full-chain scenario on `final/nl` with zero-delay cells and `psram_model_pins.v`: lock, training, weights, remod, Z over SPI, no PSRAM pin violations. About 9 minutes (job 12876). Function only, not timing.

## Regression summary

The banner now says when the `xfail` benches (#64, #67, #84) did not run, and notes that a pass in `gap_*`/`e2e_*` can be an expected failure.

## PSRAM read-data hold

The signoff SDC has `set_input_delay -min 2.0`; the datasheet hold is 1.5 ns. Re-timed the job 9813 netlist and SPEF with the signoff SDC (`rtl-test/scripts/run_psram_read_hold_sta.sh`, job 12872; netlist md5 matches `final/nl`). Worst hold slack over min/nom/max RC, ns:

| Corner | -min 2.0 (signoff) | -min 1.5 (datasheet) | -min 0.0 |
|---|---:|---:|---:|
| ff, -40 C, 3.60 V | +1.85 | **+1.35** | -0.15 |
| tt, 25 C, 3.30 V | +2.31 | **+1.81** | +0.31 |
| ss, 125 C, 3.00 V | +3.49 | **+2.99** | +1.49 |

**Hold is met at 1.5 ns with no constraint change.** The run assumes zero pad and board delay. Both add to the data's arrival (SCK pad out, board out and back, SIO pad in), so they only add hold margin. No board trace numbers were used because none are needed for the hold direction.

The missing `set_load` affects output delays, not this input check.

## Left

- `packet_end_capture` (the #84 bench) fails all 64 cases at its own precondition, `packet_end did not exercise replay`, so it does not currently test #84. Same on `origin/main`; not changed here. Fixed 2026-12-25: the harness left `blind_en` unconnected (see Open Risks #84).
- `psram_model_e2e.v` still counts the old CE#-hold condition in `mon_hold_viol`, which nothing asserts on.
- `psram_model_pins.v` violations are still only printed, except in `netlist_gls`. `gap_psram_pins` raises them by rebooting the chip with the model already in QPI mode.
- The netlist test covers one SF/BW and one packet.
- Real-PSRAM bench confirmation of CE# and data hold.
