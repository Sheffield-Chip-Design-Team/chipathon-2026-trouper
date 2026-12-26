# FPGA Emulation — Hardware Setup (Arty A7-100T)

Bring-up reference for the LoRa MIMO DSP-chain FPGA emulation on the Digilent
Arty A7-100T (`xc7a100tcsg324-1`). Covers the clock tree, UART console, and
Ethernet datapath. Verified working 2026-06-15 (UART console + `ping` to the
board both functional).

The Vivado block design is built script-only by `vivado/create_project.tcl`
(no checked-in `.bd`/`.xpr`). Build flow and firmware are at the end.

> **⚠ Sections 1–4 describe the ORIGINAL 2026-06 bring-up.** The 2026-07 re-pin
> to the MISO front-end test PCB changed several of these — notably the DSP
> **is no longer clocked by the MMCM `clk_out2`** (it now runs from the SX1257
> `CLK_OUT` on pin **F4**), `axi_dsp_ctrl` is now `axi_inj_ctrl`, the SX1257 I/Q
> pins moved, PSRAM is now a real external chip, and the host SPI slave can be
> driven by a real RPi. **Section 6 is the current pin map and takes precedence.**

---

## 1. Clock setup

Single MMCM (`clk_wiz_0`) fed by the on-board 100 MHz oscillator. **VCO = 800 MHz**
(`M=8`, `D=1`) so all three outputs use **integer** dividers — important, see the
Ethernet note below.

| clk_wiz output | Freq    | Divider   | Drives                                                     |
|----------------|---------|-----------|------------------------------------------------------------|
| `clk_in1`      | 100 MHz | (input)   | board oscillator, pin **E3**                               |
| `clk_out1`     | 100 MHz | 800/8     | MicroBlaze + AXI bus: EmacLite, Quad SPI, UARTLite, timer, MDM |
| `clk_out2`     | 32 MHz  | 800/25    | Free-running FPGA control domain (`axi_inj_ctrl`, clock monitor) |
| `clk_out3`     | 25 MHz  | 800/32    | Ethernet PHY reference clock → `eth_ref_clk` (pin **G18**) |

The MMCM reset is held inactive. Pin **C2** is the Arty's `ck_rst` signal, not
BTN0, and is deliberately not constrained as an external reset input.

**Two clock domains:**
- **100 MHz** — MicroBlaze and all standard AXI peripherals.
- **32 MHz MMCM control** — FPGA-only AXI helpers. SmartConnect performs the
  100→32 MHz clock-domain crossing.
- **32 MHz SX1257 sample clock** — the Trouper DSP chain. This clock may be absent
  until the radios are configured and therefore must not clock an AXI slave
  needed during boot.

The DSP chain is synchronous to `sx_clk_out` on F4. `axi_inj_ctrl` and
`axi_clk_sync_mon` use free-running `clk_out2`; injection outputs cross into the
sample-clock domain and still require an explicit CDC audit.

**MicroBlaze arithmetic configuration:** hardware integer multiply, integer
divide, and barrel shifting are enabled; FPU and instruction/data caches remain
disabled. Code and data use the deterministic 64 KiB LMB BRAM. `axi_timer_0`
runs at 100 MHz (10 ns/tick) for kernel, SPI, and end-to-end latency benchmarks.

**Post-route result (Vivado 2025.2, 2026-07-12):** all timing constraints pass.
Overall WNS is +1.341 ns, WHS is +0.051 ns, and pulse-width slack is +3.000 ns.
The generated bitstream is `fpga-emul/arty_dsp_emul.bit`.

---

## 2. UART console

USB-UART bridge (FTDI) on the Arty, exposed as `/dev/ttyUSB1` on the host.

| Signal             | FPGA dir | Pin  | Notes                                  |
|--------------------|----------|------|----------------------------------------|
| `UART_0_txd` (TX)  | output   | D10  | Digilent net `uart_rxd_out` (FPGA → host) |
| `UART_0_rxd` (RX)  | input    | A9   | Digilent net `uart_txd_in`  (host → FPGA) |

- IP: `axi_uartlite`, base **0x40600000**, **115200** 8N1.
- Register map: RX_FIFO `+0x00`, TX_FIFO `+0x04`, STATUS `+0x08`
  (bit2 = TX_EMPTY, bit3 = TX_FULL), CTRL `+0x0C`.

> **Pin-direction gotcha:** the Digilent net names are from the *host's*
> perspective. `uart_rxd_out` (D10) is what the FPGA **drives** (FPGA TX);
> `uart_txd_in` (A9) is what the FPGA **receives** (FPGA RX). Wiring TX to A9
> makes the FPGA fight the FTDI's TX line → host sees 0 bytes.

Read the console:
```bash
stty -F /dev/ttyUSB1 115200 raw -echo
cat /dev/ttyUSB1
```

---

## 3. Ethernet setup

On-board **TI DP83848** PHY in **MII** mode, driven by `axi_ethernetlite`
(EmacLite), base **0x40E00000**, on the 100 MHz AXI clock.

### Network parameters (firmware `sw/main.c`)
| | |
|---|---|
| FPGA IP  | `192.168.10.2` |
| FPGA MAC | `02:12:34:56:78:9b` |
| Host IP  | `192.168.10.1/24` (direct cable) |
| UDP data port   | 5005 (FPGA → host) |
| UDP status port | 5006 (FPGA → host) |
| UDP inject port | 5007 (host → FPGA) |
| UDP control port| 5008 (host → FPGA) |

EmacLite also answers ARP and ICMP echo, so `ping 192.168.10.2` is the quickest
link test.

### Pinout (Arty A7 master XDC, MII)
| Signal | Pin | | Signal | Pin |
|--------|-----|---|--------|-----|
| `eth_ref_clk` (25 MHz out) | **G18** | | `MII_0_rx_clk` | F15 |
| `phy_rst_n` | C16 | | `MII_0_rx_dv`  | G16 |
| `phy_mdc`   | F16 | | `MII_0_rxd[0..3]` | D18, E17, E18, G17 |
| `MDIO_0_mdio_io` | K13 | | `MII_0_rx_er` | C17 |
| `MII_0_tx_clk` | H16 | | `MII_0_col` | D17 |
| `MII_0_tx_en`  | H15 | | `MII_0_crs` | G14 |
| `MII_0_txd[0..3]` | H14, J14, J13, H17 | | | |

### Two requirements that are easy to miss

1. **PHY reference clock (`eth_ref_clk`, pin G18).** The DP83848 has no crystal —
   the FPGA must drive it a 25 MHz reference. Without it the PHY PLL never starts:
   no link, no link LED, host NIC shows `carrier=0`. Driving the MMCM `clk_out3`
   straight to the pin is fine (no ODDR needed; ~175 ps clk jitter is normal).

2. **EmacLite must run at ~100 MHz AXI, not 32 MHz.** EmacLite crosses its AXI
   clock to the 25 MHz MII clock internally. At 32 MHz AXI (only 1.28:1 over MII)
   that CDC is marginal and produces **MII bit-slips** — random CRC + alignment
   errors on *every* frame, in *both* directions, even though the link still
   negotiates 100M full-duplex. Running EmacLite at 100 MHz (4:1 over MII) fixes
   it. This is why the MicroBlaze/peripheral bus is 100 MHz and only the DSP is 32.

### Host-side bring-up & test
```bash
# one-time: give the host NIC connected to the Arty an address on the subnet
sudo ip addr add 192.168.10.1/24 dev <nic>
sudo ip link set <nic> up

ping 192.168.10.2                 # expect 0% loss
ip neigh show 192.168.10.2        # expect lladdr 02:12:34:56:78:9b REACHABLE
```

Diagnosing MII corruption (link up but no ping): let the NIC pass bad-FCS frames,
then inspect raw bytes —
```bash
sudo ethtool -K <nic> rx-fcs on rx-all on
sudo tcpdump -i <nic> -e -xx -c 20
```
Constant fields (EtherType `0800`, src MAC) decoding *differently each frame* +
variable frame lengths ⇒ random **bit-slips** ⇒ a clock/CDC problem (not a wiring
bug). Watch `rx_crc_errors` / `rx_align_errors` in `ethtool -S <nic>`.

---

## 4. Other peripherals

| Peripheral | IP | Base | Clock |
|------------|----|------|-------|
| DSP control | `axi_dsp_ctrl` (custom) | **0x00010000** | 32 MHz |
| Quad SPI (→ SX1257 ×4) | `axi_quad_spi` | 0x44A00000 | 100 MHz |

`axi_dsp_ctrl` register map and modes are documented in `rtl/axi_dsp_ctrl.v`.
SX1257 I/Q inputs arrive on PMOD pins synchronous to the 32 MHz `dsp_clk`.

**Status LEDs** (from `axi_inj_ctrl`, every image built after 2026-12-08):

| LED | Meaning |
|-----|---------|
| LD4 | Heartbeat, ~1 Hz: bitstream loaded, control clock running |
| LD5 | Test running: replay / loop pass active (or host injection) |
| LD6 | Flash (~33 ms) at each replay or loop-pass start; flickers in a loop soak |
| LD7 | Fault (sticky until the next good start): injector or DDR underrun, DDR AXI error, rejected replay start |

> Base addresses are assigned by `assign_bd_address`. After any BD change,
> regenerate the XSA (`vivado/gen_xsa.tcl`) and rebuild the BSP so firmware picks
> up current addresses (`make eth_fw`). Read live values from the generated
> `xparameters.h`.

---

## 5. Build & program

All from `fpga-emul/`. Vivado/Vitis 2025.2 (paths in the `Makefile`).

```bash
# 1. Block design + project (script-only; -force recreates)
vivado -mode batch -source vivado/create_project.tcl

# 2. Synthesis + implementation + bitstream  (~25-35 min on xc7a100t)
vivado -mode batch -source vivado/run_synth.tcl
#    → fpga-emul/arty_dsp_emul.bit

# 3a. Bare-metal smoke test firmware (UART + DSP reg check, no BSP)
make test_fw          # builds sw/test_fw.elf via mb-gcc
make run_test_fw      # xsdb: program .bit + download/run over JTAG

# 3b. Full Ethernet/SPI/DSP firmware (sw/main.c, needs Vitis BSP)
make eth_fw           # xsct (under xvfb) builds BSP from the XSA, then links
                      #   sw/main.c against libxil → sw/lora_mimo_fw.elf
make run_eth_fw       # xsdb: program .bit + download/run over JTAG
```

Notes:
- The `.bit`, `.xsa`, `.elf`, and `sw/vitis_ws/` are git-ignored (regenerable).
- Vitis 2025.2 `xsct` needs an X display; `make eth_fw` wraps it in `xvfb-run`
  (`sudo apt-get install -y xvfb` once).
- JTAG scripts: `vivado/run_test_fw.tcl`, `vivado/run_eth_fw.tcl`. A
  firmware-independent UART TX poke is in `vivado/uart_poke.tcl`.

### 5.1 PSRAM bench build options (env vars to `create_project.tcl`)

All of these are bench-only, and unset means the default build is unchanged.
Detail and results are in
`planning/psram-external-hardware-bringup-2026-09-13.md` Part 8.

| Env var | Effect |
|---|---|
| `BENCH_CLK=1` | DSP domain on the MMCM 32 MHz (no AFE board); implies the internal BRAM PSRAM model unless `FORCE_EXT_PSRAM=1` |
| `FORCE_EXT_PSRAM=1` | Real APS6404L pads with `BENCH_CLK` |
| `PSRAM_PIN_XDC=<file>` | Extra XDC read after `arty_dsp_emul.xdc` (overrides PSRAM pins/drive); breadboard JB/JC pinout: `tools/risk72_bench/breadboard_psram_pins_jball.xdc` |
| `RISK72_OVERSAMPLE=1` | Adds MMCM CLKOUT4 = 200 MHz; the ILA samples the QPI pads (`risk72_trace`) every 5 ns, triggered on a debug read; capture with `vivado/risk72_oversample_capture.tcl`, decode with `tools/risk72_bench/ila_decode.py` (`ILA_LTX` env selects the probe file) |
| `PSRAM_DATA_XOR=5` | XOR shim on QPI **data** nibbles only, both directions (stored image = data ^ mask); removes 4-line simultaneous rises from real IQ traffic |
| `RISK72_TRIG_CE_LONG=1` | ILA trigger = CE# low ≥ 64 dsp_clk cycles (2 µs) instead of a debug read; arm with `vivado/risk72_celong_capture.tcl` |
| `ASIC_SRC_DIR=<dir>` | Build the ASIC RTL from another `src/` tree, e.g. a `git archive <commit> src` extract for A/B tests |
| `DDR_REPLAY=1` | Adds the DDR3 MIG + `rtl/ddr_sample_reader.v`: the injector can replay captures of any length from DDR (see §7.4) |

Typical full-bench image: `BENCH_CLK=1 FORCE_EXT_PSRAM=1 RISK72_OVERSAMPLE=1
PSRAM_DATA_XOR=5 PSRAM_PIN_XDC=tools/risk72_bench/breadboard_psram_pins_jball.xdc`.
Copy `vivado_proj/arty_dsp_emul.runs/impl_1/system_wrapper.{bit,ltx}` to a named
`arty_dsp_emul_<variant>.{bit,ltx}` straight after each build: the next build
overwrites the project.

Bench gotchas (2026-11):
- The debug-port scripts in `tools/risk72_bench/` write `0x70 = 0` (capture
  ring off). The replay test (`tools/run_replay_sweep.py`) needs
  `PSRAM_EN = 1`, so reboot the firmware first.
- Any USB re-enumeration (the board resets when the breadboard is handled)
  boots the flash demo: reprogram, then check the reference line.
- A PSRAM stuck returning a constant pattern (`84 48 44…`/`C4 44 44…`) is
  recovered only by a board power cycle, not by a reprogram.

---

## 6. MISO front-end test PCB — current pin map (2026-07)

The emulator now targets the MISO front-end daughterboard (four SX1257 + external
APS6404L PSRAM), which mounts over the four Arty PMODs with the **header order
reversed**: PCB **J5→JD, J6→JC, J7→JB, J8→JA**. Full derivation and the PCB review
are in `vivado/arty_dsp_emul.xdc` and `tmp/miso_frontend_pcb_review_2026-07-08.md`.

> **⚠ This bitstream needs the daughterboard to run the DSP chain.** The DSP
> domain is clocked by the SX1257 `CLK_OUT` (pin **F4**), which only toggles after
> the SX1257 is configured over the RFFE SPI. Until then `rst_32m` holds the DSP
> in reset (by design — it mirrors silicon, where `IQ_CLK` *is* the front-end
> sample clock). PSRAM is also external (`USE_EXT_PSRAM=1`). The MicroBlaze /
> UART / Ethernet (100 MHz + 25 MHz MMCM) still run standalone.

> **⚠ J9 manual reset is non-functional on the board as fabricated.** Netlist
> check against `miso_frontend` commit `97d4322` (2026-08-19) confirms J9 pin 2
> is still on the `GND` net — the same net R22's pulldown already holds
> `RFFE_RST` at, so shorting the jumper does nothing (fix would be J9 pin 2 →
> `+3V3_RF`, never made). Bring-up relies on **POR-only float-reset**
> (datasheet §6.2.1, and the schematic's own note agrees this is safe); there
> is no way to issue an on-demand reset pulse mid-session without a bodge wire.

### 6.1 SX1257 I/Q + SPI + PSRAM

| Function | FPGA pins | Header |
|----------|-----------|--------|
| SX1257 I/Q data `hw_iq_i/q[0..3]` | G2 H2 / V11 U13 / V12 V14 / E16 J18 | JD/JC/JC/JB |
| RFFE SPI to SX1257 (MOSI/MISO)     | E2 / D2 | JD |
| RFFE NSS address `ss_io[0..1]` (→139A select) | A18 / B18 | JA |
| RFFE NSS decoder enable `rffe_nss_en` (→139A 1E-bar, active-low) | J15 | JB |
| **DSP sample clock** `sx_clk_out` = CLK_OUT_2 | **F4** | JD |
| External APS6404L PSRAM (SCK/nCE)  | D12 / D13 | JA |
| PSRAM SIO0..3                       | A11 G13 B11 K16 | JA |

### 6.2 CLK_OUT phase-lock monitor (`axi_clk_sync_mon`, base 0x0002_0000)

Samples the *other* three CLK_OUTs against the F4 sample clock to prove they are
phase-locked before trusting the single-clock design (see `rtl/axi_clk_sync_mon.v`).
Inputs are ordinary data pins (not clocks): `clk_meas[0]=F3` (CLK_OUT_1),
`clk_meas[1]=D3` (CLK_OUT_3), `clk_meas[2]=C15` (CLK_OUT_4; **change to D15 after
the C15→D15 respin**). Firmware `clk_sync_measure()` prints per-channel
LOCKED/NOT-LOCKED over UART at startup.

### 6.3 Host SPI slave — internal master vs. real RPi (`spi_sel` = SW0)

The ASIC host-SPI register interface (`trouper_top` `spi_slave`) is driven either
by the internal `axi_quad_spi` master (MicroBlaze plays the host — the CI path) or
by a **real external RPi**, selected by the **SW0 slide switch (pin A8)**:

| SW0 (A8) | Host SPI source |
|----------|-----------------|
| **down (0)** | internal `axi_quad_spi_1` master (default; no external wiring needed) |
| **up (1)**   | external RPi on the pins below |

External pins are on the Arty **dedicated SPI header** (ChipKit/Arduino SPI) plus
one ChipKit digital pin for IRQ:

| ASIC signal | FPGA dir | Arty pin | ChipKit net | RPi (SPI0, 40-pin header) |
|-------------|----------|----------|-------------|---------------------------|
| `ext_host_cs`  | in  | **C1**  | `ck_ss`   | CE0  — GPIO8  (pin 24) |
| `ext_spi_sck`  | in  | **F1**  | `ck_sck`  | SCLK — GPIO11 (pin 23) |
| `ext_spi_mosi` | in  | **H1**  | `ck_mosi` | MOSI — GPIO10 (pin 19) |
| `ext_spi_miso` | out | **G1**  | `ck_miso` | MISO — GPIO9  (pin 21) |
| `ext_irq`      | out | **R11** | `ck_io30` | any GPIO input (e.g. pin 22) |
| — GND          | —   | header GND | GND    | GND (pin 20/25) |

RPi SPI settings: **mode 0** (CPOL=0, CPHA=0), **≤10 MHz**, 8-bit, CS active-low.
The frame format matches the internal master exactly (address byte then data
byte — see `sw/main.c` `reg_write`/`reg_read` and `src/control/spi_slave.v`).

Notes:
- `SPI_SCK` is a real clock (`spi_slave` clocks flops on it), but it is muxed
  ahead of the clock buffer, so **F1 need not be clock-capable** — the BUFG sits
  on the fabric mux output. Set SW0 *before* starting SPI traffic (static select).
- With SW0 up, the internal MicroBlaze SPI master is muxed out; firmware SPI
  writes become no-ops (harmless).
- `ext_irq` (R11) mirrors the internal sticky IRQ; poll it on the RPi instead of
  the AXI GPIO when using the external host.

#### Raspberry Pi blind host

Run from `fpga-emul/` on the Pi. The default target is the taped-out A40: SPI1 at 2 MHz, because A40 drives MISO
continuously and cannot share a bus (wiring: [guide, 4.1](../docs/System%20and%20Integration%20Guide.md)). For the Arty
give `--target arty`: SPI0 CE0 at 8 MHz. `--bus` and `--cs` override this. At 2 MHz blind mode cannot keep up at
SF7/250 kHz, and the program refuses settings whose SPI time does not fit the gap. On A40 run
`a40_bringup.py` first.

```sh
python3 tools/pi_blind_host.py --target arty --poll spi --lag 2
python3 tools/pi_blind_host.py --sf 9 --bw 250 --poll spi --lag 2 --trim 0
```

The host accepts SF7–12, windows of 8–15 symbols and read trim 0–4.
Omitting `--trim` keeps a safe existing value. Optional `--sc-thr` accepts
1 through 0xFFF and updates both bytes under RX_HOLD. The detector is
inactive in blind mode. The trim and threshold persist after exit.

The host checks the training window before and after reading covariance,
discards incomplete or saturated blocks and verifies each weight write.
It sets post-gain to zero and remodulator backoff to one during the run.
The weight limit accounts for the signed high bytes used by the combiner,
so output level can be lower than in earlier full-scale bench runs.
On exit it restores the previous gain and replay delay, disables blind mode and leaves `RX_HOLD`=1, so nothing is
received until the next program starts.
It never issues packet commits or noise triggers. PSRAM debug commands are used
once, before starting, to write and read back two lines.

Check the JSONL fields `in_gap`, `used`, `saturated` and `w_us` on real hardware.
SPI readback cannot undo a late write to live weights. Pi scheduling and
SPI overhead count against the one-symbol gap, only 512 µs at SF7/BW250.

#### Raspberry Pi packet-triggered MRC

Copy `tools/pi_packet_host.py`, `tools/pi_blind_host.py`, `tools/a40_bringup.py`, `tools/eig4.c` and
`tools/commit4.c` into the same Pi directory. The packet host imports the SPI and
weight helpers and compiles the C files with `gcc` on first use. The default is A40 on SPI1. For the Arty add
`--target arty` (SPI0 CE0) with SW0 up and no other register master. The recorded trials used the bench
image built from the job 9813 RTL, with the MicroBlaze looping an 8192-sample
SF7/BW250 recording (plus a 40000-sample gap and a little noise) through the
sigma-delta injector. The host polls over SPI at 2 MHz, so no IRQ wire is
needed.

```sh
python3 pi_packet_host.py --target arty --sf 7 --bw 250 --seconds 300
```

The host programs four branches, two detector hits, threshold 256, an
eight-symbol training window, a packet timeout for the longest payloads (`--max-payload BYTES` or
`--timeout-syms` shorten it, and with it the time the chip is deaf after each lock), one symbol of
backdate and 1500 samples of replay margin. It leaves this profile loaded
with RX_HOLD asserted at exit. On A40, start with the PSRAM
power-cycled; if only `RESETB` is available, run the write/read check of `a40_bringup.py` after it (errata, "PSRAM reset").

The Pi follows the acquisition-to-training-complete transition and uses
SC_LOCK_SNAP to identify the packet. By default it reads all of Z and takes the
principal eigenvector (`--method eigvec`, solved in `eig4.c`). `--method row`
uses antenna 0's row instead: less work, but a deep fade on that antenna
degrades every weight. The host runs on the isolated CPU if `isolcpus` is set
(`--cpu` overrides). Without `gcc` the eigenvector is solved in Python, which is
too slow for SF7/BW250. It checks shadow readback, phase, lock, replay state and time
remaining before pulsing W_COMMIT. Linux scheduling can still delay the
final SPI command. The host skips expired opportunities and checks the
result of every commit. The sticky W_PENDING bit is ignored.

For the eigenvector method the commit itself (read, solve, write, check,
`W_COMMIT`) runs in `commit4.c`, on the SPI handle Python opened. Configuration,
polling and logging stay in Python. `--commit python` runs the reference version:
change that first, then mirror it in C. `test_pi_host.py` checks that both send
the same SPI transactions.

With `commit4.c` ([5-minute log](rf_results/pi_packet/arty9813_sf7_bw250_300s_ccommit.jsonl)):
3,111 packets, none skipped, service time 1.311 ms median, 1.448 ms 99th
percentile, 1.674 ms maximum.

**Eigenvector default, Python commit path** (Pi 3B, `isolcpus=3`, otherwise as below; limit 2.410 ms)

| Solver | Run | Observed packets | Skipped commits | Median / 99th / max service time |
|---|---|---:|---:|---|
| Python | 60 s | 622 | 14 | 2.272 / 2.390 / 2.446 ms |
| C | [5 minutes](rf_results/pi_packet/arty9813_sf7_bw250_300s_eigvec.jsonl) | 3,112 | 0 | 1.755 / 1.918 / 2.136 ms |
| Row method, pinned | 60 s | 622 | 0 | 1.907 / 2.123 / 2.338 ms |

The repeated stimulus is a clean recording, so eigenvector and row weights agree
almost exactly there. These runs show timing only, not a combining-gain benefit.

**Earlier row-method results on the Pi 3B and Arty A7-100T** (job 9813 RTL,
SF7/BW250, 2 MHz SPI, standard Linux scheduling)

| Run log | Observed packets | Verified commits with replay active | Skipped commits | Median service time |
|---|---:|---:|---:|---:|
| [12 seconds](rf_results/pi_packet/arty9813_sf7_bw250.jsonl) | 125 | 124 | 1 | 1.940 ms |
| [5 minutes](rf_results/pi_packet/arty9813_sf7_bw250_300s.jsonl) | 3,112 | 3,110 (99.936%) | 2 | 1.918 ms |

Service time runs from the start of the last phase-1 poll through the commit
transfer. For successful commits in the five-minute run, the 99th percentile
was 2.156 ms and the maximum was 2.373 ms. The host reserves 150 µs of the
2.560 ms window. It skips the pulse if the final check occurs
at or after 2.410 ms.

The [#73 workaround](https://github.com/Sheffield-Chip-Design-Team/chipathon-2026-trouper/issues/73)
skipped the shadow write on packet 101 of the short trial. In the longer
run, packets 661 and 2,543 reached the final check at 2.568 and 2.742 ms.
The host had verified the shadow bytes and withheld `W_COMMIT` both times.
Each following packet accepted fresh weights and reported active replay.
Lock timestamps showed no gaps in the repeated stimulus.

These runs verified register and controller behavior. They did not measure
output samples, packet decoding, diversity gain or the cause of the delays.

### 6.4 Updated peripheral base addresses

| Peripheral | IP / module | Base | Clock |
|------------|-------------|------|-------|
| Injection FIFO/pacer | `axi_inj_ctrl` (custom) | 0x0001_0000 | MMCM `clk_out2` (32 MHz) |
| CLK_OUT phase-lock monitor | `axi_clk_sync_mon` (custom) | 0x0002_0000 | MMCM `clk_out2` (32 MHz) |
| RFFE Quad SPI (→ SX1257) | `axi_quad_spi_0` | 0x44A0_0000 | 100 MHz |

> After any BD change, regenerate the XSA (`vivado/gen_xsa.tcl`) and rebuild the
> BSP so firmware picks up current addresses — read live values from the generated
> `xparameters.h` (the `#define`s in `sw/main.c` are only fallbacks).

---

## 7. Bench test tools (BENCH_CLK image, no AFE board)

All from `fpga-emul/`, host NIC on 192.168.10.x, firmware `sw/main.c`
(`make eth_fw`). Results and history are in `TODO.md`.

### 7.1 Loop soak (Mode A)

Replays one capture over and over with a gap and checks that every pass gives
the same SC lock step, N_ACC, Z and W:

```bash
python3 tools/run_loop_soak.py <capture.npy> --gap 32770 --passes 300 --mod-sync
```

`--mod-sync` resets the injection ΣΔ modulators once per pass (stimulus only).
Without it, Z jitters by a few LSB. To exercise packet-end bugs like #74, hold
replay off with `REPLAY_DELAY = 0xFFFF`.

### 7.2 Real RF: Heltec V3 -> RTL-SDR V4 -> FPGA

Flash `lora-capture/firmware/lora_tx_ctl` to the Heltec (silent until
commanded). Cable it through the attenuators to the RTL-SDR. Each detected
packet is replayed once through `trouper_top`:

```bash
python3 tools/rf_to_fpga.py --packets 50 --sf 7 --bw 250                  # clean
python3 tools/rf_to_fpga.py --packets 56 --snr=-14:-2:2                   # calibrated AWGN
python3 tools/rf_to_fpga.py --packets 30 --save-iq rf_results/clean_sf7_bw250
```

- Keep the RTL-SDR gain at 49.6. Lower gain raises the noise figure, and below
  about 25 the noise is 8-bit quantization rather than thermal.
- With 80 dB of attenuation and the Heltec at -9 dBm, packets arrive at about
  21 dB in-band SNR.
- Go below that with `--snr`: white Gaussian noise added on the host, calibrated
  in the LoRa channel bandwidth.
- Don't use the injector's own noise register for this. It isn't AWGN: I equals
  Q and the samples are correlated.

### 7.3 SC threshold sweep

Runs on saved packets: lock rate vs SNR per `SC_THR`, plus noise-only false
locks:

```bash
python3 tools/sc_thr_sweep.py rf_results/clean_sf7_bw250 --thr 460,115,82,58 --snr=-12:0:2
python3 tools/sc_thr_sweep.py rf_results/clean_sf7_bw250 --snr none --thr 82 --noise-windows 250 --gap 0
```

Results are in `planning/sc-threshold-sensitivity-2026-12-08.md` (Open Risk #88).

### 7.4 DDR replay (`DDR_REPLAY=1` image)

The MIG puts DDR3 at 0x80000000. `rtl/ddr_sample_reader.v` feeds the injector,
configured through registers 0x64-0x7C (see the `axi_inj_ctrl.v` header).

- Firmware: `CMD_DDR_WRITE/CONFIG/READ/STATUS` (19-22). Each is acknowledged,
  so uploads run stop-and-wait. REPLAY_START and LOOP_START arm the reader
  automatically.
- Host: `tools/ddr_io.py`, or `run_loop_soak.py --ddr` to lift the 16k-sample
  limit.
- Simulation: `make sim_ddr_replay`.
- Status: built and meets timing (WNS +1.27 ns), not yet run on the board.

### 7.5 Output symbol check (full loop)

`rtl/out_capture.v` (registers 0x80-0x94) records `trouper_top`'s remod output,
the 1-bit I/Q that the SX1302 would receive. It is CIC-3 decimated by 64 to
500 kS/s and stores 16,384 samples, starting at replay start.

```bash
python3 tools/out_symbol_check.py rf_results/clean_sf7_bw250 --packets 10 --save rf_results/outcheck
```

- `tools/lora_sym.py` demodulates LoRa symbols from the input window and from
  the lag-aligned output on the same grid.
- Per packet it reports: lag, gain, exact and gross (> 1 bin) symbol
  mismatches, and the residual SNR after a gain fit.
- Only valid in BENCH_CLK builds, where the capture clock is the DSP clock.
- Simulation: `make sim_out_capture`.

---

## WIP — automatic MRC latency benchmark (2026-07-11)

The FPGA build now has the hardware and firmware path needed to benchmark an
external MCU performing the weight computation:

- MicroBlaze runs at 100 MHz with hardware integer multiply/divide and barrel
  shifting; FPU and caches are disabled.
- `axi_timer_0` is mapped at `0x41C0_0000` and runs at 100 MHz (10 ns/tick).
- On sticky `IRQ_TRAINING_DONE`, `sw/main.c` automatically reads `N_ACC` and the
  complete 48-byte `Z` matrix through `axi_quad_spi_1` and Trouper's real SPI
  slave, runs the 8-iteration fixed-point eigenvector kernel, writes the 16-byte
  Q1.15 shadow weight bank, pulses `W_COMMIT`, and clears the training IRQ.
- Firmware reports compute-only and complete CSR-read/compute/write/commit
  latency as `MRC: ... compute=... cyc ... total=... cyc`.
- Manual UDP weight load/commit commands remain available for directed tests.

Build verification completed with Vivado/Vitis 2025.2. The final ELF is 28,192
bytes including BSS and contains native MicroBlaze `mul`, `idiv`, and `idivu`
instructions. The FPGA was programmed successfully over JTAG and the ELF was
downloaded; XSDB observed the MicroBlaze running.

### UART investigation and remaining blocker

The UART hardware issue was resolved on 2026-07-12. It was not the tty or UART
pins: `/dev/ttyUSB1` is the Digilent interface 01, and continuous `U` bytes from
`sw/uart_smoke.c` were captured at 115200 8N1. The deadlock occurred because
`axi_inj_ctrl` and `axi_clk_sync_mon` were AXI slaves clocked by the external
SX1257 `CLK_OUT`. Before radio configuration that clock is absent, so the shared
SmartConnect could stall an unrelated UART transaction and leave the CPU in
`XUartLite_SendByte`. Both control slaves now use free-running MMCM `clk_out2`.
A bare-metal test then completed UART and SPI accesses (terminal-loop PC
`0x0000024c`), and the full ELF no longer stops in `XUartLite_SendByte`.

No dynamic MRC latency has been captured yet. A post-fix capture of the full
firmware contained no boot text, so its later bring-up path and training trigger
still need investigation independently of the now-verified UART datapath.

Next steps:

1. Trace full-firmware bring-up and determine why it emits no boot text despite
   the verified UART datapath; expose benchmark counters through UDP/JTAG if useful.
2. Audit/synchronize the injection-control crossing from MMCM `clk_out2` into
   the SX1257 sample-clock domain.
3. Trigger a real or injected `TRAINING_DONE` event.
4. Record compute-only and end-to-end latency and compare it with the SF7–SF12
   live windows.
