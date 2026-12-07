#!/bin/bash
set -euo pipefail
INPUT=/foss/designs/risk84_trial_20261207_phaseflag_v2
OUT=${RUN_DIR:-/foss/runs}/capture_entry_early
mkdir -p "$OUT"
cd "$OUT"
make -f "$INPUT/fixed/cocotb/packet_end_capture/Makefile" DESIGN_ROOT="$INPUT/fixed" PYTHONPATH="$INPUT/entry_early/tests" SIM_BUILD="$OUT/build" COCOTB_RESULTS_FILE="$OUT/results.xml" > "$OUT/run.log" 2>&1
