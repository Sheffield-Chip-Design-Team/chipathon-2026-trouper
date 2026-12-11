#!/bin/bash
export OUT=${RUN_DIR:-/tmp}; cd /foss/designs/mcp_coverage_audit; sta -exit -no_init audit.tcl 2>&1 | tail -n 30 | tee $OUT/audit.log
