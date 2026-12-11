# Open Risk #84: capture continuity through every packet_end phase.
# Intended contract; failing phases remain visible in SUITE_GROUPS=xfail.
SIM ?= icarus
TOPLEVEL_LANG = verilog
TOPLEVEL = tb_packet_end_capture
COCOTB_TEST_MODULES = test_packet_end_capture
DESIGN_ROOT ?= /foss/designs/lora-mimo
VERILOG_SOURCES = $(DESIGN_ROOT)/src/control/psram_buf_ctrl.v \
                  $(DESIGN_ROOT)/cocotb/hdl/psram_model.v \
                  $(DESIGN_ROOT)/cocotb/hdl/tb_packet_end_capture.v
PYTHONPATH := $(DESIGN_ROOT)/cocotb/tests
COCOTB_RESULTS_FILE ?= results.xml
include $(shell cocotb-config --makefiles)/Makefile.sim
