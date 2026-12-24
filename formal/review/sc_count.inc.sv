    reg [31:0] f_ref;
    always @(posedge clk or negedge rst_n) if (!rst_n) f_ref <= 32'd0; else if (iq_valid_r) f_ref <= f_ref + 32'd1;
    always @(posedge clk) if (rst_n) begin
        s_count_exact: assert ((f_ref - sample_count) == {31'd0, iq_inc_pending});
        s_cov_pend: cover (iq_inc_pending);
    end
