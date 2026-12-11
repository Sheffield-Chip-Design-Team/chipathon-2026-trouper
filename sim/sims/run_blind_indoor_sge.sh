#!/bin/bash
# Blind combining, indoor study (sim/sims/blind_combine.py): frame length vs
# packet (0.5x-4x), sliding host-summed windows, SC hybrid, frame-split stats,
# static vs 3 Hz Doppler Rayleigh (indoor people moving), 99 % reliability.
# One process per (case, SNR point). Submit with
#   hqsub --project lora-mimo --name blind-indoor --image chipathon26 \
#         --cpus 11 --mem 24G --node proxmox-agent sim/sims/run_blind_indoor_sge.sh
# Results: $RUN_DIR/blind_indoor/{awgn,fade,dop3}_sf*.json + summary.txt
set -euo pipefail
DESIGN_ROOT=${DESIGN_ROOT:-/foss/designs}
OUT=${RUN_DIR:-/foss/runs}/blind_indoor
mkdir -p "$OUT/parts"
cd "$DESIGN_ROOT"
export PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=1 OUT
one() {   # kind sf offset
    local kind=$1 sf=$2 o=$3 fl="" fr="16,32,64,128" tr
    [ "$sf" -ge 12 ] && fr="16,32,64"
    case $kind in
        awgn) tr=600 ;;
        fade) fl=--fading; tr=1000 ;;
        dop3) fl="--doppler 3"; tr=1000 ;;
    esac
    [ "$sf" -ge 12 ] && tr=$(( tr * 2 / 5 ))
    python3 -m sim.sims.blind_combine --sf "$sf" $fl --frames $fr --sliding 8/32,8/64 \
        --hybrid 64 --offsets="$o" --trials $tr \
        --out "$OUT/parts/${kind}_sf${sf}_o$o.json" > "$OUT/parts/${kind}_sf${sf}_o$o.log" 2>&1
}
export -f one
{ for sf in 12 9 7; do
    for o in -10 -8 -6 -4 -2 0 2 4; do echo "awgn $sf $o"; done
    for k in fade dop3; do for o in -10 -8 -6 -4 -2 0 2 4 6 8 10 12 14; do echo "$k $sf $o"; done; done
  done; } | xargs -P ${WORKERS:-11} -L 1 bash -c 'one $0 $1 $2'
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
python3 -m sim.sims.blind_combine_summary "$OUT" awgn fade dop3 | tee "$OUT/summary.txt"
