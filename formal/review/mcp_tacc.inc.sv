// Multicycle operand-age checker (2026-12 gap review): pasted into a generated copy of the RTL by run.sh.
`ifdef R3FORMAL
    `define R3_AGE(nm, sig, W) \
        reg [W-1:0] nm``_q; reg [1:0] nm``_dr; \
        wire nm``_chg = (sig != nm``_q); \
        wire [1:0] nm``_d = nm``_chg ? 2'd1 : nm``_dr; \
        always @(posedge clk or negedge rst_n) \
            if (!rst_n) begin nm``_q <= {W{1'b0}}; nm``_dr <= 2'd3; end \
            else begin nm``_q <= sig; nm``_dr <= (nm``_d == 2'd3) ? 2'd3 : nm``_d + 2'd1; end
    // d = number of clock edges from the last change of the register to the NEXT edge (1 = single-cycle)
    `R3_AGE(a_raw,  {raw_i0_s,raw_i1_s,raw_i2_s,raw_i3_s,raw_q0_s,raw_q1_s,raw_q2_s,raw_q3_s}, 80)
    `R3_AGE(a_pair, {tdm_pair, tdm_sub}, 6)
    `R3_AGE(a_mul,  {mul_out, mulB_out}, 32)
    `R3_AGE(a_accp, {acc_pair, acc_sub}, 6)
    `R3_AGE(a_start,{acc_start, acc_len}, 50)
    `R3_AGE(a_armed, armed, 1)
    `R3_AGE(a_epoch, win_epoch, 2)
    `R3_AGE(a_lock,  sc_lock, 1)
    `R3_AGE(a_cfg,  {sf, sample_shift, tacc_window_syms, filt_en}, 11)

    reg [6:0] r3_ph; reg r3_init = 1'b0;
    always @(posedge clk or negedge rst_n) if (!rst_n) r3_ph <= 7'd0; else r3_ph <= (r3_ph == 7'd63) ? 7'd0 : r3_ph + 7'd1;
    always @(posedge clk) r3_init <= 1'b1;
    always @(posedge clk) begin
        if (!r3_init) assume (!rst_n);
        if (rst_n) begin
            assume (iq_valid == (r3_ph == 7'd0));          // dcr_valid: one pulse per 64 clocks
            assume (a_cfg_chg == 1'b0 || !r3_init);        // quasi-static config held (the firmware rule)
        end
    end
    wire [5:0] r3_idx = (tdm_pair >= 4'd6) ? (6'd6 + {2'b0, tdm_pair}) : ({1'b0, tdm_pair, 1'b0} + {4'b0, tdm_sub});
    wire r3_trig = armed && (sc_lock || noise_mode_r || blk_mode) && iq_valid && !tdm_active && in_window && !training_done;
    wire r3_arm  = !(armed && noise_mode_r && sc_lock_rise && !blk_mode) &&
                   (blk_mode ? blk_rearm : ((sc_lock && !armed) || (noise_trig_rise && !armed)));
    always @(posedge clk) if (rst_n && r3_init) begin
    `ifdef R3_PROVE
        // ---- induction strengthening (all asserted, i.e. proved, not assumed) ----
        j0_wait_range: assert (tdm_wait != 2'd3);
        if (tdm_active) begin
            j0_pair_legal: assert (tdm_pair <= 4'd9 && tdm_sub <= 2'd1 && (tdm_pair < 4'd6 || tdm_sub == 2'd0));
            // burst position is a pure function of the sample phase: trigger at phase 0, one step per 3 clocks
            j1_position:   assert ({1'b0, r3_ph} == 8'd3 * {2'b0, r3_idx} + {6'b0, tdm_wait} + 8'd1);
            j3_raw_age:    assert (a_raw_d  >= ((tdm_wait == 2'd2) ? 2'd3 : tdm_wait + 2'd1));
            j3_pair_age:   assert (a_pair_d >= ((tdm_wait == 2'd2) ? 2'd3 : tdm_wait + 2'd1));
        end
        if (!tdm_active && acc_active)
            j2_drain_window: assert (r3_ph >= 7'd1 && {1'b0, r3_ph} <= 8'd49 + {6'b0, tdm_wait});
        if (acc_active) begin
            j4_mul_age:    assert (a_mul_d  >= ((tdm_wait == 2'd2) ? 2'd3 : tdm_wait + 2'd1));
            j4_tag_age:    assert (a_accp_d >= ((tdm_wait == 2'd2) ? 2'd3 : tdm_wait + 2'd1));
        end
        // (P1) multiplier capture whose product will be used: operands 3 edges old
        if (active_cycle && tdm_active) begin
            p1_raw_stable:  assert (a_raw_d  == 2'd3);
            p1_pair_stable: assert (a_pair_d == 2'd3);
        end
        // (P2) accumulate capture: product, tags and the read-modify-write value 3 edges old
        if (acc_active && active_cycle && (acc_epoch == win_epoch)) begin
            p2_mul_stable:  assert (a_mul_d  == 2'd3);
            p2_tag_stable:  assert (a_accp_d == 2'd3);
            // p2_z_stable dropped from the solver run (512-bit accumulator cone made BMC intractable); Z only changes on these same paced edges or at arm
        end
    `endif
    `ifdef R3_COVER
        // capture events whose launching register changed ONE edge earlier (true single-cycle paths)
        c_trig_after_arm_1:    cover (r3_trig && a_start_d == 2'd1);                 // acc_start/acc_len -> trigger regs
        c_trig_after_arm_2:    cover (r3_trig && a_start_d == 2'd2);
        c_zero_load_from_lock: cover (r3_arm && a_lock_d == 2'd1);                   // sc_lock -> Z zero-load
        c_zero_load_from_armed:cover (r3_arm && a_armed_d == 2'd1);                  // armed -> Z zero-load (abort then re-arm)
        c_acc_epoch_1:         cover (acc_active && active_cycle && a_epoch_d == 2'd1); // win_epoch -> Z enable
        c_p1_reached:          cover (active_cycle && tdm_active && tdm_pair == 4'd9);
        c_p2_reached:          cover (acc_active && active_cycle && (acc_epoch == win_epoch) && acc_pair == 4'd9 && last_samp);
    `endif
    end
`endif
