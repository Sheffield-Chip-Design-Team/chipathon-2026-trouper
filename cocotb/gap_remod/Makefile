# cocotb/gap_remod/Makefile -- 2026-12 gap review: clipped-high input to the re-modulator (same bench as cocotb/remod_golden)
SIM ?= verilator
TOPLEVEL_LANG := verilog
TOPLEVEL := remod_golden
COCOTB_TEST_MODULES = test_gap_remod
DESIGN_ROOT ?= /foss/designs/lora-mimo
SRC := $(DESIGN_ROOT)/src
TESTS := $(DESIGN_ROOT)/cocotb/tests
VERILOG_SOURCES := $(DESIGN_ROOT)/cocotb/remod_golden/remod_golden.v $(SRC)/remod/sd_remod.v $(SRC)/remod/sd_remod_multiplierless.v
EXTRA_ARGS += --timing -Wno-fatal
PYTHONPATH := $(TESTS):$(DESIGN_ROOT)
COCOTB_RESULTS_FILE := results.xml
include $(shell cocotb-config --makefiles)/Makefile.sim
