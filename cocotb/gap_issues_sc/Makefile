# cocotb/gap_issues_sc/Makefile -- 2026-12 gap review: detector threshold top bit, overdrive clamps, unsupported SF (same bench as cocotb/sc_acc_overflow)

SIM           ?= verilator
TOPLEVEL_LANG  = verilog
TOPLEVEL            = sc_detector
COCOTB_TEST_MODULES = test_gap_issues_sc

DESIGN_ROOT   ?= /foss/designs/lora-mimo
SRC            = $(DESIGN_ROOT)/src
TESTS          = $(DESIGN_ROOT)/cocotb/tests

VERILOG_SOURCES = $(SRC)/frontend/sc_detector.v

EXTRA_ARGS += --timing -Wno-fatal --public-flat-rw

PYTHONPATH    := $(TESTS)

COCOTB_RESULTS_FILE = results.xml

include $(shell cocotb-config --makefiles)/Makefile.sim
