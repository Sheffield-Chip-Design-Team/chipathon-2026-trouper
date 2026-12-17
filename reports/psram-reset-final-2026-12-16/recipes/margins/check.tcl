read_liberty /foss/pdks/gf180mcuD/libs.ref/gf180mcu_fd_sc_mcu7t5v0/lib/gf180mcu_fd_sc_mcu7t5v0__tt_025C_3v30.lib
read_db /foss/designs/pd/pnr_margin3_10567/trouper_top.odb
read_spef /foss/designs/pd/pnr_margin3_10567/trouper_top.nom.spef
read_sdc /foss/designs/pd/pnr_margin3_10567/signoff.sdc
set_propagated_clock [all_clocks]
set fp [open "$::env(RUN_DIR)/masters.txt" w]
foreach lib [[ord::get_db] getLibs] { foreach master [$lib getMasters] { puts $fp [$master getName] } }
close $fp
foreach net [get_nets *] {
    puts "AUDIT_NET|[get_full_name $net]"
    report_check_types -max_slew -max_cap -net $net -digits 6
}
puts "ALL_NET_MARGINS_COMPLETE"
exit
