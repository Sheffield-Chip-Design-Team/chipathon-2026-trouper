#!/bin/bash
# Two-eigenvector outputs on overlapping packets (blind_host_emul.py --two-eig),
# SF7/BW250 Rayleigh. Pure Python; submit with
#   hqsub --project <p> --name blind-two-eig --image chipathon26 \
#         --cpus 9 --mem 16G fpga-emul/tools/run_blind_two_eig_sge.sh
# Result: $RUN_DIR/host_two_eig.txt (copy to fpga-emul/rf_results/blind_snr/)
set -euo pipefail
DESIGN_ROOT=${DESIGN_ROOT:-/foss/designs}
OUT=${RUN_DIR:-/foss/runs}
mkdir -p "$OUT/parts"
cd "$DESIGN_ROOT"
export PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=1 OUT
# The bench imports pull in pyserial (not in the image); nothing opens a port here.
python3 -c "import serial" 2>/dev/null || { mkdir -p "$OUT/stub"; : > "$OUT/stub/serial.py"; export PYTHONPATH="$OUT/stub"; }
one() {   # n int_db ("none" = no interferer)
    local n=$1 i=$2 extra=()
    [ "$i" != none ] && extra=(--int-db "$i")
    python3 fpga-emul/tools/blind_host_emul.py --two-eig --snrs=-6,-10 --channel rayleigh \
        --packets 200 --k 4 --seed 1 "${extra[@]}" > "$OUT/parts/$n.txt"
}
export -f one
printf '%s\n' "0 0" "1 -3" "2 -6" "3 -10" "4 none" | xargs -P 5 -L 1 bash -c 'one $0 $1'
{ head -1 "$OUT/parts/0.txt"; for f in "$OUT"/parts/?.txt; do tail -n +2 "$f"; done; } | tee "$OUT/host_two_eig.txt"
