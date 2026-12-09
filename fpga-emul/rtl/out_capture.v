`timescale 1ns / 1ps
`default_nettype none
// Bench capture of trouper_top's output: the 1-bit ΣΔ re-modulator I/Q
// (REMOD_A_*_OUT, what the gateway's SX1302 would receive) decimated by a
// CIC-3 R=64 measurement filter to 500 kS/s and stored as 16-bit I/Q in BRAM,
// so the host can demodulate the chip's output and compare it with the input.
//
// The CIC is only a measurement filter (the host low-passes further); it is
// not part of the design under test. Bits map 1 -> +1, 0 -> -1; full scale
// (constant 1) is 64^3 = 2^18, stored as bits [18:3] saturated to 16 bits.
//
// trig: 1-cycle pulse (axi_inj_ctrl replay start). If armed, the decimation
// phase restarts, `delay` output samples are skipped, then `len` are written
// from address 0. done is sticky until the next arm.
//
// Clocking: bit_i/bit_q must be synchronous to clk. That holds in BENCH_CLK
// builds (dsp_clk == ctrl_clk); with the SX1257 CLK_OUT clock it does not.
module out_capture #(
    parameter AW = 14
)(
    input  wire          clk,
    input  wire          rst_n,
    input  wire          bit_i,
    input  wire          bit_q,
    input  wire          trig,
    input  wire          arm,           // level; rising edge re-arms
    input  wire [31:0]   delay,
    input  wire [AW:0]   len,
    output reg           busy,
    output reg           done,
    output reg  [AW:0]   count,         // samples written
    input  wire [AW-1:0] rd_addr,
    output wire [31:0]   rd_data
);
    // --- CIC-3 R=64 per rail -------------------------------------------
    localparam W = 21;
    reg signed [W-1:0] ii1, ii2, ii3, qi1, qi2, qi3;
    reg signed [W-1:0] ic1, ic2, ic3, qc1, qc2, qc3;       // comb delays
    reg [5:0] ph;
    reg       ovalid;
    reg signed [W-1:0] oi, oq;
    wire signed [W-1:0] xi = bit_i ? 21'sd1 : -21'sd1;
    wire signed [W-1:0] xq = bit_q ? 21'sd1 : -21'sd1;
    reg armed, arm_d;
    wire restart = trig && armed;

    wire signed [W-1:0] di1 = ii3 - ic1, di2 = di1 - ic2, di3 = di2 - ic3;
    wire signed [W-1:0] dq1 = qi3 - qc1, dq2 = dq1 - qc2, dq3 = dq2 - qc3;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            {ii1, ii2, ii3, qi1, qi2, qi3} <= 0;
            {ic1, ic2, ic3, qc1, qc2, qc3} <= 0;
            ph <= 0; ovalid <= 1'b0; oi <= 0; oq <= 0;
        end else begin
            ii1 <= ii1 + xi; ii2 <= ii2 + ii1; ii3 <= ii3 + ii2;
            qi1 <= qi1 + xq; qi2 <= qi2 + qi1; qi3 <= qi3 + qi2;
            ovalid <= 1'b0;
            if (restart) ph <= 6'd0;
            else         ph <= ph + 6'd1;
            if (ph == 6'd63 && !restart) begin
                ic1 <= ii3; ic2 <= di1; ic3 <= di2;
                qc1 <= qi3; qc2 <= dq1; qc3 <= dq2;
                oi <= di3; oq <= dq3; ovalid <= 1'b1;
            end
        end
    end

    function [15:0] top16(input signed [W-1:0] v);
        top16 = (v >  21'sd262143) ? 16'sh7fff :
                (v < -21'sd262144) ? 16'sh8000 : v[18:3];
    endfunction

    // --- capture control ----------------------------------------------
    reg [31:0] skip;
    reg        we;
    reg [AW-1:0] waddr;
    reg [31:0] wdata;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            armed <= 1'b0; arm_d <= 1'b0; busy <= 1'b0; done <= 1'b0;
            count <= 0; skip <= 0; we <= 1'b0; waddr <= 0; wdata <= 0;
        end else begin
            arm_d <= arm;
            we <= 1'b0;
            if (arm && !arm_d) begin armed <= 1'b1; done <= 1'b0; busy <= 1'b0; count <= 0; end
            if (!arm) armed <= 1'b0;
            if (restart) begin
                armed <= 1'b0; busy <= (len != 0); count <= 0; skip <= delay;
            end else if (busy && ovalid) begin
                if (skip != 0) skip <= skip - 32'd1;
                else begin
                    we <= 1'b1; waddr <= count[AW-1:0];
                    wdata <= {top16(oi), top16(oq)};
                    count <= count + 1'b1;
                    if (count + 1'b1 == len) begin busy <= 1'b0; done <= 1'b1; end
                end
            end
        end
    end

    localparam DEPTH = 1 << AW;
`ifdef SYNTHESIS
    xpm_memory_sdpram #(
        .ADDR_WIDTH_A(AW), .ADDR_WIDTH_B(AW),
        .AUTO_SLEEP_TIME(0), .BYTE_WRITE_WIDTH_A(32),
        .CLOCKING_MODE("common_clock"), .ECC_MODE("no_ecc"),
        .MEMORY_INIT_FILE("none"), .MEMORY_INIT_PARAM("0"),
        .MEMORY_OPTIMIZATION("true"), .MEMORY_PRIMITIVE("block"),
        .MEMORY_SIZE(DEPTH * 32), .MESSAGE_CONTROL(0),
        .READ_DATA_WIDTH_B(32), .READ_LATENCY_B(1),
        .READ_RESET_VALUE_B("0"), .RST_MODE_A("SYNC"), .RST_MODE_B("SYNC"),
        .USE_EMBEDDED_CONSTRAINT(0), .USE_MEM_INIT(0),
        .WAKEUP_TIME("disable_sleep"), .WRITE_DATA_WIDTH_A(32),
        .WRITE_MODE_B("read_first")
    ) u_out_bram (
        .clka(clk), .ena(we), .wea(1'b1), .addra(waddr), .dina(wdata),
        .injectdbiterra(1'b0), .injectsbiterra(1'b0),
        .clkb(clk), .enb(1'b1), .addrb(rd_addr), .doutb(rd_data),
        .regceb(1'b1), .rstb(1'b0), .sleep(1'b0), .dbiterrb(), .sbiterrb()
    );
`else
    reg [31:0] mem [0:DEPTH-1];
    reg [31:0] rd_q;
    always @(posedge clk) begin
        if (we) mem[waddr] <= wdata;
        rd_q <= mem[rd_addr];
    end
    assign rd_data = rd_q;
`endif
endmodule
`default_nettype wire
