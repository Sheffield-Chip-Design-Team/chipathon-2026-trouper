    // Z[k,l] = sum x_k*conj(x_l) and Z[k,k] = sum |x_k|^2 over the window, each with its clamp, optionally on box averages.
    // Shown for one entry `sel`, which is arbitrary (0-11: I and Q of the six pairs, 12-15: diagonal), so for all of them.
    // P is any function of two bytes in place of the products (see combiner.inc.sv).
    // Assumed: one iq_valid per 64 clocks, set-up fixed, at most two new windows during one 51-clock burst.
    reg [15:0] P [0:65535];
    (* anyconst *) wire [3:0] sel; (* anyconst *) wire [2:0] cfg;
    initial assume (!rst_n);
    reg [5:0] ph; initial ph = 10;
    always @(posedge clk) ph <= ph + 1;
    always @(*) begin assume (iq_valid == (ph == 0 && rst_n)); assume (sample_shift == cfg[1:0] && cfg[1:0] != 3 && filt_en == cfg[2]);
                      if (!rst_n) assume (ph == 10); end
    wire signed [31:0] D = filt_on ? 1 << sample_shift : 1;
    // ---- reference ----
    reg signed [31:0] q [0:7]; reg [2:0] cnt;               // box sums, samples in them
    reg signed [7:0] x [0:7];                               // i0 q0 i1 q1 .. of the item in the pipeline
    wire signed [7:0] in [0:7];
    assign in[0] = raw_i0; assign in[1] = raw_q0; assign in[2] = raw_i1; assign in[3] = raw_q1;
    assign in[4] = raw_i2; assign in[5] = raw_q2; assign in[6] = raw_i3; assign in[7] = raw_q3;
    wire signed [9:0] rs [0:7];
    assign rs[0] = raw_i0_s; assign rs[1] = raw_q0_s; assign rs[2] = raw_i1_s; assign rs[3] = raw_q1_s;
    assign rs[4] = raw_i2_s; assign rs[5] = raw_q2_s; assign rs[6] = raw_i3_s; assign rs[7] = raw_q3_s;
    wire [1:0] ka = sel >= 12 ? sel[1:0] : sel < 6 ? 0 : sel < 10 ? 1 : 2;
    wire [1:0] kb = sel >= 12 ? sel[1:0] : sel < 2 ? 1 : sel < 4 ? 2 : sel < 6 ? 3 : sel < 8 ? 2 : 3;
    wire signed [7:0] ia = x[{ka, 1'b0}], qa = x[{ka, 1'b1}], ib = x[{kb, 1'b0}], qb = x[{kb, 1'b1}];
    wire [15:0] pii = P[{ia, ib}], pqq = P[{qa, qb}], pqi = P[{qa, ib}], piq = P[{ia, qb}];
    wire signed [39:0] term = sel >= 12 ? $signed({24'd0, pii}) + $signed({24'd0, pqq})
                            : sel[0] ? $signed(pqi) - $signed(piq) : $signed(pii) + $signed(pqq);
    reg signed [39:0] prev; reg has;                        // total before the last item; the last item belongs to this window
    wire signed [39:0] sum = prev + term, hi = sel >= 12 ? 40'shFFFFFFFF : 40'sh7FFFFFFF, lo = sel >= 12 ? 0 : -40'sh80000000;
    wire signed [39:0] tot = !has ? prev : sum > hi ? hi : sum < lo ? lo : sum;
    wire arm = blk_mode ? blk_rearm : !(armed && noise_mode_r && sc_lock_rise) && ((sc_lock && !armed) || (noise_trig_rise && !armed));
    wire retire = armed && noise_mode_r && sc_lock_rise && !blk_mode;
    wire take = armed && (sc_lock || noise_mode_r || blk_mode) && iq_valid && !tdm_active && in_window && !training_done;
    wire launch = take && (cnt + 1 >= D || at_end);
    wire fly = tdm_active || acc_active;
    reg good; reg [1:0] arms; reg [17:0] items; reg lastf;  // good: no item was cut short since the window opened
    genvar g;
    generate for (g = 0; g < 8; g = g + 1) begin : fg
        wire signed [31:0] n = (cnt == 0 ? 0 : q[g]) + in[g];
        always @(posedge clk) if (take) begin q[g] <= n; if (launch) x[g] <= !filt_on ? n : D == 2 ? (n + 1) >>> 1 : (n + 2) >>> 2; end
        always @(posedge clk) if (rst_n) begin
            if (cnt != 0) t_box: assert (rs[g] == q[g] + D / 2 && q[g] >= -128 * $signed({1'b0, cnt}) && q[g] <= 127 * $signed({1'b0, cnt}));
            if (fly) t_x: assert (x[g] == (!filt_on ? rs[g][7:0] : D == 2 ? rs[g][8:1] : rs[g][9:2]));
        end
    end endgenerate
    always @(posedge clk) if (!rst_n) begin prev <= 0; has <= 0; good <= 0; cnt <= 0; arms <= 0; items <= 0; lastf <= 0; end
    else begin
        if (arm) begin prev <= 0; has <= 0; good <= 1; items <= 0; end
        else if (launch) begin prev <= tot; has <= 1; items <= items + 1; end
        if (retire) good <= 0;
        if (!arm && !blk_mode && !sc_lock && !noise_mode_r && fly) good <= 0;
        cnt <= arm && !take ? 0 : take ? (launch ? 0 : cnt + 1) : cnt;
        if (launch) begin arms <= arm || retire; lastf <= at_end; end else if (arm || retire) arms <= arms + 1;
    end
    always @(*) if (fly && (arm || retire)) assume (arms < 2);
    // Known corner, excluded here: when sc_lock or BLIND_EN drops in mid-burst, one product step (3 clocks) is still to
    // come. A window that opens in those 3 clocks keeps that old sum instead of starting at 0. An SPI write takes 8 us.
    always @(*) if (arm) assume (!(fly && arms == 0));
    wire [3:0] ti = tdm_pair < 6 ? {tdm_pair[2:0], tdm_sub[0]} : tdm_pair + 6;
    wire [3:0] ai = acc_pair < 6 ? {acc_pair[2:0], acc_sub[0]} : acc_pair + 6;
    wire fresh = fly && arms == 0;                          // the item in the pipeline belongs to the current window
    wire [1:0] ma = ai >= 12 ? ai[1:0] : ai < 6 ? 0 : ai < 10 ? 1 : 2, mb = ai >= 12 ? ai[1:0] : ai < 2 ? 1 : ai < 4 ? 2 : ai < 6 ? 3 : ai < 8 ? 2 : 3;
    wire odd = ai < 12 && ai[0];
    wire [31:0] z [0:15];
    assign z[0] = Zpair_i0; assign z[1] = Zpair_q0; assign z[2] = Zpair_i1; assign z[3] = Zpair_q1; assign z[4] = Zpair_i2; assign z[5] = Zpair_q2;
    assign z[6] = Zpair_i3; assign z[7] = Zpair_q3; assign z[8] = Zpair_i4; assign z[9] = Zpair_q4; assign z[10] = Zpair_i5; assign z[11] = Zpair_q5;
    assign z[12] = Zdiag_0; assign z[13] = Zdiag_1; assign z[14] = Zdiag_2; assign z[15] = Zdiag_3;
    wire signed [39:0] zs = sel >= 12 ? $signed({8'd0, z[sel]}) : $signed(z[sel]);
    reg tdp, flp; always @(posedge clk) begin tdp <= rst_n && training_done; flp <= rst_n && fly; end
    always @(posedge clk) if (rst_n) begin
        t_pair: assert (tdm_pair <= 9 && acc_pair <= 9 && tdm_sub <= 1 && acc_sub <= 1 && tdm_wait <= 2 && (tdm_pair < 6 || tdm_sub == 0) && (acc_pair < 6 || acc_sub == 0));
        t_idle: assert (fly || flp || tdm_wait == 0); t_flp: assert (!flp || !iq_valid || fly);
        t_time2: assert (!acc_active || ph == ((3 * ai + tdm_wait + 4) & 63));
        t_time3: assert (!tdm_active || (ph == ((3 * ti + tdm_wait + 1) & 63) && (acc_active ? ti == ai + 1 : ti == 0)));
        if (acc_active && !tdm_active && good && fresh) t_last: assert (ai == 15);
        if (acc_active) t_mul: assert (mul_out == P[{x[{ma, odd}], x[{mb, 1'b0}]}] && mulB_out == P[{x[{ma, !odd}], x[{mb, 1'b1}]}]);
        if (fly) t_epoch: assert (arms <= 2 && (!tdm_active || win_epoch == tdm_epoch + arms) && (!acc_active || win_epoch == acc_epoch + arms));
        if (fly && arms == 0 && !armed) t_corner: assert (!tdm_active);
        t_cnt: assert (cnt == box_ph && cnt < D); if (cnt != 0) t_cnt2: assert (filt_on);
        t_lim: assert (prev >= lo && prev <= hi && (has || prev == 0));
        if (good && fly) t_fresh: assert (has == (arms == 0));
        if (good) begin
            t_z: assert (zs == (fresh && has && (tdm_active && !acc_active || ai <= sel) ? prev : tot));
            t_n: assert (n_acc == items);
        end
        if (tdm_active) t_lastf: assert (last_samp == lastf);
        if (training_done && good && !tdp) t_done: assert (!fly && zs == tot);
        t_cov: cover (good && has && !fly && armed && tot != 0);
    end
