# Checks the sign-off run did not make, on the routed layout. Same environment as sta_common.tcl.
#   margin  worst setup/hold with 5 % and 10 % on-chip variation, and with a 40/60 and 60/40 input clock
#   limits  slew, capacitance, fanout
# Recovery and removal are in reset_window.tcl and the PSRAM_SCK gate in psram_gate.tcl: the sign-off constraints
# exclude RESETB, and OpenSTA does not see the gate, so report_check_types finds no paths for either.
#   load    timing with the organisers' pad input capacitance on every output (LOAD_LIB: gf180mcu_fd_io .lib)
source [file dirname [file normalize [info script]]]/sta_common.tcl
proc ws {tag} {
  puts [format "MARGIN %-12s setup %8.3f (%d)  hold %8.3f (%d)" $tag \
    [expr [sta::worst_slack_cmd max]*1e9] [sta::endpoint_violation_count max] \
    [expr [sta::worst_slack_cmd min]*1e9] [sta::endpoint_violation_count min]]
}
proc iq_clock {width} {
  create_clock -name IQ_CLK -period 31.25 -waveform [list 0 $width] [get_ports IQ_CLK]
  set_clock_uncertainty 0.5 [get_clocks IQ_CLK]
  set_propagated_clock [all_clocks]
}
ws signoff
puts "=== slew, capacitance and fanout violators"
report_check_types -max_slew -max_capacitance -max_fanout -violators
foreach d {0.05 0.10} {
  set_timing_derate -early [expr 1.0-$d]; set_timing_derate -late [expr 1.0+$d]
  ws "derate $d"
}
set_timing_derate -early 1.0; set_timing_derate -late 1.0
foreach {name width} {duty40 12.5 duty60 18.75} { iq_clock $width; ws $name }
iq_clock 15.625
if {[info exists ::env(LOAD_LIB)]} {
  read_liberty $::env(LOAD_LIB)
  # pF on each pad-cell input pin, plus 0.03 pF of ring wire
  array set cap {_OUT 0.037 _OE 0.0875 _IE 0.0144 _CS 0.023 _SL 0.032 _PU 0.079 _PD 0.049 PDRV0 0.031 PDRV1 0.033}
  foreach p [all_outputs] {
    foreach {k v} [array get cap] { if {[string match *$k [get_full_name $p]]} { set_load [expr $v+0.03] $p } }
  }
  set_driving_cell -lib_cell gf180mcu_fd_io__in_c -pin Y -input_transition_rise 1.0 -input_transition_fall 1.0 [all_inputs]
  ws "pad load"
}
