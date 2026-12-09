#!/bin/bash
# Full core cocotb regression on the feat/blind-combine tree (blind_feat/):
# every existing suite must stay green with BLIND_EN/TACC_FILT at reset (0),
# plus the new blind_mode suite.
#   hqsub --project lora-mimo --name blind-regress --image chipathon26 --cpus 8 --mem 24G \
#         --node proxmox-agent rtl-test/scripts/run_blind_regress_sge.sh
export DESIGN_ROOT=/foss/designs/blind_feat SUITE_GROUPS=core JOBS=${JOBS:-8}
exec bash $DESIGN_ROOT/cocotb/run_toplevel_regression_sge.sh
