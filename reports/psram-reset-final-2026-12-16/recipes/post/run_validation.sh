#!/bin/bash
set -euo pipefail
export PDK_ROOT=/foss/pdks PDK=gf180mcuD
D=/foss/designs/pd/pnr_post_10571
OUT=${RUN_DIR:-/foss/runs}
mkdir -p "$OUT"
cd "$OUT"
progress() { printf '%s\n' "$1" | tee "$OUT/progress.txt"; }
progress '1/5 Typical post-route SPI simulation'
VDIR=$PDK_ROOT/$PDK/libs.ref/gf180mcu_fd_sc_mcu7t5v0/verilog
cells=()
for f in "$VDIR"/*.v; do [[ "$f" = *blackbox* ]] || cells+=("$f"); done
# Normalize only the escaped dotted cell names that Icarus SDF cannot annotate.
sed -E 's/\\u_sio_ant([0-3])\.([a-z_]+) /u_sio_ant\1_\2/g' "$D/route.nl.v" > "$OUT/spi.nl.v"
sed -E 's/u_sio_ant([0-3])\\\.([a-z_]+)/u_sio_ant\1_\2/g' "$D/typical.sdf" > "$OUT/typical.sdf"
iverilog -g2005 -gspecify -ginterconnect -s tb_trouper_spi_gl \
 -D 'GL_CORNER="nom_tt_025C_3v30"' -o "$OUT/spi.vvp" \
 "$D/spi_gl.v" "$OUT/spi.nl.v" "${cells[@]}" > "$OUT/compile.log" 2>&1
vvp -N "$OUT/spi.vvp" +SDF="$OUT/typical.sdf" +SDFSCOPE=tb_trouper_spi_gl.dut > "$OUT/spi.log" 2>&1
grep -q '=== GL SPI harness PASS' "$OUT/spi.log"
if grep -q 'FAIL' "$OUT/spi.log"; then cat "$OUT/spi.log"; exit 1; fi
printf 'SPI GLS PASS\n'

run_lvs() {
 local tag=$1 gds=$2
 mkdir -p "$OUT/$tag/extraction"; cd "$OUT/$tag"
 python3 - "$D/extract_bridged.tcl" "$gds" "$OUT/$tag" <<'PY'
import pathlib,sys
s=pathlib.Path(sys.argv[1]).read_text()
s=s.replace('/foss/designs/pd/bridged_lvs_9813/trouper_top_bridged.gds',sys.argv[2])
s=s.replace('/foss/runs/extraction',sys.argv[3]+'/extraction')
s=s.replace('/foss/runs/trouper_top_bridged.spice',sys.argv[3]+'/trouper_top_bridged.spice')
pathlib.Path('extract.tcl').write_text(s)
PY
 magic -dnull -noconsole -rcfile "$PDK_ROOT/$PDK/libs.tech/magic/gf180mcuD.magicrc" extract.tcl > magic.log 2>&1
 test -s trouper_top_bridged.spice
 local setup=/usr/local/lib/python3.12/dist-packages/librelane/scripts/netgen/setup.tcl
 test -f "$setup" || setup="$PDK_ROOT/$PDK/libs.tech/netgen/gf180mcuD_setup.tcl"
 cat > lvs.tcl <<TCL
set circuit1 [readnet spice $OUT/$tag/trouper_top_bridged.spice]
set circuit2 [readnet verilog /dev/null]
readnet spice $PDK_ROOT/$PDK/libs.ref/gf180mcu_fd_sc_mcu7t5v0/spice/gf180mcu_fd_sc_mcu7t5v0.spice \$circuit2
readnet verilog $D/trouper_top.pnl.v \$circuit2
lvs "\$circuit1 trouper_top" "\$circuit2 trouper_top" $setup $OUT/$tag/lvs.rpt -blackbox -json $OUT/$tag/lvs.json
TCL
 netgen -batch source lvs.tcl > netgen.log 2>&1
 cd "$OUT"
}
progress '2/5 Bridged-GDS LVS'
run_lvs positive "$D/trouper_top.gds"
grep -q 'Circuits match uniquely' "$OUT/positive/lvs.rpt"
printf 'Bridged LVS PASS\n'
progress '3/5 LVS negative control'
klayout -b -r "$D/inject_short.py" -rd src="$D/trouper_top.gds" \
 -rd out="$OUT/shorted.gds" -rd x=800 -rd y0=500 -rd y1=545 -rd layer=34
run_lvs negative "$OUT/shorted.gds"
if grep -q 'Circuits match uniquely' "$OUT/negative/lvs.rpt"; then echo 'NEGATIVE CONTROL FAILED'; exit 1; fi
grep -qE 'Netlists do not match|electrically shorted' "$OUT/negative/lvs.rpt"
printf 'LVS negative control PASS (short detected)\n'
progress '4/5 Tile swap and outside-A40 XOR'
klayout -b -r "$D/swap_a40.py" -rd chip_gds="$D/reference_tile.gds" \
 -rd macro_gds="$D/trouper_top.gds" -rd output_gds="$OUT/tile.gds" > "$OUT/swap.log" 2>&1
klayout -b -r "$D/xor_check.py" -rd a="$D/reference_tile.gds" \
 -rd b="$OUT/tile.gds" -rd out_json="$OUT/xor.json" > "$OUT/xor.log" 2>&1
python3 - "$OUT/xor.json" <<'PY'
import json,sys
assert json.load(open(sys.argv[1]))['pass'], 'Tile XOR failed'
PY
progress '5/5 A40 seam connectivity'
klayout -b -r "$D/seam_trace.py" -rd gds="$OUT/tile.gds" -rd out_json="$OUT/seam.json" > "$OUT/seam.log" 2>&1
python3 - "$OUT/seam.json" <<'PY'
import json,sys
r=json.load(open(sys.argv[1])); assert r['pass'], r
print('SEAM PASS:',len(r['checks']),'checks')
PY
progress '5/5 COMPLETE: SPI GLS, bridged LVS, negative control, tile XOR and seam PASS'
