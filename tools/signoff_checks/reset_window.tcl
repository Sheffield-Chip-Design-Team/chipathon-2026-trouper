# When RESETB may rise, in ns after a rising IQ_CLK edge at the chip pins, so that every flop sees the release in
# the same clock. Uses SDC = a sign-off SDC without the RESETB false path. Same environment as sta_common.tcl.
source [file dirname [file normalize [info script]]]/sta_common.tcl
set_input_delay 0 -clock IQ_CLK [get_ports RESETB]
foreach {mm what} {max "latest safe release (recovery and setup)" min "earliest safe release (removal and hold)"} {
  array unset W
  foreach pe [find_timing_paths -path_delay $mm -from [get_ports RESETB] -group_path_count 20000 -unique_paths_to_endpoint -slack_max 1000] {
    set k "[$pe check_role]/[get_name [$pe target_clk]]"
    set s [sta::time_sta_ui [$pe slack]]
    if {![info exists W($k)] || $s < $W($k)} { set W($k) $s }
  }
  foreach k [lsort [array names W]] {
    if {[string match */IQ_CLK $k]} { puts [format "RESET %-44s %-20s %7.2f ns" $what $k [expr {$mm eq "max" ? $W($k) : -$W($k)}]] }
  }
}
