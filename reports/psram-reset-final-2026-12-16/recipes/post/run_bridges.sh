#!/bin/bash
set -euo pipefail
D=/foss/designs/pd/pnr_post_10563
OUT=${RUN_DIR:-/foss/runs}
mkdir -p "$OUT"
klayout -b -r "$D/build_bridges.py" -rd macro_gds="$D/streamout.gds" -rd output_gds="$OUT/trouper_top.gds"
klayout -b -r "$D/verify_bridges.py" -rd streamout="$D/streamout.gds" -rd bridged="$OUT/trouper_top.gds"
md5sum "$D/streamout.gds" "$OUT/trouper_top.gds"
