# cocotb/gap_psram_trim/Makefile
# PSRAM_RD_TRIM=1 must exactly compensate a one-clock board round-trip delay on the debug read path (pin-only model, +DIN).
#
# Added by the 2026-12 verification gap review (reports/verification-gap-review-2026-12.md).
# Usage (inside the chipathon26 container): make ; locally: cocotb/run_gap_local.sh gap_psram_pins

# Icarus: Verilator 5.046 does not reproduce the model's +DIN delay (delayed
# nonblocking assignment longer than an SCK period), so this check fails there.
SIM           ?= icarus
TOPLEVEL_LANG  = verilog
TOPLEVEL            = tb_trouper_cocotb
COCOTB_TEST_MODULES = test_gap_psram_pins
COCOTB_TEST_FILTER  ?= t_trim_dbg
# TRIM=1..4 selects the setting; the board delay is TRIM clocks. 2 or more also exercises the wait counter (mutant 513).
TRIM                ?= 3
PLUSARGS            += +TRIMN=$(TRIM) +DIN=$(shell python3 -c "print(31.25*$(TRIM))")
export COCOTB_TEST_FILTER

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
    $(HDL)/psram_model_pins.v            \
    $(HDL)/tb_trouper_cocotb.v

COMPILE_ARGS += -g2012

PYTHONPATH    := $(TESTS):$(DESIGN_ROOT)

COCOTB_RESULTS_FILE = results.xml

include $(shell cocotb-config --makefiles)/Makefile.sim
