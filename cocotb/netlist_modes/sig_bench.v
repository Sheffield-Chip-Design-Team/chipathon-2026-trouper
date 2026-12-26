// Bench of test_netlist_modes.py: tb_trouper_cocotb plus the antenna stimulus and a pin recorder, in Verilog because
// per-clock Python is too slow for SF11 and SF12.
`timescale 1ns/1ps
module sig_bench (input wire IQ_CLK, RESETB, HOST_CS, SPI_SCK, SPI_MOSI, output wire SPI_MISO, IRQ_OUT);
    reg [3:0] iq_i = 0, iq_q = 0;
    tb_trouper_cocotb tb (.IQ_CLK(IQ_CLK), .RESETB(RESETB), .IQ_DATA_I(iq_i), .IQ_DATA_Q(iq_q), .HOST_CS(HOST_CS),
                          .SPI_SCK(SPI_SCK), .SPI_MOSI(SPI_MOSI), .SPI_MISO(SPI_MISO), .IRQ_OUT(IRQ_OUT));
    wire clk = IQ_CLK;
    wire [31:0] pins = {13'd0, tb.REMOD_A_I, tb.REMOD_A_Q, SPI_MISO, IRQ_OUT, tb.ARRAY_ACQ_N_OUT, tb.ARRAY_ACQ_N_OE,
                        tb.DBG0_OUT, tb.DBG0_OE, tb.psram_ce_n, tb.psram_sck, 1'b0, tb.psram_sio_out, tb.psram_sio_oe};
    // per antenna: amplitude (codes, 0..127), phase (degrees); tone of period 8 samples, or DC when dc=1
    reg signed [31:0] amp0 = 0, amp1 = 0, amp2 = 0, amp3 = 0, ph0 = 0, ph1 = 0, ph2 = 0, ph3 = 0;
    reg        dc = 0;
    reg [31:0] n = 0;
    integer    li [0:3], lq [0:3], ai [0:3], aq [0:3], k;
    reg [3:0]  bi, bq;
    integer    a, p;
    initial for (k = 0; k < 4; k = k + 1) begin li[k] = 0; lq[k] = 0; ai[k] = 0; aq[k] = 0; end
    always @(posedge clk) if (!RESETB) begin                  // every test starts from the same stimulus
        for (k = 0; k < 4; k = k + 1) begin ai[k] = 0; aq[k] = 0; end
        n <= 0; iq_i <= 0; iq_q <= 0;
    end else begin
        if (n[5:0] == 0) for (k = 0; k < 4; k = k + 1) begin
            a = k == 0 ? amp0 : k == 1 ? amp1 : k == 2 ? amp2 : amp3;
            p = (k == 0 ? ph0 : k == 1 ? ph1 : k == 2 ? ph2 : ph3) + (dc ? 0 : 45 * n[8:6]);
            li[k] = $rtoi($floor($itor(a) * $cos($itor(p) * 0.017453292519943295) + 0.5));
            lq[k] = $rtoi($floor($itor(a) * $sin($itor(p) * 0.017453292519943295) + 0.5));
        end
        for (k = 0; k < 4; k = k + 1) begin
            bi[k] = ai[k] >= 0; ai[k] = ai[k] + li[k] + (ai[k] >= 0 ? -127 : 127);
            bq[k] = aq[k] >= 0; aq[k] = aq[k] + lq[k] + (aq[k] >= 0 ? -127 : 127);
        end
        iq_i <= bi;
        iq_q <= bq;
        n <= n + 1;
    end
    // one hash per 4096 clocks of every recorded pin, sampled on the falling edge
    reg        on = 0;
    reg [31:0] h = 0, clocks = 0;
    reg [31:0] chunk [0:16383];
    function [31:0] mix(input [31:0] x, input [31:0] y);
        begin mix = (x ^ y) * 32'd16777619; mix = {mix[18:0], mix[31:19]} + 32'h9E3779B9; end
    endfunction
    always @(negedge clk) if (on) begin
        h = mix(h, pins);
        if (clocks[11:0] == 12'hFFF) begin chunk[clocks[25:12]] = h; h = 0; end
        clocks <= clocks + 1;
    end
`ifdef REC
    rec u_rec (.clk(clk), .on(on));
`endif
endmodule
