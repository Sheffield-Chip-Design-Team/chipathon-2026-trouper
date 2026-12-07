#!/bin/bash
set -uo pipefail
export DESIGN_ROOT=/foss/designs/risk84_trial_20261207_phaseflag_v2/fixed
OUT=${RUN_DIR:-/foss/runs}/risk84_checks
mkdir -p "$OUT"
export RUN_DIR="$OUT"
export SUITES="packet_end_capture replay_delay replay_data psram_ops qspi_owner sc_ant_sel noise_trig reg_reset_sweep trouper_top bypass_e2e trouper_capture"
export JOBS=4
bash "$DESIGN_ROOT/cocotb/run_toplevel_regression_sge.sh" > "$OUT/regression.log" 2>&1 &
suite_pid=$!
cd "$DESIGN_ROOT/formal"
sby -f -d "$OUT/formal" psram_buf_ctrl.sby > "$OUT/formal.log" 2>&1
formal_rc=$?
wait "$suite_pid"
suite_rc=$?
printf 'formal_rc=%s\nregression_rc=%s\n' "$formal_rc" "$suite_rc" | tee "$OUT/checks_status.txt"
if [ "$formal_rc" -ne 0 ] || [ "$suite_rc" -ne 0 ]; then exit 1; fi
