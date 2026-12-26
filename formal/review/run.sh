#!/bin/bash
# Proofs added by the 2026-12 verification gap review.
#   formal/review/run.sh [proof ...]       (default: all)
# Works from a read-only checkout: everything is staged under $RUN_DIR/formal_review
# (default <repo>/../gap_runs). Needs sby, yosys, yices/abc on PATH (or SBY=/path/to/sby).
# A proof marked xfail=<assertion> documents an open issue: it must FAIL on that assertion and no other, and a
# PASS is reported as "FIXED?" so the marker gets removed.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd); ROOT=$(cd "$HERE/../.." && pwd)
SBY=${SBY:-sby}
W=${RUN_DIR:-$ROOT/../gap_runs}/formal_review
ALL="psram_pinmap:pass spi_e2e:pass reg_bank:pass array_sync:pass sc_count:pass dec_valid:pass remod_s1:pass glue_buf_active:xfail=g_buf_active_implies_packet_active glue_relaxed:pass glue_burst_len:xfail=g_burst_len_legal mcp_tacc:pass mcp_dec:pass mcp_sc:pass mcp_dec_negctl:negctl mcp_sc_negctl:negctl mcp_tacc_negctl:negctl combiner:pass dc_chan:pass dc_wire:pass tacc_math:pass sc_math:pass mul13:pass dec_math:pass dec_mac:pass remod_math:pass"
for a in "$@"; do case " $ALL" in *" $a:"*) ;; *) echo "no proof called $a"; exit 1 ;; esac; done
rm -rf "$W"; mkdir -p "$W/formal/review/build" "$W/src"
cp -r "$ROOT/src/." "$W/src/"; cp "$HERE"/*.sby "$HERE"/*.sv "$HERE"/*.v "$HERE"/*.py "$HERE"/*.cpp "$W/formal/review/"
[ -z "${PATCH:-}" ] || (cd "$W" && eval "$PATCH") || exit 1      # planted bugs: see plant.py
cd "$W/formal/review" || exit 1
S=../../src
python3 gen.py $S/control/psram_buf_ctrl.v build/psram_buf_ctrl_pinmap.v --drop-formal-block --inject psram_pinmap.inc.sv || exit 1
python3 gen.py $S/frontend/sc_detector.v build/sc_detector_count.v --inject sc_count.inc.sv || exit 1
python3 gen.py $S/remod/sd_remod_multiplierless.v build/sd_remod_s1.v --inject remod_s1.inc.sv || exit 1
python3 gen.py $S/top/trouper_top.v build/array_acq_sync.v --module array_acq_sync || exit 1
# multicycle operand-age proofs: checker pasted in; products abstracted to a concatenation
# (changes whenever an operand changes, so conservative for a stability proof)
python3 gen.py $S/combiner/training_acc.v build/t.v --inject mcp_tacc.inc.sv || exit 1
sed -e 's/opA_a \* opA_b/{opA_a, opA_b}/' -e 's/opB_a \* opB_b/{opB_a, opB_b}/' build/t.v > build/training_acc_mcp.v
[ "$(grep -c '{opA_a, opA_b}' build/training_acc_mcp.v)" -ge 1 ] || { echo "training_acc product text changed: update run.sh"; exit 1; }
sed -e "s/localparam \[1:0\] TDM_WAIT = 2'd2;/localparam [1:0] TDM_WAIT = 2'd1;/" build/training_acc_mcp.v > build/training_acc_mcp_neg.v
! cmp -s build/training_acc_mcp.v build/training_acc_mcp_neg.v || { echo "training_acc TDM_WAIT text changed: update run.sh"; exit 1; }
python3 gen.py $S/decimator/sd_decimator_poly.v build/sd_decimator_poly_mcp.v --inject mcp_dec.inc.sv || exit 1
sed -e "s/localparam \[1:0\] MAC_WAIT = 2'd2;/localparam [1:0] MAC_WAIT = 2'd1;/" build/sd_decimator_poly_mcp.v > build/sd_decimator_poly_mcp_neg.v
! cmp -s build/sd_decimator_poly_mcp.v build/sd_decimator_poly_mcp_neg.v || { echo "MAC_WAIT text changed: update run.sh"; exit 1; }
python3 gen.py $S/frontend/sc_detector.v build/s.v --inject mcp_sc.inc.sv || exit 1
sed -e 's/wire signed \[15:0\] tdm_mul = tdm_a_r \* tdm_b_r;/wire signed [15:0] tdm_mul = {tdm_a_r, tdm_b_r};/' build/s.v > build/sc_detector_mcp.v
grep -q 'tdm_mul = {tdm_a_r, tdm_b_r}' build/sc_detector_mcp.v || { echo "sc_detector product text changed: update run.sh"; exit 1; }
sed -e "s/localparam \[1:0\] TDM_WAIT = 2'd2;/localparam [1:0] TDM_WAIT = 2'd1;/" build/sc_detector_mcp.v > build/sc_detector_mcp_neg.v
! cmp -s build/sc_detector_mcp.v build/sc_detector_mcp_neg.v || { echo "sc_detector TDM_WAIT text changed: update run.sh"; exit 1; }
# arithmetic proofs (2026-12-26): products become an arbitrary function where that makes them provable
gen(){ python3 gen.py "$S/$1" "build/$2" "${@:3}" || exit 1; }; sub(){ python3 subst.py "build/$1" "${@:2}" || exit 1; }
gen combiner/mrc_combiner.v combiner.v --inject combiner.inc.sv
sub combiner.v '= w_r * xi_r;' '= F[{w_r, xi_r}];' '= w_r * xq_r;' '= F[{w_r, xq_r}];'
gen frontend/dc_removal.v dc_chan.v --module dc_removal_chan --inject dc_chan.inc.sv
cp $S/frontend/dc_removal.v $S/decimator/sd_decimator_poly.v build/
gen combiner/training_acc.v tacc_math.v --inject tacc_math.inc.sv
sub tacc_math.v '<= opA_a * opA_b;' '<= P[{opA_a, opA_b}];' '<= opB_a * opB_b;' '<= P[{opB_a, opB_b}];'
gen frontend/sc_detector.v sc_math.v --module sc_detector --inject sc_math.inc.sv
sub sc_math.v 'tdm_mul = tdm_a_r * tdm_b_r;' 'tdm_mul = P[{tdm_a_r, tdm_b_r}];' '.done(mul_done), .p(eval_prod));' '.done(mul_done));' \
    'serial_mul13 u_eval_mul (' 'wire signed [12:0] f_la, f_lb; wire [4:0] f_n; sc_mul_any u_eval_mul (.la(f_la), .lb(f_lb), .n(f_n),'
gen frontend/sc_detector.v mul13.v --module serial_mul13 --inject mul13.inc.sv
gen decimator/sd_decimator_poly.v dec_math.v --inject dec_math.inc.sv; sub dec_math.v --macs
gen remod/sd_remod_multiplierless.v sd_remod_math.v --inject remod_math.inc.sv
rc=0
for e in $ALL; do
    p=${e%%:*}; want=${e##*:}; name=${want#*=}; want=${want%%=*}
    if [ $# -gt 0 ]; then case " $* " in *" $p "*) ;; *) continue ;; esac; fi
    s=$SECONDS; $SBY -f "$p.sby" $(grep -qx "${TASK:-}" "$p.sby" && echo "$TASK") > "$p.log" 2>&1; r=$?
    # vacuity guard: every task must have elaborated at least one assert or cover of ours
    n=$(cat "$p"*/model/design.log 2>/dev/null | grep -c '\$assert\|\$cover\|\$check')
    if [ "$n" -eq 0 ]; then echo "$p: VACUOUS (no property cells in the model)"; rc=1; continue; fi
    case "$want:$r" in
        pass:0)  echo "$p: PASS ($((SECONDS-s))s)" ;;
        negctl:0) echo "$p: NEGATIVE CONTROL PASSED, the matching proof cannot fail ($((SECONDS-s))s)"; rc=1 ;;
        negctl:*) echo "$p: negative control fails as it must ($((SECONDS-s))s)" ;;
        xfail:0) echo "$p: FIXED? expected to fail but passed ($((SECONDS-s))s)"; rc=1 ;;
        xfail:*) got=$(sed -n 's/.*Assert failed in [^:]*: \([^ ]*\).*/\1/p' "$p.log" | sort -u | tr '\n' ' ')
                 if [ "$got" = "$name " ]; then echo "$p: fails as expected on $name, open issue ($((SECONDS-s))s)"
                 else echo "$p: FAIL, not the known failure: '$got' instead of '$name' ($((SECONDS-s))s)"; rc=1; fi ;;
        *)       echo "$p: FAIL rc=$r ($((SECONDS-s))s) see $W/formal/review/$p.log"; rc=1 ;;
    esac
done
# every operand pair of the detector's serial multiplier, on the RTL (2^26 products, about 20 s on four cores)
if [ $# -eq 0 ] || case " $* " in *" mul13 "*) ;; *) false ;; esac; then
    gen frontend/sc_detector.v serial_mul13.v --module serial_mul13
    if ${VERILATOR:-verilator} --cc --exe --build -O3 -CFLAGS -O3 -Wno-fatal --Mdir mul13obj build/serial_mul13.v mul13_all.cpp > mul13_all.log 2>&1; then
        pids=(); for i in 0 1 2 3; do mul13obj/Vserial_mul13 $i 4 > mul13_all.$i & pids+=($!); done
        for q in "${pids[@]}"; do wait "$q" || rc=1; done
        echo "mul13_all: $(cat mul13_all.[0-3] | awk '{n+=$1; w+=$3} END {print n " products, " w " wrong"}')"
    else echo "mul13_all: BUILD FAILED, see $W/formal/review/mul13_all.log"; rc=1; fi
fi
exit $rc
