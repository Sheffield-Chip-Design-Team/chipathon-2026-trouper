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
done
export LIB=$LIBD/gf180mcu_fd_sc_mcu7t5v0__tt_025C_3v30.lib O=$OUT
$OR -no_splash -exit "$HERE/cdc_structural.tcl" > "$OUT/cdc.log" 2>&1
echo "== clock-domain crossings: $(cut -f1 "$OUT/cross.tsv" | sort | uniq -c | tr '\n' ' ')  (details: $OUT/cross.tsv)"
