#!/bin/bash
# Run the 2026-12 gap-review suites without Docker or SGE.
#   cocotb/run_gap_local.sh [suite ...]        (default: every gap suite)
# Needs verilator, cocotb and numpy on PATH (gap_psram_trim needs iverilog). Output goes to $RUN_DIR
# (default: <repo>/../gap_runs), one folder per suite; nothing is written
# inside the repo. Extra make arguments: MAKE_ARGS="PLUSARGS=+TRACE=1".
# Exit code is non-zero if any test fails that is not listed as an expected
# failure (expect_fail in the test, tied to a GitHub issue).
set -uo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
RUN_DIR=${RUN_DIR:-$ROOT/../gap_runs}
SUITES=${*:-gap_ctrl gap_psram_pins gap_psram_trim gap_sc gap_tacc gap_dec gap_remod gap_issues gap_issues_sc e2e_flow e2e_extra e2e_limits e2e_headroom}
# PYTHONPATH must exist in the environment so the suite Makefile's own value is exported.
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=${PYTHONPATH:-}
rc=0
for s in $SUITES; do
    out=$RUN_DIR/$s; mkdir -p "$out"; rm -f "$out/results.xml"
    make -C "$ROOT/cocotb/$s" DESIGN_ROOT="$ROOT" SIM_BUILD="$out/sim_build" \
        COCOTB_RESULTS_FILE="$out/results.xml" ${MAKE_ARGS:-} > "$out/run.log" 2>&1
    python3 - "$out/results.xml" "$s" <<'P' || rc=1
import sys, xml.etree.ElementTree as X
try:
    tc = list(X.parse(sys.argv[1]).getroot().iter('testcase'))
except Exception as e:
    print(f"{sys.argv[2]}: NO RESULTS ({e})"); sys.exit(1)
bad = 0
for t in tc:
    if t.find('skipped') is not None:
        continue
    f = t.find('failure') is not None or t.find('error') is not None
    bad += f
    print(f"{sys.argv[2]}: {t.get('name')}: {'FAIL' if f else 'pass'}")
sys.exit(1 if bad or not tc else 0)
P
done
exit $rc
