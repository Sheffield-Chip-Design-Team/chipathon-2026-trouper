#!/bin/bash
set -euo pipefail
export MP=3 THR=3
unset TABLES  # Always the full deck for this promotion.
D=/foss/designs/pd/pnr_post_10571
sha256sum "$D/trouper_top.gds"
bash "$D/klayout_drc_guarded.sh" "$D/trouper_top.gds" trouper_top D
