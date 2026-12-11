# risk72_celong_capture.tcl -- arm the 200 MHz pad ILA of a RISK72_TRIG_CE_LONG build and wait
# for CE# to be held low >= 64 dsp_clk cycles (2 us), i.e. a tCEM / stuck-CE# event. No stimulus
# of its own: run the replay (or anything) from another shell while this waits.
# Usage: vivado -mode batch -source vivado/risk72_celong_capture.tcl -tclargs <tag> [<timeout_s>]
set here [file normalize [file dirname [info script]]]
set tag  [expr {[llength $argv] > 0 ? [lindex $argv 0] : "celong"}]
set tmo  [expr {[llength $argv] > 1 ? [lindex $argv 1] : 180}]
set out_dir "$here/../tools/risk72_bench/caps/2026-11-18"
file mkdir $out_dir
open_hw_manager
connect_hw_server
open_hw_target
set dev [lindex [get_hw_devices xc7a100t*] 0]
current_hw_device $dev
set ltx "$here/../arty_dsp_emul_risk72_shim5_celong.ltx"
set_property PROBES.FILE $ltx $dev
set_property FULL_PROBES.FILE $ltx $dev
refresh_hw_device -update_hw_probes true $dev
set ila [lindex [get_hw_ilas -of_objects $dev] 0]
set p0 [get_hw_probes -of_objects $ila -filter {NAME =~ "*risk72_trigger*"}]
set_property TRIGGER_COMPARE_VALUE eq1'b1 $p0
# keep ~9.5 us of history before the trigger (2048-sample window)
set_property CONTROL.TRIGGER_POSITION 1900 $ila
run_hw_ila $ila
puts "ARMED"
if {[catch {wait_on_hw_ila $ila -timeout [expr {int(ceil($tmo / 60.0))}]} err]} {
    puts "NO TRIGGER within ${tmo}s ($err)"
    close_hw_target
    exit 0
}
# wait_on_hw_ila returns normally on timeout: check the core actually triggered.
set st [get_property STATUS.CORE_STATUS $ila]
puts "ILA core status: $st"
if {![string match -nocase "*FULL*" $st]} {
    puts "NO TRIGGER within ${tmo}s (core status $st)"
    close_hw_target
    exit 0
}
set wdata [upload_hw_ila_data $ila]
set csv "$out_dir/ila_${tag}.csv"
write_hw_ila_data -csv_file $csv -force $wdata
puts "TRIGGERED -> $csv"
close_hw_target
exit
