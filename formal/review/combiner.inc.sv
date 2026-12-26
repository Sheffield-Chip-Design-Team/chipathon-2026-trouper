    // y = sat8(sum(W*x) >>> (8 - post_gain_shift)), or the selected antenna in bypass, 31 clocks after x_valid.
    // F is any function of two bytes (a memory that is never written); run.sh puts it in place of the 8x8 product in the
    // RTL copy too. Equal for every F, so equal for multiplication.
    // Assumed: the weights hold still during a burst (reg_bank refuses W writes while they are in use).
    reg signed [15:0] F [0:65535];
    initial assume (!rst_n);
    wire signed [7:0] fre [0:3], fim [0:3];
    assign fre[0] = W_re0; assign fre[1] = W_re1; assign fre[2] = W_re2; assign fre[3] = W_re3;
    assign fim[0] = W_im0; assign fim[1] = W_im1; assign fim[2] = W_im2; assign fim[3] = W_im3;
    wire [63:0] f_w = {W_re0, W_im0, W_re1, W_im1, W_re2, W_im2, W_re3, W_im3};
    reg [63:0] f_wp, f_x; reg [2:0] f_pgs;
    reg f_mrc; reg [1:0] f_byp; reg [5:0] f_age; reg f_done;
    always @(posedge clk_16m) begin
        f_wp <= f_w; f_pgs <= post_gain_shift;
        if (state != 0) f_age <= f_age + 1;
        if (state == 0 && x_valid) begin
            f_x <= {x_i0, x_q0, x_i1, x_q1, x_i2, x_q2, x_i3, x_q3}; f_mrc <= W_valid && !mode; f_byp <= bypass_ant; f_age <= 0;
        end
        f_done <= rst_n && state != 0 && f_age == 29;
    end
    always @(*) if (state != 0 || f_done) assume (f_w == f_wp);
    wire signed [7:0] fi [0:3], fq [0:3];
    wire signed [31:0] ri [0:3], rq [0:3], pi [0:3], pq [0:3], si [0:4], sq [0:4];
    assign si[0] = 0; assign sq[0] = 0;
    genvar fk;
    generate for (fk = 0; fk < 4; fk = fk + 1) begin : f_g
        assign fi[fk] = f_x[63-16*fk -: 8]; assign fq[fk] = f_x[55-16*fk -: 8];
        assign ri[fk] = F[{fre[fk], fi[fk]}]; assign rq[fk] = F[{fre[fk], fq[fk]}];      // Re(W) * x
        assign pi[fk] = ri[fk] - F[{fim[fk], fq[fk]}]; assign pq[fk] = rq[fk] + F[{fim[fk], fi[fk]}];
        assign si[fk+1] = si[fk] + pi[fk]; assign sq[fk+1] = sq[fk] + pq[fk];
        always @(posedge clk_16m) if (rst_n && state != 0) begin
            c_sample: assert (xr_i[fk] == fi[fk] && xr_q[fk] == fq[fk]);
            if (state == 2*fk + 1) c_op_re: assert (w_r == fre[fk] && xi_r == fi[fk] && xq_r == fq[fk]);
            if (state == 2*fk + 2) c_op_im: assert (w_r == fim[fk] && xi_r == fq[fk] && xq_r == fi[fk] && a_r == ri[fk] && c_r == rq[fk]);
            if (state == 2*fk + 3) c_prod: assert (prod_i_r == pi[fk] && prod_q_r == pq[fk]);
            if (state == 2*fk + 2 || state == 2*fk + 3) c_acc: assert (acc_i == si[fk] && acc_q == sq[fk]);
        end
    end endgenerate
    function signed [7:0] fsat; input signed [31:0] v; fsat = v > 127 ? 8'sd127 : v < -128 ? -8'sd128 : v[7:0]; endfunction
    wire signed [31:0] f_yi = si[4] >>> (8 - f_pgs), f_yq = sq[4] >>> (8 - f_pgs);
    always @(posedge clk_16m) if (rst_n) begin
        c_state: assert (state <= 10 && mac_wait <= 2 && (state != 0 || mac_wait == 0));
        if (state == 1) c_clear: assert (acc_i == 0 && acc_q == 0);
        if (state != 0) begin
            c_age: assert (f_age == 3 * (state - 1) + mac_wait);
            c_mode: assert (use_mrc_r == f_mrc && bypass_i_r == fi[f_byp] && bypass_q_r == fq[f_byp]);
        end
        if (state == 10) c_total: assert (acc_i_final_r == si[4] && acc_q_final_r == sq[4]);
        c_latency: assert (y_valid == f_done);
        if (f_done) c_y: assert (y_i == (f_mrc ? fsat(f_yi) : fi[f_byp]) && y_q == (f_mrc ? fsat(f_yq) : fq[f_byp]));
        c_cov: cover (f_done && f_mrc && y_i == 127);
    end
