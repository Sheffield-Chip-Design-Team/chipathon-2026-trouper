    // =====================================================================
    // E2E pin-level stimulus. Included inside tb_e2e.
    //  * free-running 32 MHz IQ_CLK
    //  * LoRa packet generator: N identical upchirps, 2 sync upchirps,
    //    2.25 downchirps, pseudo-random payload upchirps -- one common
    //    waveform seen through 4 different complex antenna gains + AWGN,
    //    each rail through a first-order 1-bit sigma-delta (same modulator
    //    as cocotb/tests/test_trouper_top.sdm_driver) onto IQ_DATA_I/Q.
    //  * read-only monitors (never write DUT internals).
    // =====================================================================
    reg IQ_CLK = 1'b0;
    always #15.625 IQ_CLK = ~IQ_CLK;

    reg [5:0]  psram_rd_skip = 6'd5;

    // ---- control, written by cocotb ----
    reg [3:0]  st_sf     = 4'd7;
    reg        st_bw125  = 1'b0;
    reg [15:0] st_amp0 = 0, st_amp1 = 0, st_amp2 = 0, st_amp3 = 0;   // 1/16 code
    reg [15:0] st_ph0  = 0, st_ph1  = 0, st_ph2  = 0, st_ph3  = 0;   // degrees
    reg [15:0] st_noise = 0;                                         // 1/16 code sigma / rail @1 MS/s
    reg signed [31:0] st_cfo = 0;                                    // Hz
    reg [7:0]  st_npre = 8'd8;
    reg [15:0] st_npay = 16'd20;
    reg        st_go   = 1'b0;      // toggle to launch one packet
    reg        st_restart = 1'b0;   // toggle to clear all noise and sigma-delta state (repeatable noise)
    reg [31:0] st_seed = 32'd1;
    reg        st_cw   = 1'b0;      // 1: plain CW instead of chirps (debug)

    // ---- status, read by cocotb ----
    reg        st_busy = 1'b0;
    reg [15:0] st_pkt_cnt = 0;
    reg [31:0] st_start_samp = 0;   // u_dut.iq_samp_cnt when the packet's first bit was driven
    reg [31:0] st_end_samp = 0;
    reg [31:0] mon_lock_cnt = 0, mon_hit_cnt = 0, mon_eval_cnt = 0;
    reg [31:0] mon_pa_rise_samp = 0, mon_pa_fall_samp = 0, mon_lock_samp = 0;
    reg [31:0] mon_tdone_samp = 0, mon_rpl_first_samp = 0, mon_wvalid_samp = 0;
    reg [31:0] mon_remod_tog_i = 0, mon_remod_tog_q = 0;
    reg signed [31:0] mon_rm_i = 0, mon_rm_q = 0;     // sinc^2(64) of the REMOD pins (+-1)
    reg [31:0] mon_hold_viol = 0;

    reg [3:0] IQ_DATA_I = 4'd0, IQ_DATA_Q = 4'd0;

    reg        st_go_q = 1'b0, st_restart_q = 1'b0;
    reg [39:0] st_t = 0;
    reg [63:0] st_rng = 64'h9E3779B97F4A7C15;
    reg [5:0]  st_ndiv = 0;
    real st_phase, st_dph, st_cs, st_sn, st_frac, st_u, st_bw;
    real st_cp [0:3];
    real st_sp [0:3];
    real st_a  [0:3];
    real st_ni [0:3];
    real st_nq [0:3];
    real st_acc_i [0:3];
    real st_acc_q [0:3];
    real st_x, st_y, st_g;
    reg [39:0] st_T, st_pre_end, st_sync_end, st_down_end, st_pay_end, st_pos, st_rel;
    reg [31:0] st_k, st_psym, st_h;
    reg        st_up, st_on;
    integer    st_j;

    task automatic st_gauss(output real g);
        begin
            st_rng = st_rng ^ (st_rng << 13);
            st_rng = st_rng ^ (st_rng >> 7);
            st_rng = st_rng ^ (st_rng << 17);
            g = ($itor(st_rng[15:0]) + $itor(st_rng[31:16]) + $itor(st_rng[47:32]) + $itor(st_rng[63:48])) / 65536.0;
            g = (g - 2.0) * 1.7320508;
        end
    endtask

    initial begin
        st_phase = 0.0;
        for (st_j = 0; st_j < 4; st_j = st_j + 1) begin
            st_cp[st_j] = 1.0; st_sp[st_j] = 0.0; st_a[st_j] = 0.0;
            st_ni[st_j] = 0.0; st_nq[st_j] = 0.0; st_acc_i[st_j] = 0.0; st_acc_q[st_j] = 0.0;
        end
    end

    always @(posedge IQ_CLK) begin
        st_restart_q <= st_restart;
        if (st_restart != st_restart_q) begin
            st_rng = 64'h9E3779B97F4A7C15 ^ {st_seed, st_seed};
            st_phase = 0.0;
            for (st_j = 0; st_j < 4; st_j = st_j + 1) begin
                st_ni[st_j] = 0.0; st_nq[st_j] = 0.0; st_acc_i[st_j] = 0.0; st_acc_q[st_j] = 0.0;
            end
        end
        // ---- packet launch ----
        st_go_q <= st_go;
        if (st_go != st_go_q && !st_busy) begin
            st_busy <= 1'b1;
            st_t    <= 0;
            st_pkt_cnt <= st_pkt_cnt + 16'd1;
            st_start_samp <= u_dut.iq_samp_cnt;
            st_a[0] = $itor(st_amp0) / 16.0; st_a[1] = $itor(st_amp1) / 16.0;
            st_a[2] = $itor(st_amp2) / 16.0; st_a[3] = $itor(st_amp3) / 16.0;
            st_cp[0] = $cos($itor(st_ph0) * 0.017453292519943295); st_sp[0] = $sin($itor(st_ph0) * 0.017453292519943295);
            st_cp[1] = $cos($itor(st_ph1) * 0.017453292519943295); st_sp[1] = $sin($itor(st_ph1) * 0.017453292519943295);
            st_cp[2] = $cos($itor(st_ph2) * 0.017453292519943295); st_sp[2] = $sin($itor(st_ph2) * 0.017453292519943295);
            st_cp[3] = $cos($itor(st_ph3) * 0.017453292519943295); st_sp[3] = $sin($itor(st_ph3) * 0.017453292519943295);
            st_rng = st_rng ^ {st_seed, st_seed};
            if (st_rng == 64'd0) st_rng = 64'h9E3779B97F4A7C15;
        end

        // ---- waveform ----
        st_T        = (40'd1 << st_sf) * (st_bw125 ? 40'd256 : 40'd128);
        st_bw       = st_bw125 ? 125000.0 : 250000.0;
        st_pre_end  = st_npre * st_T;
        st_sync_end = st_pre_end + 2 * st_T;
        st_down_end = st_sync_end + 2 * st_T + (st_T >> 2);
        st_pay_end  = st_down_end + st_npay * st_T;
        st_on = st_busy;
        st_up = 1'b1; st_k = 0; st_pos = 0;
        if (st_busy) begin
            if (st_t < st_pre_end) begin
                st_pos = st_t % st_T;
            end else if (st_t < st_sync_end) begin
                st_rel = st_t - st_pre_end;
                st_pos = st_rel % st_T;
                st_k   = (st_rel < st_T) ? 32'd24 : 32'd32;
            end else if (st_t < st_down_end) begin
                st_rel = st_t - st_sync_end;
                st_pos = st_rel % st_T;
                st_up  = 1'b0;
            end else if (st_t < st_pay_end) begin
                st_rel  = st_t - st_down_end;
                st_pos  = st_rel % st_T;
                st_psym = st_rel / st_T;
                st_h    = (st_psym + st_seed) * 32'd2654435761 + 32'd12345;
                st_k    = (st_h >> 9) & ((32'd1 << st_sf) - 32'd1);
            end else begin
                st_on = 1'b0;
                st_busy <= 1'b0;
                st_end_samp <= u_dut.iq_samp_cnt;
            end
            st_t <= st_t + 40'd1;
        end
        if (st_on) begin
            if (st_cw) st_u = 0.125;
            else begin
                st_frac = $itor(st_pos) / $itor(st_T) + $itor(st_k) / $itor(32'd1 << st_sf);
                if (st_frac >= 1.0) st_frac = st_frac - 1.0;
                st_u = st_up ? (st_frac - 0.5) : (0.5 - st_frac);
            end
            st_dph   = 6.283185307179586 * (st_bw * st_u + $itor(st_cfo)) / 32.0e6;
            st_phase = st_phase + st_dph;
            if (st_phase > 3.141592653589793)  st_phase = st_phase - 6.283185307179586;
            if (st_phase < -3.141592653589793) st_phase = st_phase + 6.283185307179586;
            st_cs = $cos(st_phase); st_sn = $sin(st_phase);
        end else begin
            st_cs = 0.0; st_sn = 0.0;
        end

        // ---- noise: fresh Gaussian per rail every 32 clocks (1 MS/s) ----
        st_ndiv <= (st_restart != st_restart_q) ? 6'd0 : st_ndiv + 6'd1;
        if (st_ndiv[4:0] == 5'd0) begin
            for (st_j = 0; st_j < 4; st_j = st_j + 1) begin
                st_gauss(st_g); st_ni[st_j] = st_g * $itor(st_noise) / 16.0;
                st_gauss(st_g); st_nq[st_j] = st_g * $itor(st_noise) / 16.0;
            end
        end

        // ---- per-antenna gain + first-order sigma-delta ----
        for (st_j = 0; st_j < 4; st_j = st_j + 1) begin
            st_x = st_a[st_j] * (st_cs * st_cp[st_j] - st_sn * st_sp[st_j]) + st_ni[st_j];
            st_y = st_a[st_j] * (st_cs * st_sp[st_j] + st_sn * st_cp[st_j]) + st_nq[st_j];
            if (st_acc_i[st_j] >= 0.0) begin IQ_DATA_I[st_j] <= 1'b1; st_acc_i[st_j] = st_acc_i[st_j] + st_x - 127.0; end
            else                       begin IQ_DATA_I[st_j] <= 1'b0; st_acc_i[st_j] = st_acc_i[st_j] + st_x + 127.0; end
            if (st_acc_q[st_j] >= 0.0) begin IQ_DATA_Q[st_j] <= 1'b1; st_acc_q[st_j] = st_acc_q[st_j] + st_y - 127.0; end
            else                       begin IQ_DATA_Q[st_j] <= 1'b0; st_acc_q[st_j] = st_acc_q[st_j] + st_y + 127.0; end
        end
    end

    // ---------------- read-only monitors ----------------
    reg mon_lock_q = 0, mon_pa_q = 0, mon_td_q = 0, mon_ra_q = 0, mon_wv_q = 0;
    reg mon_ri_q = 0, mon_rq_q = 0, mon_rpl_seen = 0;
    // sinc^4(64) CIC of the +-1 REMOD pin streams (wrap-around 32-bit arithmetic)
    reg signed [31:0] ci_i [0:3];
    reg signed [31:0] ci_q [0:3];
    reg signed [31:0] cd_i [0:3][0:63];
    reg signed [31:0] cd_q [0:3][0:63];
    reg signed [31:0] cv_i, cv_q, ct_i, ct_q;
    reg [5:0] mon_hp = 0;
    integer mon_j, mon_k;
    initial for (mon_j = 0; mon_j < 4; mon_j = mon_j + 1) begin
        ci_i[mon_j] = 0; ci_q[mon_j] = 0;
        for (mon_k = 0; mon_k < 64; mon_k = mon_k + 1) begin cd_i[mon_j][mon_k] = 0; cd_q[mon_j][mon_k] = 0; end
    end
    always @(posedge IQ_CLK) if (RESETB) begin
        mon_lock_q <= u_dut.sc_lock;
        mon_pa_q   <= u_dut.packet_active;
        mon_td_q   <= u_dut.training_done;
        mon_ra_q   <= u_dut.psram_replay_active_w;
        mon_wv_q   <= u_dut.W_valid;
        if (u_dut.sc_lock && !mon_lock_q) begin mon_lock_cnt <= mon_lock_cnt + 1; mon_lock_samp <= u_dut.iq_samp_cnt; end
        if (u_dut.sc_hit_dbg)           mon_hit_cnt  <= mon_hit_cnt + 1;
        if (u_dut.sc_eval_done_pulse)   mon_eval_cnt <= mon_eval_cnt + 1;
        if (u_dut.packet_active && !mon_pa_q) mon_pa_rise_samp <= u_dut.iq_samp_cnt;
        if (!u_dut.packet_active && mon_pa_q) mon_pa_fall_samp <= u_dut.iq_samp_cnt;
        if (u_dut.training_done && !mon_td_q) mon_tdone_samp <= u_dut.iq_samp_cnt;
        if (u_dut.W_valid && !mon_wv_q)       mon_wvalid_samp <= u_dut.iq_samp_cnt;
        if (!u_dut.psram_replay_active_w) mon_rpl_seen <= 1'b0;
        else if (u_dut.rpl_valid && !mon_rpl_seen) begin mon_rpl_seen <= 1'b1; mon_rpl_first_samp <= u_dut.iq_samp_cnt; end
        mon_ri_q <= REMOD_A_I; mon_rq_q <= REMOD_A_Q;
        if (REMOD_A_I != mon_ri_q) mon_remod_tog_i <= mon_remod_tog_i + 1;
        if (REMOD_A_Q != mon_rq_q) mon_remod_tog_q <= mon_remod_tog_q + 1;
        ci_i[0] = ci_i[0] + (REMOD_A_I ? 32'sd1 : -32'sd1);
        ci_q[0] = ci_q[0] + (REMOD_A_Q ? 32'sd1 : -32'sd1);
        for (mon_j = 1; mon_j < 4; mon_j = mon_j + 1) begin
            ci_i[mon_j] = ci_i[mon_j] + ci_i[mon_j-1];
            ci_q[mon_j] = ci_q[mon_j] + ci_q[mon_j-1];
        end
        cv_i = ci_i[3]; cv_q = ci_q[3];
        for (mon_j = 0; mon_j < 4; mon_j = mon_j + 1) begin
            ct_i = cv_i - cd_i[mon_j][mon_hp]; cd_i[mon_j][mon_hp] = cv_i; cv_i = ct_i;
            ct_q = cv_q - cd_q[mon_j][mon_hp]; cd_q[mon_j][mon_hp] = cv_q; cv_q = ct_q;
        end
        mon_hp <= mon_hp + 6'd1;
        mon_rm_i <= cv_i; mon_rm_q <= cv_q;
        if (u_psram.hold_violation) mon_hold_viol <= mon_hold_viol + 1;
    end
