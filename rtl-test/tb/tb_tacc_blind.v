// tb_tacc_blind.v -- training_acc blind block mode + boxcar prefilter.
// Drives a correlated random 4-branch stream (common int8 "signal" + per-branch
// noise), enables blk_mode, and logs every input sample and every block's Z at
// the training_done rising edge.  rtl-test/scripts/check_tacc_blind.py rebuilds
// the expected Z/Zdiag/n_acc per block from the sample log and compares.
// Plusargs: +SS=<1|2> +FILT=<0|1> +SF=<7..> +WIN=<8..15> +BLOCKS=<n> +LOG=<file>
`timescale 1ns/1ps
module tb_tacc_blind;
    reg clk = 0, rst_n = 0, iq_valid = 0;
    always #15.625 clk = ~clk;   // 32 MHz
    reg signed [7:0] ri [0:3], rq [0:3];
    reg blk_mode = 0, filt_en = 0;
    reg [3:0] sf; reg [1:0] ss; reg [3:0] win;
    wire signed [31:0] zi0, zq0, zi1, zq1, zi2, zq2, zi3, zq3, zi4, zq4, zi5, zq5;
    wire [31:0] zd0, zd1, zd2, zd3;
    wire done, done_pkt, nabort, armed;
    wire [17:0] n_acc;

    training_acc dut (
        .clk(clk), .rst_n(rst_n), .iq_valid(iq_valid),
        .raw_i0(ri[0]), .raw_i1(ri[1]), .raw_i2(ri[2]), .raw_i3(ri[3]),
        .raw_q0(rq[0]), .raw_q1(rq[1]), .raw_q2(rq[2]), .raw_q3(rq[3]),
        .sc_lock(1'b0), .timing_ref(32'd0), .sf(sf), .sample_shift(ss),
        .tacc_window_syms(win), .noise_trig(1'b0),
        .blk_mode(blk_mode), .filt_en(filt_en),
        .Zpair_i0(zi0), .Zpair_q0(zq0), .Zpair_i1(zi1), .Zpair_q1(zq1),
        .Zpair_i2(zi2), .Zpair_q2(zq2), .Zpair_i3(zi3), .Zpair_q3(zq3),
        .Zpair_i4(zi4), .Zpair_q4(zq4), .Zpair_i5(zi5), .Zpair_q5(zq5),
        .Zdiag_0(zd0), .Zdiag_1(zd1), .Zdiag_2(zd2), .Zdiag_3(zd3),
        .training_done(done), .training_done_pkt(done_pkt), .noise_abort(nabort),
        .n_acc(n_acc), .training_armed(armed));

    integer fd, k, blocks, nblk, cnt, seed, s_i, s_q, v, pkt_seen;
    reg done_q;
    reg [8*128-1:0] logf;
    function signed [7:0] clip8; input integer x;
        clip8 = (x > 127) ? 8'sd127 : (x < -128) ? -8'sd128 : x[7:0];
    endfunction

    initial begin
        if (!$value$plusargs("SS=%d", ss))     ss = 2;
        if (!$value$plusargs("FILT=%d", v))    v = 0;  filt_en = v[0];
        if (!$value$plusargs("SF=%d", sf))     sf = 7;
        if (!$value$plusargs("WIN=%d", win))   win = 8;
        if (!$value$plusargs("BLOCKS=%d", blocks)) blocks = 3;
        if (!$value$plusargs("LOG=%s", logf))  logf = "tacc_blind.log";
        fd = $fopen(logf, "w");
        $fdisplay(fd, "CFG %0d %0d %0d %0d", sf, ss, filt_en, win);
        seed = 1234 + ss * 10 + filt_en;
        for (k = 0; k < 4; k = k + 1) begin ri[k] = 0; rq[k] = 0; end
        cnt = 0; nblk = 0; pkt_seen = 0; done_q = 0;
        repeat (10) @(posedge clk);
        rst_n = 1;
        // a few idle samples, then enable blind mode between samples
        repeat (5) begin
            @(posedge clk); iq_valid <= 1; @(posedge clk); iq_valid <= 0;
            cnt = cnt + 1; repeat (62) @(posedge clk);
        end
        blk_mode <= 1;
        $fdisplay(fd, "BLK %0d", cnt);
        while (nblk < blocks) begin
            // common component +- per-branch noise, clipped to int8
            s_i = $random(seed) % 40; s_q = $random(seed) % 40;
            for (k = 0; k < 4; k = k + 1) begin
                ri[k] = clip8(s_i * (k + 1) / 2 + ($random(seed) % 60));
                rq[k] = clip8(s_q * (k + 1) / 2 - s_i * k / 3 + ($random(seed) % 60));
            end
            $fdisplay(fd, "S %0d %0d %0d %0d %0d %0d %0d %0d %0d", cnt,
                      ri[0], rq[0], ri[1], rq[1], ri[2], rq[2], ri[3], rq[3]);
            @(posedge clk); iq_valid <= 1; @(posedge clk); iq_valid <= 0;
            cnt = cnt + 1;
            repeat (62) begin
                @(posedge clk);
                if (done_pkt) pkt_seen = 1;
                if (done && !done_q) begin
                    $fdisplay(fd, "Z %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d",
                              cnt, n_acc, zi0, zq0, zi1, zq1, zi2, zq2, zi3, zq3, zi4, zq4, zi5, zq5,
                              zd0, zd1, zd2, zd3);
                    nblk = nblk + 1;
                end
                done_q = done;
            end
        end
        $fdisplay(fd, "PKT %0d", pkt_seen);
        $fclose(fd);
        $finish;
    end
endmodule
