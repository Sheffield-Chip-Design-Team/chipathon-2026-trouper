    // Each output sample is the two half-band filters applied to its own channel's CIC samples, for one arbitrary stream
    // `sel` (0-3: I of antenna 0-3, 4-7: Q), so for all eight. The reference keeps plain linear histories; the RTL keeps
    // split delay lines and shares one filter. Here the two filters return any value, and the proof is that they get exactly
    // the right inputs and that each result goes to the right place; dec_mac.sby proves the formulas. The CIC sample is checked as the third difference of the last integrator.
    (* anyconst *) wire [2:0] sel; wire [1:0] sc = sel[1:0]; wire sq = sel[2];
    initial assume (!rst_n);
    reg signed [7:0] u [0:10], v [0:14]; reg signed [13:0] w [0:2]; reg signed [7:0] e1, e2, h [0:10];
    reg [5:0] t; integer n;                                 // t: clocks since the last HB2 frame's CIC tick, modulo 64
    wire signed [13:0] i1 = sq ? int_q1[sc] : int_i1[sc], i2 = sq ? int_q2[sc] : int_i2[sc], i3 = sq ? int_q3[sc] : int_i3[sc];
    // third difference: d(n) = i - w0, dd = d - (w0 - w1), ddd = dd - ((w0 - w1) - (w1 - w2))
    wire signed [13:0] c2z = w[0] - w[1], c2y = w[1] - w[2], c3z = c2z - c2y, dn = i3 - w[0], ddn = dn - c2z;
    wire signed [13:0] d3 = ddn - c3z; wire signed [13:0] d3s = (d3 + 14'sd16) >>> 5;
    wire signed [7:0] c8 = d3s > 127 ? 8'sd127 : d3s < -128 ? -8'sd128 : d3s[7:0];
    wire tick = cic_count == 15, tickA = tick && hb1_phase;
    wire frame = hb1_busy && hb1_mac_ready && hb1_stream_last, frameA = frame && hb2_phase;
    wire get1 = hb1_busy && hb1_mac_ready && hb1_stream == sel, get2 = hb2_busy && hb2_mac_ready && hb2_stream == sel;
    wire signed [7:0] r1 = get1 ? h1_result : e1;           // this stream's result, also when it is the last one
    always @(posedge clk_32m) if (!rst_n) begin
        for (n = 0; n < 11; n = n + 1) u[n] <= 0; for (n = 0; n < 15; n = n + 1) v[n] <= 0;
        w[0] <= 0; w[1] <= 0; w[2] <= 0; e1 <= 0; e2 <= 0; t <= 32;
    end else begin
        t <= t + 1;
        if (tick) begin w[0] <= i3; w[1] <= w[0]; w[2] <= w[1]; u[0] <= c8; for (n = 1; n < 11; n = n + 1) u[n] <= u[n-1]; end
        e1 <= r1; if (get2) e2 <= h2_result;
        if (tickA) begin h[0] <= c8; for (n = 1; n < 11; n = n + 1) h[n] <= u[n-1]; end
        if (frame) begin v[0] <= r1; for (n = 1; n < 15; n = n + 1) v[n] <= v[n-1]; end
    end
    wire [5:0] t2 = t - 56;                                 // clocks since the last HB2 start
    wire signed [7:0] snap = sq ? h1bc_snap_q[sc] : h1bc_snap_i[sc], hold = sq ? hb1_hold_q[sc] : hb1_hold_i[sc];
    wire signed [7:0] out = sq ? iq_out_q[8*sc +: 8] : iq_out_i[8*sc +: 8];
    reg signed [13:0] n1, n2, n3; reg ev; always @(posedge clk_32m) begin
        ev <= rst_n; n1 <= i1 + ((sq ? iq_in_q[sc] : iq_in_i[sc]) ? 1 : -1); n2 <= i2 + i1; n3 <= i3 + i2; end
    reg run1, run2; always @(posedge clk_32m) if (!rst_n) begin run1 <= 0; run2 <= 0; end else begin if (tickA) run1 <= 1; if (frameA) run2 <= 1; end
    genvar g;
    generate for (g = 0; g < 11; g = g + 1) begin : fh
        always @(posedge clk_32m) if (rst_n && hb1_busy) d_hist: assert (h[g] == (!hb1_phase ? u[g] : g < 10 ? u[g+1] : h[10]));
        if (g < 6) always @(posedge clk_32m) if (rst_n && hb1_busy) d_tap: assert ((sq ? h1a_q[sc][g] : h1a_i[sc][g]) == h[2*g]);
    end
    for (g = 0; g < 8; g = g + 1) begin : fg
        if (g < 6) always @(posedge clk_32m) if (rst_n) d_h1a: assert ((sq ? h1a_q[sc][g] : h1a_i[sc][g]) == (hb1_phase ? (g < 5 ? u[2*g+1] : (sq ? h1a_q[sc][5] : h1a_i[sc][5])) : u[2*g]));
        if (g < 3) always @(posedge clk_32m) if (rst_n) d_h1b: assert ((sq ? h1b_q[sc][g] : h1b_i[sc][g]) == (hb1_phase ? u[2*g] : u[2*g+1]));
        always @(posedge clk_32m) if (rst_n) d_h2a: assert ((sq ? h2a_q[sc][g] : h2a_i[sc][g]) == (hb2_phase ? (g < 7 ? v[2*g+1] : (sq ? h2a_q[sc][7] : h2a_i[sc][7])) : v[2*g]));
        if (g < 4) always @(posedge clk_32m) if (rst_n) d_h2b: assert ((sq ? h2b_q[sc][g] : h2b_i[sc][g]) == (hb2_phase ? v[2*g] : v[2*g+1]));
    end endgenerate
    always @(posedge clk_32m) if (rst_n) begin
        if (ev) d_int: assert (i1 == n1 && i2 == n2 && i3 == n3);
        d_comb: assert ((sq ? comb_q1_z[sc] : comb_i1_z[sc]) == w[0] && (sq ? comb_q2_z[sc] : comb_i2_z[sc]) == c2z &&
                        (sq ? comb_q3_z[sc] : comb_i3_z[sc]) == c3z);
        d_time: assert (cic_count == t[3:0] && hb1_phase == t[4] && hb1_busy == (run1 && t[4:0] < 24) && (!run1 || hb2_phase == (t >= 24 && t < 56)));
        if (!run1) d_first: assert (t >= 32 && !hb2_phase && !run2);
        d_time2: assert (hb2_busy == (run2 && t2 < 24) && iq_valid == (run2 && t2 == 24 ? 4'hF : 4'h0));
        if (hb1_busy) d_step1: assert (hb1_stream == t[4:0] / 3 && hb1_wait == t[4:0] % 3); if (hb2_busy) d_step2: assert (hb2_stream == t2 / 3 && hb2_wait == t2 % 3);
        if (hb1_busy && hb1_stream == sel) d_in1: assert ({h1a0, h1a1, h1a2, h1a3, h1a4, h1a5, h1bc} == {h[0], h[2], h[4], h[6], h[8], h[10], h[5]});
        if (hb2_busy && hb2_stream == sel) d_in2: assert ({h2a0, h2a1, h2a2, h2a3, h2a4, h2a5, h2a6, h2a7, h2bc} ==
                                                          {v[0], v[2], v[4], v[6], v[8], v[10], v[12], v[14], v[7]});
        if (hb1_busy && hb1_stream > sel) d_hold: assert (hold == e1);
        if (hb1_busy) d_snap: assert (snap == h[5]);
        if (run2 && (!hb2_busy || hb2_stream > sel)) d_out: assert (out == e2);
        d_cov: cover (|iq_valid && out != 0);
    end
