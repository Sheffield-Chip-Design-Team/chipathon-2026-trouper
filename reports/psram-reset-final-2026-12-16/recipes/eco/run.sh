#!/bin/bash
set -euo pipefail
export PDK_ROOT=/foss/pdks PDK=gf180mcuD STD_CELL_LIBRARY=gf180mcu_fd_sc_mcu7t5v0
export PATH=/foss/tools/openroad-librelane/bin:$PATH
D=/foss/designs/psram_reset_eco_fixed2_10539
OUT=${RUN_DIR:-/foss/runs}
(cd "$D" && sha256sum -c seed_manifest.sha256 > "$OUT/seed_verified.txt")
cp -a "$D/seed/." "$OUT/"
mkdir -p "$OUT/eco_prepare" "$OUT/eco_run"
python3 - "$D" "$OUT" <<'SETUP'
import json,pathlib,sys
d,out=map(pathlib.Path,sys.argv[1:])
s=(d/'base_env.tcl').read_text()
prefix=out/'eco_prepare/trouper_top'
s += '\nset ::env(CURRENT_ODB) '+str(out/'pnr_psram_reset_main/run/44-openroad-resizertimingpostgrt/trouper_top.odb')+'\n'
s += 'set ::env(_SDC_IN) '+str(out/'pnr_psram_reset_main/run/44-openroad-resizertimingpostgrt/trouper_top.sdc')+'\n'
s += 'set ::env(STEP_DIR) '+str(out/'eco_prepare')+'\n'
for kind,ext in [('ODB','odb'),('DEF','def'),('SDC','sdc'),('NL','nl.v'),('PNL','pnl.v')]:
 s += 'set ::env(SAVE_'+kind+') '+str(prefix)+'.'+ext+'\n'
for i,(corner,cellcorner) in enumerate([('nom_tt_025C_3v30','tt_025C_3v30'),('max_ss_125C_3v00','ss_125C_3v00'),('max_ff_n40C_3v60','ff_n40C_3v60')]):
 lib='/foss/pdks/gf180mcuD/libs.ref/gf180mcu_fd_sc_mcu7t5v0/lib/gf180mcu_fd_sc_mcu7t5v0__'+cellcorner+'.lib'
 s += 'set ::env(_LIB_CORNER_'+str(i)+') {'+corner+' '+lib+'}\n'
s += 'set ::env(_PNR_EXCLUDED_CELLS) {}\n'
(out/'eco_prepare/env.tcl').write_text(s)
state=json.loads((d/'initial_state.json').read_text())
for kind,ext in [('odb','odb'),('def','def'),('sdc','sdc'),('nl','nl.v'),('pnl','pnl.v')]:state[kind]=str(prefix)+'.'+ext
(out/'eco_initial_state.json').write_text(json.dumps(state,indent=2)+'\n')
SETUP
export SCRIPTS_DIR=/usr/local/lib/python3.12/dist-packages/librelane/scripts
export _TCL_ENV_IN="$OUT/eco_prepare/env.tcl"
openroad -exit "$D/repair.tcl" > "$OUT/eco_prepare/repair.log" 2>&1
unset _TCL_ENV_IN
cd "$OUT/pnr_psram_reset_main/src/config"
librelane --pdk "$PDK" --scl "$STD_CELL_LIBRARY" --from OpenROAD.DetailedRouting  --with-initial-state "$OUT/eco_initial_state.json" --force-run-dir "$OUT/eco_run" trouper_top.json  > "$OUT/eco_flow.log" 2>&1
