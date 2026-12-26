// Functional coverage of trouper_top: which situations a simulation reached. Passive; bound in by run_fcov.sh.
// The bins it should reach, and what each means, are in cocotb/fcov.py. Results go to +FCOV=<file>, one bin per line.
`define T trouper_top
module func_cov;
    int hit [string];
    function automatic void b(input string s); if (hit.exists(s)) hit[s] = hit[s] + 1; else hit[s] = 1; endfunction
    function automatic void bi(input string s, input int n); b($sformatf("%s%0d", s, n)); endfunction

    wire clk = `T.IQ_CLK, rst = `T.RESETB;
    wire act = `T.packet_active; wire [2:0] phase = `T.packet_phase; wire hold = `T.rb_rx_hold;
    wire rpl = `T.psram_replay_active_w, blind = `T.rb_blind_en;
    reg act_d, lock_d, rpl_d, blind_d, tdone_d, skip_d, miss_d, wrap_d, armed_d, late_d, w_in_time, replayed, ended, owner_d, peer_d;
    reg [2:0] phase_d; reg [31:0] end_cnt; reg [7:0] irq_d; reg [31:0] seen_y, seen_dc, seen_z, seen_r;
    wire [2:0] sfi = `T.rb_sf_cfg - 4'd6;
    string cfg; int tmo; int src; int gap;
    localparam int WR [0:44] = '{4,6,8,9,10,11,12,13,14,15,16,17,24,25,26,27,30,31,39,48,49,50,51,52,53,54,55,56,57,58,59,60,61,62,63,
                                 112,114,115,116,117,119,120,121,122,123};

    always @(posedge clk) if (rst !== 1'b1) begin
        {act_d, lock_d, rpl_d, blind_d, tdone_d, skip_d, miss_d, armed_d, late_d, w_in_time, replayed, ended, owner_d, peer_d} <= 0; phase_d <= 0; irq_d <= 0;
        end_cnt <= 0; b("reset.any"); if (act === 1'b1) b("reset.in_packet"); if (rpl === 1'b1) b("reset.in_replay");
    end else begin
        if (`T.array_acq_drive_oe && !peer_d) b("lock.tells_peer"); peer_d <= `T.array_acq_drive_oe;
        act_d <= act; lock_d <= `T.sc_lock; rpl_d <= rpl; blind_d <= blind; phase_d <= phase; tdone_d <= `T.training_done;
        // ---- lock: set-up in use, where the lock came from, how soon after the last packet ----
        if (`T.sc_lock && !lock_d) begin
            cfg = $sformatf("sf%0d_bw%0d", `T.rb_sf_cfg, `T.rb_bw_sel ? 125 : 250); b({"lock.", cfg});
            bi("lock.ants_", `T.rb_antenna_en); bi("lock.detector_ant_", `T.rb_sc_ant_sel); bi("lock.sc_filt_", `T.rb_sc_filt);
            bi("lock.hits_req_", `T.rb_sc_hits_req); bi("lock.backdate_", `T.rb_replay_backdate_syms); bi("lock.tacc_filt_", `T.rb_tacc_filt);
            bi("lock.window_", `T.rb_tacc_window_syms); b(`T.rb_mimo_mode[0] ? "lock.mode_bypass" : "lock.mode_mrc");
            tmo = `T.rb_pkt_timeout_syms;
            b(tmo < 13 ? "lock.timeout_1_12" : tmo < 80 ? "lock.timeout_13_79" : tmo == 80 ? "lock.timeout_80" : tmo < 255 ? "lock.timeout_81_254" : "lock.timeout_255");
            b(`T.u_sc.sc_lock_natural_pulse ? "lock.natural" : `T.u_sc.sc_lock_sample_dbg == `T.u_sc.timing_ref ? "lock.forced" : "lock.peer");
            if (ended && `T.u_sc.sc_lock_natural_pulse) begin
                gap = (`T.u_sc.sample_count - end_cnt) >> (`T.rb_sf_cfg + `T.rb_sample_shift);
                b(gap <= `T.rb_sc_hits_req + 1 ? "lock.first_chance_after_packet" : "lock.later_after_packet");
            end
        end
        // ---- packet: how it went ----
        if (act && phase != phase_d) bi("phase.", phase);
        if (`T.rb_w_commit_pulse) begin
            b(!act ? (`T.W_valid ? "commit.idle_again" : "commit.idle") : phase == 1 ? "commit.before_training_done" : phase == 2 ? "commit.in_time" :
              rpl ? "commit.during_replay" : "commit.after_deadline");
            if (act && phase == 2) w_in_time <= 1;
        end
        if (rpl && !blind) replayed <= 1;
        if (!act && act_d) begin
            b(!replayed ? "packet.no_replay" : w_in_time ? "packet.combined" : `T.psram_w_commit_late ? "packet.late_weights" : "packet.no_weights");
            if (replayed) begin b({w_in_time ? "packet.combined_" : "packet.bypassed_", cfg}); bi("packet.trim_", `T.rb_psram_rd_trim); end
            if (replayed && w_in_time) bi("packet.combined_ants_", `T.active_antenna_en);
            if (replayed && !w_in_time) bi("packet.bypassed_ants_", `T.active_antenna_en);
            w_in_time <= 0; replayed <= 0; ended <= 1; end_cnt <= `T.u_sc.sample_count;
        end
        if (rpl && !rpl_d && !blind) begin
            b(`T.rb_replay_delay_samples == 0 ? "replay.delay_0" : `T.rb_replay_delay_samples < 1500 ? "replay.delay_1_1499" :
              `T.rb_replay_delay_samples == 1500 ? "replay.delay_1500" : "replay.delay_longer");
        end
        // ---- PSRAM ----
        skip_d <= `T.psram_sample_skip; miss_d <= `T.psram_replay_missed; late_d <= `T.psram_w_commit_late; owner_d <= `T.rb_psram_ctrl[3];
        if (`T.psram_sample_skip && !skip_d) b("psram.sample_skip"); if (`T.psram_replay_missed && !miss_d) b("psram.replay_missed");
        if (`T.psram_overflow) b("psram.overflow");
        if (`T.u_psram.wr_ptr < 23'd64 && wrap_d) b("psram.pointer_wrap"); wrap_d <= `T.u_psram.wr_ptr > 23'h7FFF00;
        if (`T.rb_psram_dbg_rd_trig) b(act ? "psram.debug_read_in_packet" : "psram.debug_read"); if (`T.rb_psram_dbg_wr_trig) b(act ? "psram.debug_write_in_packet" : "psram.debug_write");
        if (`T.psram_dbg_busy_w && `T.iq_valid && !act) b("psram.debug_meets_capture");
        if (`T.rb_psram_ctrl[3] && !owner_d) b(rpl ? "psram.owner_in_replay" : act ? "psram.owner_in_packet" : "psram.owner_idle");
        // ---- noise window and blind mode ----
        armed_d <= `T.training_armed;
        if (`T.noise_trig_accept) b("noise.started"); if (`T.noise_trig_rejected) b(act ? "noise.refused_in_packet" : "noise.refused_busy");
        if (`T.noise_abort) b("noise.cut_by_lock"); if (`T.sigma2_valid) b("noise.done");
        if (`T.noise_window_active && `T.sc_hit_dbg) b("noise.hit_in_window");
        if (blind && !blind_d) b("blind.on"); if (!blind && blind_d) b("blind.off");
        if (blind && `T.training_done && !tdone_d) begin b("blind.block"); bi("blind.window_", `T.rb_tacc_window_syms); b($sformatf("blind.sf%0d", `T.rb_sf_cfg)); end
        // ---- registers ----
        if (`T.ce_16m && `T.rb_we) begin
            bi("write.", `T.rb_addr);
            if (`T.u_rb.cfg_locked_addr && !`T.u_rb.cfg_wr_ok) bi("refused.", `T.rb_addr);
            if (act && (`T.rb_addr inside {8'h04, 8'h06, 8'h19, 8'h70, 8'h77, 8'h78, 8'h7A, 8'h7B})) bi("refused.", `T.rb_addr);
            if (`T.rb_addr[7:4] == 3 && (blind || `T.W_valid)) b(blind ? "write.weights_in_blind" : "refused.weights");
            if (`T.rb_addr == 8'h1A) b(act ? "hold.written_in_packet" : "hold.written_idle");
        end
        if (`T.spi_reg_re) bi("read.", `T.spi_reg_re_addr);
        // ---- interrupts ----
        irq_d <= `T.rb_irq_status_dbg;
        for (int i = 0; i < 5; i++) begin
            if (`T.rb_irq_status_dbg[i] && !irq_d[i]) begin bi("irq.set_", i); if (irq_d != 0) b("irq.second_while_pending"); end
            if (!`T.rb_irq_status_dbg[i] && irq_d[i]) bi("irq.clear_", i);
            if (`T.ce_16m && `T.rb_we && `T.rb_addr == 8'h03 && `T.rb_wdata[i] && `T.rb_irq_set[i]) b("irq.set_and_clear_together");
        end
        if (`T.rb_dbg_ctrl0[7]) bi("debug.group_", `T.rb_dbg_ctrl0[6:4]); if (`T.rb_dbg_ctrl1[7]) bi("debug.group_", `T.rb_dbg_ctrl1[6:4]);
        // ---- data path ----
        if (`T.comb_y_valid) begin
            if (`T.comb_use_mrc) begin
                bi("combiner.gain_", `T.rb_comb_post_gain_shift); bi("remod.backoff_", `T.rb_remod_backoff_shift);
                if (`T.comb_y_i == 127 || `T.comb_y_q == 127) b("combiner.clip_high"); if (`T.comb_y_i == -128 || `T.comb_y_q == -128) b("combiner.clip_low");
            end else bi("combiner.bypass_ant_", `T.bypass_ant);
            if (`T.psram_silence) b("remod.silenced");
        end
        if (`T.dcr_valid) for (int k = 0; k < 4; k++) begin
            if (`T.dcr_i[k] == 127 || `T.dcr_q[k] == 127) bi("dc.clip_high_ant", k); if (`T.dcr_i[k] == -128 || `T.dcr_q[k] == -128) bi("dc.clip_low_ant", k);
        end
        if (`T.training_done && !tdone_d) for (int k = 0; k < 6; k++) begin
            if (`T.Zpair_i[k] == 32'h7FFFFFFF || `T.Zpair_q[k] == 32'h7FFFFFFF) b("accumulator.pair_clamp_high");
            if (`T.Zpair_i[k] == 32'h80000000 || `T.Zpair_q[k] == 32'h80000000) b("accumulator.pair_clamp_low");
            if (`T.Zpair_i[k] < 0) b("accumulator.i_negative"); else b("accumulator.i_positive");
            if (`T.Zpair_q[k] < 0) b("accumulator.q_negative"); else b("accumulator.q_positive");
            if (k < 4 && `T.Zdiag[k] == 32'hFFFFFFFF) b("accumulator.diagonal_clamp");
        end
        if (`T.sc_eval_done_pulse) begin
            b(`T.u_sc.eval_hit ? "detector.hit" : "detector.miss"); if (!`T.u_sc.eval_hit && `T.u_sc.hit_count != 0 && !`T.sc_lock) b("detector.streak_broken");
            if (`T.u_sc.eval_e_acc == 0) b("detector.no_energy");
        end
        if (`T.bringup_en_q && `T.bsrc_valid) begin bi("source.mode_", `T.rb_bringup_ctrl[2:1]); b(`T.rb_bringup_ampl < 0 ? "source.negative" : "source.positive"); end
    end
    int f; string name, k;
    final if ($value$plusargs("FCOV=%s", name)) begin
        f = $fopen(name, "a"); if (hit.first(k)) do $fwrite(f, "%s %0d\n", k, hit[k]); while (hit.next(k)); $fclose(f);
    end
endmodule
bind trouper_top func_cov u_func_cov ();
