# PSRAM read-data hold check on the routed netlist (issue #82).
# The signoff SDC uses set_input_delay -min 2.0 (APS6404L tACLK min); the
# datasheet output hold tKOH is 1.5 ns. This re-times the SIO input paths with
# other -min values. Analysis only: no constraint file is changed.
# Env: CORNER, RC (min|nom|max), IN (dir with netlist + SPEF), SDC
set c $::env(CORNER); set rc $::env(RC); set in $::env(IN)
read_liberty /foss/pdks/gf180mcuD/libs.ref/gf180mcu_fd_sc_mcu7t5v0/lib/gf180mcu_fd_sc_mcu7t5v0__$c.lib
read_verilog $in/trouper_top.nl.v
link_design trouper_top
read_spef $in/trouper_top.$rc.spef
read_sdc $::env(SDC)
set_propagated_clock [all_clocks]
set sio [get_ports {PSRAM_SIO_0_IN PSRAM_SIO_1_IN PSRAM_SIO_2_IN PSRAM_SIO_3_IN}]
# 2.0 = signoff control; 1.5 = tKOH with zero pad/board delay; 0.0 = margin probe
foreach d {2.0 1.5 0.0} {
    set_input_delay -clock_fall -min $d -clock PSRAM_SCK $sio
    puts "#### $c rc=$rc input_delay_min=$d"
    report_checks -path_delay min -from $sio -group_path_count 4 \
        -format full_clock_expanded -digits 3
}
