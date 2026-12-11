#!/bin/bash
# Blind frame-based eigen-combining link model (sim/sims/blind_combine.py):
# SF7/9/11/12 x AWGN/Rayleigh, one process per case. Pure Python; submit with
#   hqsub --project lora-mimo --name blind-combine --image chipathon26 \
#         --cpus 8 --mem 16G sim/sims/run_blind_combine_sge.sh
# Results: $RUN_DIR/blind_combine/{awgn,fade}_sf*.{json,log} + summary.txt
set -euo pipefail
DESIGN_ROOT=${DESIGN_ROOT:-/foss/designs}
OUT=${RUN_DIR:-/foss/runs}/blind_combine
mkdir -p "$OUT"
cd "$DESIGN_ROOT"
export PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=1 OUT
run() {   # sf kind
    local sf=$1 kind=$2 tr=300 fl="" offs="-14,-12,-10,-8,-6,-4,-2,0,2,4"
    [ "$sf" -ge 11 ] && tr=150
    [ "$kind" = fade ] && fl=--fading && offs="$offs,6,8,10,12"
    python3 -m sim.sims.blind_combine --sf "$sf" $fl --frames 4,16,64 --offsets="$offs" \
        --trials $tr --out "$OUT/${kind}_sf$sf.json" > "$OUT/${kind}_sf$sf.log" 2>&1
}
export -f run
printf '%s\n' "12 fade" "12 awgn" "11 fade" "11 awgn" "9 fade" "9 awgn" "7 fade" "7 awgn" \
    | xargs -P 8 -L 1 bash -c 'run $0 $1'
python3 -m sim.sims.blind_combine_summary "$OUT" | tee "$OUT/summary.txt"
