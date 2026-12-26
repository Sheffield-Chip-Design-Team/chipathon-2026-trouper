#!/bin/bash
# Functional coverage: run suites with the coverage monitor (hdl/func_cov.sv) and compare with the plan in fcov.py.
#   cocotb/run_fcov.sh [suite[:test filter] ...]     JOBS=4 at a time; output in $RUN_DIR/fcov (default <repo>/../gap_runs/fcov)
# Not included: the suites that need the recorded captures (mrc_absent_branch, weight_gen_spi_flow, ...).
# Suite results still come from run_gap_local.sh; this only measures what they reach.
set -uo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd); export ROOT OUT=${RUN_DIR:-$ROOT/../gap_runs}/fcov
SUITES=${*:-pi_host trouper_top e2e_flow e2e_extra e2e_limits blind_mode host_only_e2e bypass_e2e bypass_antenna replay_data replay_delay noise_trig gap_ctrl gap_issues gap_errata gap_psram_pins qspi_owner psram_ops w_missed w_valid_split w_shadow_lock sc_force_lock sc_ant_sel moderate_risks dbg_write dbg_write_collision dbg_probe warmup_rearm irq_pins array_sync remod_backoff bringup_src e2e_overlap fcov_fill}
mkdir -p "$OUT"
one(){
    n=${1%%:*}; t=${1#$n}; t=${t#:}; d=$OUT/$n${t:+.$(echo "$t" | tr -c "a-zA-Z0-9\n" _)}; mkdir -p "$d"; rm -f "$d/bins" "$d/results.xml"; s=$SECONDS
    [ "$ROOT/cocotb/hdl/func_cov.sv" -nt "$d/sim_build/Vtop" ] && rm -rf "$d/sim_build"     # make does not see this file
    COMPILE_ARGS="$ROOT/cocotb/hdl/func_cov.sv" PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=${PYTHONPATH:-} COCOTB_PLUSARGS="+FCOV=$d/bins" \
        make -C "$ROOT/cocotb/$n" DESIGN_ROOT="$ROOT" ${t:+COCOTB_TEST_FILTER="'$t'"} SIM_BUILD="$d/sim_build" COCOTB_RESULTS_FILE="$d/results.xml" > "$d/run.log" 2>&1
    echo "$1: $(grep -oE 'TESTS=[0-9]+ PASS=[0-9]+ FAIL=[0-9]+' "$d/run.log" | tail -1) $(sort -u "$d/bins" 2>/dev/null | wc -l | tr -d ' ') bins ($((SECONDS-s))s)"
}
export -f one
printf '%s\n' $SUITES | xargs -P "${JOBS:-4}" -n 1 bash -c 'one "$0"'
python3 "$ROOT/cocotb/fcov.py" "$OUT"
