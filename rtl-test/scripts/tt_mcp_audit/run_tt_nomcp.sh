#!/bin/bash
export OUT=${RUN_DIR:-/tmp}; cd /foss/designs/mcp_coverage_audit; sta -exit -no_init nomcp.tcl 2>&1 | grep -v "^Warning" | tail -n 40 | tee $OUT/nomcp.log
