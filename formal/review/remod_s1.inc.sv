    initial assume (!rst_n);
    // With the loop input bounded to |x| <= 404 (the largest value the interpolator can
    // emit for int8 inputs in [-64, 64]) integrator 1 never needs its +4095 clamp.
    always @(*) begin
        assume (in_i >= -10'sd404 && in_i <= 10'sd404);
        assume (in_q >= -10'sd404 && in_q <= 10'sd404);
    end
    always @(posedge clk_32m) if (rst_n) begin
        r_s1_i_no_clamp: assert (s1_i_next <= 14'sd4095);
        r_s1_q_no_clamp: assert (s1_q_next <= 14'sd4095);
    end
