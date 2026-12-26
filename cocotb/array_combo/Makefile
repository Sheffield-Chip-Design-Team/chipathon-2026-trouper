# cocotb/array_combo/Makefile
# Two connected chips whose lock, reset and hold fall on the same few clocks.
# Usage (inside the chipathon26 container): make ; locally: cocotb/run_gap_local.sh array_combo
# About half an hour in one go. Parts can run side by side: make COCOTB_TEST_FILTER="'lock_skew/part=0'"

SIM           ?= verilator
TOPLEVEL_LANG  = verilog
TOPLEVEL            = tb_array_pair
COCOTB_TEST_MODULES = test_array_combo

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
    $(HDL)/psram_model.v                 \
    $(HDL)/tb_array_pair.v

EXTRA_ARGS += --timing -Wno-fatal --public-flat-rw -O3

PYTHONPATH    := $(TESTS)

COCOTB_RESULTS_FILE = results.xml

include $(shell cocotb-config --makefiles)/Makefile.sim
