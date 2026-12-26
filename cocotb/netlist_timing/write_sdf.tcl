# Delay files of the layout for run.sh, one corner per call (OpenROAD):
#   CORNER=tt_025C_3v30 RC=nom SPEF=<dir> PDK=<...>/gf180mcuD OUT=<dir> openroad -exit -no_splash write_sdf.tcl
# Corners used: nom_tt_025C_3v30, max_ff_n40C_3v60, max_ss_125C_3v00 (link them to nom_tt.sdf, max_ff.sdf, max_ss.sdf).
# SPEF/<rc>.spef: parasitics extracted from final/def (LibreLane step OpenROAD.RCX); the repository does not hold them.
set root [file normalize [file dirname [info script]]/../..]
set lib $::env(PDK)/libs.ref/gf180mcu_fd_sc_mcu7t5v0
read_lef $lib/techlef/gf180mcu_fd_sc_mcu7t5v0__nom.tlef
foreach f [glob $lib/lef/*.lef] { read_lef $f }
read_def $root/final/def/trouper_top.def
read_liberty $lib/lib/gf180mcu_fd_sc_mcu7t5v0__$::env(CORNER).lib
read_sdc $root/final/sdc/trouper_top.sdc
set_propagated_clock [all_clocks]
read_spef $::env(SPEF)/$::env(RC).spef
write_sdf -corner default -divider . -include_typ $::env(OUT)/$::env(RC)_$::env(CORNER).sdf
