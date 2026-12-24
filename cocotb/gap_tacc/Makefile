# cocotb/gap_tacc/Makefile -- 2026-12 gap review: anti-phase pair clamps negative (same bench as cocotb/tacc_acc_overflow)

SIM           ?= verilator
TOPLEVEL_LANG  = verilog
TOPLEVEL            = training_acc
COCOTB_TEST_MODULES = test_gap_tacc

DESIGN_ROOT   ?= /foss/designs/lora-mimo
SRC            = $(DESIGN_ROOT)/src
TESTS          = $(DESIGN_ROOT)/cocotb/tests

VERILOG_SOURCES = $(SRC)/combiner/training_acc.v

EXTRA_ARGS += --timing -Wno-fatal --public-flat-rw

PYTHONPATH    := $(TESTS)

COCOTB_RESULTS_FILE = results.xml

include $(shell cocotb-config --makefiles)/Makefile.sim
