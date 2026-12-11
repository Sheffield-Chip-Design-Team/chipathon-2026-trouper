`timescale 1ns / 1ps
`default_nettype none
// DDR-backed sample source for axi_inj_ctrl (DDR_REPLAY builds only).
//
// AXI4 read master (32-bit data, INCR bursts of up to 16 beats, one burst in
// flight) that streams complex int8 samples out of DDR3 into a small FWFT
// FIFO. All configuration comes from axi_inj_ctrl as plain wires; this module
// has no register file of its own, so builds without DDR simply leave the
// injector's ddr_* inputs unconnected (tied 0).
//
// Memory layout: sample k is the 16-bit little-endian halfword at
// cfg_base + 2k, {I[15:8], Q[7:0]} -- the same format as CAP_DATA. Each 32-bit
// beat therefore carries samples 2j (low half) and 2j+1 (high half).
//
// Ring: samples [0, cfg_ring) are read in order and wrap back to 0 forever,
// so a looped replay just keeps consuming. An odd cfg_ring is handled exactly
// (the last word's high half is dropped). cfg_base must be 4-byte aligned.
// Bursts never cross the ring end or a 4 KB boundary.
//
// Stream mode (cfg_stream=1): never fetch sample index >= cfg_limit, where
// cfg_limit is the monotonic count of samples the CPU has written into the
// ring. Fetch granularity is whole words, so the CPU should advance the limit
// in even steps. fetched (RO) is the monotonic count of samples fetched.
//
// arm: level. Rising edge (or 0) flushes the FIFO and restarts at sample 0;
// a burst already in flight is drained and discarded.
module ddr_sample_reader #(
    parameter FIFO_AW = 6               // 64 words = 128 samples
)(
    (* X_INTERFACE_PARAMETER = "ASSOCIATED_BUSIF m_axi, ASSOCIATED_RESET aresetn" *)
    input  wire        aclk,
    input  wire        aresetn,

    // --- AXI4 read master ---
    output reg  [31:0] m_axi_araddr,
    output reg  [7:0]  m_axi_arlen,
    output wire [2:0]  m_axi_arsize,
    output wire [1:0]  m_axi_arburst,
    output wire [3:0]  m_axi_arcache,
    output wire [2:0]  m_axi_arprot,
    output reg         m_axi_arvalid,
    input  wire        m_axi_arready,
    input  wire [31:0] m_axi_rdata,
    input  wire [1:0]  m_axi_rresp,
    input  wire        m_axi_rlast,
    input  wire        m_axi_rvalid,
    output wire        m_axi_rready,
    // Write channels unused but present so the BD infers a full AXI4 master.
    output wire [31:0] m_axi_awaddr,
    output wire [7:0]  m_axi_awlen,
    output wire [2:0]  m_axi_awsize,
    output wire [1:0]  m_axi_awburst,
    output wire [3:0]  m_axi_awcache,
    output wire [2:0]  m_axi_awprot,
    output wire        m_axi_awvalid,
    input  wire        m_axi_awready,
    output wire [31:0] m_axi_wdata,
    output wire [3:0]  m_axi_wstrb,
    output wire        m_axi_wlast,
    output wire        m_axi_wvalid,
    input  wire        m_axi_wready,
    input  wire [1:0]  m_axi_bresp,
    input  wire        m_axi_bvalid,
    output wire        m_axi_bready,

    // --- configuration / control from axi_inj_ctrl ---
    input  wire        arm,
    input  wire [31:0] cfg_base,
    input  wire [31:0] cfg_ring,        // samples, >= 1
    input  wire        cfg_stream,
    input  wire [31:0] cfg_limit,

    // --- sample stream to axi_inj_ctrl (FWFT) ---
    output wire [15:0] s_data,
    output wire        s_valid,
    input  wire        s_pop,           // ignored while !s_valid

    // --- status ---
    output wire [7:0]  level,           // words in FIFO
    output reg  [31:0] fetched,         // samples fetched since arm
    output reg         resp_err         // sticky SLVERR/DECERR since arm
);
    assign m_axi_arsize  = 3'd2;
    assign m_axi_arburst = 2'b01;
    assign m_axi_arcache = 4'b0011;
    assign m_axi_arprot  = 3'b000;
    assign m_axi_awaddr = 32'd0; assign m_axi_awlen = 8'd0; assign m_axi_awsize = 3'd2;
    assign m_axi_awburst = 2'b01; assign m_axi_awcache = 4'b0011; assign m_axi_awprot = 3'd0;
    assign m_axi_awvalid = 1'b0; assign m_axi_wdata = 32'd0; assign m_axi_wstrb = 4'd0;
    assign m_axi_wlast = 1'b0; assign m_axi_wvalid = 1'b0; assign m_axi_bready = 1'b1;

    localparam DEPTH = 1 << FIFO_AW;

    // ---------------------------------------------------------------- FIFO
    // Entry = {cnt2, word}: cnt2=1 when both halves are valid.
    reg [32:0] mem [0:DEPTH-1];
    reg [FIFO_AW:0] wptr, rptr;
    wire [FIFO_AW:0] used = wptr - rptr;
    assign level = used;
    wire fifo_empty = (used == 0);

    reg arm_d;
    wire restart = (arm && !arm_d) || !arm;

    reg busy, discard;
    reg [4:0] beats_left;               // beats still expected in this burst
    reg [31:0] word_idx;                // next word to request, within ring
    reg [31:0] burst_word0;             // ring word index of its first beat
    reg [4:0]  beat_n;

    wire [31:0] ring_words = (cfg_ring + 32'd1) >> 1;
    wire        ring_odd   = cfg_ring[0];

    // Candidate burst length
    wire [31:0] to_end  = ring_words - word_idx;
    wire [31:0] addr_nx = cfg_base + (word_idx << 2);
    wire [10:0] to_4k   = 11'd1024 - {1'b0, addr_nx[11:2]};
    // Words the stream limit still allows (word granularity).
    wire [31:0] lim_words = (cfg_limit > fetched) ? ((cfg_limit - fetched) >> 1) : 32'd0;
    reg  [4:0]  blen;
    always @(*) begin
        blen = 5'd16;
        if (to_end < blen) blen = to_end[4:0];
        if ({21'd0, to_4k} < blen) blen = to_4k[4:0];
        if (cfg_stream && lim_words < blen) blen = lim_words[4:0];
    end
    wire room = (DEPTH - used) >= 16;
    wire can_issue = arm && !restart && !busy && room && blen != 0 && cfg_ring != 0;

    assign m_axi_rready = 1'b1;          // FIFO room reserved before issue

    // FWFT read side
    reg half;
    wire [32:0] head = mem[rptr[FIFO_AW-1:0]];
    assign s_valid = !fifo_empty;
    assign s_data  = half ? head[31:16] : head[15:0];
    wire do_pop = s_pop && s_valid;

    integer k;
    always @(posedge aclk or negedge aresetn) begin
        if (!aresetn) begin
            arm_d <= 1'b0;
            wptr <= 0; rptr <= 0; half <= 1'b0;
            busy <= 1'b0; discard <= 1'b0; beats_left <= 0;
            word_idx <= 0; burst_word0 <= 0; beat_n <= 0;
            m_axi_arvalid <= 1'b0; m_axi_araddr <= 32'd0; m_axi_arlen <= 8'd0;
            fetched <= 32'd0; resp_err <= 1'b0;
        end else begin
            arm_d <= arm;

            // AR handshake
            if (m_axi_arvalid && m_axi_arready)
                m_axi_arvalid <= 1'b0;

            // R beats
            if (busy && m_axi_rvalid) begin
                if (!discard) begin
                    mem[wptr[FIFO_AW-1:0]] <= {
                        !(ring_odd && (burst_word0 + beat_n == ring_words - 1)),
                        m_axi_rdata};
                    wptr <= wptr + 1'b1;
                    fetched <= fetched +
                        ((ring_odd && (burst_word0 + beat_n == ring_words - 1)) ? 32'd1 : 32'd2);
                    if (m_axi_rresp[1]) resp_err <= 1'b1;
                end
                beat_n <= beat_n + 1'b1;
                if (m_axi_rlast || beats_left == 5'd1) begin
                    busy <= 1'b0;
                    discard <= 1'b0;
                end
                beats_left <= beats_left - 1'b1;
            end

            // Pop
            if (do_pop) begin
                if (!half && head[32]) half <= 1'b1;
                else begin half <= 1'b0; rptr <= rptr + 1'b1; end
            end

            if (restart) begin
                // Flush. An in-flight burst (AR possibly still pending) is
                // drained by the R logic above and its data dropped.
                wptr <= 0; rptr <= 0; half <= 1'b0;
                word_idx <= 0;
                fetched <= 32'd0;
                if (arm) resp_err <= 1'b0;    // rising edge clears it
                if (busy && !(m_axi_rvalid && (m_axi_rlast || beats_left == 5'd1)))
                    discard <= 1'b1;
            end else if (can_issue) begin
                m_axi_araddr  <= addr_nx;
                m_axi_arlen   <= {3'd0, blen} - 8'd1;
                m_axi_arvalid <= 1'b1;
                busy          <= 1'b1;
                discard       <= 1'b0;
                beats_left    <= blen;
                burst_word0   <= word_idx;
                beat_n        <= 5'd0;
                word_idx      <= (word_idx + blen == ring_words) ? 32'd0 : word_idx + blen;
            end
        end
    end

endmodule
`default_nettype wire
