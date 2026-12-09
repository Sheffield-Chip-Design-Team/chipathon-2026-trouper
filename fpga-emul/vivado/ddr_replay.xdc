# DDR_REPLAY builds only. MIG pins and clocks come from the MIG IP's own XDC.
# init_calib_complete (MIG ui_clk) is a slow level into axi_inj_ctrl's 2-FF
# synchroniser on ctrl_clk; both clocks descend from sys_clk_pin, so without
# this the tool times the crossing as a related-clock path.
set_false_path -quiet -to [get_cells -quiet -hierarchical -filter {NAME =~ *ddr_calib_s1_reg*}]
