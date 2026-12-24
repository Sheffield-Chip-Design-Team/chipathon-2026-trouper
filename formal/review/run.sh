#!/bin/bash
# Proofs added by the 2026-12 verification gap review.
#   formal/review/run.sh [proof ...]       (default: all)
# Works from a read-only checkout: everything is staged under $RUN_DIR/formal_review
# (default <repo>/../gap_runs). Needs sby, yosys, yices/abc on PATH (or SBY=/path/to/sby).
# A proof marked xfail documents an open issue: it must FAIL, and a PASS is reported
# as "FIXED?" so the marker gets removed.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd); ROOT=$(cd "$HERE/../.." && pwd)
SBY=${SBY:-sby}
W=${RUN_DIR:-$ROOT/../gap_runs}/formal_review
ALL="psram_pinmap:pass spi_e2e:pass reg_bank:pass array_sync:pass sc_count:pass dec_valid:pass remod_s1:pass glue_buf_active:xfail psram_real_packet_end:xfail mcp_tacc:pass mcp_dec:pass mcp_sc:pass mcp_dec_negctl:negctl"
rm -rf "$W"; mkdir -p "$W/formal/review/build" "$W/src"
cp -r "$ROOT/src/." "$W/src/"; cp "$HERE"/*.sby "$HERE"/*.sv "$HERE"/gen.py "$W/formal/review/"; cp "$HERE"/../psram_buf_ctrl_formal.sv "$W/formal/"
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
python3 gen.py $S/decimator/sd_decimator_poly.v build/sd_decimator_poly_mcp.v --inject mcp_dec.inc.sv || exit 1
sed -e "s/localparam \[1:0\] MAC_WAIT = 2'd2;/localparam [1:0] MAC_WAIT = 2'd1;/" build/sd_decimator_poly_mcp.v > build/sd_decimator_poly_mcp_neg.v
! cmp -s build/sd_decimator_poly_mcp.v build/sd_decimator_poly_mcp_neg.v || { echo "MAC_WAIT text changed: update run.sh"; exit 1; }
python3 gen.py $S/frontend/sc_detector.v build/s.v --inject mcp_sc.inc.sv || exit 1
sed -e 's/wire signed \[15:0\] tdm_mul = tdm_a_r \* tdm_b_r;/wire signed [15:0] tdm_mul = {tdm_a_r, tdm_b_r};/' build/s.v > build/sc_detector_mcp.v
grep -q 'tdm_mul = {tdm_a_r, tdm_b_r}' build/sc_detector_mcp.v || { echo "sc_detector product text changed: update run.sh"; exit 1; }
python3 - <<'P' || exit 1
s = open('../psram_buf_ctrl_formal.sv').read()
old = 'm_buf_active_implies_packet_active: assume (packet_active);'
assert s.count(old) == 1, 'assumption text changed: update formal/review/run.sh'
new = 'm_buf_active_implies_packet_active: assume (packet_active || pa_q1 || pa_q2);'
reg = ("    reg pa_q1, pa_q2;\n    always @(posedge clk_32m or negedge rst_n) if (!rst_n) begin pa_q1 <= 0; pa_q2 <= 0; end "
       "else begin pa_q1 <= packet_active; pa_q2 <= pa_q1; end\n")
i = s.rfind('\n', 0, s.index(old)); j = s.rfind('always', 0, i)
j = s.rfind('\n', 0, j) + 1
open('build/psram_buf_ctrl_formal_relaxed.sv', 'w').write(s[:j] + reg + s[j:].replace(old, new))
P
rc=0
for e in $ALL; do
    p=${e%%:*}; want=${e##*:}
    if [ $# -gt 0 ]; then case " $* " in *" $p "*) ;; *) continue ;; esac; fi
    s=$SECONDS; $SBY -f "$p.sby" > "$p.log" 2>&1; r=$?
    # vacuity guard: every task must have elaborated at least one assert or cover of ours
    n=$(cat "$p"*/model/design.log 2>/dev/null | grep -c '\$assert\|\$cover\|\$check')
    if [ "$n" -eq 0 ]; then echo "$p: VACUOUS (no property cells in the model)"; rc=1; continue; fi
    case "$want:$r" in
        pass:0)  echo "$p: PASS ($((SECONDS-s))s)" ;;
        negctl:0) echo "$p: NEGATIVE CONTROL PASSED, the matching proof cannot fail ($((SECONDS-s))s)"; rc=1 ;;
        negctl:*) echo "$p: negative control fails as it must ($((SECONDS-s))s)" ;;
        xfail:0) echo "$p: FIXED? expected to fail but passed ($((SECONDS-s))s)"; rc=1 ;;
        xfail:*) echo "$p: fails as expected, open issue ($((SECONDS-s))s): $(grep -ho 'Assert failed in [^:]*: [^ ]*' "$p.log" | sort -u | head -3 | tr '\n' ';')" ;;
        *)       echo "$p: FAIL rc=$r ($((SECONDS-s))s) see $W/formal/review/$p.log"; rc=1 ;;
    esac
done
exit $rc
