# cocotb/fcov_fill/Makefile
# Situations that the functional coverage plan (fcov.py) asks for and no other suite reaches.
#
# Added by the 2026-12 verification gap review (reports/verification-gap-review-2026-12.md).
# Usage (inside the chipathon26 container): make ; locally: cocotb/run_gap_local.sh fcov_fill

SIM           ?= verilator
TOPLEVEL_LANG  = verilog
TOPLEVEL            = tb_e2e
COCOTB_TEST_MODULES = test_fcov_fill

DESIGN_ROOT   ?= /foss/designs/lora-mimo
SRC            = $(DESIGN_ROOT)/src
HDL            = $(DESIGN_ROOT)/cocotb/hdl
TESTS          = $(DESIGN_ROOT)/cocotb/tests

VERILOG_SOURCES = \
    $(SRC)/top/trouper_top.v             \
    $(SRC)/decimator/sd_decimator_poly.v \
    $(SRC)/frontend/dc_removal.v         \
    $(SRC)/frontend/sc_detector.v        \
    $(SRC)/combiner/training_acc.v       \
    $(SRC)/combiner/mrc_combiner.v       \
    $(SRC)/debug/bringup_src.v           \
    $(SRC)/control/packet_ctrl_fsm.v     \
    $(SRC)/control/psram_buf_ctrl.v      \
    $(SRC)/control/spi_slave.v           \
    $(SRC)/control/reg_bank.v            \
    $(SRC)/remod/sd_remod.v              \
    $(SRC)/remod/sd_remod_multiplierless.v \
    $(HDL)/psram_model_e2e.v             \
    $(HDL)/tb_e2e.v

EXTRA_ARGS += --timing -Wno-fatal --public-flat-rw -I$(HDL) -O3

PYTHONPATH    := $(TESTS):$(DESIGN_ROOT)

COCOTB_RESULTS_FILE = results.xml

include $(shell cocotb-config --makefiles)/Makefile.sim
