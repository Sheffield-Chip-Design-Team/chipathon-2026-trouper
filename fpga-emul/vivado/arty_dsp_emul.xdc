# arty_dsp_emul.xdc
# Pin constraints for Arty A7-100T — LoRa MIMO DSP emulation
#
# Reuses AFE eval board pin assignments (JA/JB/JC for SX1257 I/Q and SPI).
# Adds JD PMOD for REMOD output (combined sigma-delta output).
#
# ============================================================================
# Board clock (100 MHz)
# ============================================================================
set_property PACKAGE_PIN E3  [get_ports clk100mhz]
set_property IOSTANDARD  LVCMOS33 [get_ports clk100mhz]
create_clock -add -period 10.000 -name sys_clk_pin [get_ports clk100mhz]

# C2 is ChipKit ck_rst, not BTN0, and is intentionally unused. The MMCM reset
# is tied inactive inside the block design; JTAG provides MicroBlaze reset.

# ============================================================================
# DSP clock (32 MHz = 100 MHz * 8 / 25, derived from MMCM — internal)
# Vivado auto-derives this from the clk_wiz_0 configuration; no explicit
# create_generated_clock needed. The alias is used for input/output delay refs.
# ============================================================================
# create_generated_clock inferred automatically by Vivado for clk_wiz_0/clk_out1

# ============================================================================
# Ethernet MII (Arty A7-100T on-board LAN8720A)
# Pin assignments from Digilent Arty-A7-100-Master.xdc
# ============================================================================
set_property PACKAGE_PIN H15  [get_ports {MII_0_tx_en}]
set_property PACKAGE_PIN H14  [get_ports {MII_0_txd[0]}]
set_property PACKAGE_PIN J14  [get_ports {MII_0_txd[1]}]
set_property PACKAGE_PIN J13  [get_ports {MII_0_txd[2]}]
set_property PACKAGE_PIN H17  [get_ports {MII_0_txd[3]}]
set_property PACKAGE_PIN H16  [get_ports {MII_0_tx_clk}]
set_property PACKAGE_PIN G16  [get_ports {MII_0_rx_dv}]
set_property PACKAGE_PIN D18  [get_ports {MII_0_rxd[0]}]
set_property PACKAGE_PIN E17  [get_ports {MII_0_rxd[1]}]
set_property PACKAGE_PIN E18  [get_ports {MII_0_rxd[2]}]
set_property PACKAGE_PIN G17  [get_ports {MII_0_rxd[3]}]
set_property PACKAGE_PIN F15  [get_ports {MII_0_rx_clk}]
set_property PACKAGE_PIN C17  [get_ports {MII_0_rx_er}]
set_property PACKAGE_PIN D17  [get_ports {MII_0_col}]
set_property PACKAGE_PIN G14  [get_ports {MII_0_crs}]
set_property PACKAGE_PIN C16  [get_ports {phy_rst_n_0}]
set_property PACKAGE_PIN F16  [get_ports {phy_mdc_0}]
set_property PACKAGE_PIN K13  [get_ports {MDIO_0_mdio_io}]
# 25 MHz reference clock driven from FPGA to the DP83848 PHY (Sch=eth_ref_clk).
# Required for the PHY to run; without it there is no link and no link LED.
set_property PACKAGE_PIN G18  [get_ports {eth_ref_clk}]

set_property IOSTANDARD LVCMOS33 [get_ports {MII_0_*}]
set_property IOSTANDARD LVCMOS33 [get_ports {phy_rst_n_0}]
set_property IOSTANDARD LVCMOS33 [get_ports {phy_mdc_0}]
set_property IOSTANDARD LVCMOS33 [get_ports {MDIO_0_*}]
set_property IOSTANDARD LVCMOS33 [get_ports {eth_ref_clk}]

# ============================================================================
# UART (USB-UART bridge, Arty A7)
# Digilent schematic net names (FPGA perspective):
#   D10 = uart_rxd_out -> FPGA OUTPUT to host  => FPGA TX  (UART_0_txd)
#   A9  = uart_txd_in  -> FPGA INPUT from host => FPGA RX  (UART_0_rxd)
# NOTE: these were previously swapped (TX on A9), so the FPGA was driving the
# FTDI's own TXD pin and the host received 0 bytes. Corrected per master XDC.
# ============================================================================
set_property PACKAGE_PIN A9   [get_ports {UART_0_rxd}]
set_property PACKAGE_PIN D10  [get_ports {UART_0_txd}]
set_property IOSTANDARD LVCMOS33 [get_ports {UART_0_*}]

# ============================================================================
# MISO front-end test PCB pin map  (re-pinned per tmp/miso_frontend_pcb_review_2026-07-08.md)
# ============================================================================
# The daughterboard mounts over the Arty with the HEADER ORDER REVERSED:
#     PCB J5 -> Arty JD,   PCB J6 -> Arty JC,
#     PCB J7 -> Arty JB,   PCB J8 -> Arty JA
# (pin 1 mates with pin 1 within each header; pins 5/11 = GND, 6/12 = 3V3_IN).
#
# Consequences of the real PCB net list (review findings 6 & 7):
#   * SX1257 I/Q data is scattered by chip across ALL FOUR headers, not grouped
#     JA=chip0/1, JC=chip2/3 as before. Re-pinned below to the physical nets.
#   * NSS is a 2-bit ENCODED address (RFFE_NSS_A0/A1) feeding an on-board
#     SN74LVC1G139 2-to-4 decoder — NOT four one-hot selects. Only ss_io[0]/[1]
#     have a pin; the BD is now built with 2 SS bits so ss_io[2]/[3] no longer
#     exist. Firmware still emits a one-hot select on the two lines; reworking it
#     to a true 2-bit ENCODED address is the open TODO (fpga-emul/TODO.md).
#   * PSRAM is a REAL external APS6404L on JA (was the internal psram_model).
#     DONE: fpga_dsp_wrap USE_EXT_PSRAM=1 + IOBUFs; pins constrained below.
#   * CLK_OUT_1..4 are the SX1257 I/Q sampling clocks (MRCC pins). DONE: the DSP
#     domain is now clocked from CLK_OUT_2 (F4, P-side MRCC) via a BUFG, silicon
#     (IQ_CLK = SX1257 CLK_OUT); the MMCM 32 MHz is unused. See bottom + BD.
#   * remod_i/remod_q have NO net on this receive-only PCB — their old pins
#     (D4/D3) now carry RFFE_SCK/CLK_OUT_3. DONE: dropped from the BD (no port).
#
# ---------------------------------------------------------------------------
# SX1257 I/Q data  (FPGA reads I_OUT_n / Q_OUT_n; index n-1 -> hw_iq_*[n-1])
# ---------------------------------------------------------------------------
# chip 1  (PCB J5 -> JD pin 10 / 9)
set_property PACKAGE_PIN G2   [get_ports {hw_iq_i[0]}] ;# I_OUT_1
set_property PACKAGE_PIN H2   [get_ports {hw_iq_q[0]}] ;# Q_OUT_1
# chip 2  (PCB J6 -> JC pin 4 / 10)
set_property PACKAGE_PIN V11  [get_ports {hw_iq_i[1]}] ;# I_OUT_2
set_property PACKAGE_PIN U13  [get_ports {hw_iq_q[1]}] ;# Q_OUT_2
# chip 3  (PCB J6 -> JC pin 2 / 8)
set_property PACKAGE_PIN V12  [get_ports {hw_iq_i[2]}] ;# I_OUT_3
set_property PACKAGE_PIN V14  [get_ports {hw_iq_q[2]}] ;# Q_OUT_3
# chip 4  (PCB J7 -> JB pin 2 / 8)
set_property PACKAGE_PIN E16  [get_ports {hw_iq_i[3]}] ;# I_OUT_4
set_property PACKAGE_PIN J18  [get_ports {hw_iq_q[3]}] ;# Q_OUT_4
set_property IOSTANDARD LVCMOS33 [get_ports {hw_iq_i[*]}]
set_property IOSTANDARD LVCMOS33 [get_ports {hw_iq_q[*]}]

# ---------------------------------------------------------------------------
# SX1257 SPI  (PCB J5 -> JD)
# ---------------------------------------------------------------------------
# RFFE_MOSI  J5 pin 7 -> JD  E2
set_property PACKAGE_PIN E2   [get_ports {SPI_0_0_io0_io}]
set_property IOSTANDARD LVCMOS33 [get_ports {SPI_0_0_io0_io}]
# RFFE_MISO  J5 pin 8 -> JD  D2
set_property PACKAGE_PIN D2   [get_ports {SPI_0_0_io1_io}]
set_property IOSTANDARD LVCMOS33 [get_ports {SPI_0_0_io1_io}]
# RFFE_SCK   J5 pin 1 -> JD  D4  — AXI Quad SPI drives SCK internally (no BD port).
#            The board routes SCK to D4; expose a SCK port in the BD to constrain it.
#
# NSS: 2-bit encoded address into the on-board SN74LVC139A (review finding 4/6).
# Map the two available select bits to the address pins as a stop-gap; firmware
# must be reworked to emit a 2-bit code rather than a one-hot select.
# RFFE_NSS_A0  PCB J8 -> JA  A18
set_property PACKAGE_PIN A18  [get_ports {SPI_0_0_ss_io[0]}]
set_property IOSTANDARD LVCMOS33 [get_ports {SPI_0_0_ss_io[0]}]
# RFFE_NSS_A1  PCB J8 -> JA  B18
set_property PACKAGE_PIN B18  [get_ports {SPI_0_0_ss_io[1]}]
set_property IOSTANDARD LVCMOS33 [get_ports {SPI_0_0_ss_io[1]}]
# ss_io[2] / ss_io[3]: no longer exist — the BD now builds axi_quad_spi_0 with
# 2 SS bits (C_NUM_SS_BITS=2), matching the two board pins above.
#
# RFFE_NSS_nEN  PCB J7 pin 10 -> JB  J15  — 139A per-decoder enable (1E-bar).
# Board-side fix for review finding 4 (all-deselect impossible); this is its
# FPGA-side counterpart (BD port rffe_nss_en, driven by axi_gpio_nss_en).
# Confirmed via netlist export against miso_frontend commit 97d4322: net
# RFFE_NSS_nEN = {U6.1 (~1E), R21.2 (pull-up), J7.10}.
set_property PACKAGE_PIN J15  [get_ports {rffe_nss_en}]
set_property IOSTANDARD LVCMOS33 [get_ports {rffe_nss_en}]

# ---------------------------------------------------------------------------
# remod_i / remod_q: NO net on this receive-only PCB. Dropped from the BD (no
# top-level port, no constraint). Their former pins D4/D3 are now RFFE_SCK /
# CLK_OUT_3. Re-add a BD port + pin here if a TX/remod path is added.
# ---------------------------------------------------------------------------

# ============================================================================
# External APS6404L PSRAM QPI bus (PCB J8 -> JA, 200 ohm series)
# Active build: fpga_dsp_wrap USE_EXT_PSRAM=1 (BD sets it), IOBUFs on psram_sio.
# 200 ohm series into ~15 pF adds ~3 ns/crossing; folds into psram_buf_ctrl's
# read-timing budget at 32 MHz SCLK (see PCB review finding 7).
# ---------------------------------------------------------------------------
set_property PACKAGE_PIN D12  [get_ports {psram_sck}]     ;# PSRAM_SCLK  JA pin 4
set_property PACKAGE_PIN D13  [get_ports {psram_ce_n}]    ;# PSRAM_nCE   JA pin 7
set_property PACKAGE_PIN A11  [get_ports {psram_sio[0]}]  ;# SI  / SIO0  JA pin 3
set_property PACKAGE_PIN G13  [get_ports {psram_sio[1]}]  ;# SO  / SIO1  JA pin 1
set_property PACKAGE_PIN B11  [get_ports {psram_sio[2]}]  ;# SIO2        JA pin 2
set_property PACKAGE_PIN K16  [get_ports {psram_sio[3]}]  ;# SIO3        JA pin 10
set_property IOSTANDARD LVCMOS33 [get_ports {psram_sck psram_ce_n}]
set_property IOSTANDARD LVCMOS33 [get_ports {psram_sio[*]}]

# ============================================================================
# SX1257 CLK_OUT — the DSP-domain sample clock (32 MHz)
# ============================================================================
# The real ASIC's IQ_CLK is the SX1257 CLK_OUT, so the emulator clocks its whole
# DSP domain from CLK_OUT (see create_project.tcl: sx_clk_out -> BUFG -> dsp_clk).
# The ASIC needs only ONE clock; the board brings out all four CLK_OUTs so the
# other three can be MEASURED against this one to prove they are phase-locked
# before committing the single-clock architecture to silicon (they share one
# TCXO, so they are frequency-locked; static inter-chip phase skew is the open
# question — measure it, and note RFFE_RST, the shared divider reset, currently
# floats: PCB review finding 5).
#
# MUST use CLK_OUT_2 on JD F4. Every clock-capable pin is half of a P/N
# differential pair, and a single-ended clock is only legal on the P (master)
# side — the dedicated low-skew route to the clock buffers is bonded to P; an
# N pin reaches the clock tree only via the differential buffer, so the placer
# rejects a single-ended clock on it (Place 30-876). Of the four CLK_OUTs, only
# F4 is a P pin. Pairing (verified via Vivado get_package_pins on this part):
#   CLK_OUT_1 = F3  (IO_L13N_T2_MRCC_35)  N  <- P partner is F4 (= CLK_OUT_2)
#   CLK_OUT_2 = F4  (IO_L13P_T2_MRCC_35)  P  <- USE THIS
#   CLK_OUT_3 = D3  (IO_L12N_T1_MRCC_35)  N  <- P partner is E3 = the Arty 100 MHz
#                                              onboard oscillator (occupied) -> dead end
#   CLK_OUT_4 = D15 (IO_L12P_T1_MRCC_15) P  <- was C15 pre-respin; P-partner of
#                                             the same L12_15 pair, on the 0-ohm
#                                             JB header (JB pin 3). C15 (JB pin 4,
#                                             the old CLK_OUT_4 net) is now n/c.
# The review preferred the old C15 net for its 0-ohm edge, but C15 is an N pin
# and thus electrically unusable as a clock. F4 sits behind JD's 200-ohm series
# R (softer edge; measure it). F3/D3/C15 remain usable as ordinary SAMPLED
# inputs for the clock-sync measurement above — they only fail AS clocks, which
# we don't want.
#
# BOARD RESPIN (done): the PCB moved the CLK_OUT_4 net one pin, C15 -> D15 (JB
# pin 3), the P-partner of the same L12_15 pair. D15 is a P-side MRCC on the
# 0-ohm JB header, giving a clock that is BOTH clock-legal AND clean-edged.
# (CLK_OUT_3 cannot be rescued this way: its P partner E3 is the onboard
# oscillator, not on a header.)
set_property PACKAGE_PIN F4   [get_ports {sx_clk_out}]
set_property IOSTANDARD LVCMOS33 [get_ports {sx_clk_out}]
create_clock -period 31.250 -name sx_clk_out [get_ports {sx_clk_out}]

# The SX1257 sample clock and the MMCM-derived clocks (100 MHz MicroBlaze/AXI,
# 25 MHz PHY ref) come from independent oscillators — the board TCXO vs the Arty
# crystal. Declare them asynchronous; the AXI clock converters and reset
# synchronisers in the BD handle the CDC. Without this the tool would time false
# paths between the two unrelated domains.
set_clock_groups -asynchronous \
    -group [get_clocks -include_generated_clocks sys_clk_pin] \
    -group [get_clocks sx_clk_out]

# ============================================================================
# CLK_OUT phase-lock measurement inputs (axi_clk_sync_mon)
# ============================================================================
# The other three SX1257 CLK_OUTs, brought in as ORDINARY sampled inputs (not
# clocks — so the N-side pins F3/D3/C15 are perfectly fine here) and measured
# against the F4 sample clock to prove they are phase-locked. See the pin-pairing
# note above and axi_clk_sync_mon.v.
#   clk_meas[0] = CLK_OUT_1 (JD F3)
#   clk_meas[1] = CLK_OUT_3 (JD D3)
#   clk_meas[2] = CLK_OUT_4 (JB D15, per the C15->D15 respin)
set_property PACKAGE_PIN F3   [get_ports {clk_meas[0]}]
set_property PACKAGE_PIN D3   [get_ports {clk_meas[1]}]
set_property PACKAGE_PIN D15  [get_ports {clk_meas[2]}]
set_property IOSTANDARD LVCMOS33 [get_ports {clk_meas[*]}]
# These carry a ~32 MHz clock but are treated as async data (sampled + toggle-
# counted in the dsp_clk domain); no create_clock. Exclude from clock-domain
# timing so the tool does not try to time them as clocks.
set_false_path -from [get_ports {clk_meas[*]}]

# ============================================================================
# Host SPI slave — external RPi host path (selected by spi_sel)
# ============================================================================
# The ASIC's host-SPI slave (trouper_top spi_slave) is normally driven by the
# internal axi_quad_spi master (spi_sel=0, for CI). Setting spi_sel=1 routes it
# to these external pins so a real RPi host drives the register interface on
# actual pins/timing. Pins are the Arty ChipKit dedicated SPI header + one ck_io
# for IRQ + slide switch SW0 for the select (all from Arty-A7-100-Master.xdc).
#   ext_host_cs  = ck_ss   (C1)   ext_spi_sck  = ck_sck  (F1)
#   ext_spi_mosi = ck_mosi (H1)   ext_spi_miso = ck_miso (G1)
#   ext_irq      = ck_io30 (R11)  spi_sel      = sw[0]   (A8)
set_property PACKAGE_PIN C1   [get_ports {ext_host_cs}]
set_property PACKAGE_PIN F1   [get_ports {ext_spi_sck}]
set_property PACKAGE_PIN H1   [get_ports {ext_spi_mosi}]
set_property PACKAGE_PIN G1   [get_ports {ext_spi_miso}]
set_property PACKAGE_PIN R11  [get_ports {ext_irq}]
set_property PACKAGE_PIN A8   [get_ports {spi_sel}]
set_property IOSTANDARD LVCMOS33 [get_ports {ext_host_cs ext_spi_sck ext_spi_mosi ext_spi_miso ext_irq spi_sel}]

# External SPI clock: RPi SPI, CPOL=0/CPHA=0, up to 10 MHz (100 ns). It is muxed
# (fpga_dsp_wrap sel_spi_sck) BEFORE becoming the spi_slave clock, so F1 is an
# ordinary data input and the BUFG sits on the fabric mux output (F1 need not be
# clock-capable). spi_slave resynchronises everything into dsp_clk via 2-FF, so
# this clock is asynchronous to all others.
create_clock -period 100.000 -name ext_spi_sck [get_ports {ext_spi_sck}]
set_clock_groups -asynchronous -group [get_clocks ext_spi_sck]

# ============================================================================
# Timing constraints
# ============================================================================
# Board-level PMOD data timing (hw_iq, SPI, PSRAM) is left unconstrained for
# bring-up. The previous generic delays were binding against multiple derived
# clocks and producing critical warnings during implementation.

# RISK72_ILA debug-only capture (create_project.tcl): risk72_trace/risk72_trigger
# are dsp_clk (clk_out2, 32 MHz) domain signals sampled by an ILA clocked from
# clk_out1 (100 MHz) to oversample the QPI SCK edge -- a deliberate async probe,
# not a real synchronous path, and there is no synchronizer on these debug-only
# nets (none needed: nothing downstream of the ILA feeds back into the design).
# Without this exception STA reports it as a real clk_out2->clk_out1 setup
# violation (WNS ~-2 ns) purely from oversampling an unrelated clock's data,
# which doesn't affect capture usability (only which of two adjacent samples an
# occasional torn nibble lands in) and shouldn't gate signoff on a debug-only
# build. Absent nets (RISK72_ILA=0, the normal build) make this a no-op.
set_false_path -quiet -through [get_nets -quiet -hierarchical {*risk72_trace*}]
set_false_path -quiet -through [get_nets -quiet -hierarchical {*risk72_trigger*}]

# ---------------------------------------------------------------------------
# Bench status LEDs (axi_inj_ctrl led[3:0]): LD4 heartbeat, LD5 test running
# (replay/loop active), LD6 flash per replay/loop pass, LD7 sticky fault
# (underrun / AXI error / rejected start; cleared by the next good start).
set_property -dict {PACKAGE_PIN H5  IOSTANDARD LVCMOS33} [get_ports {led[0]}]
set_property -dict {PACKAGE_PIN J5  IOSTANDARD LVCMOS33} [get_ports {led[1]}]
set_property -dict {PACKAGE_PIN T9  IOSTANDARD LVCMOS33} [get_ports {led[2]}]
set_property -dict {PACKAGE_PIN T10 IOSTANDARD LVCMOS33} [get_ports {led[3]}]
set_false_path -to [get_ports {led[*]}]
