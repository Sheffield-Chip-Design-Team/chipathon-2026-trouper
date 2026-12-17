source $::env(SCRIPTS_DIR)/openroad/common/io.tcl
read_current_odb
source $::env(SCRIPTS_DIR)/openroad/common/dpl_cell_pad.tcl
set_propagated_clock [all_clocks]
set_thread_count 10
set block $::block
set dbu [$block getDbUnitsPerMicron]
set delta_area 0.0
set resized {}
proc signal_map {inst} {
    set result [dict create]
    foreach it [$inst getITerms] {
        set mt [$it getMTerm]
        if {[$mt getSigType] in {POWER GROUND}} {continue}
        set net [$it getNet]
        if {$net eq "NULL" || $net eq ""} {set name UNCONNECTED} else {set name [$net getName]}
        dict set result [$mt getName] $name
    }
    return $result
}
foreach {name old new} {
    _33438_ clkinv_1 clkinv_2
    _33505_ clkinv_1 clkinv_2
    _40047_ aoi222_1 aoi222_2
    _46484_ nor3_1 nor3_2
    _47307_ aoi221_1 aoi221_2
    _47308_ aoi211_1 aoi211_2
    _47319_ oai21_1 oai21_2
    _47320_ xor2_1 xor2_2
    _47339_ xnor2_1 xnor2_2
    _47357_ oai21_1 oai21_2
    _48250_ aoi21_1 aoi21_2
    _49099_ aoi21_1 aoi21_2
    _49216_ aoi21_1 aoi21_2
    _71275_ buf_1 buf_2
    _39820_ nor4_1 nor4_2
    _40146_ nor4_1 nor4_2
    _46824_ xor2_1 xor2_2
    _46851_ nand2_1 nand2_2
    _47297_ oai21_1 oai21_2
    _49213_ aoi21_1 aoi21_2
    _70284_ dffq_1 dffq_2
    _70288_ dffq_1 dffq_2
} {
    set inst [$block findInst $name]
    if {$inst eq "NULL"} {error "Missing ECO instance $name"}
    set old_full gf180mcu_fd_sc_mcu7t5v0__$old
    set new_full gf180mcu_fd_sc_mcu7t5v0__$new
    set master [$inst getMaster]
    if {[$master getName] ne $old_full} {error "Unexpected ECO master at $name: [$master getName]"}
    set before [signal_map $inst]
    set area_before [expr {[$master getWidth]*[$master getHeight]/double($dbu*$dbu)}]
    replace_cell $name $new_full
    set master [$inst getMaster]
    if {[$master getName] ne $new_full} {error "OpenDB master did not update at $name"}
    set after [signal_map $inst]
    if {[lsort [dict keys $before]] ne [lsort [dict keys $after]]} {error "Pin set changed at $name"}
    dict for {pin net} $before {
        if {[dict get $after $pin] ne $net} {error "Connectivity changed at $name/$pin"}
    }
    set delta [expr {[$master getWidth]*[$master getHeight]/double($dbu*$dbu)-$area_before}]
    set delta_area [expr {$delta_area+$delta}]
    lappend resized $inst
    puts "ECO_REPLACE|$name|$old_full|$new_full|area_delta=$delta"
}
puts "ECO_TOTAL_AREA_DELTA_UM2=$delta_area"
foreach inst $resized { $inst setPlacementStatus PLACED }
set original_status [dict create]
foreach other [$block getInsts] {
    if {$other in $resized} {continue}
    set status [$other getPlacementStatus]
    if {$status eq "PLACED"} {
        dict set original_status [$other getName] $status
        $other setPlacementStatus LOCKED
    }
}
puts "ECO_LOCAL_PLACEMENT: fixed [dict size $original_status] unchanged instances"
detailed_placement -max_displacement {500 400}
dict for {name status} $original_status { [$block findInst $name] setPlacementStatus $status }
check_placement -verbose
source $::env(SCRIPTS_DIR)/openroad/common/grt.tcl
write_views
exit
