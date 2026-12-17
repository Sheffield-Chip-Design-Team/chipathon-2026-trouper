#!/bin/bash
# =====================================================================
# Open Risk #54 / spi-slave-verification-plan test 18  --  MIN_FF (hold) corner
#
# The tapeout-candidate signoff config (src/config/trouper_top.json) has
# STA_CORNERS = {nom_tt, max_ss, max_ff} and HOLD_VIOLATION_CORNERS = [""],
# so it never emits a fast / min-parasitic SDF. This job derives
# min_ff_n40C_3v60 SDF directly from the SAME routed database + min-RC
# SPEF that sizing-ECO job 10571 produced (no new P&R, no placement perturbation),
# then runs the black-box gate-level host-SPI harness against it.
#
# min_ff = fast-fast silicon (-40C / 3.60 V) + minimum extracted RC =
# the hold / edge-ordering corner -- what matters for a CDC boundary
# sim. NOT timing signoff; STA remains authoritative.
# =====================================================================
set -u
export PDK_ROOT=/foss/pdks
export PDK=gf180mcuD

CAND=/foss/designs/pd/pnr_post_10571/minff         # staged from job 10571 eco_run/final/
ODB=$CAND/trouper_top.odb
SPEF=$CAND/spef/min/trouper_top.min.spef
SDC=$CAND/trouper_top.sdc
NL=$CAND/trouper_top.nl.v
FFLIB=$PDK_ROOT/$PDK/libs.ref/gf180mcu_fd_sc_mcu7t5v0/lib/gf180mcu_fd_sc_mcu7t5v0__ff_n40C_3v60.lib
TB=/foss/designs/pd/pnr_post_10571/spi_gl.v
CORNER=min_ff_n40C_3v60

OUT=${RUN_DIR:-/foss/runs}/gl_spi_sdf_item54_minff
mkdir -p "$OUT"
LOG=$OUT/gl_spi_sdf_minff.log
exec > >(stdbuf -oL cat | tee "$LOG") 2>&1
cd "$OUT"

echo "=== Open Risk #54 GL SPI harness  MIN_FF corner  START $(date --iso-8601=seconds) on $(hostname) ==="
iverilog -V 2>/dev/null | head -1
openroad -version 2>/dev/null | head -1
echo
echo "--- input checksums ---"
md5sum "$ODB" "$SPEF" "$SDC" "$NL" "$TB"
echo

# ---------- 1. derive min_ff SDF from the routed DB + min SPEF ----------
SDF=$OUT/trouper_top__${CORNER}.sdf
cat > "$OUT/gen_sdf.tcl" <<TCL
read_liberty $FFLIB
read_db      $ODB
read_spef    $SPEF
read_sdc     $SDC
set_propagated_clock [all_clocks]
puts "=== STA hold summary (min_ff, informational) ==="
report_worst_slack -min
report_tns -min
write_sdf -corner default -include_typ $SDF
puts "=== wrote $SDF ==="
exit
TCL
echo "--- OpenROAD: generating $CORNER SDF ---"
openroad -no_init -exit "$OUT/gen_sdf.tcl"
rc=$?
echo "openroad rc=$rc"
if [ ! -s "$SDF" ]; then echo "SDF GENERATION FAILED"; exit 1; fi
ls -la "$SDF"; md5sum "$SDF"

# Legacy netlists can have escaped dotted instance names (\u_sio_antN.antsplit) that
# crash iverilog SDF annotation (job 9817). Rename them in both netlist and SDF
# (rename-only, same as GLS job 9822); STA above used the original names.
sed -E 's/\\u_sio_ant([0-3])\.([a-z_]+) /u_sio_ant\1_\2/g' "$NL" > "$OUT/trouper_top.renamed.nl.v"
sed -E 's/u_sio_ant([0-3])\\\.([a-z_]+)/u_sio_ant\1_\2/g' "$SDF" > "$OUT/trouper_top__${CORNER}.renamed.sdf"
echo "renamed netlist: $(grep -c 'u_sio_ant[0-3]_antsplit' "$OUT/trouper_top.renamed.nl.v") hits, escaped left: $(grep -c 'u_sio_ant[0-3]\.antsplit' "$OUT/trouper_top.renamed.nl.v")"
echo "renamed SDF: $(grep -c 'u_sio_ant[0-3]_antsplit' "$OUT/trouper_top__${CORNER}.renamed.sdf") hits, escaped left: $(grep -c 'u_sio_ant[0-3]\\\.antsplit' "$OUT/trouper_top__${CORNER}.renamed.sdf")"
NL=$OUT/trouper_top.renamed.nl.v
SDF=$OUT/trouper_top__${CORNER}.renamed.sdf
echo

# ---------- 2. compile + run the black-box harness ----------
VDIR=$PDK_ROOT/$PDK/libs.ref/gf180mcu_fd_sc_mcu7t5v0/verilog
CELLS=$(find "$VDIR" -maxdepth 1 -name '*.v' ! -name '*blackbox*' | sort)
VVP=$OUT/tb_${CORNER}.vvp
echo "--- iverilog compile ---"
iverilog -g2005 -gspecify -ginterconnect \
    -s tb_trouper_spi_gl \
    -D GL_CORNER="\"$CORNER\"" \
    -o "$VVP" \
    "$TB" "$NL" $CELLS
rc=$?
if [ $rc -ne 0 ]; then echo "COMPILE FAILED rc=$rc"; exit $rc; fi

echo "--- vvp run (SDF MINIMUM) ---"
vvp -N "$VVP" +SDF="$SDF" +SDFMTM=MINIMUM +SDFSCOPE=tb_trouper_spi_gl.dut
sim_rc=$?
if [ "$sim_rc" -ne 0 ]; then echo "SIMULATION FAILED rc=$sim_rc"; exit "$sim_rc"; fi
if [ -f "$OUT/sdf_annotate.log" ]; then head -30 "$OUT/sdf_annotate.log"; fi
echo "=== SIMULATION EXIT $sim_rc $(date --iso-8601=seconds) ==="

if grep -q 'GL SPI harness FAIL' "$LOG"; then exit 1; fi
grep -q 'GL SPI harness PASS' "$LOG"
