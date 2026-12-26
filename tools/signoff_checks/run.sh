#!/bin/bash
# Review sign-off checks on the routed layout (2026-12 verification gap review).
#   ODB=<trouper_top.odb> SPEF_DIR=<dir with {nom,max,min}/trouper_top.<rc>.spef> \
#   PDK_ROOT=<pdk root> [OPENROAD=openroad] tools/signoff_checks/run.sh [out_dir]
# Writes reports to out_dir (default ./signoff_checks_out). Nothing in the repo is modified.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd); ROOT=$(cd "$HERE/../.." && pwd)
OUT=${1:-$PWD/signoff_checks_out}; mkdir -p "$OUT"; OUT=$(cd "$OUT" && pwd)
OR=${OPENROAD:-openroad}
LIBD=$PDK_ROOT/gf180mcuD/libs.ref/gf180mcu_fd_sc_mcu7t5v0/lib
SDC0=$ROOT/src/config/pnr_32m_scoped_v25_b6_signoff.sdc
bad=0
rm -f "$OUT"/{mcp,remod_loop,extra,reset,gate}_*.rpt "$OUT"/{cross.tsv,cdc.log,supply.log,VDD.sp,VSS.sp}      # nothing old may count
want() { [ "$(grep -c "$2" "$1")" -ge "$3" ] || { echo "MISSING OR FAILED: $2 in $1"; bad=1; }; }
# the sign-off constraints must be met: setup and hold at typical and fast, hold at slow (setup there is issue #70)
met() { awk -v slow="$2" '/^MARGIN signoff/ {n++; if ($6 < 0 || (!slow && $4 < 0)) n = -9} END {exit n != 1}' "$1" || { echo "TIMING NOT MET: $1"; bad=1; }; }
# there must be a moment at which RESETB may rise: the first latest limit after the last earliest one
window() { awk '/^RESET latest/ {if (!a++ || $(NF-1) < l) l = $(NF-1)} /^RESET earliest/ {if (!b++ || $(NF-1) > e) e = $(NF-1)} END {exit !(a && b && l > e)}' "$1" \
    || { echo "NO SAFE RELEASE OF RESETB: $1"; bad=1; }; }
# signoff SDC without the blanket paced_dsp multicycle exception
sed -e 's|^set_multicycle_path 3 -setup -through \$paced_nets|# removed for the check: &|' \
    -e 's|^set_multicycle_path 2 -hold  -through \$paced_nets|# removed for the check: &|' "$SDC0" > "$OUT/nopaced.sdc"
[ "$(grep -c '^# removed for the check' "$OUT/nopaced.sdc")" = 2 ] || { echo "paced_dsp lines not found in the SDC"; exit 1; }
# signoff SDC without clock groups / async false paths, for the structural CDC list
grep -v -e '^set_clock_groups -asynchronous' -e '^set_false_path -from \[get_ports \(RESETB\|HOST_CS\|ARRAY_ACQ_N_IN\)\]' "$SDC0" > "$OUT/noexc.sdc"
for c in "tt_025C_3v30 nom" "tt_025C_3v30 max" "ss_125C_3v00 max" "ss_n40C_3v00 max"; do set -- $c
    export LIB=$LIBD/gf180mcu_fd_sc_mcu7t5v0__$1.lib SPEF=$SPEF_DIR/$2/trouper_top.$2.spef
    SDC=$SDC0          $OR -no_splash -exit "$HERE/sta_mcp_single_cycle.tcl" > "$OUT/mcp_$1.$2.signoff.rpt" 2>&1
    SDC=$OUT/nopaced.sdc $OR -no_splash -exit "$HERE/sta_mcp_single_cycle.tcl" > "$OUT/mcp_$1.$2.single_cycle.rpt" 2>&1
    SDC=$SDC0          $OR -no_splash -exit "$HERE/sta_remod_loop.tcl" > "$OUT/remod_loop_$1.$2.rpt" 2>&1
    echo "== $1 ($2 RC): single-cycle arcs, slack as signed off -> slack with a 1-clock budget"
    paste <(grep -E '=== ARC|slack' "$OUT/mcp_$1.$2.signoff.rpt" | paste - - | awk '{print $3, $(NF-2)}') \
          <(grep -E 'slack' "$OUT/mcp_$1.$2.single_cycle.rpt" | awk '{print $1, $3}')
    echo "== $1 ($2 RC): re-modulator loop"; grep -E '=== |slack' "$OUT/remod_loop_$1.$2.rpt"
    for r in signoff single_cycle; do want "$OUT/mcp_$1.$2.$r.rpt" ' slack ' 8; done
    want "$OUT/remod_loop_$1.$2.rpt" ' slack ' 2
done
# margins, gating, loads and the reset window at the slow, typical and fast corners
sed -e '/^set_false_path -from \[get_ports RESETB\]/d' -e '/^set_multicycle_path/d' -e 's/^set_clock_uncertainty 0.5 /set_clock_uncertainty 0.0 /' "$SDC0" > "$OUT/reset.sdc"
for c in "tt_025C_3v30 nom tt_025C_3v30" "ss_125C_3v00 max ss_125C_2v97" "ff_n40C_3v60 min ff_n40C_3v63"; do set -- $c   # corner, RC, pad-cell corner
    export LIB=$LIBD/gf180mcu_fd_sc_mcu7t5v0__$1.lib SPEF=$SPEF_DIR/$2/trouper_top.$2.spef
    LOAD_LIB=$PDK_ROOT/gf180mcuD/libs.ref/gf180mcu_fd_io/lib/gf180mcu_fd_io__$3.lib SDC=$SDC0 \
        $OR -no_splash -exit "$HERE/extra_checks.tcl" > "$OUT/extra_$1.$2.rpt" 2>&1
    SDC=$OUT/reset.sdc $OR -no_splash -exit "$HERE/reset_window.tcl" > "$OUT/reset_$1.$2.rpt" 2>&1
    SDC=$SDC0 $OR -no_splash -exit "$HERE/psram_gate.tcl" > "$OUT/gate_$1.$2.rpt" 2>&1
    echo "== $1 ($2 RC): margins, PSRAM clock gate and RESETB release window"
    grep -h '^MARGIN\|^RESET \|^GATE ' "$OUT/extra_$1.$2.rpt" "$OUT/gate_$1.$2.rpt" "$OUT/reset_$1.$2.rpt"
    # a check that found nothing to check is not a pass
    want "$OUT/extra_$1.$2.rpt" '^MARGIN' 6
    met "$OUT/extra_$1.$2.rpt" $([ "${1%%_*}" = ss ] && echo 1 || echo 0)
    want "$OUT/gate_$1.$2.rpt" '^GATE .* OK$' 1
    for k in recovery setup hold removal; do want "$OUT/reset_$1.$2.rpt" "^RESET .* $k/IQ_CLK" 1; done
    window "$OUT/reset_$1.$2.rpt"
done
export LIB=$LIBD/gf180mcu_fd_sc_mcu7t5v0__tt_025C_3v30.lib O=$OUT
$OR -no_splash -exit "$HERE/cdc_structural.tcl" > "$OUT/cdc.log" 2>&1
want "$OUT/cdc.log" "^CDC done" 1
want "$OUT/cross.tsv" . 1
echo "== clock-domain crossings: $(cut -f1 "$OUT/cross.tsv" | sort | uniq -c | tr '\n' ' ')  (details: $OUT/cross.tsv)"
# supply current: needs a VCD of the netlist (VCD=<file> VCD_SCOPE=<tb/instance>) for the cell activity
if [ -n "${VCD:-}" ]; then
    export LIB=$LIBD/gf180mcu_fd_sc_mcu7t5v0__tt_025C_3v30.lib SPEF=$SPEF_DIR/nom/trouper_top.nom.spef O=$OUT VOLT=3.3
    SDC=$SDC0 $OR -no_splash -exit "$HERE/supply_net.tcl" > "$OUT/supply.log" 2>&1
    for n in VDD VSS; do python3 "$HERE/supply_em.py" $n "$OUT" || { echo "MISSING OR FAILED: supply current of $n"; bad=1; }; done
fi
exit $bad
