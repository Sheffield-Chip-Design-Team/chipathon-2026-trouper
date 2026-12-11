# MCP coverage audit: for every rb_* config net, classify each reached endpoint
# as single-cycle (required ~1 period) or multicycle-covered, with TT slack.
read_liberty /foss/pdks/gf180mcuD/libs.ref/gf180mcu_fd_sc_mcu7t5v0/lib/gf180mcu_fd_sc_mcu7t5v0__tt_025C_3v30.lib
read_verilog /foss/designs/mcp_coverage_audit/trouper_top.nl.v
link_design trouper_top
read_spef /foss/designs/mcp_coverage_audit/trouper_top.nom.spef
read_sdc /foss/designs/mcp_coverage_audit/signoff.sdc
set period 31.25
set out [open $::env(OUT)/coverage.tsv w]
puts $out "net\tendpoint\tendpoint_net\trequired\tslack\tcovered"
set nets [get_nets rb_*]
puts "rb_* nets: [llength $nets]"
foreach n $nets {
  set nn [get_full_name $n]
  set pes [find_timing_paths -through $n -path_delay max -group_path_count 4000 -endpoint_path_count 1 -unique_paths_to_endpoint]
  foreach pe $pes {
    set pts [get_property $pe points]
    set last [lindex $pts end]
    set slk [get_property $pe slack]
    set req [expr {[get_property $last arrival] + $slk}]
    set ep [get_full_name [get_property $pe endpoint]]
    # endpoint register's Q net name for readability
    set epn ""
    set inst [get_cells -of_objects [get_pins $ep] -quiet]
    if {$inst ne ""} {
      set qp [get_pins -quiet -of_objects $inst -filter "direction == output"]
      if {$qp ne ""} { set qn [get_nets -quiet -of_objects [lindex $qp 0]]; if {$qn ne ""} { set epn [get_full_name $qn] } }
    }
    set cov [expr {$req > 1.5*$period ? 1 : 0}]
    puts $out "$nn\t$ep\t$epn\t$req\t$slk\t$cov"
  }
}
close $out
puts "done"
