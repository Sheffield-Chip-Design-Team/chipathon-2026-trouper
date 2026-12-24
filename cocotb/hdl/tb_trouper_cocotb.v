// tb_trouper_cocotb.v — thin Verilog wrapper for cocotb integration tests.
// Exposes only the ports cocotb needs to drive; wires psram_model internally
// so Python code doesn't have to implement the PSRAM QPI protocol.
`default_nettype none

module tb_trouper_cocotb #(
    // Full APS6404L size, so no SC delay or replay distance can alias
    // (see psram_model.v).
    parameter integer PSRAM_ADDR_BITS = 23
) (
    input  wire        IQ_CLK,
    input  wire        RESETB,
    input  wire [3:0]  IQ_DATA_I,
    input  wire [3:0]  IQ_DATA_Q,
    output wire        REMOD_A_I,
    output wire        REMOD_A_Q,
    input  wire        HOST_CS,
    input  wire        SPI_SCK,
    input  wire        SPI_MOSI,
    output wire        SPI_MISO,
    output wire        IRQ_OUT,
    // ---- A40 pad-control tie-offs, exposed for cocotb/pad_tieoffs.
    //      Passed straight through from trouper_top so Verilator cannot
    //      constant-fold them out of the VPI hierarchy.
    output wire        IQ_CLK_PU,
    output wire        IQ_CLK_PD,
    output wire        RESETB_PU,
    output wire        RESETB_PD,
    output wire        IQ_DATA_I_0_PU,
    output wire        IQ_DATA_I_0_PD,
    output wire        IQ_DATA_I_1_PU,
    output wire        IQ_DATA_I_1_PD,
    output wire        IQ_DATA_I_2_PU,
    output wire        IQ_DATA_I_2_PD,
    output wire        IQ_DATA_I_3_PU,
    output wire        IQ_DATA_I_3_PD,
    output wire        IQ_DATA_Q_0_PU,
    output wire        IQ_DATA_Q_0_PD,
    output wire        IQ_DATA_Q_1_PU,
    output wire        IQ_DATA_Q_1_PD,
    output wire        IQ_DATA_Q_2_PU,
    output wire        IQ_DATA_Q_2_PD,
    output wire        IQ_DATA_Q_3_PU,
    output wire        IQ_DATA_Q_3_PD,
    output wire        HOST_CS_PU,
    output wire        HOST_CS_PD,
    output wire        SPI_SCK_PU,
    output wire        SPI_SCK_PD,
    output wire        SPI_MOSI_PU,
    output wire        SPI_MOSI_PD,
    output wire        PSRAM_SIO_0_CS,
    output wire        PSRAM_SIO_0_SL,
    output wire        PSRAM_SIO_0_PU,
    output wire        PSRAM_SIO_0_PD,
    output wire        PSRAM_SIO_0_PDRV0,
    output wire        PSRAM_SIO_0_PDRV1,
    output wire        PSRAM_SIO_1_CS,
    output wire        PSRAM_SIO_1_SL,
    output wire        PSRAM_SIO_1_PU,
    output wire        PSRAM_SIO_1_PD,
    output wire        PSRAM_SIO_1_PDRV0,
    output wire        PSRAM_SIO_1_PDRV1,
    output wire        PSRAM_SIO_2_CS,
    output wire        PSRAM_SIO_2_SL,
    output wire        PSRAM_SIO_2_PU,
    output wire        PSRAM_SIO_2_PD,
    output wire        PSRAM_SIO_2_PDRV0,
    output wire        PSRAM_SIO_2_PDRV1,
    output wire        PSRAM_SIO_3_CS,
    output wire        PSRAM_SIO_3_SL,
    output wire        PSRAM_SIO_3_PU,
    output wire        PSRAM_SIO_3_PD,
    output wire        PSRAM_SIO_3_PDRV0,
    output wire        PSRAM_SIO_3_PDRV1,
    output wire        PSRAM_CE_N_OE,
    output wire        PSRAM_CE_N_IE,
    output wire        PSRAM_CE_N_CS,
    output wire        PSRAM_CE_N_SL,
    output wire        PSRAM_CE_N_PU,
    output wire        PSRAM_CE_N_PD,
    output wire        PSRAM_CE_N_PDRV0,
    output wire        PSRAM_CE_N_PDRV1,
    output wire        REMOD_A_I_OE,
    output wire        REMOD_A_I_IE,
    output wire        REMOD_A_I_CS,
    output wire        REMOD_A_I_SL,
    output wire        REMOD_A_I_PU,
    output wire        REMOD_A_I_PD,
    output wire        REMOD_A_I_PDRV0,
    output wire        REMOD_A_I_PDRV1,
    output wire        REMOD_A_Q_OE,
    output wire        REMOD_A_Q_IE,
    output wire        REMOD_A_Q_CS,
    output wire        REMOD_A_Q_SL,
    output wire        REMOD_A_Q_PU,
    output wire        REMOD_A_Q_PD,
    output wire        REMOD_A_Q_PDRV0,
    output wire        REMOD_A_Q_PDRV1,
    output wire        SPI_MISO_OE,
    output wire        SPI_MISO_IE,
    output wire        SPI_MISO_CS,
    output wire        SPI_MISO_SL,
    output wire        SPI_MISO_PU,
    output wire        SPI_MISO_PD,
    output wire        SPI_MISO_PDRV0,
    output wire        SPI_MISO_PDRV1,
    output wire        IRQ_OUT_OE,
    output wire        IRQ_OUT_IE,
    output wire        IRQ_OUT_CS,
    output wire        IRQ_OUT_SL,
    output wire        IRQ_OUT_PU,
    output wire        IRQ_OUT_PD,
    output wire        IRQ_OUT_PDRV0,
    output wire        IRQ_OUT_PDRV1,
    output wire        PSRAM_SCK_OE,
    output wire        PSRAM_SCK_IE,
    output wire        PSRAM_SCK_CS,
    output wire        PSRAM_SCK_SL,
    output wire        PSRAM_SCK_PU,
    output wire        PSRAM_SCK_PD,
    output wire        ARRAY_ACQ_N_OUT,
    output wire        ARRAY_ACQ_N_OE,
    output wire        ARRAY_ACQ_N_IE,
    output wire        ARRAY_ACQ_N_CS,
    output wire        ARRAY_ACQ_N_SL,
    output wire        ARRAY_ACQ_N_PU,
    output wire        ARRAY_ACQ_N_PD,
    output wire        ARRAY_ACQ_N_PDRV0,
    output wire        ARRAY_ACQ_N_PDRV1,
    output wire        DBG0_OUT,
    output wire        DBG0_OE,
    output wire        DBG0_IE,
    output wire        DBG0_CS,
    output wire        DBG0_SL,
    output wire        DBG0_PU,
    output wire        DBG0_PD,
    output wire        DBG0_PDRV0,
    output wire        DBG0_PDRV1
);
    wire        psram_ce_n;
    wire        psram_sck;   // real gated SCK, for the psram_model #69 guardrail
    wire [3:0]  psram_sio_out, psram_sio_oe, psram_sio_in, psram_sio_ie;
    wire [3:0]  psram_sio_drive;
`ifdef GF180_IO_MODEL
    tri  [3:0]  psram_sio_pad;
`endif

    // Array acquisition sync input. Idle high -- that is what the mandatory
    // external pull-up does when no chip is asserting. Declared as a reg
    // rather than a module port so every existing suite gets the correct idle
    // level with no change, while a test that cares can drive
    // dut.ARRAY_ACQ_N_IN directly.
    // See planning/array-acquisition-sync.md.
    reg        ARRAY_ACQ_N_IN = 1'b1;

    trouper_top u_dut (
        .IQ_CLK        (IQ_CLK),
        .RESETB        (RESETB),
                .IQ_DATA_I_0 (IQ_DATA_I[0]),
        .IQ_DATA_I_1 (IQ_DATA_I[1]),
        .IQ_DATA_I_2 (IQ_DATA_I[2]),
        .IQ_DATA_I_3 (IQ_DATA_I[3]),
                .IQ_DATA_Q_0 (IQ_DATA_Q[0]),
        .IQ_DATA_Q_1 (IQ_DATA_Q[1]),
        .IQ_DATA_Q_2 (IQ_DATA_Q[2]),
        .IQ_DATA_Q_3 (IQ_DATA_Q[3]),
        .REMOD_A_I_OUT     (REMOD_A_I),
        .REMOD_A_Q_OUT     (REMOD_A_Q),
        .PSRAM_SCK_OUT     (psram_sck),
        .PSRAM_CE_N_OUT    (psram_ce_n),
                .PSRAM_SIO_0_OUT (psram_sio_out[0]),
        .PSRAM_SIO_1_OUT (psram_sio_out[1]),
        .PSRAM_SIO_2_OUT (psram_sio_out[2]),
        .PSRAM_SIO_3_OUT (psram_sio_out[3]),
                .PSRAM_SIO_0_IN (psram_sio_in[0]),
        .PSRAM_SIO_1_IN (psram_sio_in[1]),
        .PSRAM_SIO_2_IN (psram_sio_in[2]),
        .PSRAM_SIO_3_IN (psram_sio_in[3]),
        .PSRAM_SIO_0_OE (psram_sio_oe[0]),
        .PSRAM_SIO_1_OE (psram_sio_oe[1]),
        .PSRAM_SIO_2_OE (psram_sio_oe[2]),
        .PSRAM_SIO_3_OE (psram_sio_oe[3]),
        .PSRAM_SIO_0_IE (psram_sio_ie[0]),
        .PSRAM_SIO_1_IE (psram_sio_ie[1]),
        .PSRAM_SIO_2_IE (psram_sio_ie[2]),
        .PSRAM_SIO_3_IE (psram_sio_ie[3]),
        .HOST_CS       (HOST_CS),
        .SPI_SCK       (SPI_SCK),
        .SPI_MOSI      (SPI_MOSI),
        .SPI_MISO_OUT      (SPI_MISO),
        .IRQ_OUT_OUT       (IRQ_OUT),
        .IQ_CLK_PU           (IQ_CLK_PU),
        .IQ_CLK_PD           (IQ_CLK_PD),
        .RESETB_PU           (RESETB_PU),
        .RESETB_PD           (RESETB_PD),
        .IQ_DATA_I_0_PU      (IQ_DATA_I_0_PU),
        .IQ_DATA_I_0_PD      (IQ_DATA_I_0_PD),
        .IQ_DATA_I_1_PU      (IQ_DATA_I_1_PU),
        .IQ_DATA_I_1_PD      (IQ_DATA_I_1_PD),
        .IQ_DATA_I_2_PU      (IQ_DATA_I_2_PU),
        .IQ_DATA_I_2_PD      (IQ_DATA_I_2_PD),
        .IQ_DATA_I_3_PU      (IQ_DATA_I_3_PU),
        .IQ_DATA_I_3_PD      (IQ_DATA_I_3_PD),
        .IQ_DATA_Q_0_PU      (IQ_DATA_Q_0_PU),
        .IQ_DATA_Q_0_PD      (IQ_DATA_Q_0_PD),
        .IQ_DATA_Q_1_PU      (IQ_DATA_Q_1_PU),
        .IQ_DATA_Q_1_PD      (IQ_DATA_Q_1_PD),
        .IQ_DATA_Q_2_PU      (IQ_DATA_Q_2_PU),
        .IQ_DATA_Q_2_PD      (IQ_DATA_Q_2_PD),
        .IQ_DATA_Q_3_PU      (IQ_DATA_Q_3_PU),
        .IQ_DATA_Q_3_PD      (IQ_DATA_Q_3_PD),
        .HOST_CS_PU          (HOST_CS_PU),
        .HOST_CS_PD          (HOST_CS_PD),
        .SPI_SCK_PU          (SPI_SCK_PU),
        .SPI_SCK_PD          (SPI_SCK_PD),
        .SPI_MOSI_PU         (SPI_MOSI_PU),
        .SPI_MOSI_PD         (SPI_MOSI_PD),
        .PSRAM_SIO_0_CS      (PSRAM_SIO_0_CS),
        .PSRAM_SIO_0_SL      (PSRAM_SIO_0_SL),
        .PSRAM_SIO_0_PU      (PSRAM_SIO_0_PU),
        .PSRAM_SIO_0_PD      (PSRAM_SIO_0_PD),
        .PSRAM_SIO_0_PDRV0   (PSRAM_SIO_0_PDRV0),
        .PSRAM_SIO_0_PDRV1   (PSRAM_SIO_0_PDRV1),
        .PSRAM_SIO_1_CS      (PSRAM_SIO_1_CS),
        .PSRAM_SIO_1_SL      (PSRAM_SIO_1_SL),
        .PSRAM_SIO_1_PU      (PSRAM_SIO_1_PU),
        .PSRAM_SIO_1_PD      (PSRAM_SIO_1_PD),
        .PSRAM_SIO_1_PDRV0   (PSRAM_SIO_1_PDRV0),
        .PSRAM_SIO_1_PDRV1   (PSRAM_SIO_1_PDRV1),
        .PSRAM_SIO_2_CS      (PSRAM_SIO_2_CS),
        .PSRAM_SIO_2_SL      (PSRAM_SIO_2_SL),
        .PSRAM_SIO_2_PU      (PSRAM_SIO_2_PU),
        .PSRAM_SIO_2_PD      (PSRAM_SIO_2_PD),
        .PSRAM_SIO_2_PDRV0   (PSRAM_SIO_2_PDRV0),
        .PSRAM_SIO_2_PDRV1   (PSRAM_SIO_2_PDRV1),
        .PSRAM_SIO_3_CS      (PSRAM_SIO_3_CS),
        .PSRAM_SIO_3_SL      (PSRAM_SIO_3_SL),
        .PSRAM_SIO_3_PU      (PSRAM_SIO_3_PU),
        .PSRAM_SIO_3_PD      (PSRAM_SIO_3_PD),
        .PSRAM_SIO_3_PDRV0   (PSRAM_SIO_3_PDRV0),
        .PSRAM_SIO_3_PDRV1   (PSRAM_SIO_3_PDRV1),
        .PSRAM_CE_N_OE       (PSRAM_CE_N_OE),
        .PSRAM_CE_N_IE       (PSRAM_CE_N_IE),
        .PSRAM_CE_N_CS       (PSRAM_CE_N_CS),
        .PSRAM_CE_N_SL       (PSRAM_CE_N_SL),
        .PSRAM_CE_N_PU       (PSRAM_CE_N_PU),
        .PSRAM_CE_N_PD       (PSRAM_CE_N_PD),
        .PSRAM_CE_N_PDRV0    (PSRAM_CE_N_PDRV0),
        .PSRAM_CE_N_PDRV1    (PSRAM_CE_N_PDRV1),
        .REMOD_A_I_OE        (REMOD_A_I_OE),
        .REMOD_A_I_IE        (REMOD_A_I_IE),
        .REMOD_A_I_CS        (REMOD_A_I_CS),
        .REMOD_A_I_SL        (REMOD_A_I_SL),
        .REMOD_A_I_PU        (REMOD_A_I_PU),
        .REMOD_A_I_PD        (REMOD_A_I_PD),
        .REMOD_A_I_PDRV0     (REMOD_A_I_PDRV0),
        .REMOD_A_I_PDRV1     (REMOD_A_I_PDRV1),
        .REMOD_A_Q_OE        (REMOD_A_Q_OE),
        .REMOD_A_Q_IE        (REMOD_A_Q_IE),
        .REMOD_A_Q_CS        (REMOD_A_Q_CS),
        .REMOD_A_Q_SL        (REMOD_A_Q_SL),
        .REMOD_A_Q_PU        (REMOD_A_Q_PU),
        .REMOD_A_Q_PD        (REMOD_A_Q_PD),
        .REMOD_A_Q_PDRV0     (REMOD_A_Q_PDRV0),
        .REMOD_A_Q_PDRV1     (REMOD_A_Q_PDRV1),
        .SPI_MISO_OE         (SPI_MISO_OE),
        .SPI_MISO_IE         (SPI_MISO_IE),
        .SPI_MISO_CS         (SPI_MISO_CS),
        .SPI_MISO_SL         (SPI_MISO_SL),
        .SPI_MISO_PU         (SPI_MISO_PU),
        .SPI_MISO_PD         (SPI_MISO_PD),
        .SPI_MISO_PDRV0      (SPI_MISO_PDRV0),
        .SPI_MISO_PDRV1      (SPI_MISO_PDRV1),
        .IRQ_OUT_OE          (IRQ_OUT_OE),
        .IRQ_OUT_IE          (IRQ_OUT_IE),
        .IRQ_OUT_CS          (IRQ_OUT_CS),
        .IRQ_OUT_SL          (IRQ_OUT_SL),
        .IRQ_OUT_PU          (IRQ_OUT_PU),
        .IRQ_OUT_PD          (IRQ_OUT_PD),
        .IRQ_OUT_PDRV0       (IRQ_OUT_PDRV0),
        .IRQ_OUT_PDRV1       (IRQ_OUT_PDRV1),
        .PSRAM_SCK_OE        (PSRAM_SCK_OE),
        .PSRAM_SCK_IE        (PSRAM_SCK_IE),
        .PSRAM_SCK_CS        (PSRAM_SCK_CS),
        .PSRAM_SCK_SL        (PSRAM_SCK_SL),
        .PSRAM_SCK_PU        (PSRAM_SCK_PU),
        .PSRAM_SCK_PD        (PSRAM_SCK_PD),
        .ARRAY_ACQ_N_IN      (ARRAY_ACQ_N_IN),
        .ARRAY_ACQ_N_OUT     (ARRAY_ACQ_N_OUT),
        .ARRAY_ACQ_N_OE      (ARRAY_ACQ_N_OE),
        .ARRAY_ACQ_N_IE      (ARRAY_ACQ_N_IE),
        .ARRAY_ACQ_N_CS      (ARRAY_ACQ_N_CS),
        .ARRAY_ACQ_N_SL      (ARRAY_ACQ_N_SL),
        .ARRAY_ACQ_N_PU      (ARRAY_ACQ_N_PU),
        .ARRAY_ACQ_N_PD      (ARRAY_ACQ_N_PD),
        .ARRAY_ACQ_N_PDRV0   (ARRAY_ACQ_N_PDRV0),
        .ARRAY_ACQ_N_PDRV1   (ARRAY_ACQ_N_PDRV1),
        .DBG0_IN             (1'b0),
        .DBG0_OUT            (DBG0_OUT),
        .DBG0_OE             (DBG0_OE),
        .DBG0_IE             (DBG0_IE),
        .DBG0_CS             (DBG0_CS),
        .DBG0_SL             (DBG0_SL),
        .DBG0_PU             (DBG0_PU),
        .DBG0_PD             (DBG0_PD),
        .DBG0_PDRV0          (DBG0_PDRV0),
        .DBG0_PDRV1          (DBG0_PDRV1)
    );

`ifdef GF180_IO_MODEL
    // Optional physical-pad wrapper for the PSRAM regression.  The external
    // PSRAM model drives PAD only while selected and after the ASIC releases
    // it; in the default fast wrapper the same signal is connected directly.
    assign psram_sio_pad = (!psram_ce_n && !psram_sio_oe) ? psram_sio_drive : 4'bz;

    genvar gi;
    generate
        for (gi = 0; gi < 4; gi = gi + 1) begin : g_psram_sio_pad
            gf180mcu_fd_io__bi_t u_pad (
                .CS(1'b0), .SL(1'b0), .IE(psram_sio_ie[gi]),
                .OE(psram_sio_oe[gi]), .PU(1'b0), .PD(1'b0),
                .A(psram_sio_out[gi]), .PDRV0(1'b1), .PDRV1(1'b1),
                .PAD(psram_sio_pad[gi]), .Y(psram_sio_in[gi]),
                .DVDD(), .DVSS(), .VDD(), .VSS()
            );
        end
    endgenerate
`else
    assign psram_sio_in = psram_sio_drive;
`endif

    psram_model #(.ADDR_BITS(PSRAM_ADDR_BITS), .RD_LAUNCH_SKIP(5)) u_psram (
        .clk_32m (IQ_CLK),
        .rst_n   (RESETB),
        .ce_n    (psram_ce_n),
        .sio_out (psram_sio_out),
        .sio_oe  (psram_sio_oe),
        .sio_in  (psram_sio_drive),
        .sck     (psram_sck),
        // 2026-09-14 fix (Open Risks #72): `psram_sck` is a live
        // `sck_en_q & clk` signal derived combinationally from the exact
        // same clock this model's own logic triggers on -- a
        // self-referential gated-clock race that made Icarus never see it
        // go high inside the model, silently breaking every debug/del/
        // replay QPI transaction (writes/reads never touched mem[]).
        // Feed the model trouper_top's internal, plain-registered enable
        // instead (hierarchical testbench-only peek; not a DUT port
        // change) for its main transaction logic -- race-free since it
        // isn't derived from the clock it's sampled against.
`ifdef TROUPER_GLS
        // Netlist: no internal names to peek. Only the pin-driven
        // psram_model_pins.v is used there, and it ignores sck_en.
        .sck_en  (1'b0)
`else
        .sck_en  (u_dut.psram_sck_en_q)
`endif
    );

`ifndef TROUPER_GLS

    // ---- Sample-counter agreement check (every suite on this harness) ------
    // trouper_top keeps three counters of the same dcr_valid samples:
    // iq_samp_cnt (packet FSM, psram buf_base), u_tacc.sample_count (training
    // window) and u_sc.sample_count (the domain timing_ref is produced in).
    // timing_ref is only meaningful to its consumers if their pairwise
    // offsets never change after reset. Two bugs broke exactly that and both
    // passed every suite: the 2026-07 double count, and the sc_clr
    // iq_inc_pending drop (one lost count per packet end, cocotb/
    // sc_sample_count, job 8667). Checked 20 clocks after each dcr_valid,
    // when every deferred increment for that sample has landed. Baseline is
    // re-taken at every reset. +NO_CNT_CHECK disables it for a suite that
    // deliberately pokes a counter.
    reg        cnt_chk_dis;
    initial    cnt_chk_dis = $test$plusargs("NO_CNT_CHECK");
    reg [4:0]  cnt_chk_dly;
    reg        cnt_chk_have_base;
    reg [31:0] cnt_base_sc, cnt_base_tacc;
    wire [31:0] cnt_off_sc   = u_dut.iq_samp_cnt - u_dut.u_sc.sample_count;
    wire [31:0] cnt_off_tacc = u_dut.iq_samp_cnt - u_dut.u_tacc.sample_count;
    always @(posedge IQ_CLK or negedge RESETB) begin
        if (!RESETB) begin
            cnt_chk_dly       <= 5'd0;
            cnt_chk_have_base <= 1'b0;
            cnt_base_sc       <= 32'd0;
            cnt_base_tacc     <= 32'd0;
        end else begin
            if (u_dut.dcr_valid)
                cnt_chk_dly <= 5'd20;
            else if (cnt_chk_dly != 5'd0)
                cnt_chk_dly <= cnt_chk_dly - 5'd1;
            if (cnt_chk_dly == 5'd1 && !cnt_chk_dis) begin
                if (!cnt_chk_have_base) begin
                    cnt_base_sc       <= cnt_off_sc;
                    cnt_base_tacc     <= cnt_off_tacc;
                    cnt_chk_have_base <= 1'b1;
                end else if (cnt_off_sc != cnt_base_sc || cnt_off_tacc != cnt_base_tacc) begin
                    $display("SAMPLE-COUNTER DRIFT at iq_samp_cnt=%0d: iq-u_sc %0d (base %0d), iq-u_tacc %0d (base %0d)",
                             u_dut.iq_samp_cnt, $signed(cnt_off_sc), $signed(cnt_base_sc),
                             $signed(cnt_off_tacc), $signed(cnt_base_tacc));
                    $fatal(1, "sample counters drifted apart (timing_ref domain broken)");
                end
            end
        end
    end

`endif

    // The GF180 bi_t cell leaves IE=OE=1 uncharacterized.  Keep this
    // top-level check in the functional PSRAM wrapper, independent of the
    // separate foundry-I/O-cell model smoke test.
    always @(posedge IQ_CLK) begin
        #1; // allow OE's continuous inverse onto IE to settle
        if (|(psram_sio_ie & psram_sio_oe))
            $fatal(1, "PSRAM SIO pad has IE=OE=1");
    end

endmodule
`default_nettype wire
