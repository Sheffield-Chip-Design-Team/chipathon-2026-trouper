#!/bin/bash
set -euo pipefail
export PDK_ROOT=/foss/pdks PDK=gf180mcuD STD_CELL_LIBRARY=gf180mcu_fd_sc_mcu7t5v0
TRIAL_VARIANT=${TRIAL_VARIANT:-fixed}
case "$TRIAL_VARIANT" in baseline|fixed) ;; *) exit 2;; esac
INPUT=/foss/designs/risk84_trial_20261207_phaseflag_v2/$TRIAL_VARIANT
OUT=${RUN_DIR:-/foss/runs}/risk84_$TRIAL_VARIANT
mkdir -p "$OUT/run" "$OUT/inputs"
exec > >(stdbuf -oL tee "$OUT/pnr.log") 2>&1
cp -a "$INPUT/src" "$OUT/inputs/"
cp "$INPUT/manifest.json" "$OUT/inputs/manifest.json"
python3 - "$OUT/inputs" <<'PY'
from pathlib import Path
import json,hashlib,sys
r=Path(sys.argv[1])
for p,digest in json.loads((r/'manifest.json').read_text()).items():
 assert hashlib.sha256((r/p).read_bytes()).hexdigest()==digest,p
c=json.loads((r/'src/config/trouper_top.json').read_text())
assert c['CLOCK_PERIOD']==31.25 and c['DIE_AREA']=='0 0 1675 1110'
assert c['DPL_CELL_PADDING']==2 and c['PL_TARGET_DENSITY_PCT']==65
print('Verified source manifest and canonical A40 config',flush=True)
PY
cd "$OUT/inputs/src/config"
librelane --pdk "$PDK" --scl "$STD_CELL_LIBRARY" --force-run-dir "$OUT/run" trouper_top.json
