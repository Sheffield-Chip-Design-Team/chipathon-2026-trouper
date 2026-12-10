// axi_inj_ctrl.v
// AXI4-Lite peripheral: I/Q injection FIFO + rate-matching pacer for
// fpga_dsp_wrap. Lets firmware push synthetic int8 I/Q samples (4 antennas)
// over Ethernet/UDP and have them paced out at a fixed rate to feed
// fpga_dsp_wrap's ΣΔ re-modulators, which turn them into a 1-bit stream muxed
// onto hw_iq_i/hw_iq_q in place of the real SX1257 pins. This replaces the
// old int8-level INJECT mode (which bypassed the decimator entirely): here
// the injected signal goes back through the real R=64 decimator and the rest
// of trouper_top's chain, exactly like a real antenna would produce it.
//
// Clock domain: runs entirely on dsp_clk (32 MHz) — same as fpga_dsp_wrap and
// the DSP chain. A Vivado AXI clock converter bridges the MicroBlaze AXI bus
// (100 MHz) to this peripheral, same pattern as the old axi_dsp_ctrl.
//
// Register map (byte addresses, 32-bit access):
//   0x00  CTRL       R/W  [0] INJ_EN — 1: hw_iq_i/hw_iq_q sourced from the
//                         paced ΣΔ-modulated injection stream instead of the
//                         real SX1257 pins
//   0x04  STATUS     RO   [0] FIFO_EMPTY  [1] FIFO_FULL
//                         [2] UNDERRUN (sticky, cleared on read: pacer fired
//                             while FIFO was empty — a zero sample was paced
//                             out instead)
//   0x08  INJ_LO     WO   stage {i0,q0,i1,q1} (int8 each)
//   0x0C  INJ_HI     WO   stage {i2,q2,i3,q3}; write pushes the combined
//                         64-bit entry into the FIFO
//   0x10  INJ_PERIOD R/W  [31:0] pacer period in dsp_clk cycles; default 64
//
// Replay/channel-emulation extension.  It is deliberately additive: the
// live UDP FIFO interface above is unchanged and remains the quick Ethernet
// smoke-test path.  Replay stores one base complex stream in BRAM, paces it
// locally, and derives four branches with independent complex coefficients and
// deterministic pseudo-Gaussian noise.
//   0x14  CAP_ADDR    R/W capture write address
//   0x18  CAP_DATA    WO {I,Q} signed int8; write stores at CAP_ADDR, ++addr
//   0x1c  CAP_LENGTH  R/W number of valid capture samples (1..16384)
//   0x20  REPLAY_CTRL WO [0] start, [1] abort; start requires live INJ_EN=0
//   0x24  REPLAY_STAT RO [0] active [1] done [2] bad_start [3] cap_valid
//   0x30..0x3c CHn_COEFF R/W {gain_i,gain_q}, signed Q1.15, n=0..3
//   0x40..0x4c CHn_NOISE R/W [7:0] noise scale: white, I/Q independent, per-component
//              rms = 9.22*scale/32 LSB (sum of 4 uniform nibbles; complex power
//              170*(scale/32)^2, spread over the full 500 kHz).
//   0x50  NOISE_SEED  R/W deterministic run seed
// Loop extension (Mode A soak, 2026-12-07).  Defaults (0) keep the one-shot
// replay above bit-for-bit unchanged.
//   0x54  LOOP_CTRL   R/W [0] LOOP_EN: restart at sample 0 after each pass
//                         until abort.  [1] RESEED: reload the noise LFSRs at
//                         every pass start, so noise is identical per pass.
//                         [2] MOD_SYNC: pulse inj_sync for one clock with the
//                         last sample of every pass (end of the gap), which
//                         fpga_dsp_wrap uses to clear the injection sd_remod
//                         state.  The stimulus modulator then starts every
//                         pass from the same state, so the chip sees a
//                         bit-identical (still uninterrupted) stream per pass.
//                         Off by default: a free-running modulator is the
//                         realistic case.  Test-stimulus only, not the ASIC.
//   0x58  GAP_LEN     R/W samples appended to every pass after the capture.
//                         They go through the same channel path with a zero
//                         base sample, i.e. noise-only (all-zero if noise=0).
//   0x5C  LOOP_COUNT  RO  passes completed (capture + gap) since start
//   0x60  SAMPLE_COUNT RO samples paced out since start (capture + gap)
//
// DDR source (DDR_REPLAY builds: ddr_sample_reader + MIG; elsewhere the ddr_*
// inputs are tied 0, DDR_STATUS.calib reads 0 and these registers are inert):
//   0x64  DDR_BASE    R/W byte address of sample 0 (4-byte aligned)
//   0x68  DDR_LENGTH  R/W capture samples per pass when DDR_SRC=1 (replaces
//                         CAP_LENGTH; up to 2^32-1, gap/loop logic unchanged)
//   0x6C  DDR_CTRL    R/W [0] DDR_SRC: replay capture samples come from DDR
//                         [1] ARM: rising edge flushes the reader and starts
//                             prefetching at sample 0; set it, wait for
//                             DDR_STATUS.level, then REPLAY start. Cleared by
//                             abort and at the end of a non-looped replay.
//                         [2] STREAM: reader never fetches past DDR_LIMIT
//                         [3] QUAD: four independent streams. Each paced
//                             sample takes 4 consecutive DDR halfwords
//                             (antenna 0..3, {I,Q} each) instead of one
//                             shared base sample; DDR_LENGTH stays in sample
//                             times and the default ring becomes 4*LENGTH
//                             halfwords. CHn_COEFF/NOISE still apply per
//                             branch (set unity/0 for host-made channels).
//   0x70  DDR_STATUS  RO  [0] calib done [1] underrun (sticky, clear on read:
//                         a capture sample was paced while the reader FIFO was
//                         empty -> zero sent) [2] AXI read error (sticky
//                         since ARM) [3] armed [15:8] reader FIFO words
//   0x74  DDR_RING    R/W ring size in samples; reads wrap to sample 0 after
//                         it. 0 = DDR_LENGTH (looped replay of one capture)
//   0x78  DDR_LIMIT   R/W STREAM mode: samples written so far (monotonic since
//                         ARM); advance in even steps
//   0x7C  DDR_FETCHED RO  samples fetched by the reader since ARM
//
// Output capture (out_capture.v, BENCH_CLK builds): trouper_top's 1-bit remod
// output, CIC-3 /64 to 500 kS/s, 16-bit {I,Q} into a 16k-word BRAM.
//   0x80  OUT_CTRL    R/W [0] ARM: rising edge arms; the next replay start
//                         or looped-pass restart triggers the capture
//                         [1] AT: trigger instead on the paced sample whose
//                             SAMPLE_COUNT equals OUT_AT (back-to-back
//                             captures anywhere in a long looped replay)
//   0x84  OUT_STATUS  RO  [0] busy [1] done [31:16] samples written
//   0x88  OUT_DELAY   R/W 500 kS/s samples skipped after the trigger
//   0x8C  OUT_LEN     R/W samples to capture (1..16384)
//   0x90  OUT_ADDR    R/W read address
//   0x94  OUT_DATA    RO  word at OUT_ADDR {I[31:16],Q[15:0]}; OUT_ADDR++
//   0x98  OUT_AT      R/W SAMPLE_COUNT that triggers the capture when OUT_CTRL[1]
// One pass is exactly CAP_LENGTH + GAP_LEN samples of INJ_PERIOD clocks each,
// with no idle slot between passes, so pass k starts at sample k*L.
//                         (32 MHz / 64 = 500 kHz, matching the decimator's
//                         R=64 output rate that sd_remod expects)

`default_nettype none

module axi_inj_ctrl #(
    parameter C_S_AXI_DATA_WIDTH = 32,
    parameter C_S_AXI_ADDR_WIDTH = 8,
    parameter CAPTURE_ADDR_W = 14
) (
    input  wire                             s_axi_aclk,
    input  wire                             s_axi_aresetn,
    input  wire [C_S_AXI_ADDR_WIDTH-1:0]    s_axi_awaddr,
    input  wire [2:0]                       s_axi_awprot,
    input  wire                             s_axi_awvalid,
    output reg                              s_axi_awready,
    input  wire [C_S_AXI_DATA_WIDTH-1:0]    s_axi_wdata,
    input  wire [C_S_AXI_DATA_WIDTH/8-1:0]  s_axi_wstrb,
    input  wire                             s_axi_wvalid,
    output reg                              s_axi_wready,
    output reg  [1:0]                       s_axi_bresp,
    output reg                              s_axi_bvalid,
    input  wire                             s_axi_bready,
    input  wire [C_S_AXI_ADDR_WIDTH-1:0]    s_axi_araddr,
    input  wire [2:0]                       s_axi_arprot,
    input  wire                             s_axi_arvalid,
    output reg                              s_axi_arready,
    output reg  [C_S_AXI_DATA_WIDTH-1:0]    s_axi_rdata,
    output reg  [1:0]                       s_axi_rresp,
    output reg                              s_axi_rvalid,
    input  wire                             s_axi_rready,

    // Outputs to fpga_dsp_wrap (dsp_clk domain == s_axi_aclk)
    output wire        inj_en,
    output wire        inj_valid,
    output wire        inj_sync,
    output wire signed [7:0] inj_i0, inj_q0,
    output wire signed [7:0] inj_i1, inj_q1,
    output wire signed [7:0] inj_i2, inj_q2,
    output wire signed [7:0] inj_i3, inj_q3,

    // --- DDR sample reader (ddr_sample_reader.v); leave unconnected if absent
    input  wire        ddr_calib,       // MIG init_calib_complete (async)
    output wire        ddr_arm,
    output wire [31:0] ddr_base,
    output wire [31:0] ddr_ring,
    output wire        ddr_stream,
    output wire [31:0] ddr_limit,
    input  wire [15:0] ddr_s_data,
    input  wire        ddr_s_valid,
    output wire        ddr_s_pop,
    input  wire [7:0]  ddr_level,
    input  wire [31:0] ddr_fetched,
    input  wire        ddr_resp_err,

    // --- trouper_top remod output (fpga_dsp_wrap remod_i/q), for out_capture
    input  wire        remod_i,
    input  wire        remod_q,

    // --- Arty LD4..LD7 bench status (see led logic below)
    output wire [3:0]  led
);

    wire clk   = s_axi_aclk;
    wire rst_n = s_axi_aresetn;

    // =========================================================================
    // AXI write channel
    // =========================================================================
    reg [C_S_AXI_ADDR_WIDTH-1:0] aw_addr_lat;
    reg [C_S_AXI_DATA_WIDTH-1:0] w_data_lat;
    reg aw_pend, w_pend;
    reg do_write;
    reg [C_S_AXI_ADDR_WIDTH-1:0] wr_addr;
    reg [C_S_AXI_DATA_WIDTH-1:0] wr_data;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            s_axi_awready <= 1'b0; s_axi_wready <= 1'b0;
            s_axi_bvalid  <= 1'b0; s_axi_bresp  <= 2'b0;
            aw_pend <= 1'b0; w_pend <= 1'b0;
            do_write <= 1'b0;
        end else begin
            do_write <= 1'b0;
            s_axi_awready <= 1'b0;
            s_axi_wready  <= 1'b0;

            if (s_axi_awvalid && !aw_pend) begin
                aw_addr_lat  <= s_axi_awaddr;
                aw_pend      <= 1'b1;
                s_axi_awready <= 1'b1;
            end
            if (s_axi_wvalid && !w_pend) begin
                w_data_lat  <= s_axi_wdata;
                w_pend      <= 1'b1;
                s_axi_wready <= 1'b1;
            end

            if (aw_pend && w_pend) begin
                wr_addr  <= aw_addr_lat;
                wr_data  <= w_data_lat;
                do_write <= 1'b1;
                aw_pend  <= 1'b0;
                w_pend   <= 1'b0;
                s_axi_bvalid <= 1'b1;
                s_axi_bresp  <= 2'b00;
            end
            if (s_axi_bvalid && s_axi_bready)
                s_axi_bvalid <= 1'b0;
        end
    end

    // =========================================================================
    // AXI read channel
    // =========================================================================
    reg [C_S_AXI_ADDR_WIDTH-1:0] rd_addr;
    reg do_read;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            s_axi_arready <= 1'b0;
            s_axi_rvalid  <= 1'b0;
            s_axi_rresp   <= 2'b0;
            do_read       <= 1'b0;
        end else begin
            s_axi_arready <= 1'b0;
            if (s_axi_arvalid && !s_axi_rvalid && !do_read) begin
                rd_addr       <= s_axi_araddr;
                do_read       <= 1'b1;
                s_axi_arready <= 1'b1;
            end
            /* Let the register-file process consume do_read before RVALID is
             * asserted.  This guarantees that RDATA is stable for the master,
             * rather than returning the preceding register's value. */
            if (do_read) begin
                s_axi_rvalid  <= 1'b1;
                s_axi_rresp   <= 2'b00;
                do_read       <= 1'b0;
            end
            else if (s_axi_rvalid && s_axi_rready)
                s_axi_rvalid <= 1'b0;
        end
    end

    // =========================================================================
    // Registers
    // =========================================================================
    reg        ctrl_inj_en;               // 0x00[0], live FIFO mode only
    reg [31:0] inj_period_reg;            // 0x10, default 64
    reg [31:0] inj_lo_stage;              // 0x08 staging

    reg        underrun_sticky;

    localparam [7:0] ADDR_CTRL       = 8'h00;
    localparam [7:0] ADDR_STATUS     = 8'h04;
    localparam [7:0] ADDR_INJ_LO     = 8'h08;
    localparam [7:0] ADDR_INJ_HI     = 8'h0C;
    localparam [7:0] ADDR_INJ_PERIOD = 8'h10;
    localparam [7:0] ADDR_CAP_ADDR   = 8'h14;
    localparam [7:0] ADDR_CAP_DATA   = 8'h18;
    localparam [7:0] ADDR_CAP_LENGTH = 8'h1c;
    localparam [7:0] ADDR_REPLAY_CTL = 8'h20;
    localparam [7:0] ADDR_REPLAY_STA = 8'h24;
    localparam [7:0] ADDR_COEFF0     = 8'h30;
    localparam [7:0] ADDR_NOISE0     = 8'h40;
    localparam [7:0] ADDR_NOISE_SEED = 8'h50;
    localparam [7:0] ADDR_LOOP_CTRL  = 8'h54;
    localparam [7:0] ADDR_GAP_LEN    = 8'h58;
    localparam [7:0] ADDR_LOOP_COUNT = 8'h5C;
    localparam [7:0] ADDR_SAMPLE_CNT = 8'h60;
    localparam [7:0] ADDR_DDR_BASE   = 8'h64;
    localparam [7:0] ADDR_DDR_LENGTH = 8'h68;
    localparam [7:0] ADDR_DDR_CTRL   = 8'h6C;
    localparam [7:0] ADDR_DDR_STATUS = 8'h70;
    localparam [7:0] ADDR_DDR_RING   = 8'h74;
    localparam [7:0] ADDR_DDR_LIMIT  = 8'h78;
    localparam [7:0] ADDR_DDR_FETCH  = 8'h7C;
    localparam [7:0] ADDR_OUT_CTRL   = 8'h80;
    localparam [7:0] ADDR_OUT_STATUS = 8'h84;
    localparam [7:0] ADDR_OUT_DELAY  = 8'h88;
    localparam [7:0] ADDR_OUT_LEN    = 8'h8C;
    localparam [7:0] ADDR_OUT_ADDR   = 8'h90;
    localparam [7:0] ADDR_OUT_DATA   = 8'h94;
    localparam [7:0] ADDR_OUT_AT     = 8'h98;

    localparam CAPTURE_DEPTH = 1 << CAPTURE_ADDR_W;
`ifdef SYNTHESIS
    wire [15:0] capture_data_r;
`else
    reg [15:0] capture_mem [0:CAPTURE_DEPTH-1];
    reg [15:0] capture_data_r;
`endif
    reg [CAPTURE_ADDR_W-1:0] capture_addr;
    reg [CAPTURE_ADDR_W:0] capture_length;
    reg replay_active, replay_done, replay_bad_start;
    reg replay_start_req, replay_abort_req;
    reg [31:0] replay_index;
    reg        out_arm, out_at_en;
    reg [31:0] out_at;
    reg [31:0] out_delay;
    reg [14:0] out_len;
    reg [13:0] out_addr;
    wire       out_busy, out_done;
    wire [14:0] out_count;
    wire [31:0] out_rd_data;
    wire       replay_go;
    reg [31:0] ddr_base_r, ddr_length_r, ddr_ring_r, ddr_limit_r;
    reg        ddr_src, ddr_arm_r, ddr_stream_r, ddr_underrun, replay_end_pulse;
    reg        ddr_quad;
    reg        pass_restart_pulse;   // loop pass wrapped back to sample 0
    (* ASYNC_REG = "TRUE" *) reg ddr_calib_s1, ddr_calib_s2;
    always @(posedge s_axi_aclk) begin
        ddr_calib_s1 <= ddr_calib;
        ddr_calib_s2 <= ddr_calib_s1;
    end
    reg        loop_en, loop_reseed, loop_mod_sync, inj_sync_r;
    reg [31:0] gap_len, gap_index, loop_count, sample_count;
    reg        in_gap;
    reg signed [15:0] coeff_i [0:3];
    reg signed [15:0] coeff_q [0:3];
    reg [7:0] noise_scale [0:3];
    reg [15:0] noise_seed;
    reg [31:0] lfsr [0:3];   // x^32+x^22+x^2+x+1, 32 steps per sample

    function signed [7:0] approx_gauss;
        input [15:0] s;
        reg [5:0] sum;
        begin
            sum = s[3:0] + s[7:4] + s[11:8] + s[15:12];
            approx_gauss = $signed({1'b0, sum}) - 8'sd30;
        end
    endfunction
    // 2026-12-09: was a 16-bit LFSR stepped ONE bit per sample with Q = byte-
    // swapped I (same four nibbles -> Q == I exactly): coloured (lag-1 rho 0.57)
    // and on one line in IQ. Now 32 fresh bits per sample: I from [15:0], Q
    // from [31:16], white and independent (period 2^32-1 samples).
    function [31:0] lfsr_next;
        input [31:0] s;
        integer k;
        reg [31:0] t;
        begin
            t = s;
            for (k = 0; k < 32; k = k + 1) t = {t[30:0], t[31]^t[21]^t[1]^t[0]};
            lfsr_next = t;
        end
    endfunction
    function [31:0] lfsr_seed;
        input [15:0] seed;
        input [1:0]  ch;
        reg   [15:0] hi, lo, c16;
        begin
            c16 = {14'd0, ch};
            hi  = ~seed ^ (16'h3c5a + c16);
            lo  = seed ^ (16'h1d0f * (c16 + 16'd1));
            lfsr_seed = {hi, lo};
        end
    endfunction
    function signed [7:0] sat8;
        input signed [31:0] x;
        begin
            if (x > 127)       sat8 = 8'sd127;
            else if (x < -128) sat8 = -8'sd128;
            else               sat8 = x[7:0];
        end
    endfunction

    // =========================================================================
    // Injection FIFO
    // =========================================================================
    wire [63:0] inj_fifo_wdata = {inj_lo_stage, wr_data};
    reg         inj_fifo_wr_en;
    wire        inj_fifo_full;
    wire [63:0] inj_fifo_rdata;
    wire        inj_fifo_empty;
    reg         inj_pop;

    sync_fifo #(.DATA_W(64), .ADDR_W(8)) u_inj_fifo (
        .clk     (clk),
        .rst_n   (rst_n),
        .wr_en   (inj_fifo_wr_en),
        .wr_data (inj_fifo_wdata),
        .full    (inj_fifo_full),
        .rd_en   (inj_pop),
        .rd_data (inj_fifo_rdata),
        .empty   (inj_fifo_empty),
        .half    ()
    );

    always @(*) begin
        inj_fifo_wr_en = 1'b0;
        if (do_write && wr_addr == ADDR_INJ_HI) inj_fifo_wr_en = 1'b1;
    end

    // =========================================================================
    // Register writes
    // =========================================================================
    integer ci;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            ctrl_inj_en    <= 1'b0;
            inj_period_reg <= 32'd64;
            inj_lo_stage   <= 32'd0;
            capture_addr <= 0;
            capture_length <= 0;
            replay_start_req <= 1'b0;
            replay_abort_req <= 1'b0;
            noise_seed <= 16'h1;
            loop_en <= 1'b0;
            loop_reseed <= 1'b0;
            loop_mod_sync <= 1'b0;
            gap_len <= 32'd0;
            ddr_base_r <= 32'd0; ddr_length_r <= 32'd0; ddr_ring_r <= 32'd0;
            ddr_limit_r <= 32'd0; ddr_src <= 1'b0; ddr_arm_r <= 1'b0; ddr_stream_r <= 1'b0; ddr_quad <= 1'b0;
            out_arm <= 1'b0; out_at_en <= 1'b0; out_at <= 32'd0; out_delay <= 32'd0; out_len <= 15'd16384; out_addr <= 14'd0;
            for (ci = 0; ci < 4; ci = ci + 1) begin
                coeff_i[ci] <= 16'sh7fff;
                coeff_q[ci] <= 16'sh0000;
                noise_scale[ci] <= 0;
            end
        end else begin
            replay_start_req <= 1'b0;
            replay_abort_req <= 1'b0;
            if (replay_abort_req || replay_end_pulse) ddr_arm_r <= 1'b0;
            if (do_read && rd_addr == ADDR_OUT_DATA) out_addr <= out_addr + 14'd1;
            if (do_write) case (wr_addr)
                ADDR_CTRL:       ctrl_inj_en    <= wr_data[0];
                ADDR_INJ_LO:     inj_lo_stage   <= wr_data;
                ADDR_INJ_PERIOD: inj_period_reg <= wr_data;
                ADDR_CAP_ADDR:   capture_addr <= wr_data[CAPTURE_ADDR_W-1:0];
                ADDR_CAP_DATA: begin
                    capture_addr <= capture_addr + 1'b1;
                end
                ADDR_CAP_LENGTH: capture_length <= (wr_data > CAPTURE_DEPTH) ? CAPTURE_DEPTH : wr_data[CAPTURE_ADDR_W:0];
                ADDR_REPLAY_CTL: begin
                    replay_start_req <= wr_data[0];
                    replay_abort_req <= wr_data[1];
                end
                ADDR_NOISE_SEED: noise_seed <= wr_data[15:0];
                ADDR_LOOP_CTRL: begin loop_en <= wr_data[0]; loop_reseed <= wr_data[1];
                                      loop_mod_sync <= wr_data[2]; end
                ADDR_GAP_LEN:   gap_len <= wr_data;
                ADDR_DDR_BASE:   ddr_base_r <= {wr_data[31:2], 2'b00};
                ADDR_DDR_LENGTH: ddr_length_r <= wr_data;
                ADDR_DDR_CTRL: begin ddr_src <= wr_data[0]; ddr_arm_r <= wr_data[1];
                                     ddr_stream_r <= wr_data[2]; ddr_quad <= wr_data[3]; end
                ADDR_DDR_RING:   ddr_ring_r <= wr_data;
                ADDR_DDR_LIMIT:  ddr_limit_r <= wr_data;
                ADDR_OUT_CTRL:   begin out_arm <= wr_data[0]; out_at_en <= wr_data[1]; end
                ADDR_OUT_AT:     out_at <= wr_data;
                ADDR_OUT_DELAY:  out_delay <= wr_data;
                ADDR_OUT_LEN:    out_len <= (wr_data > 32'd16384) ? 15'd16384 : wr_data[14:0];
                ADDR_OUT_ADDR:   out_addr <= wr_data[13:0];
                ADDR_COEFF0: begin coeff_i[0] <= wr_data[31:16]; coeff_q[0] <= wr_data[15:0]; end
                ADDR_COEFF0+4: begin coeff_i[1] <= wr_data[31:16]; coeff_q[1] <= wr_data[15:0]; end
                ADDR_COEFF0+8: begin coeff_i[2] <= wr_data[31:16]; coeff_q[2] <= wr_data[15:0]; end
                ADDR_COEFF0+12: begin coeff_i[3] <= wr_data[31:16]; coeff_q[3] <= wr_data[15:0]; end
                ADDR_NOISE0: noise_scale[0] <= wr_data[7:0];
                ADDR_NOISE0+4: noise_scale[1] <= wr_data[7:0];
                ADDR_NOISE0+8: noise_scale[2] <= wr_data[7:0];
                ADDR_NOISE0+12: noise_scale[3] <= wr_data[7:0];
                default: ;
            endcase
        end
    end

    // Explicit XPM RAM gives a genuine Artix BRAM implementation.  Vivado's
    // inference engine otherwise maps this common-clock, 16k x 16 dual-port
    // pattern into distributed RAM.  Keep a behavioural array for Verilator.
`ifdef SYNTHESIS
    xpm_memory_sdpram #(
        .ADDR_WIDTH_A(CAPTURE_ADDR_W), .ADDR_WIDTH_B(CAPTURE_ADDR_W),
        .AUTO_SLEEP_TIME(0), .BYTE_WRITE_WIDTH_A(16),
        .CLOCKING_MODE("common_clock"), .ECC_MODE("no_ecc"),
        .MEMORY_INIT_FILE("none"), .MEMORY_INIT_PARAM("0"),
        .MEMORY_OPTIMIZATION("true"), .MEMORY_PRIMITIVE("block"),
        .MEMORY_SIZE(CAPTURE_DEPTH * 16), .MESSAGE_CONTROL(0),
        .READ_DATA_WIDTH_B(16), .READ_LATENCY_B(1),
        .READ_RESET_VALUE_B("0"), .RST_MODE_A("SYNC"), .RST_MODE_B("SYNC"),
        .USE_EMBEDDED_CONSTRAINT(0), .USE_MEM_INIT(0),
        .WAKEUP_TIME("disable_sleep"), .WRITE_DATA_WIDTH_A(16),
        .WRITE_MODE_B("read_first")
    ) u_capture_bram (
        .clka(clk), .ena(do_write && wr_addr == ADDR_CAP_DATA),
        .wea(1'b1), .addra(capture_addr), .dina(wr_data[15:0]),
        .injectdbiterra(1'b0), .injectsbiterra(1'b0),
        .clkb(clk), .enb(replay_active),
        .addrb(replay_index[CAPTURE_ADDR_W-1:0]), .doutb(capture_data_r),
        .regceb(1'b1), .rstb(1'b0), .sleep(1'b0),
        .dbiterrb(), .sbiterrb()
    );
`else
    always @(posedge clk) begin
        if (do_write && wr_addr == ADDR_CAP_DATA)
            capture_mem[capture_addr] <= wr_data[15:0];
        if (replay_active)
            capture_data_r <= capture_mem[replay_index[CAPTURE_ADDR_W-1:0]];
    end
`endif

    // =========================================================================
    // Rate-matching pacer: pops the FIFO every inj_period_reg dsp_clk cycles
    // =========================================================================
    reg [31:0] pace_timer;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            pace_timer <= 32'd0;
            inj_pop    <= 1'b0;
        end else begin
            inj_pop <= 1'b0;
            if (ctrl_inj_en || replay_active) begin
                if (pace_timer >= inj_period_reg - 1) begin
                    pace_timer <= 32'd0;
                    inj_pop    <= 1'b1;
                end else begin
                    pace_timer <= pace_timer + 32'd1;
                end
            end else begin
                pace_timer <= 32'd0;
            end
        end
    end

    reg        inj_valid_r;
    reg signed [7:0] i0_r, q0_r, i1_r, q1_r, i2_r, q2_r, i3_r, q3_r;
    // In the gap the channel path sees a zero base sample (noise only).
    wire [31:0] pass_len = ddr_src ? ddr_length_r
                                   : {{(31-CAPTURE_ADDR_W){1'b0}}, capture_length};
    wire [15:0] src_sample = !ddr_src ? capture_data_r
                           : (ddr_s_valid ? ddr_s_data : 16'h0000);
    wire signed [7:0] replay_i = in_gap ? 8'sd0 : src_sample[15:8];
    wire signed [7:0] replay_q = in_gap ? 8'sd0 : src_sample[7:0];
    // --- QUAD: gather 4 halfwords (antenna 0..3) per paced sample ----------
    wire        ddr_q = ddr_src && ddr_quad;
    reg  [15:0] quad_buf [0:3];
    reg  [1:0]  quad_n;
    reg         quad_have, quad_arm_d;
    wire        quad_fill = ddr_q && ddr_arm_r && !quad_have && ddr_s_valid;
    wire        quad_take = inj_pop && replay_active && !replay_start_req && !in_gap && ddr_q;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            quad_n <= 2'd0; quad_have <= 1'b0; quad_arm_d <= 1'b0;
        end else begin
            quad_arm_d <= ddr_arm_r;
            if (!ddr_q || !ddr_arm_r || !quad_arm_d) begin    // flush with the reader
                quad_n <= 2'd0; quad_have <= 1'b0;
            end else begin
                if (quad_fill) begin
                    quad_buf[quad_n] <= ddr_s_data;
                    quad_n <= quad_n + 2'd1;
                    if (quad_n == 2'd3) quad_have <= 1'b1;
                end
                if (quad_take) quad_have <= 1'b0;
            end
        end
    end
    wire [15:0] qs0 = quad_have ? quad_buf[0] : 16'h0000;
    wire [15:0] qs1 = quad_have ? quad_buf[1] : 16'h0000;
    wire [15:0] qs2 = quad_have ? quad_buf[2] : 16'h0000;
    wire [15:0] qs3 = quad_have ? quad_buf[3] : 16'h0000;
    wire signed [7:0] r_i0 = ddr_q ? (in_gap ? 8'sd0 : qs0[15:8]) : replay_i;
    wire signed [7:0] r_q0 = ddr_q ? (in_gap ? 8'sd0 : qs0[7:0])  : replay_q;
    wire signed [7:0] r_i1 = ddr_q ? (in_gap ? 8'sd0 : qs1[15:8]) : replay_i;
    wire signed [7:0] r_q1 = ddr_q ? (in_gap ? 8'sd0 : qs1[7:0])  : replay_q;
    wire signed [7:0] r_i2 = ddr_q ? (in_gap ? 8'sd0 : qs2[15:8]) : replay_i;
    wire signed [7:0] r_q2 = ddr_q ? (in_gap ? 8'sd0 : qs2[7:0])  : replay_q;
    wire signed [7:0] r_i3 = ddr_q ? (in_gap ? 8'sd0 : qs3[15:8]) : replay_i;
    wire signed [7:0] r_q3 = ddr_q ? (in_gap ? 8'sd0 : qs3[7:0])  : replay_q;
    wire        quad_underrun = quad_take && !quad_have;
    assign replay_go = replay_start_req && !ctrl_inj_en && pass_len != 0;
    wire out_at_hit = inj_pop && replay_active && !replay_start_req && sample_count == out_at;
    out_capture #(.AW(14)) u_out_cap (
        .clk(clk), .rst_n(rst_n), .bit_i(remod_i), .bit_q(remod_q),
        .trig(out_at_en ? out_at_hit : (replay_go | pass_restart_pulse)), .arm(out_arm), .delay(out_delay), .len(out_len),
        .busy(out_busy), .done(out_done), .count(out_count),
        .rd_addr(out_addr), .rd_data(out_rd_data));
    assign ddr_s_pop = ddr_q ? quad_fill
                             : (inj_pop && !replay_start_req && replay_active && ddr_src && !in_gap);
    assign ddr_arm    = ddr_arm_r;
    assign ddr_base   = ddr_base_r;
    assign ddr_ring   = (ddr_ring_r != 0) ? ddr_ring_r : (ddr_quad ? ddr_length_r << 2 : ddr_length_r);
    assign ddr_stream = ddr_stream_r;
    assign ddr_limit  = ddr_limit_r;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n)                              ddr_underrun <= 1'b0;
        else if ((ddr_s_pop && !ddr_s_valid && !ddr_q) || quad_underrun) ddr_underrun <= 1'b1;
        else if (do_read && rd_addr == ADDR_DDR_STATUS) ddr_underrun <= 1'b0;
    end
    reg signed [31:0] mix_i, mix_q, noise_i, noise_q;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            inj_valid_r <= 1'b0;
            inj_sync_r <= 1'b0;
            replay_end_pulse <= 1'b0;
            pass_restart_pulse <= 1'b0;
            {i0_r,q0_r,i1_r,q1_r,i2_r,q2_r,i3_r,q3_r} <= 64'h0;
            replay_active <= 1'b0;
            replay_done <= 1'b0;
            replay_bad_start <= 1'b0;
            replay_index <= 0;
            in_gap <= 1'b0;
            gap_index <= 32'd0;
            loop_count <= 32'd0;
            sample_count <= 32'd0;
            for (ci = 0; ci < 4; ci = ci + 1) lfsr[ci] <= 32'h1 + ci;
        end else begin
            inj_valid_r <= 1'b0;
            inj_sync_r <= 1'b0;
            replay_end_pulse <= 1'b0;
            pass_restart_pulse <= 1'b0;
            if (replay_abort_req) begin
                replay_active <= 1'b0;
                in_gap <= 1'b0;
            end
            if (replay_start_req) begin
                replay_done <= 1'b0;
                replay_bad_start <= ctrl_inj_en || (pass_len == 0);
                if (!ctrl_inj_en && pass_len != 0) begin
                    replay_active <= 1'b1;
                    replay_index <= 0;
                    in_gap <= 1'b0;
                    gap_index <= 32'd0;
                    loop_count <= 32'd0;
                    sample_count <= 32'd0;
                    for (ci = 0; ci < 4; ci = ci + 1)
                        lfsr[ci] <= lfsr_seed(noise_seed, ci[1:0]);
                end
            end else if (inj_pop) begin
                inj_valid_r <= 1'b1;
                if (replay_active) begin
                    mix_i = r_i0 * coeff_i[0] - r_q0 * coeff_q[0]; mix_q = r_i0 * coeff_q[0] + r_q0 * coeff_i[0];
                    noise_i = approx_gauss(lfsr[0][15:0]) * $signed({1'b0,noise_scale[0]}); noise_q = approx_gauss(lfsr[0][31:16]) * $signed({1'b0,noise_scale[0]});
                    i0_r <= sat8((mix_i >>> 15) + (noise_i >>> 5)); q0_r <= sat8((mix_q >>> 15) + (noise_q >>> 5));
                    mix_i = r_i1 * coeff_i[1] - r_q1 * coeff_q[1]; mix_q = r_i1 * coeff_q[1] + r_q1 * coeff_i[1];
                    noise_i = approx_gauss(lfsr[1][15:0]) * $signed({1'b0,noise_scale[1]}); noise_q = approx_gauss(lfsr[1][31:16]) * $signed({1'b0,noise_scale[1]});
                    i1_r <= sat8((mix_i >>> 15) + (noise_i >>> 5)); q1_r <= sat8((mix_q >>> 15) + (noise_q >>> 5));
                    mix_i = r_i2 * coeff_i[2] - r_q2 * coeff_q[2]; mix_q = r_i2 * coeff_q[2] + r_q2 * coeff_i[2];
                    noise_i = approx_gauss(lfsr[2][15:0]) * $signed({1'b0,noise_scale[2]}); noise_q = approx_gauss(lfsr[2][31:16]) * $signed({1'b0,noise_scale[2]});
                    i2_r <= sat8((mix_i >>> 15) + (noise_i >>> 5)); q2_r <= sat8((mix_q >>> 15) + (noise_q >>> 5));
                    mix_i = r_i3 * coeff_i[3] - r_q3 * coeff_q[3]; mix_q = r_i3 * coeff_q[3] + r_q3 * coeff_i[3];
                    noise_i = approx_gauss(lfsr[3][15:0]) * $signed({1'b0,noise_scale[3]}); noise_q = approx_gauss(lfsr[3][31:16]) * $signed({1'b0,noise_scale[3]});
                    i3_r <= sat8((mix_i >>> 15) + (noise_i >>> 5)); q3_r <= sat8((mix_q >>> 15) + (noise_q >>> 5));
                    for (ci = 0; ci < 4; ci = ci + 1) lfsr[ci] <= lfsr_next(lfsr[ci]);
                    sample_count <= sample_count + 32'd1;
                    if (!in_gap && replay_index + 32'd1 < pass_len)
                        replay_index <= replay_index + 32'd1;
                    else if (!in_gap && gap_len != 0) begin
                        in_gap <= 1'b1;            // capture done, start gap
                        gap_index <= 32'd0;
                    end else if (in_gap && gap_index + 32'd1 < gap_len)
                        gap_index <= gap_index + 32'd1;
                    else begin                     // end of pass
                        loop_count <= loop_count + 32'd1;
                        in_gap <= 1'b0;
                        gap_index <= 32'd0;
                        replay_index <= 0;
                        if (loop_en && !replay_abort_req) begin
                            inj_sync_r <= loop_mod_sync;   // with this sample's inj_valid
                            pass_restart_pulse <= 1'b1;
                            if (loop_reseed)       // overrides lfsr_next above
                                for (ci = 0; ci < 4; ci = ci + 1)
                                    lfsr[ci] <= lfsr_seed(noise_seed, ci[1:0]);
                        end else begin
                            replay_active <= 1'b0;
                            replay_done <= 1'b1;
                            replay_end_pulse <= 1'b1;
                        end
                    end
                end else if (!inj_fifo_empty) begin
                    i0_r <= $signed(inj_fifo_rdata[63:56]);
                    q0_r <= $signed(inj_fifo_rdata[55:48]);
                    i1_r <= $signed(inj_fifo_rdata[47:40]);
                    q1_r <= $signed(inj_fifo_rdata[39:32]);
                    i2_r <= $signed(inj_fifo_rdata[31:24]);
                    q2_r <= $signed(inj_fifo_rdata[23:16]);
                    i3_r <= $signed(inj_fifo_rdata[15:8]);
                    q3_r <= $signed(inj_fifo_rdata[7:0]);
                end else begin
                    {i0_r,q0_r,i1_r,q1_r,i2_r,q2_r,i3_r,q3_r} <= 64'h0;
                end
            end
        end
    end

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n)                          underrun_sticky <= 1'b0;
        else if (inj_pop && inj_fifo_empty)   underrun_sticky <= 1'b1;
        else if (do_read && rd_addr == ADDR_STATUS) underrun_sticky <= 1'b0;
    end

    // --- Bench status LEDs (Arty LD4..LD7) --------------------------------
    // led[0] LD4 heartbeat (~1 Hz at 32 MHz): bitstream + clock alive
    // led[1] LD5 test running: replay/loop active (or host streaming inj_en)
    // led[2] LD6 pass activity: ~33 ms flash at every replay / loop-pass start
    // led[3] LD7 fault: injector FIFO or DDR underrun, AXI error, or a
    //        rejected replay start; sticky until the next good replay start
    reg [24:0] led_hb;
    reg [19:0] led_pass;
    reg        led_fault;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            led_hb <= 25'd0; led_pass <= 20'd0; led_fault <= 1'b0;
        end else begin
            led_hb <= led_hb + 25'd1;
            if (replay_go || pass_restart_pulse) led_pass <= {20{1'b1}};
            else if (led_pass != 0)              led_pass <= led_pass - 20'd1;
            if (replay_go)                       led_fault <= 1'b0;
            else if ((inj_pop && inj_fifo_empty && ctrl_inj_en) ||
                     (ddr_s_pop && !ddr_s_valid && !ddr_q) || quad_underrun || ddr_resp_err ||
                     (replay_start_req && !replay_go))
                                                 led_fault <= 1'b1;
        end
    end
    assign led = {led_fault, (led_pass != 0), (replay_active | ctrl_inj_en), led_hb[24]};

    assign inj_en    = ctrl_inj_en | replay_active;
    assign inj_valid = inj_valid_r;
    assign inj_sync  = inj_sync_r;
    assign inj_i0 = i0_r; assign inj_q0 = q0_r;
    assign inj_i1 = i1_r; assign inj_q1 = q1_r;
    assign inj_i2 = i2_r; assign inj_q2 = q2_r;
    assign inj_i3 = i3_r; assign inj_q3 = q3_r;

    // =========================================================================
    // Register reads
    // =========================================================================
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            s_axi_rdata <= 32'd0;
        end else if (do_read) begin
            case (rd_addr)
                ADDR_CTRL:       s_axi_rdata <= {31'd0, ctrl_inj_en};
                ADDR_STATUS:     s_axi_rdata <= {29'd0, underrun_sticky,
                                                  inj_fifo_full, inj_fifo_empty};
                ADDR_INJ_PERIOD: s_axi_rdata <= inj_period_reg;
                ADDR_CAP_ADDR:   s_axi_rdata <= capture_addr;
                ADDR_CAP_LENGTH: s_axi_rdata <= capture_length;
                ADDR_REPLAY_STA: s_axi_rdata <= {28'd0, (capture_length != 0), replay_bad_start, replay_done, replay_active};
                ADDR_NOISE_SEED: s_axi_rdata <= noise_seed;
                ADDR_LOOP_CTRL:  s_axi_rdata <= {29'd0, loop_mod_sync, loop_reseed, loop_en};
                ADDR_GAP_LEN:    s_axi_rdata <= gap_len;
                ADDR_LOOP_COUNT: s_axi_rdata <= loop_count;
                ADDR_SAMPLE_CNT: s_axi_rdata <= sample_count;
                ADDR_DDR_BASE:   s_axi_rdata <= ddr_base_r;
                ADDR_DDR_LENGTH: s_axi_rdata <= ddr_length_r;
                ADDR_DDR_CTRL:   s_axi_rdata <= {28'd0, ddr_quad, ddr_stream_r, ddr_arm_r, ddr_src};
                ADDR_DDR_STATUS: s_axi_rdata <= {16'd0, ddr_level, 4'd0, ddr_arm_r,
                                                 ddr_resp_err, ddr_underrun, ddr_calib_s2};
                ADDR_DDR_RING:   s_axi_rdata <= ddr_ring_r;
                ADDR_DDR_LIMIT:  s_axi_rdata <= ddr_limit_r;
                ADDR_DDR_FETCH:  s_axi_rdata <= ddr_fetched;
                ADDR_OUT_CTRL:   s_axi_rdata <= {30'd0, out_at_en, out_arm};
                ADDR_OUT_AT:     s_axi_rdata <= out_at;
                ADDR_OUT_STATUS: s_axi_rdata <= {1'b0, out_count, 14'd0, out_done, out_busy};
                ADDR_OUT_DELAY:  s_axi_rdata <= out_delay;
                ADDR_OUT_LEN:    s_axi_rdata <= {17'd0, out_len};
                ADDR_OUT_ADDR:   s_axi_rdata <= {18'd0, out_addr};
                ADDR_OUT_DATA:   s_axi_rdata <= out_rd_data;
                ADDR_COEFF0: s_axi_rdata <= {coeff_i[0],coeff_q[0]};
                ADDR_COEFF0+4: s_axi_rdata <= {coeff_i[1],coeff_q[1]};
                ADDR_COEFF0+8: s_axi_rdata <= {coeff_i[2],coeff_q[2]};
                ADDR_COEFF0+12: s_axi_rdata <= {coeff_i[3],coeff_q[3]};
                ADDR_NOISE0: s_axi_rdata <= noise_scale[0];
                ADDR_NOISE0+4: s_axi_rdata <= noise_scale[1];
                ADDR_NOISE0+8: s_axi_rdata <= noise_scale[2];
                ADDR_NOISE0+12: s_axi_rdata <= noise_scale[3];
                default:         s_axi_rdata <= 32'd0;
            endcase
        end
    end

endmodule
`default_nettype wire
