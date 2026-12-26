    // y = sat8(x - floor(a/32)), a += x - floor(a/32); a never overflows; a constant input settles to y = 0.
    initial assume (!rst_n);
    reg f_past; initial f_past = 0;
    reg signed [31:0] f_a, f_d; reg f_v; reg signed [7:0] f_c; reg signed [31:0] f_dist;
    wire signed [31:0] f_acc = dc_est_acc, f_diff = $signed(sample_in) - (f_acc >>> 5);
    // distance of a from the resting interval [32x, 32x+31]
    function [31:0] f_far; input signed [31:0] a; input signed [31:0] x; f_far = a < 32*x ? 32*x - a : a > 32*x + 31 ? a - 32*x - 31 : 0; endfunction
    always @(posedge clk_32m) begin
        f_past <= rst_n; f_v <= rst_n && sample_valid; f_a <= f_acc; f_d <= f_diff; f_c <= sample_in; f_dist <= f_far(f_acc, sample_in);
        if (rst_n && f_past) begin
            if (f_v) begin
                d_acc: assert (f_acc == f_a + f_d);
                d_out: assert (sample_out == (f_d > 127 ? 127 : f_d < -128 ? -128 : f_d));
                d_settles: assert (f_far(f_acc, f_c) < f_dist || f_dist == 0 && f_far(f_acc, f_c) == 0);
                d_rest: assert ((f_dist == 0) == (sample_out == 0));
            end else d_hold: assert (f_acc == f_a);
            d_cov: cover (f_v && f_d == 100 && f_a < 0);
        end
    end
