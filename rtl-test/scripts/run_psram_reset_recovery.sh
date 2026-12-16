#!/usr/bin/env bash
# Run inside chipathon26 (iverilog/vvp); outputs stay outside the source tree.
set -euo pipefail
RTL_ROOT=${RTL_ROOT:-$(cd "$(dirname "$0")/../.." && pwd)}
OUT=${OUT:-/tmp/psram-reset-recovery}
mkdir -p "$OUT"
for div in 1 2 4; do
    iverilog -g2012 -s tb_psram_reset_recovery \
        -Ptb_psram_reset_recovery.DIV="$div" -o "$OUT/reset$div.vvp" \
        "$RTL_ROOT/rtl-test/tb/tb_psram_reset_recovery.sv" \
        "$RTL_ROOT/src/control/psram_buf_ctrl.v"
    vvp "$OUT/reset$div.vvp" | tee "$OUT/reset$div.log"
done
