# cocotb/ — Trouper functional verification

cocotb testbenches for the Trouper top level (`src/top/trouper_top.v`). Self-contained: the
HDL harness and sim models live under `hdl/`, the Python tests under `tests/`, and each test
setup has its own directory with a `Makefile`.

## Layout

```
cocotb/
  trouper_top/     Makefile — SF7–SF12 × BW250/125 integration suite (Icarus)
  trouper_capture/ Makefile — measured-IQ playback through the full chain (Verilator)
  packet_ctrl_fsm/ Makefile — standalone cycle-accurate PCFSM/model suite (Verilator)
  hdl/
    tb_trouper_cocotb.v   — Verilog test harness (TOPLEVEL)
    psram_model.v         — APS6404L PSRAM behavioural model (8 MB; violations are fatal)
  tests/
    test_trouper_top.py       — main integration tests + shared helpers
    test_capture_playback.py  — drives trouper_top with a real capture
    test_packet_ctrl_fsm.py   — standalone PCFSM requirement tests
    packet_ctrl_fsm_model.py  — cycle-accurate reusable PCFSM reference model
    iq_capture.py             — capture → 32 MS/s ΣΔ resampling helper
    sweep_captures.py         — batch sweep driver
```

Each Makefile pulls RTL from `../../src/<block>/`, HDL from `hdl/`, and the Python module from
`tests/` (via `PYTHONPATH`). RTL is referenced — never duplicated — so the DUT always matches
`src/`.

## Running

Inside the `hpretl/iic-osic-tools:chipathon26` container (repo at `/foss/designs/lora-mimo`):

```bash
# Full SF/BW integration suite (Icarus)
cd cocotb/trouper_top && make
make TESTCASE=test_sf7_bw250,test_sf7_bw125     # subset

# Standalone packet-control FSM suite
cd cocotb/packet_ctrl_fsm && make

# Measured-IQ playback (Verilator)
cd cocotb/trouper_capture && \
  make CAPTURE_NPY=/foss/designs/lora-mimo/lora-capture/captures/<file>.npy \
       CAPTURE_SF=7 CAPTURE_BW=250 CAPTURE_NSAMP=60000
```

`DESIGN_ROOT` defaults to `/foss/designs/lora-mimo` (the container mount); override it to run
against a different checkout.

## Host software and gap-review suites

`run_gap_local.sh [suite ...]` runs these without Docker or SGE; it exits non-zero on any unexpected failure.

- `pi_host/`: the unmodified Pi programs (`fpga-emul/tools`) driving the RTL over SPI. Covers bring-up faults, every
  SF/BW, long payloads, host stalls, recovery, and combining gain with unequal antenna noise. `LONG_PAYLOAD=1` adds the
  full-length packets at all 12 settings (about an hour).
- `e2e_flow/`: compares every combiner output with the spec during replay. A planted I/Q swap in the
  replay path passed five other suites, so keep it in every regression.
- `e2e_overlap/`: packets that overlap the previous one, without (known issue) and with the `REPLAY_BACKDATE` workaround (#77).
- `ctrl_combo/`: control events that meet each other: preambles from 20 symbols before to 20 after a packet end, blind mode in and out at any phase, register writes and debug accesses on the clocks of lock and packet end, the sample counter wrapping inside a packet, a forced packet that ends in the middle of a preamble. Every packet is checked down to the combiner's output. About 25 minutes.
- `array_combo/`: two connected chips whose lock, reset and hold fall on the same few clocks. About 40 minutes; see its Makefile for running parts side by side.
- `chip_limits/`: known limits of the taped-out chip, held to what they are today: lowest signal level for a lock, locks on a carrier under the noise, no PSRAM debug access in blind mode. About 3 minutes.
- `fcov_fill/`: situations that the functional coverage plan asks for and no other suite reaches.
- `run_fcov.sh [suite[:test filter] ...]`: functional coverage. It binds `hdl/func_cov.sv` into the RTL, runs the suites and
  reports which planned situations (`fcov.py`) were not reached. The simulation results themselves do not change.
- `netlist_modes/`: all scenarios on the final netlist, without delays.
- `netlist_timing/`: the same scenarios in windows, with cell and wire delays (needs OSS CVC, see its README).

## Regression

`run_toplevel_regression_sge.sh` runs **every** suite in this directory as one SGE job:

```bash
export HLAB_SGE_URL=http://nas.home:4783
hqsub --name top_regression --project lora-mimo --cpus 8 --mem 24G \
      /srv/eda/designs/$USER/lora-mimo/cocotb/run_toplevel_regression_sge.sh
```

Two groups, split by what a suite *needs*, not by how much it is trusted:

| Group | Suites | Notes |
|---|---|---|
| `core` (default) | everything self-contained | RTL + `hdl/` only; ~40 suites |
| `capture` | `trouper_capture`, `weight_gen_spi_flow`, `capture_two_packet` | need a measured `.npy` from `$SHARED_DIR/lora-mimo-captures/captures` (read-only in every SGE job); `capture_two_packet` is ~50 min |

Further groups are `xfail` (directed benches for Open Risks #64, #67, #84), `padring`,
`gap` and `gls` (`netlist_gls`: the routed netlist in `final/nl`, so `git lfs pull` first). The summary banner says so when the `xfail` benches did not run. `all` includes them: `check_xfail.py` reports XFAIL when the failing tests and messages match the open risk, and FAIL otherwise.

Environment: `SUITE_GROUPS=core|capture|xfail|padring|gap|gls|all` (default `core` — **not** `GROUPS`, which
bash owns), `SUITES="a b c"` to override the selection entirely, `JOBS=n` to run n
suites concurrently, `DESIGN_ROOT` / `RUN_DIR` / `SHARED_DIR` for the mounts.

The script **fails if a `cocotb/<dir>/Makefile` is in neither group** — add every new
suite to `SUITES_CORE` or `SUITES_CAPTURE` at the top of the script. That check exists
because the previous hand-maintained list had drifted to 20 of 41 suites while still
printing "REGRESSION CLEAN"; two real breakages were sitting in the unrun half
(2026-08-30). A capture suite whose `.npy` mount is absent reports `SKIPPED`, never
`PASSED`, and a skip keeps the run from being reported clean.
