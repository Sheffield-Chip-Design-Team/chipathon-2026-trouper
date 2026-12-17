#!/bin/bash
set -euo pipefail
export PATH=/foss/tools/openroad-librelane/bin:$PATH
D=/foss/designs/pd/pnr_margin3_10567
OUT=${RUN_DIR:-/foss/runs}
openroad -exit "$D/check.tcl" > "$OUT/audit.log" 2>&1
