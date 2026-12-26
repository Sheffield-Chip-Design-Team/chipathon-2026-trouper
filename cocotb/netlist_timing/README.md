# netlist_timing: the routed netlist with cell and wire delays

`netlist_modes` checks what the netlist does, without delays. This suite runs short windows of the same scenarios with
the delays of the layout and a live PSRAM model. Every functional pin is compared before every clock, and all
flip-flops every 2,048 clocks. `IRQ_OUT`, `ARRAY_ACQ_N` and `DBG0` are also watched for glitches between clocks.

    export PDK=<...>/gf180mcuD SDF=<directory with nom_tt.sdf, max_ff.sdf, max_ss.sdf> CVC=<OSS CVC 7.00c>
    ./run.sh prepare            # record the scenarios, cut the windows, prepare the cell models and delay files
    ./run.sh nom_tt             # or max_ff, max_ss. LIST=<file> for some windows, JOBS=<n>

A full corner takes one to two hours with four jobs; one window about 70 seconds.

| File | Purpose |
|---|---|
| `rec.v`, `windows.py`, `flops.py` | record a scenario, choose the windows that cover the most flip-flops, state loading |
| `write_sdf.tcl` | writes the delay files from the layout |
| `cells.py`, `sdf.py` | rewrite the PDK models and the OpenSTA delay file for CVC |
| `tb_win.v` | loads the state, drives the pins, compares |
| `mem_live.v` | APS6404L behind pad and board delays; checks its datasheet limits and bus contention |
| `report.py` | adds up the logs; exit code 1 unless every window matches |
| `spi_bits.py` | tells which SPI bit a differing clock belongs to |

Two windows differ from the recording, for known reasons, and `report.py` accepts exactly those differences: three
`DBG_STATUS` reads in `source_and_probes.34` return the live debug pins, which are not synchronised (#79), and in
`blindreset.166` `RESETB` falls during a memory write (see the errata, "Reset while running").

## Options worth running

    ./run.sh nom_tt +HALF=11000              # 45 MHz: how much margin a typical chip has
    ./run.sh nom_tt +RAND=1                  # the 578 flip-flops without reset start at random values
    ./run.sh max_ss +HALF=31250 +OFF=12000   # the slow corner does not run at 32 MHz (#70), so 16 MHz

`+OFF` is when `RESETB` rises after a clock edge. It must be inside the release window of the corner (errata #72): the
slow corner needs 5.2 to 11.5 ns, with the bench's own input delay on top.

## What a clean run does not show

* No timing message is not proof of timing. A path that is far too late is captured one clock late without a message;
  only the comparison finds it. The comparison is shown to work with a late path and with a hold fault.
* Flip-flop toggles are not path coverage: static timing analysis remains the proof for paths. Some flip-flops never
  change in any scenario, mostly high bits of counters and addresses.
* The PDK models are two-state here: an unknown value cannot spread, and a violated flip-flop keeps its sampled value.
* Not covered: the real board and pad ring, on-chip variation, supply drop, the slew of `PSRAM_SCK`, SPI host timing and
  reset release (`rtl-test/tb/tb_trouper_spi_gl.v`).

This suite and the proofs of `formal/review/run.sh` are run by hand: they need tools and files that the regression
scripts do not have.
