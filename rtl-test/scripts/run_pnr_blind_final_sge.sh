#!/bin/bash
# Full A40 P&R of feat/blind-combine at 4b3779b (final blind RTL incl. SC-clear /
# PSRAM gate fixes after job 9749), canonical src/config/trouper_top.json, no overrides.
# Compare against promoted job 8671 (same config, base RTL): util, area, DRC, WNS.
#   hqsub --project lora-mimo --name pnr-blind-final --image chipathon26 --cpus 10 --mem 24G \
#         --node proxmox-agent rtl-test/scripts/run_pnr_blind_final_sge.sh
set -euo pipefail
export PDK_ROOT=/foss/pdks PDK=gf180mcuD STD_CELL_LIBRARY=gf180mcu_fd_sc_mcu7t5v0
OUT=${RUN_DIR:-/foss/runs}/pnr_a40_blind_final
mkdir -p "$OUT/run"
exec > >(stdbuf -oL cat | tee "$OUT/pnr.log") 2>&1
echo "=== A40 P&R blind-final START $(date --iso-8601=seconds) on $(hostname) ==="
rm -rf "$OUT/src"
cp -r /foss/designs/blind_final_4b3779b/src "$OUT/src"
grep -q "blind_off = {replay_delay_samples" "$OUT/src/control/psram_buf_ctrl.v"
grep -q "blk_rearm" "$OUT/src/combiner/training_acc.v"
echo "RTL markers present"
cd "$OUT/src/config"
librelane --pdk "$PDK" --scl "$STD_CELL_LIBRARY" --force-run-dir "$OUT/run" trouper_top.json
echo "=== EXIT $? $(date --iso-8601=seconds) ==="
