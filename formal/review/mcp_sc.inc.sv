// Multicycle operand-age checker (2026-12 gap review): pasted into a generated copy of the RTL by run.sh.
`ifdef R3FORMAL
    `define R3_AGE(nm, sig, W) \
        reg [W-1:0] nm``_q; reg [1:0] nm``_dr; \
        wire nm``_chg = (sig != nm``_q); \
        wire [1:0] nm``_d = nm``_chg ? 2'd1 : nm``_dr; \
        always @(posedge clk or negedge rst_n) \
            if (!rst_n) begin nm``_q <= {W{1'b0}}; nm``_dr <= 2'd3; end \
            else begin nm``_q <= sig; nm``_dr <= (nm``_d == 2'd3) ? 2'd3 : nm``_d + 2'd1; end
    `R3_AGE(a_op,  {tdm_a_r, tdm_b_r}, 16)
    `R3_AGE(a_mr,  tdm_mul_r, 16)
    `R3_AGE(a_acc, {acc_ci0, acc_cq0, acc_E0cur, acc_E0del}, 128)
    `R3_AGE(a_sc,  sample_count, 32)
    `R3_AGE(a_mark, eval_sample_mark, 32)
    `R3_AGE(a_thr, sc_thr, 16)
    `R3_AGE(a_cfg, {sf, sample_shift, filt_en, sc_hits_req}, 9)
    reg [6:0] r3_ph; reg r3_init = 1'b0;
    always @(posedge clk or negedge rst_n) if (!rst_n) r3_ph <= 7'd0; else r3_ph <= (r3_ph == 7'd63) ? 7'd0 : r3_ph + 7'd1;
    always @(posedge clk) r3_init <= 1'b1;
    wire r3_cap = tdm_busy && (tdm_wait == TDM_WAIT);
    always @(posedge clk) begin
        if (!r3_init) assume (!rst_n);
        if (rst_n) begin
            assume (iq_valid == (r3_ph == 7'd0));
            assume (a_cfg_chg == 1'b0 || !r3_init);
        end
        if (rst_n && r3_init) begin
        `ifdef R3_PROVE
            j_wait_range: assert (tdm_wait != 2'd3);
            if (tdm_busy) begin
                j_op_age:  assert (a_op_d  >= ((tdm_wait == 2'd2) ? 2'd3 : tdm_wait + 2'd1));
                j_mr_age:  assert (a_mr_d  >= ((tdm_wait == 2'd2) ? 2'd3 : tdm_wait + 2'd1));
                j_acc_age: assert (a_acc_d >= ((tdm_wait == 2'd2) ? 2'd3 : tdm_wait + 2'd1));
            end
            if (r3_cap) begin
                p_tdm_operands_3: assert (a_op_d == 2'd3);
                if (tdm_step[0]) p_tdm_mulr_3: assert (a_mr_d == 2'd3);
                if (tdm_step[0]) p_tdm_acc_3:  assert (a_acc_d == 2'd3);
            end
        `endif
        `ifdef R3_BMCONLY
            if (metric_valid_pulse && !sc_lock && eval_hit) p_mark_3: assert (a_mark_d == 2'd3);   // eval_sample_mark -> timing_ref (bounded only)
        `endif
        `ifdef R3_COVER
            c_sync_lock_count_1:  cover (sc_lock_sync && !sc_lock && !sc_clr && a_sc_d == 2'd1);   // sample_count -> timing_ref single-cycle
            c_force_lock_count_1: cover (sc_lock_force && !sc_lock && !sc_clr && a_sc_d == 2'd1);
            c_thr_at_mul_start_1: cover (mul_start && eval_step == 4'd3 && a_thr_d == 2'd1);       // SC_THR (ungated reg) -> serial-mult operand latch
            c_cap_reached: cover (r3_cap && tdm_step == 4'd7);
        `endif
        end
    end
`endif
