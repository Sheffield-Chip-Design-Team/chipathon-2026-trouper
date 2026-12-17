#!/usr/bin/env bash
# Full canonical A40 P&R with QPI Exit recovery; TT timing acceptance.
# Submit with --project lora-mimo --image chipathon26 --cpus 10 --mem 24G.
set -euo pipefail
export PDK_ROOT=/foss/pdks PDK=gf180mcuD STD_CELL_LIBRARY=gf180mcu_fd_sc_mcu7t5v0
INPUT=${INPUT:-/foss/designs/psram_reset_main_20261216}
OUT=${RUN_DIR:-/foss/runs}/pnr_psram_reset_main
mkdir -p "$OUT/run"
exec > >(stdbuf -oL cat | tee "$OUT/pnr.log") 2>&1
printf 'PSRAM reset-recovery P&R, typical timing target; job=%s\n' "${JOB_ID:-local}"
cp -r "$INPUT/src" "$OUT/src"
cp "$INPUT/source_manifest.sha256" "$OUT/"
cp "$INPUT/provenance.txt" "$OUT/"
(cd "$OUT" && sha256sum -c source_manifest.sha256 > source_verified.txt)
python3 - "$OUT/src" <<'PY'
import json, pathlib, sys
src = pathlib.Path(sys.argv[1])
c = json.loads((src/'config/trouper_top.json').read_text())
assert c['CLOCK_PERIOD'] == 31.25
assert c['DEFAULT_CORNER'] == 'nom_tt_025C_3v30'
assert c['DPL_CELL_PADDING'] == 2 and c['PL_TARGET_DENSITY_PCT'] == 65
assert "6'd32: begin ce_n <= 1'b0; sio_oe <= 4'hF; sio_out <= 4'hF" in (src/'control/psram_buf_ctrl.v').read_text()
print('Verified canonical configuration and QPI Exit preamble')
PY
cd "$OUT/src/config"
librelane --pdk "$PDK" --scl "$STD_CELL_LIBRARY" \
    --force-run-dir "$OUT/run" trouper_top.json
printf 'Flow complete: %s\n' "$OUT/run"
