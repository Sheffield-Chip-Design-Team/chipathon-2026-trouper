# Setup slack of the sigma-delta re-modulator's one-clock feedback loop (out_q/out_i back to
# themselves through the three integrators). It runs on every clock from reset release
# because `en` is tied high, so it is the first failing path exercised at the slow corner.
source [file dirname [file normalize [info script]]]/sta_common.tcl
foreach p {REMOD_A_Q_OUT REMOD_A_I_OUT} {
  foreach f [get_fanin -to [get_ports $p] -startpoints_only -only_cells] {
    puts "=== $p loop flop [get_full_name $f] (lib=[file tail $::env(LIB)])"
    report_checks -path_delay max -to [get_pins [get_full_name $f]/D] -digits 3
  }
}
exit
