#!/bin/bash
set -euo pipefail
D=/foss/designs/pd/pnr_post_10563
OUT=${RUN_DIR:-/foss/runs}
mkdir -p "$OUT"
export MCP_AUDIT_LIBERTY=/foss/pdks/gf180mcuD/libs.ref/gf180mcu_fd_sc_mcu7t5v0/lib/gf180mcu_fd_sc_mcu7t5v0__tt_025C_3v30.lib
export MCP_AUDIT_TECH_LEF=/foss/pdks/gf180mcuD/libs.ref/gf180mcu_fd_sc_mcu7t5v0/techlef/gf180mcu_fd_sc_mcu7t5v0__nom.tlef
export MCP_AUDIT_CELL_LEF=/foss/pdks/gf180mcuD/libs.ref/gf180mcu_fd_sc_mcu7t5v0/lef/gf180mcu_fd_sc_mcu7t5v0.lef
export MCP_AUDIT_SDC="$D/signoff.sdc"
for stage in synth route; do
 export MCP_AUDIT_STAGE=$stage MCP_AUDIT_REPORT="$OUT/mcp_audit_$stage.evidence"
 export MCP_AUDIT_NETLIST="$D/${stage}.nl.v" MCP_AUDIT_SPEF=""
 if [ "$stage" = route ]; then export MCP_AUDIT_SPEF="$D/trouper_top.nom.spef"; fi
 openroad -exit "$D/mcp_audit.tcl" > "$OUT/mcp_audit_$stage.log" 2>&1
 echo "$stage evidence collected"
done
