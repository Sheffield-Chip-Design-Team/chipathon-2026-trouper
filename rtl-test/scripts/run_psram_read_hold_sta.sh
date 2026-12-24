#!/bin/bash
# PSRAM read-hold STA (issue #82). Stage the routed netlist and SPEFs of the
# run under test in $IN first, then:
#   hqsub --name psram_hold --project lora-mimo --image chipathon26 \
#         /foss/designs/rtl-test/scripts/run_psram_read_hold_sta.sh
set -uo pipefail
D=${DESIGN_ROOT:-/foss/designs}
export IN=${IN:-$D/rtl-test/psram_hold_inputs}
export SDC=${SDC:-$D/src/config/pnr_32m_scoped_v25_b6_signoff.sdc}
md5sum "$IN"/trouper_top.* "$SDC"
for CORNER in ff_n40C_3v60 tt_025C_3v30 ss_125C_3v00; do
    for RC in min nom max; do
        CORNER=$CORNER RC=$RC sta -no_splash -exit "$D/rtl-test/scripts/psram_read_hold_sta.tcl"
    done
done
