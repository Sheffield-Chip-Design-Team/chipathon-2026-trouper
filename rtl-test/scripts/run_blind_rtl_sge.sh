#!/bin/bash
# Blind block combining RTL (feat/blind-combine): compile check, training_acc
# unit test (block grid + boxcar prefilter vs Python reference), and a Yosys
# hierarchical area comparison baseline vs feature on the P&R source list.
# Expects the two source trees on NFS:
#   blind_base/src  (HEAD before the change)   blind_feat/src  (feature)
#   blind_feat/rtl-test/{tb,scripts}           (TB + checker)
# Submit with
#   hqsub --project lora-mimo --name blind-rtl --image chipathon26 --cpus 4 --mem 8G \
#         --node proxmox-agent rtl-test/scripts/run_blind_rtl_sge.sh
set -uo pipefail
D=${DESIGN_ROOT:-/foss/designs}
OUT=${RUN_DIR:-/foss/runs}
LIB=/foss/pdks/gf180mcuD/libs.ref/gf180mcu_fd_sc_mcu7t5v0/lib/gf180mcu_fd_sc_mcu7t5v0__tt_025C_3v30.lib
FILES="frontend/dc_removal.v top/trouper_top.v combiner/mrc_combiner.v debug/bringup_src.v
       control/packet_ctrl_fsm.v control/psram_buf_ctrl.v control/reg_bank.v
       frontend/sc_detector.v decimator/sd_decimator_poly.v remod/sd_remod.v
       remod/sd_remod_multiplierless.v control/spi_slave.v combiner/training_acc.v"
rc=0

echo "=== 1. iverilog compile (feature top) ==="
( cd $D/blind_feat/src && iverilog -g2005 -Wall -o $OUT/top.vvp -s trouper_top $FILES ) \
    2>&1 | grep -v "timescale\|inherit" | tee $OUT/compile.log
[ -f $OUT/top.vvp ] && echo "compile OK" || { echo "compile FAILED"; rc=1; }

echo "=== 2. training_acc unit test ==="
iverilog -g2005 -o $OUT/tb.vvp -s tb_tacc_blind \
    $D/blind_feat/rtl-test/tb/tb_tacc_blind.v $D/blind_feat/src/combiner/training_acc.v || rc=1
LOGS=""
for cfg in "2 0 8" "2 1 8" "1 1 8" "2 1 15" "1 0 9"; do
    set -- $cfg
    L=$OUT/tacc_ss$1_f$2_w$3.log
    vvp -n $OUT/tb.vvp +SS=$1 +FILT=$2 +WIN=$3 +SF=7 +BLOCKS=3 +LOG=$L > /dev/null
    LOGS="$LOGS $L"
done
python3 $D/blind_feat/rtl-test/scripts/check_tacc_blind.py $LOGS | tee $OUT/unit.txt || rc=1

echo "=== 3. Yosys area: base vs feature ==="
synth() {   # tree
    local T=$1 YS=$OUT/synth_$1.ys
    { for f in $FILES; do echo "read_verilog $D/blind_$T/src/$f"; done
      cat <<EOF
hierarchy -top trouper_top
synth -top trouper_top
dfflibmap -liberty $LIB
abc -liberty $LIB -D 31250
setundef -zero
opt_clean -purge
tee -o $OUT/stat_$T.txt stat -liberty $LIB -top trouper_top
EOF
    } > $YS
    yosys -q -s $YS > $OUT/yosys_$T.log 2>&1 || echo "yosys $T FAILED"
}
synth base & synth feat & wait
python3 - "$OUT" <<'PY' | tee $OUT/area.txt
import re, sys
o = sys.argv[1]
def parse(t):
    d, cur = {}, None
    for ln in open(f"{o}/stat_{t}.txt"):
        m = re.match(r"=== (\S+) ===", ln)
        if m: cur = m.group(1)
        m = re.search(r"Chip area for (?:top )?module '\\?(\S+)': ([\d.]+)", ln)
        if m: d[m.group(1)] = float(m.group(2))
        m = re.search(r"of which used for sequential elements: ([\d.]+)", ln)
        if m and cur: d[cur + ".seq"] = float(m.group(1))
    return d
b, f = parse("base"), parse("feat")
print(f"{'module':28s}{'base':>12s}{'feat':>12s}{'delta':>10s}")
for k in sorted(set(b) | set(f)):
    if b.get(k) != f.get(k) or k == "trouper_top":
        print(f"{k:28s}{b.get(k,0):12.0f}{f.get(k,0):12.0f}{f.get(k,0)-b.get(k,0):+10.0f}")
PY
grep -A3 "design hierarchy" $OUT/stat_feat.txt | head -5
exit $rc
