`default_nettype none
module dec_fv (input wire clk, rst_n, input wire [3:0] di, dq);
    wire [31:0] oi, oq; wire [3:0] v;
    sd_decimator_poly dut (.clk_32m(clk), .rst_n(rst_n), .iq_in_i(di), .iq_in_q(dq), .iq_out_i(oi), .iq_out_q(oq), .iq_valid(v));
    initial assume (!rst_n);
    reg past; initial past = 0; always @(posedge clk) past <= 1;
    always @(posedge clk) if (past) assume (rst_n);
    reg [6:0] gap; reg seen;
    always @(posedge clk) if (!rst_n) begin gap <= 0; seen <= 0; end else begin
        if (|v) begin gap <= 0; seen <= 1; end else if (gap != 7'd127) gap <= gap + 1; end
    always @(posedge clk) if (rst_n && past) begin
        d_all_same: assert (v == 4'h0 || v == 4'hF);
        if (seen)  d_period: assert ((|v) == (gap == 7'd63));
        if (!seen) d_first:  assert (gap <= 7'd126);
        c_v: cover (seen && (|v));
    end
endmodule
