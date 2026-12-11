#!/bin/bash
# feat/blind-combine verification (quick job): training_acc blind unit test,
# legacy training_acc equivalence benches on base AND feature (BLIND_EN/TACC_FILT
# tied 0 must change nothing), all formal proofs incl. the new blind proof, and
# the new cocotb blind_mode suite. Trees staged on NFS: blind_base/, blind_feat/.
#   hqsub --project lora-mimo --name blind-verif --image chipathon26 --cpus 4 --mem 8G \
#         rtl-test/scripts/run_blind_verif_sge.sh
set -uo pipefail
D=/foss/designs
F=$D/blind_feat
OUT=${RUN_DIR:-/foss/runs}
rc=0
res() { echo "RESULT $1: $2" | tee -a $OUT/summary.txt; [ "$2" = PASS ] || rc=1; }

echo "=== 1. training_acc blind unit test ==="
iverilog -g2005 -o $OUT/tb.vvp -s tb_tacc_blind $F/rtl-test/tb/tb_tacc_blind.v $F/src/combiner/training_acc.v
LOGS=""
for cfg in "2 0 8" "2 1 8" "1 1 8" "2 1 15" "1 0 9"; do
    set -- $cfg; L=$OUT/tacc_ss$1_f$2_w$3.log
    vvp -n $OUT/tb.vvp +SS=$1 +FILT=$2 +WIN=$3 +SF=7 +BLOCKS=3 +LOG=$L > /dev/null; LOGS="$LOGS $L"
done
python3 $F/rtl-test/scripts/check_tacc_blind.py $LOGS > $OUT/unit.txt; r=$?; tail -1 $OUT/unit.txt
res tacc_blind_unit $([ $r = 0 ] && echo PASS || echo FAIL)

echo "=== 2. legacy training_acc equivalence benches, base vs feature ==="
for T in base feat; do
    R=$D/blind_$T
    iverilog -g2005 -o $OUT/eq_$T.vvp -s tb_training_acc_equiv $R/rtl-test/tb/tb_training_acc_equiv.v \
        $R/rtl-test/tb/training_acc_ref.v $R/src/combiner/training_acc.v 2>&1 | tail -3
    vvp -n $OUT/eq_$T.vvp > $OUT/eq_$T.log 2>&1
    res "tacc_equiv_$T" $(grep -q "TACC_EQUIV: PASS" $OUT/eq_$T.log && echo PASS || echo FAIL)
    iverilog -g2005 -o $OUT/rl_$T.vvp -s tb_tacc_resetless_equiv $R/rtl-test/tb/tb_tacc_resetless_equiv.v \
        $R/src/combiner/training_acc.v 2>&1 | tail -3
    vvp -n $OUT/rl_$T.vvp > $OUT/rl_$T.log 2>&1
    res "tacc_resetless_$T" $(grep -q "^PASS" $OUT/rl_$T.log && echo PASS || echo FAIL)
done

echo "=== 3. formal (all proofs, feature tree) ==="
( export SRC_ROOT=$F RUN_DIR=$OUT; bash $F/formal/run_formal_both.sh ) > $OUT/formal.log 2>&1
grep -E "=== .* exit=|VACUITY|OVERALL" $OUT/formal.log
res formal $(grep -q "OVERALL rc=0" $OUT/formal.log && echo PASS || echo FAIL)

echo "=== 4. cocotb blind_mode suite ==="
( export DESIGN_ROOT=$F RUN_DIR=$OUT/cocotb SUITES="blind_mode"; mkdir -p $OUT/cocotb
  bash $F/cocotb/run_toplevel_regression_sge.sh ) > $OUT/cocotb.log 2>&1
tail -15 $OUT/cocotb.log
res cocotb_blind_mode $(grep -qiE "REGRESSION CLEAN|ALL PASS" $OUT/cocotb.log && echo PASS || echo FAIL)

echo "=== SUMMARY ==="; cat $OUT/summary.txt; exit $rc
