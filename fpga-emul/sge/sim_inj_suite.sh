#!/bin/bash
# Injector / DDR / output-capture testbenches (Verilator), incl. QUAD mode.
#   hqsub --project lora-mimo --image chipathon26 --cpus 2 --mem 4G \
#         /srv/eda/designs/timothyn-dev/lora-mimo/fpga-emul/sge/sim_inj_suite.sh
set -uo pipefail
OUT=${RUN_DIR:-/foss/runs}
mkdir -p "$OUT/build"; rm -rf "$OUT/build/fpga-emul"
cp -r /foss/designs/fpga-emul "$OUT/build/fpga-emul"
cp -r /foss/designs/src "$OUT/build/src" 2>/dev/null || true
cd "$OUT/build/fpga-emul"; rm -rf obj_dir_*
rc=0
for t in sim_ddr_replay sim_out_capture sim_inj_loop sim_inj_replay; do
  grep -q "^$t:" Makefile || { echo "skip $t"; continue; }
  echo "======== make $t ========"
  make $t > $t.log 2>&1; r=$?
  tail -15 $t.log
  grep -qE "(^|TB )PASS" $t.log && ! grep -q "FAIL" $t.log || r=1
  echo "$t exit=$r"; [ $r -ne 0 ] && rc=1
done
echo "=== SUITE rc=$rc ==="; exit $rc
