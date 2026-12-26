// dc_removal: each output belongs to its own input. After reset every estimate is 0, so the first output equals the input.
module dc_wire_fv (input wire clk, rst_n, input wire [63:0] x, input wire v);
    wire [63:0] y; wire yv; reg [63:0] xp; reg vp, first; reg [1:0] t; initial t = 0;
    dc_removal dut (.clk_32m(clk), .rst_n(rst_n), .sample_valid(v), .sample_out_valid(yv),
        .sample_i0(x[7:0]), .sample_i1(x[15:8]), .sample_i2(x[23:16]), .sample_i3(x[31:24]),
        .sample_q0(x[39:32]), .sample_q1(x[47:40]), .sample_q2(x[55:48]), .sample_q3(x[63:56]),
        .sample_out_i0(y[7:0]), .sample_out_i1(y[15:8]), .sample_out_i2(y[23:16]), .sample_out_i3(y[31:24]),
        .sample_out_q0(y[39:32]), .sample_out_q1(y[47:40]), .sample_out_q2(y[55:48]), .sample_out_q3(y[63:56]));
    always @(*) assume (rst_n == (t != 0));
    always @(posedge clk) begin
        if (t != 3) t <= t + 1;
        vp <= rst_n && v; xp <= x; first <= !rst_n || (first && !v);
        if (t > 1) w_valid: assert (yv == vp);
        if (t > 1 && vp && t == 2) w_own: assert (y == xp);
    end
endmodule
