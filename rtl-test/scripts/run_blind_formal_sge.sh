#!/bin/bash
# Blind-mode psram_buf_ctrl proof only (formal/psram_buf_ctrl_blind.sby) on the
# staged feature tree.
#   hqsub --project lora-mimo --name blind-formal --image chipathon26 --cpus 2 --mem 4G \
#         rtl-test/scripts/run_blind_formal_sge.sh
set -uo pipefail
W=${RUN_DIR:-/foss/runs}/formal
rm -rf $W; mkdir -p $W
cp -r /foss/designs/blind_feat/formal $W/formal; cp -r /foss/designs/blind_feat/src $W/src
cd $W/formal
sby -f psram_buf_ctrl_blind.sby; r=$?
grep -rq "_formal" psram_buf_ctrl_blind*/model/ || { echo "VACUITY WARNING"; r=1; }
echo "=== psram_buf_ctrl_blind exit=$r ==="; exit $r
