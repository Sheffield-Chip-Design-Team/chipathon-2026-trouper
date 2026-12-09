// fpga_dsp_wrap.v
// FPGA emulation wrapper for the LoRa MIMO ASIC.
// Directly instantiates trouper_top.v (the tapeout top level) — spi_slave and
// reg_bank included — instead of hand-wiring the individual DSP blocks. This
// gives 1:1 fidelity with the real ASIC's control-plane RTL: the host-SPI
// register interface, its arbiter against the Grouper inter-chip bus, and all
// register-driven config/status live in trouper_top.v exactly as they will on
// silicon.
//
// HOST_CS/SPI_SCK/SPI_MOSI/SPI_MISO are internal-only signals here — the
// Vivado block design (create_project.tcl) wires them to a dedicated
// axi_quad_spi core acting as the SPI master, so MicroBlaze firmware talks to
// trouper_top's spi_slave exactly as the real host RPi would (no external
// pins, no loopback wiring needed).
//
// The Grouper inter-chip register bus was removed from trouper_top.v on
// 2026-09-01 (Grouper is not taping out), so the host SPI path is the only
// register master here as well.
//
// Dropped vs. the previous hand-wired wrapper:
//   - DECIM_ETH mode / eth_data,eth_push,eth_full: trouper_top.v exposes no
//     internal per-stage taps, only REMOD_A_I/Q and the SPI-readable register
//     map (sc_lock, Z pairs, W, energy, ...). Verification now happens by
//     having firmware read those registers over SPI.
//
// Injection (replaces the old int8-level INJECT mode, which bypassed the
// decimator entirely and so isn't reachable through trouper_top.v's real
// 1-bit ΣΔ input): when inj_en is asserted, four sd_remod instances (the same
// tapeout ΣΔ re-modulator used for the TX path) turn firmware-supplied int8
// I/Q samples (paced by axi_inj_ctrl.v at the decimator's R=64 output rate)
// back into a 1-bit stream, muxed onto hw_iq_i/hw_iq_q in place of the real
// SX1257 pins. This exercises the real decimator and the rest of the chain,
// unlike the old bypass.
//
// PSRAM: parameter USE_EXT_PSRAM selects the QPI back-end.
//   0 (default) — psram_model.v, a BRAM-backed APS6404L QPI model driven by
//     trouper_top's psram_buf_ctrl. No external pins; used by the Verilator
//     smoke tests and any bitstream built without the MISO front-end board.
//   1 — the real external APS6404L on the daughterboard (PCB J8 -> Arty JA).
//     Four IOBUFs bridge trouper_top's SIO_OUT/OE/IN to the bidirectional
//     psram_sio[3:0] pads; psram_sck/psram_ce_n become real output pins. The
//     block design (create_project.tcl) sets this to 1 and constrains the pins
//     in arty_dsp_emul.xdc. (IOBUF is a UNISIM primitive, so it must stay out
//     of the USE_EXT_PSRAM=0 path to keep the Verilator build clean.)
//
// Clock domain: single clock (clk = 32 MHz), matching trouper_top's
// single-clock-domain design (ce_16m derived internally). On the board this
// clk is the SX1257 CLK_OUT (the front-end sample clock), exactly as the ASIC's
// IQ_CLK is on silicon — the BD BUFGs CLK_OUT_2 (JD F4) into this pin. The old
// MMCM 32 MHz is no longer used.
//
// Source RTL directory (relative to this file): ../../src/ (definitive)

`default_nettype none

module fpga_dsp_wrap #(
    // 0 = internal BRAM PSRAM model (sim / no-daughterboard); 1 = external
    // APS6404L via IOBUFs on psram_sio/psram_sck/psram_ce_n (board bitstream).
    parameter USE_EXT_PSRAM = 0,
    // Keep the controller/host SPI at 32 MHz but slow QPI pin transitions
    // for external-PSRAM characterization.
    parameter integer PSRAM_QPI_CLK_DIV = 1,
    // Bench-only data-nibble shim (Open Risks #72/#73, 2026-11-21): XOR mask applied to
    // QPI DATA nibbles only (never command/address/wait), on both write and read, so the
    // stored image is data^mask and the controller sees the original data. 0 = off
    // (default, bit-identical to before). 5 (0101) removes every 4-line simultaneous
    // rise from real IQ traffic. Never part of the ASIC.
    parameter integer PSRAM_DATA_XOR = 0,
    // Bench-only ILA trigger select (2026-11-21): 0 = trigger on a debug read (default,
    // unchanged); 1 = trigger when CE# has been low for >= 64 consecutive dsp_clk cycles
    // (2 us at 32 MHz; no legitimate QPI op exceeds ~45), i.e. a tCEM / stuck-CE# hunt.
    parameter integer RISK72_TRIG_CE_LONG = 0
) (
    input  wire        clk,
    input  wire        rst_n,

    // -----------------------------------------------------------------------
    // Hardware I/Q inputs — 1-bit sigma-delta streams at clk rate (32 MS/s
    // from SX1257[3:0]). Overridden by the injection path below when
    // inj_en is asserted.
    // -----------------------------------------------------------------------
    input  wire [3:0]  hw_iq_i,
    input  wire [3:0]  hw_iq_q,

    // -----------------------------------------------------------------------
    // Injection path (from axi_inj_ctrl.v, dsp_clk domain). When inj_en is
    // high, four sd_remod instances turn inj_i/q into a 1-bit stream that
    // replaces hw_iq_i/hw_iq_q feeding trouper_top.
    // -----------------------------------------------------------------------
    input  wire        inj_en,
    input  wire        inj_valid,
    // One-clock pulse from axi_inj_ctrl (LOOP_CTRL.MOD_SYNC): clear the
    // injection sd_remod state at a fixed point of every loop pass. The
    // inj_en mux stays on the injected stream, so the chip input is never
    // interrupted. Test-stimulus only.
    input  wire        inj_sync,
    input  wire signed [7:0] inj_i0, inj_q0,
    input  wire signed [7:0] inj_i1, inj_q1,
    input  wire signed [7:0] inj_i2, inj_q2,
    input  wire signed [7:0] inj_i3, inj_q3,

    // -----------------------------------------------------------------------
    // ΣΔ re-modulated output. Route to PMOD pins for oscilloscope / SX1302
    // connectivity testing.
    // -----------------------------------------------------------------------
    output wire        remod_i,
    output wire        remod_q,

    // -----------------------------------------------------------------------
    // External APS6404L PSRAM QPI bus (only driven when USE_EXT_PSRAM=1; tied
    // off / high-Z otherwise). psram_sio is bidirectional (SIO0..3); direction
    // is set per-bit by trouper_top's psram_buf_ctrl via the IOBUF T inputs.
    // -----------------------------------------------------------------------
    output wire        psram_sck,
    output wire        psram_ce_n,
    inout  wire [3:0]  psram_sio,

    // -----------------------------------------------------------------------
    // Host-SPI register interface. Two possible masters, selected by spi_sel:
    //   spi_sel=0 (default): the internal axi_quad_spi core (MicroBlaze plays
    //     the RPi host over host_cs/spi_sck/spi_mosi; spi_miso feeds back). This
    //     is the self-contained path used by CI / regression.
    //   spi_sel=1: a REAL external host (RPi) on the ext_* pins, so the actual
    //     host<->ASIC SPI link (10 MHz timing, CS framing, MISO drive, IRQ
    //     handshake) is validated on hardware. spi_sel is a static board switch.
    // Note: SPI_SCK is muxed BEFORE it becomes the spi_slave clock, so the
    // external ext_spi_sck pin is an ordinary data input into the mux LUT (the
    // BUFG sits on the mux output) — it does NOT need a clock-capable pin.
    // -----------------------------------------------------------------------
    input  wire        spi_sel,        // 0 = internal master, 1 = external RPi

    input  wire        host_cs,        // internal master (from axi_quad_spi)
    input  wire        spi_sck,
    input  wire        spi_mosi,
    output wire        spi_miso,        // to internal master's io1_i

    input  wire        ext_host_cs,    // external RPi host pins
    input  wire        ext_spi_sck,
    input  wire        ext_spi_mosi,
    output wire        ext_spi_miso,

    // -----------------------------------------------------------------------
    // Sticky IRQ, driven from trouper_top's IRQ_OUT.
    // irq feeds the internal AXI GPIO (firmware poll); ext_irq is the same
    // signal on a pin for a real external host.
    // -----------------------------------------------------------------------
    output wire        irq,
    output wire        ext_irq,

    // The ASIC's two digital debug-pad values.  These are deliberately kept
    // as internal FPGA nets (the receive-only daughterboard has no spare
    // physical debug routing); create_project.tcl connects them to an ILA.
    output wire        dbg0,
    output wire        dbg1,

    // FPGA-only Risk #72 instrumentation. These expose the QPI debug engine
    // to the bench ILA without changing any ASIC-visible behaviour.
    output wire        risk72_trigger,
    output wire [31:0] risk72_trace
);

    // QPI pad nets between trouper_top's psram_buf_ctrl and the selected
    // back-end (internal BRAM model or external IOBUFs — see generate below).
    wire        ps_sck, ps_ce_n;
    wire [3:0]  ps_sio_out, ps_sio_in, ps_sio_oe;
    // Pad-side SIO values (after the PSRAM_DATA_XOR shim; equal to ps_sio_* when it is 0).
    wire [3:0]  pad_sio_out, pad_sio_in;

    // 2026-09-14 Open Risks #72 follow-up, part 3: the host-SPI wire was
    // proven clean (previous trace variant, see git history/Open Risks.md)
    // -- the wrong debug-read byte is already present on MISO before
    // axi_quad_spi_1 or firmware ever touch it. This variant moves one
    // layer deeper: trace psram_buf_ctrl's own internal read pointer
    // (dbg_idx, dbg_addr_cur) and the raw QPI SIO pins to the PSRAM chip
    // itself, to see whether the debug engine is reading the WRONG address
    // (a stale/aliased read -- dbg_addr_cur has drifted from the base the
    // firmware wrote) or the RIGHT address but wrong data comes back over
    // the QPI SIO lines (i.e. the chip itself, or a pad-launch timing
    // issue, and not the debug engine's own bookkeeping).
    //
    // All of these signals are native to dsp_clk (psram_buf_ctrl's own
    // clock domain, same as ps_sck) -- create_project.tcl samples this ILA
    // directly off dsp_clk (no CDC, no oversampling needed), matching the
    // RISK73_SC_TRACE precedent. Trigger stays on the RD_TRIG-specific
    // dbg_mode && !dbg_wr_mode edge from the previous variant.
    wire risk72_dbg_read_active = u_top.u_psram.dbg_mode && !u_top.u_psram.dbg_wr_mode;
    // CE#-low watchdog for the ILA (RISK72_TRIG_CE_LONG): consecutive dsp_clk cycles
    // with the pad CE# low, saturating.
    reg [7:0] ce_low_cyc;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n)            ce_low_cyc <= 8'd0;
        else if (ps_ce_n)      ce_low_cyc <= 8'd0;
        else if (ce_low_cyc != 8'hFF) ce_low_cyc <= ce_low_cyc + 8'd1;
    end
    wire ce_long = (ce_low_cyc >= 8'd64);
    assign risk72_trigger = (RISK72_TRIG_CE_LONG != 0) ? ce_long : risk72_dbg_read_active;
    assign risk72_trace = {
        ps_ce_n,                          // [31]
        ps_sck,                           // [30]
        pad_sio_out,                      // [29:26] as driven on the pins (post-shim)
        pad_sio_in,                       // [25:22] as seen on the pins (pre-unshim)
        u_top.u_psram.dbg_idx,            // [21:19] byte index within the 8-byte dbg burst
        u_top.u_psram.dbg_addr_cur[15:0], // [18:3]  low 16 bits of the address the debug
                                           //         engine is actually driving to the PSRAM
                                           //         (base 0x00F800 for this WVP test)
        u_top.u_psram.dbg_mode,           // [2]  context: is a debug op in flight
        u_top.u_psram.dbg_wr_mode,        // [1]  context: write (vs read) debug op
        u_top.u_psram.qpi_busy            // [0]  context
    };

    // =========================================================================
    // Injection path: 4x sd_remod turn paced int8 samples into a 1-bit stream,
    // muxed onto hw_iq_i/hw_iq_q in place of the real SX1257 pins.
    // =========================================================================
    wire [3:0] inj_mod_i, inj_mod_q;
    // en low for one clock (inj_sync) clears the stimulus modulators only;
    // muxed_iq below still selects them on inj_en.

    sd_remod u_inj_remod0 (.clk_32m(clk), .rst_n(rst_n), .in_i(inj_i0), .in_q(inj_q0),
                            .in_valid(inj_valid), .en(inj_en & ~inj_sync),
                            .out_i(inj_mod_i[0]), .out_q(inj_mod_q[0]));
    sd_remod u_inj_remod1 (.clk_32m(clk), .rst_n(rst_n), .in_i(inj_i1), .in_q(inj_q1),
                            .in_valid(inj_valid), .en(inj_en & ~inj_sync),
                            .out_i(inj_mod_i[1]), .out_q(inj_mod_q[1]));
    sd_remod u_inj_remod2 (.clk_32m(clk), .rst_n(rst_n), .in_i(inj_i2), .in_q(inj_q2),
                            .in_valid(inj_valid), .en(inj_en & ~inj_sync),
                            .out_i(inj_mod_i[2]), .out_q(inj_mod_q[2]));
    sd_remod u_inj_remod3 (.clk_32m(clk), .rst_n(rst_n), .in_i(inj_i3), .in_q(inj_q3),
                            .in_valid(inj_valid), .en(inj_en & ~inj_sync),
                            .out_i(inj_mod_i[3]), .out_q(inj_mod_q[3]));

    wire [3:0] muxed_iq_i = inj_en ? inj_mod_i : hw_iq_i;
    wire [3:0] muxed_iq_q = inj_en ? inj_mod_q : hw_iq_q;

    // Host-SPI source select. spi_sel is static (board switch); the 3 slave
    // inputs mux internal (axi_quad_spi) vs external (RPi) here, ahead of
    // spi_slave. spi_slave clocks on SPI_SCK, so the sck mux output becomes a
    // clock (fabric->BUFG), keeping the external ext_spi_sck pin non-clock.
    wire sel_host_cs = spi_sel ? ext_host_cs  : host_cs;
    wire sel_spi_sck = spi_sel ? ext_spi_sck  : spi_sck;
    wire sel_spi_mosi= spi_sel ? ext_spi_mosi : spi_mosi;

    // trouper_top SPI-slave output + IRQ, fanned out to both internal and pins.
    wire miso_w, irq_w;
    assign spi_miso     = miso_w;   // to internal axi_quad_spi io1_i
    assign ext_spi_miso = miso_w;   // to external RPi pin
    assign irq          = irq_w;    // to internal AXI GPIO
    assign ext_irq      = irq_w;    // to external IRQ pin

    // trouper_top is the A40 padframe top level: every functional signal sits
    // on a bidirectional pad broken out as <PAD>_IN / <PAD>_OUT / <PAD>_OE plus
    // ~130 pad-control tie-off outputs (PU/PD/CS/SL/PDRV0/PDRV1/IE). None of the
    // pad-control ports mean anything on an Arty FPGA, so only the real signal
    // ports are wired here; the unconnected pad-control *outputs* are covered by
    // --Wno-PINMISSING (see Makefile). Every trouper_top *input* pad is tied off
    // explicitly below so nothing floats.
    trouper_top #(
        .PSRAM_QPI_CLK_DIV (PSRAM_QPI_CLK_DIV)
    ) u_top (
        .IQ_CLK        (clk),
        .RESETB        (rst_n),
        .IQ_DATA_I_0   (muxed_iq_i[0]),
        .IQ_DATA_I_1   (muxed_iq_i[1]),
        .IQ_DATA_I_2   (muxed_iq_i[2]),
        .IQ_DATA_I_3   (muxed_iq_i[3]),
        .IQ_DATA_Q_0   (muxed_iq_q[0]),
        .IQ_DATA_Q_1   (muxed_iq_q[1]),
        .IQ_DATA_Q_2   (muxed_iq_q[2]),
        .IQ_DATA_Q_3   (muxed_iq_q[3]),

        .REMOD_A_I_OUT     (remod_i),
        .REMOD_A_Q_OUT     (remod_q),
        .REMOD_A_I_IN      (1'b0),
        .REMOD_A_Q_IN      (1'b0),

        .PSRAM_SCK_OUT     (ps_sck),
        .PSRAM_SCK_IN      (1'b0),
        .PSRAM_CE_N_OUT    (ps_ce_n),
        .PSRAM_CE_N_IN     (1'b0),
        .PSRAM_SIO_0_OUT (ps_sio_out[0]),
        .PSRAM_SIO_1_OUT (ps_sio_out[1]),
        .PSRAM_SIO_2_OUT (ps_sio_out[2]),
        .PSRAM_SIO_3_OUT (ps_sio_out[3]),
        .PSRAM_SIO_0_IN (ps_sio_in[0]),
        .PSRAM_SIO_1_IN (ps_sio_in[1]),
        .PSRAM_SIO_2_IN (ps_sio_in[2]),
        .PSRAM_SIO_3_IN (ps_sio_in[3]),
        .PSRAM_SIO_0_OE (ps_sio_oe[0]),
        .PSRAM_SIO_1_OE (ps_sio_oe[1]),
        .PSRAM_SIO_2_OE (ps_sio_oe[2]),
        .PSRAM_SIO_3_OE (ps_sio_oe[3]),

        .HOST_CS       (sel_host_cs),
        .SPI_SCK       (sel_spi_sck),
        .SPI_MOSI      (sel_spi_mosi),
        .SPI_MISO_OUT  (miso_w),
        .SPI_MISO_IN   (1'b0),

        .IRQ_OUT_OUT   (irq_w),
        .IRQ_OUT_IN    (1'b0),

        .DBG0_IN       (1'b0),
        .DBG0_OUT      (dbg0),

        // Array-acquisition sync: idle high, as the mandatory external pull-up
        // holds it when no chip is asserting (planning/array-acquisition-sync.md).
        .ARRAY_ACQ_N_IN (1'b1)
    );

    // IRQ_OUT_OUT is the shared debug/IRQ pad: with DBG_CTRL1.EN it carries
    // the DBG1 column, otherwise it remains the sticky IRQ.  Export the exact
    // pad value so the trace reproduces what silicon exposes.
    assign dbg1 = irq_w;

    // =========================================================================
    // PSRAM back-end select.
    //   USE_EXT_PSRAM=1 : real APS6404L on the daughterboard. Four IOBUFs make
    //     psram_sio[3:0] bidirectional — T=~oe so the controller drives the pad
    //     when psram_buf_ctrl asserts the per-bit output enable, and samples the
    //     chip's read data on ps_sio_in otherwise. sck/ce_n are plain outputs.
    //   USE_EXT_PSRAM=0 : BRAM-backed model, no external pins. The board pads
    //     are parked (sck low, ce_n high, sio high-Z) so an unconstrained/
    //     unconnected build is still safe. (No IOBUF here →
    //     Verilator/iverilog clean.)
    // =========================================================================
    generate
    if (USE_EXT_PSRAM) begin : g_ext_psram
        assign psram_sck  = ps_sck;
        assign psram_ce_n = ps_ce_n;

        // ---- PSRAM_DATA_XOR shim (bench only; see the parameter) -------------
        // Output: trouper_top relaunches CE#/SIO on negedge clk and SCK rises on
        // posedge clk while psram_sck_en_q is set. sck_edges counts SCK rising
        // edges since CE# fell, so at each negedge it equals the index of the
        // nibble being launched (0-1 cmd, 2-7 addr, 8+ write data). out_mask is
        // registered on that same negedge, so it changes together with the data
        // and never mid-nibble at an SCK edge (tHD).
        // Input: data and wait nibbles arrive while CE# is low and the controller
        // drives nothing (all OE low); wait-cycle samples are ignored by the
        // controller, so XOR-ing the whole turnaround window is safe. QE init is
        // SPI on SIO0 (OE=0001) and is never masked.
        localparam [3:0] XMASK = PSRAM_DATA_XOR[3:0];
        reg [3:0] sck_edges;
        always @(posedge clk or negedge rst_n) begin
            if (!rst_n)                                   sck_edges <= 4'd0;
            else if (ps_ce_n)                             sck_edges <= 4'd0;
            else if (u_top.psram_sck_en_q && sck_edges != 4'd8) sck_edges <= sck_edges + 4'd1;
        end
        reg [3:0] out_mask;
        always @(negedge clk or negedge rst_n) begin
            if (!rst_n) out_mask <= 4'd0;
            else        out_mask <= (sck_edges == 4'd8) ? XMASK : 4'd0;
        end
        wire rd_window = !ps_ce_n && (ps_sio_oe == 4'b0000);
        assign pad_sio_out = ps_sio_out ^ out_mask;
        assign ps_sio_in   = pad_sio_in ^ (rd_window ? XMASK : 4'd0);

        genvar gi;
        for (gi = 0; gi < 4; gi = gi + 1) begin : g_sio_iobuf
            IOBUF u_iobuf (
                .I  (pad_sio_out[gi]),  // controller → pad (post-shim)
                .O  (pad_sio_in[gi]),   // pad → controller (pre-unshim)
                .T  (~ps_sio_oe[gi]),   // T=0 drives; oe=1 means drive
                .IO (psram_sio[gi])
            );
        end
    end else begin : g_int_psram
        assign psram_sck  = 1'b0;
        assign psram_ce_n = 1'b1;
        assign psram_sio  = 4'bzzzz;
        assign pad_sio_out = ps_sio_out;   // no shim on the internal model
        assign pad_sio_in  = ps_sio_in;
        psram_model #(.ADDR_BITS(18)) u_psram_mem (   // 256 KB: SC delay line for every SF, full replay up to M=2048 (~64 BRAM36)
            .clk_32m (clk),
            .rst_n   (rst_n),
            .ce_n    (ps_ce_n),
            .sio_out (ps_sio_out),
            .sio_oe  (ps_sio_oe),
            .sio_in  (ps_sio_in),
            .sck     (ps_sck),
            .sck_en  (u_top.psram_sck_en_q)
        );
    end
    endgenerate

endmodule
`default_nettype wire
