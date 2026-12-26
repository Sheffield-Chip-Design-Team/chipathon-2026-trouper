# The PSRAM_SCK clock gate: how long the enable is stable before and after the clock is high at the AND gate.
# report_check_types -clock_gating_* never lists it, because a gate that only drives an output is not taken for a clock
# gate. Same environment as sta_common.tcl. PLANT=<ns> delays the enable, to show that the check can fail.
source [file dirname [file normalize [info script]]]/sta_common.tcl
set n [get_nets PSRAM_SCK_OUT]
while 1 {
  set c [get_cells -of_objects [get_pins -of_objects $n -filter "direction==output"]]
  set in [get_pins -of_objects $c -filter "direction==input"]
  if {[llength $in] != 1} break
  set n [get_nets -of_objects $in]
}
set plant [expr {[info exists ::env(PLANT)] ? $::env(PLANT) : 0}]
foreach p $in {
  sta::redirect_string_begin; report_arrival $p; set txt [sta::redirect_string_end]
  # the times in a line are min:max; a clock pin rises on the rising edge
  if {[regexp {IQ_CLK \^\) r ([\d.]+):} $txt - rise] && [regexp {IQ_CLK v\) .* f [\d.]+:([\d.]+)} $txt - fall]} continue
  if {[regexp {IQ_CLK v\) r ([\d.]+):([\d.]+) f ([\d.]+):([\d.]+)} $txt - a b c2 d]} {
    # the first number of a pair is counted from time 0 of its own edge by some versions: use the clock edge
    foreach v {a c2} { if {[set $v] < 15.625} { set $v [expr [set $v] + 15.625] } }
    set first [expr min($a, $c2) + $plant]; set last [expr max($b, $d) + $plant]
  }
}
puts [format "GATE PSRAM_SCK enable changes %.2f ns after the clock falls, %.2f ns before it rises: %s" \
  [expr $first - $fall] [expr 31.25 + $rise - $last] [expr {$first > $fall && 31.25 + $rise > $last ? "OK" : "FAIL"}]]
