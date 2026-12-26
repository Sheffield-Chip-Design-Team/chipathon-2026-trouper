# cocotb/netlist_modes/Makefile
# The routed netlist against the RTL on every output pin, across spreading factors, bandwidths, bypass and error
# cases (issue #82). Verilator, because Icarus runs the netlist at a few hundred clocks a second. netlist_gls keeps
# one setting on Icarus with the PDK's own flip-flop tables.
#
#   make            # netlist (GATES=1, default) against golden/<test>.json
#   make GATES=0    # the RTL against the same files
#   make GATES=0 WRITE=1    # re-record after an RTL change

SIM           ?= verilator
TOPLEVEL_LANG  = verilog
TOPLEVEL            = sig_bench
COCOTB_TEST_MODULES = test_netlist_modes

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
# modules, unlike UDPs, need an instance name: number them in a copy of the PDK's cell file
SIM_BUILD    ?= sim_build
CELLS_NAMED   = $(SIM_BUILD)/cells_named.v
DUT_SOURCES   = $(HDL)/gf180_udp_modules.v $(CELLS_NAMED) $(NETLIST)
EXTRA_ARGS   += -DFUNCTIONAL
ifeq ($(REC),1)
# record pins and flip-flops for the runs with delays: see ../netlist_timing
NT            = $(HDL)/../netlist_timing
DUT_SOURCES  += $(NT)/rec.v
CUSTOM_COMPILE_DEPS += $(SIM_BUILD)/flop_q.vh
EXTRA_ARGS   += -DREC -I$(SIM_BUILD)
endif
endif

VERILOG_SOURCES = $(HDL)/../netlist_modes/bench.vlt $(DUT_SOURCES) $(HDL)/psram_model_pins.v $(HDL)/tb_trouper_cocotb.v \
    $(HDL)/../netlist_modes/sig_bench.v

# only the bench is visible to the test, so the netlist can be optimised
EXTRA_ARGS += -DTROUPER_GLS --timing -Wno-fatal -Wno-lint -Wno-style --no-public-flat-rw

PYTHONPATH    := $(TESTS):$(DESIGN_ROOT)

COCOTB_RESULTS_FILE = results.xml

include $(shell cocotb-config --makefiles)/Makefile.sim

$(SIM_BUILD)/flop_q.vh: $(NETLIST) $(NT)/flops.py | $(SIM_BUILD)
	python3 $(NT)/flops.py $(NETLIST) $(SIM_BUILD)

ifeq ($(GATES),1)
$(CELLS_NAMED): $(CELLS)/gf180mcu_fd_sc_mcu7t5v0.v | $(SIM_BUILD)
	awk '/^[ \t]*gf180mcu_fd_sc_mcu7t5v0__udp_[a-z_]*\(/ {sub(/\(/, " u" ++n "(")} {print}' $< > $@
endif
