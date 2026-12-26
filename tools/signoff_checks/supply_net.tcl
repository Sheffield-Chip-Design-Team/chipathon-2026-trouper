# Writes the resistor network and cell currents of VDD and VSS for supply_em.py. Same environment as sta_common.tcl,
# plus VCD, VCD_SCOPE, VOLT and O (output directory).
source [file dirname [file normalize [info script]]]/sta_common.tcl
read_vcd -scope $::env(VCD_SCOPE) $::env(VCD)
report_activity_annotation
report_power
foreach {n v} [list VDD $::env(VOLT) VSS 0] {
  set_pdnsim_net_voltage -net $n -voltage $v
  analyze_power_grid -net $n -source_type STRAPS
  write_pg_spice -net $n -source_type STRAPS $::env(O)/$n.sp
}
