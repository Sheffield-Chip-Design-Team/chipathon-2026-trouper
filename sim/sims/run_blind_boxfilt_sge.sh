#!/bin/bash
# Covariance-path filter: ideal +-BW/2 brickwall vs the RTL accumulate-and-dump
# (box, D = oversampling factor). blindF:64 and slideF:8/64; SF7/9/12 at BW125
# plus SF9 at BW250 (D = 2); static AWGN and static Rayleigh.
# Submit with
#   hqsub --project lora-mimo --name blind-boxfilt --image chipathon26 \
#         --cpus 11 --mem 24G --node proxmox-agent sim/sims/run_blind_boxfilt_sge.sh
# Results: $RUN_DIR/blind_boxfilt/{awgn,fade}{ideal,box}{,bw250}_sf*.json + summary.txt
set -euo pipefail
DESIGN_ROOT=${DESIGN_ROOT:-/foss/designs}
OUT=${RUN_DIR:-/foss/runs}/blind_boxfilt
mkdir -p "$OUT/parts"
cd "$DESIGN_ROOT"
export PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=1 OUT
one() {   # kind filt bw sf offset
    local kind=$1 filt=$2 bw=$3 sf=$4 o=$5 fl="" tr cf tag
    case $kind in awgn) tr=300 ;; fade) fl=--fading; tr=600 ;; esac
    [ "$sf" -ge 11 ] && tr=$(( tr * 2 / 5 ))
    [ "$filt" = box ] && cf="--cov-filter box" || cf="--cov-filter"
    tag=${kind}${filt}; [ "$bw" = 250 ] && tag=${tag}bw250
    python3 -m sim.sims.blind_combine --sf "$sf" --bw "$bw" $fl --frames 64 --sliding 8/64 \
        --hybrid 64 $cf --offsets="$o" --trials $tr \
        --out "$OUT/parts/${tag}_sf${sf}_o$o.json" > "$OUT/parts/${tag}_sf${sf}_o$o.log" 2>&1
}
export -f one
{ for f in ideal box; do
    for c in "125 12" "125 9" "125 7" "250 9"; do
      for o in -10 -8 -6 -4 -2 0 2; do echo "awgn $f $c $o"; done
      for o in -8 -6 -4 -2 0 2 4 6 8 10 12 14; do echo "fade $f $c $o"; done
    done
  done; } | xargs -P ${WORKERS:-11} -L 1 bash -c 'one $0 $1 $2 $3 $4'
python3 - <<'PY'
import json, glob, re, collections, os
P = os.environ["OUT"] + "/"
g = collections.defaultdict(list)
for f in glob.glob(P + "parts/*.json"):
    k, sf = re.match(r".*/(\w+?)_sf(\d+)_o", f).groups()
    g[(k, sf)] += json.load(open(f))
for (k, sf), rows in g.items():
    json.dump(sorted(rows, key=lambda r: r["snr_db"]), open(f"{P}{k}_sf{sf}.json", "w"), indent=1)
print(len(g), "cases merged")
PY
python3 -m sim.sims.blind_combine_summary "$OUT" awgn fade | tee "$OUT/summary.txt"
