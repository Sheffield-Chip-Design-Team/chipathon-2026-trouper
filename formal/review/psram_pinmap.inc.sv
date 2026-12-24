    // ---- 2026-12 gap review: complete CE#/SIO-OE map, no environment assumptions (all inputs free, incl. blind_en, qspi_owner, rd_wait_trim) ----
    initial assume (!rst_n);
    wire f_kN = !dbg_mode, f_kW = dbg_mode && dbg_wr_mode, f_kR = dbg_mode && !dbg_wr_mode;
    wire f_run = (state == S_WRITE || state == S_REPLAY);
    wire f_rpl = (state == S_REPLAY);
    wire [5:0] f_last = f_rpl ? 6'd58 : 6'd46;
    // expected pin state as a pure function of (state, kind, sub)
    wire f_drv = qpi_busy && ( (f_rpl || f_kN) ? ((sub >= 6'd1 && sub <= 6'd25) || (sub >= 6'd27 && sub <= 6'd34))
                             : f_kW            ?  (sub >= 6'd1 && sub <= 6'd25)
                             :                    (sub >= 6'd1 && sub <= 6'd8) );
    wire f_cel = qpi_busy && ( (f_rpl || f_kN) ? ((sub >= 6'd1 && sub <= 6'd25) || (sub >= 6'd27 && sub <= f_last) || sub == 6'd63)
                             : f_kW            ?  (sub >= 6'd1 && sub <= 6'd25)
                             :                   ((sub >= 6'd1 && sub <= 6'd32) || sub == 6'd63) );
    wire f_samp = qpi_busy && ( (f_rpl)        ? (sub >= 6'd42 && sub <= 6'd57)
                              : f_kN           ? (sub >= 6'd42 && sub <= 6'd45)
                              : f_kR           ? (sub >= 6'd16 && sub <= 6'd31) : 1'b0 );
    always @(posedge clk_32m) if (rst_n) begin
        if (f_run) begin
            n_sub_legal: assert (!qpi_busy || ((f_rpl || f_kN) ? (sub <= f_last || sub == 6'd63)
                                              : f_kW ? (sub <= 6'd25) : (sub <= 6'd32 || sub == 6'd63)));
            n_oe_map:    assert (sio_oe == (f_drv ? 4'hF : 4'h0));
            n_ce_map:    assert (ce_n == !f_cel);
            if (f_samp) n_sample_released: assert (sio_oe == 4'd0 && !ce_n);
        end
        if (state == S_UNINIT || state == S_QE_INIT) n_init_idle: assert (!qpi_busy);
        if (state == S_UNINIT) n_uninit_quiet: assert (ce_n);
        n_state_legal: assert (state <= S_REPLAY);
    end
