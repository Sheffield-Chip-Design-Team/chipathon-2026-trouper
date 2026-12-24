# Shared setup for the review STA scripts. Environment:
#   ODB     routed database of the signed-off layout (OpenROAD .odb)
#   SPEF    extracted parasitics for the RC corner
#   LIB     liberty file for the PVT corner (gf180mcu_fd_sc_mcu7t5v0__<corner>.lib)
#   SDC     constraints (default: src/config/pnr_32m_scoped_v25_b6_signoff.sdc)
# final/ ships DEF/GDS/netlists but no .odb or .spef: rebuild them by running the
# LibreLane sign-off steps (OpenROAD.RCX) on final/def/trouper_top.def.
set here [file dirname [file normalize [info script]]]
if {![info exists ::env(SDC)]} { set ::env(SDC) $here/../../src/config/pnr_32m_scoped_v25_b6_signoff.sdc }
read_db $::env(ODB)
read_liberty $::env(LIB)
read_sdc $::env(SDC)
set_propagated_clock [all_clocks]
read_spef $::env(SPEF)
proc drv {pat} {
  set cells {}
  foreach n [get_nets -hierarchical $pat] {
    foreach p [get_pins -of_objects $n -filter "direction==output"] { lappend cells [get_cells -of_objects $p] }
  }
  return $cells
}
proc rpt {tag from to} {
  puts "=== ARC $tag (lib=[file tail $::env(LIB)], sdc=[file tail $::env(SDC)])"
  if {[llength $from] == 0} { puts "  (no start cells matched)"; return }
  if {$to eq ""} { report_checks -path_delay max -from $from -digits 2 -format full -group_path_count 1
  } else { report_checks -path_delay max -from $from -to $to -digits 2 -format full -group_path_count 1 }
}
