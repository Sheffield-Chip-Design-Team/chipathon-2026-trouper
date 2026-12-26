# cocotb/netlist_gls/Makefile
# The SF7/BW250 full-chain scenario on the routed netlist (final/nl, Git LFS),
# pins only, with the datasheet-driven PSRAM model (issue #82).
#
# Usage (inside the chipathon26 container):
#   make            # netlist (GATES=1, default)
#   make GATES=0    # same tests on the RTL
#   make GATES=0 WRITE=1 COCOTB_TEST_MODULES=test_netlist_signature   # re-record golden.json after an RTL change

SIM           ?= icarus
TOPLEVEL_LANG  = verilog
TOPLEVEL            = tb_trouper_cocotb
COCOTB_TEST_MODULES = test_netlist_signature,test_netlist_gls

DESIGN_ROOT   ?= /foss/designs/lora-mimo
SRC            = $(DESIGN_ROOT)/src
HDL            = $(DESIGN_ROOT)/cocotb/hdl
TESTS          = $(DESIGN_ROOT)/cocotb/tests
NETLIST       ?= $(DESIGN_ROOT)/final/nl/trouper_top.nl.v
CELLS         ?= /foss/pdks/gf180mcuD/libs.ref/gf180mcu_fd_sc_mcu7t5v0/verilog
GATES         ?= 1

DUT_SOURCES = \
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
    $(SRC)/remod/sd_remod_multiplierless.v

ifeq ($(GATES),1)
DUT_SOURCES   = $(CELLS)/primitives.v $(CELLS)/gf180mcu_fd_sc_mcu7t5v0.v $(NETLIST)
COMPILE_ARGS += -DTROUPER_GLS -DFUNCTIONAL
endif

VERILOG_SOURCES = $(DUT_SOURCES) $(HDL)/psram_model_pins.v $(HDL)/tb_trouper_cocotb.v

COMPILE_ARGS += -g2012

PYTHONPATH    := $(TESTS):$(DESIGN_ROOT)

COCOTB_RESULTS_FILE = results.xml

include $(shell cocotb-config --makefiles)/Makefile.sim
