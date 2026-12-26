#!/bin/bash
# The routed netlist with cell and wire delays, in short windows of every netlist_modes scenario.
#
#   run.sh prepare              record the scenarios on the zero-delay netlist, cut the windows, prepare the models
#   run.sh <corner> [args]      run all windows: nom_tt, max_ff, max_ss. LIST=<file> for some of them, JOBS=<n>
#                               args go to the bench: +BOARD=<ps> one-way board delay, +HALF=<ps>, +OFF=<ps>
#                               (RESETB release after the clock edge), +RAND=<seed> random power-up values
#
# A window loads the recorded state of all flip-flops and runs 2048 clocks at speed. Every functional pin is compared
# before every clock and all flip-flops every 2048 clocks. The memory is live (mem_live.v): it hears the chip's delayed pins
# through the PDK's pad delays and answers with the datasheet's. RECORDED=1 plays back the recorded answers instead
# (not together with a small +OFF: the recorded answers are placed for the normal phase).
# Coverage counts only what happens after the first 128 clocks, when the multi-clock paths are in motion again; the
# runs named <scenario>.0x<n> start inside reset and are not broken up.
#
# Needs: Verilator and cocotb, OSS CVC 7.00c (CVC=<command>), the PDK (PDK=<...>/gf180mcuD) and the OpenSTA delay
# files of the layout (SDF=<directory> with <corner>.sdf, written by write_sdf.tcl).
# Not covered: SPI host timing and reset release (rtl-test/tb/tb_trouper_spi_gl.v), and the real board.
set -e
here=$(cd "$(dirname "$0")" && pwd); root=$(cd "$here/../.." && pwd)
work=${WORK:-$here/work}; cells=$PDK/libs.ref/gf180mcu_fd_sc_mcu7t5v0/verilog; mkdir -p "$work"

if [ "$1" = prepare ]; then
  python3 "$here/cells.py" "$cells" "$work/cells.v"
  python3 "$here/flops.py" "$root/final/nl/trouper_top.nl.v" "$work"
  # CVC does not take a dot inside a name of the delay file
  sed -E 's/\\u_sio_ant([0-3])\.([a-z]+) /u_sio_ant\1_\2 /g' "$root/final/nl/trouper_top.nl.v" > "$work/nl.v"
  for c in nom_tt:max max_ss:max max_ff:min; do python3 "$here/sdf.py" "$SDF/${c%:*}.sdf" "$work/${c%:*}.sdf" ${c#*:}; done
  names=$(cd "$here/../netlist_modes/golden" && ls | sed 's/\.json//' | grep -v other_settings) more=other_settings
  for s in $names $more; do
    make -C "$here/../netlist_modes" DESIGN_ROOT="$root" CELLS="$cells" REC=1 SIM_BUILD="$work/sim" \
      COCOTB_TEST_FILTER="'[.]$s\$\$'" COCOTB_RESULTS_FILE="$work/$s.xml" PLUSARGS="+REC=$work/$s"
  done
  # bypass_blind, then blind in the same simulation: the only recording with a reset while the chip is working
  make -C "$here/../netlist_modes" DESIGN_ROOT="$root" CELLS="$cells" REC=1 SIM_BUILD="$work/sim" \
    COCOTB_TEST_FILTER="'blind\$\$'" COCOTB_RESULTS_FILE="$work/blindreset.xml" PLUSARGS="+REC=$work/blindreset"
  python3 "$here/windows.py" -k 3 --long debug_window:0:4 sf7_bw250:0:122 --also blindreset:166 \
    --trim sf7_bw250:2 sf7_bw125:1 -- \
    "$work/flops.txt" "$work/win" $(for s in $names blindreset; do echo "$s=$work/$s"; done)
  # other_settings changes the read trim as it runs, so its windows are cut separately
  for t in "0 0 1 2 3 4" "1 60 160" "2 219 370"; do
    set -- $t; trim=$1; shift
    python3 "$here/windows.py" -k 0 --also $(for b; do echo other_settings:$b; done) --trim other_settings:$trim -- \
      "$work/flops.txt" "$work/win$trim" other_settings="$work/other_settings"
    cat "$work/win$trim/all.lst" >> "$work/win/all.lst"
  done
  exit
fi

corner=$1; shift
case $corner in  # pads at 20 pF, full drive (PDK liberty): SCK rise and fall, CE#/SIO rise and fall, input; memory tACLK
  nom_tt) p="+CKR=3570 +CKF=3642 +DR=3411 +DF=3586 +PI=1611 +TACLK=5500";;
  max_ss) p="+CKR=6666 +CKF=6634 +DR=6368 +DF=6586 +PI=2964 +TACLK=5500";;
  max_ff) p="+CKR=2197 +CKF=2317 +DR=2099 +DF=2251 +PI=990 +TACLK=2000";;
  *) sed -n 2,20p "$0"; exit 1;;
esac
[ "$RECORDED" = 1 ] || p="$p +LIVE"
list=${LIST:-$work/win/all.lst}; jobs=${JOBS:-4}; out=$work/out.$corner; rm -rf "$out"; mkdir -p "$out"
for ((j = 0; j < jobs; j++)); do
  mkdir "$out/$j"; awk "NR % $jobs == $j" "$list" > "$out/$j/list"
  (cd "$out/$j" && ${CVC:-cvc64} +interp +typdelays +incdir+"$work" "$here/tb_win.v" "$here/mem_live.v" "$work/nl.v" \
     -v "$work/cells.v" +WIN="$out/$j/list" +sdf_annotate "$work/$corner.sdf+tb_win.u_dut" $p "$@" > log 2>&1) &
done
wait
# timing-check messages before the first window belong to loading, not to the chip
python3 "$here/report.py" "$list" "$out"/*/log
