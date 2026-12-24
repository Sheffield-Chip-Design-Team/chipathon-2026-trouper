# Structural clock-domain-crossing list on the routed design.
# For every flop pin reached from the other clock domain or from an asynchronous input:
# what drives it, and what its output feeds. Env: ODB, LIB, O (output dir holding noexc.sdc =
# the signoff SDC with set_clock_groups and the async false paths removed; run.sh builds it).
set O $::env(O)
read_db $::env(ODB)
read_liberty $::env(LIB)
read_sdc $O/noexc.sdc
proc cells_of {clk} { set d [dict create]; foreach c [all_registers -clock $clk -cells] { dict set d [get_full_name $c] 1 }; return $d }
set spi [cells_of SPI_SCK]; set iq [cells_of IQ_CLK]
puts "REGS spi [dict size $spi] iq [dict size $iq]"
proc dom {pin} { global spi iq
  if {[$pin is_top_level_port]} { return "port:[get_full_name $pin]" }
  set c [get_full_name [$pin instance]]
  if {[dict exists $spi $c] && [dict exists $iq $c]} { return both }
  if {[dict exists $spi $c]} { return spi }
  if {[dict exists $iq $c]} { return iq }
  return none }
set f [open $O/cross.tsv w]
proc emit {tag ep} { global f
  set srcs [dict create]; set names {}
  foreach s [get_fanin -to $ep -startpoints_only -flat] { set d [dom $s]; dict incr srcs $d; if {[llength $names] < 6} { lappend names [get_full_name $s] } }
  set cell [$ep instance]; set outs {}; set nout 0; set direct 0
  foreach q [get_pins -quiet -of_objects $cell -filter "direction==output"] {
    foreach e [get_fanout -from $q -endpoints_only -flat] { incr nout; if {[llength $outs] < 4} { lappend outs [get_full_name $e] } }
    foreach e [get_fanout -from $q -flat -levels 1] { if {![$e is_top_level_port] && [get_full_name $e] ne [get_full_name $q]} { set lp [$e liberty_port]; if {$lp ne "NULL" && [get_full_name $e] ne ""} { incr direct } } }
  }
  puts $f "$tag\t[get_full_name $ep]\t[[$cell liberty_cell] name]\t$srcs\t$nout\t$direct\t$names\t$outs" }
set seen [dict create]
foreach c [dict keys $spi] { foreach q [get_pins -quiet -of_objects [get_cells $c] -filter "direction==output"] {
  foreach e [get_fanout -from $q -endpoints_only -flat] { if {[$e is_top_level_port]} continue
    set n [get_full_name $e]; if {[dom $e] eq "iq" && ![dict exists $seen $n]} { dict set seen $n 1; emit spi2iq $e } } } }
foreach c [dict keys $spi] { foreach ip [get_pins -quiet -of_objects [get_cells $c] -filter "direction==input"] {
  set hit 0; foreach s [get_fanin -to $ip -startpoints_only -flat] { if {[dom $s] eq "iq"} { set hit 1; break } }
  if {$hit} { emit iq2spi $ip } } }
foreach p {RESETB HOST_CS ARRAY_ACQ_N_IN SPI_MOSI IQ_CLK SPI_SCK} {
  foreach e [get_fanout -from [get_ports $p] -endpoints_only -flat] { if {[$e is_top_level_port]} continue
    puts $f "port_$p\t[get_full_name $e]\t[[[$e instance] liberty_cell] name]\t[dom $e]" } }
close $f; puts "CDC done"; exit
