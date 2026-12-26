// Recorder of the netlist_modes scenarios (make -C netlist_modes REC=1 PLUSARGS=+REC=<prefix>), for the runs with
// routed delays. Everything is sampled 125 ps before a clock edge, in the zero-delay netlist:
//   <prefix>.vec   3 words a clock: inputs before the rising edge; inputs before the falling edge; output pins before
//                  the rising edge and a count of PSRAM_SCK edges
//   <prefix>.st    every 2048 clocks: all flip-flops, before the rising edge
//   <prefix>.tog   for the same 2048 clocks: which flip-flops changed. The first 128 clocks are the lead-in and do
//                  not count: a window starts from settled logic, and by then every multi-clock path is in motion
`timescale 1ns/1ps
`include "flop_n.vh"
module rec (input wire clk, on);
    localparam W = (`NFLOP + 31) / 32;
    wire [`NFLOP-1:0] q = {
`include "flop_q.vh"
    };
    wire [16:0] in  = {tb.RESETB, tb.HOST_CS, tb.SPI_SCK, tb.SPI_MOSI, tb.ARRAY_ACQ_N_IN, tb.psram_sio_in,
                       tb.IQ_DATA_I, tb.IQ_DATA_Q};
    wire [18:0] out = {tb.REMOD_A_I, tb.REMOD_A_Q, tb.SPI_MISO, tb.IRQ_OUT, tb.ARRAY_ACQ_N_OUT, tb.ARRAY_ACQ_N_OE,
                       tb.DBG0_OUT, tb.DBG0_OE, tb.psram_ce_n, tb.psram_sck, 1'b0, tb.psram_sio_out, tb.psram_sio_oe};
    reg  [12:0] sck = 0;
    always @(posedge tb.psram_sck) sck = sck + 1;
    reg  [1023:0] prefix;
    integer fv = 0, fs, ft, k;
    reg  [31:0] n = 0;
    reg  [W*32-1:0] now, last, tog;
    reg  live = 0;
    // from inside the first reset, so that a run can start there
    always @(negedge clk) if (on || live || tb.RESETB === 1'b0) begin
        #15.5;
        if (fv == 0) begin
            if (!$value$plusargs("REC=%s", prefix)) begin $display("no +REC"); $finish; end
            fv = $fopen({prefix, ".vec"}, "wb"); fs = $fopen({prefix, ".st"}, "wb"); ft = $fopen({prefix, ".tog"}, "wb");
        end
        now = q;
        if (!live) begin last = now; tog = 0; end
        if (n[10:0] > 128 || n[10:0] == 0) tog = tog | (now ^ last);
        last = now;
        if (n[10:0] == 0) begin
            if (n != 0) for (k = 0; k < W; k = k + 1) $fwrite(ft, "%u", tog[32*k +: 32]);
            for (k = 0; k < W; k = k + 1) $fwrite(fs, "%u", now[32*k +: 32]);
            tog = 0;
        end
        $fwrite(fv, "%u", {15'd0, in});
        live = 1;
        n = n + 1;
    end
    // out belongs to the same rising edge as the first word of the line, but is written with the second
    reg [31:0] o;
    always @(posedge clk) if (live) begin
        #15.5;
        $fwrite(fv, "%u%u", {15'd0, in}, o);
    end
    always @(negedge clk) begin #15.5; o = {sck, out}; end
endmodule
