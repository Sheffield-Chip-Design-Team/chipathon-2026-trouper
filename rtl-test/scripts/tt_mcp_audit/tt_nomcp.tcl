read_liberty /foss/pdks/gf180mcuD/libs.ref/gf180mcu_fd_sc_mcu7t5v0/lib/gf180mcu_fd_sc_mcu7t5v0__tt_025C_3v30.lib
read_verilog /foss/designs/mcp_coverage_audit/trouper_top.nl.v
link_design trouper_top
read_spef /foss/designs/mcp_coverage_audit/trouper_top.nom.spef
foreach sdc {nomcp.sdc} {
  read_sdc /foss/designs/mcp_coverage_audit/$sdc
  puts "=== $sdc"
  report_wns
  report_tns
  report_worst_slack -max
  report_worst_slack -min
  set f [open $::env(OUT)/$sdc.viol w]
  foreach pe [find_timing_paths -path_delay max -slack_max 0 -group_path_count 100000 -endpoint_path_count 1 -unique_paths_to_endpoint] {
    puts $f "[get_full_name [get_property $pe startpoint]]\t[get_full_name [get_property $pe endpoint]]\t[get_property $pe slack]"
  }
  close $f
  set f [open $::env(OUT)/$sdc.lowmargin w]
  foreach pe [find_timing_paths -path_delay max -slack_max 5 -group_path_count 100000 -endpoint_path_count 1 -unique_paths_to_endpoint] {
    puts $f "[get_full_name [get_property $pe startpoint]]\t[get_full_name [get_property $pe endpoint]]\t[get_property $pe slack]"
  }
  close $f
}
