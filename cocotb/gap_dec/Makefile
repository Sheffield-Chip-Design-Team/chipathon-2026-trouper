# cocotb/gap_dec/Makefile -- 2026-12 gap review: full-scale square waves into the decimator (same bench as cocotb/decimator_golden)

SIM                  ?= verilator
TOPLEVEL_LANG        := verilog
TOPLEVEL             := sd_decimator_poly
COCOTB_TEST_MODULES = test_gap_dec

DESIGN_ROOT          ?= /foss/designs/lora-mimo
SRC                  := $(DESIGN_ROOT)/src
TESTS                := $(DESIGN_ROOT)/cocotb/tests

VERILOG_SOURCES      := $(SRC)/decimator/sd_decimator_poly.v
EXTRA_ARGS           += --timing -Wno-fatal
PYTHONPATH           := $(TESTS):$(DESIGN_ROOT)
COCOTB_RESULTS_FILE  := results.xml

include $(shell cocotb-config --makefiles)/Makefile.sim
