`default_nettype none
// packet_ctrl_fsm + psram_buf_ctrl + the trouper_top.v glue between them (lines 550-553, 1255-1261)
module glue_fv (
    input wire clk, input wire rst_n,
    input wire sc_lock, input wire [31:0] timing_ref, input wire training_done, input wire W_commit,
    input wire [3:0] sf, input wire bw_sel, input wire [7:0] pkt_timeout_syms, input wire [3:0] tacc_window_syms,
    input wire psram_en_w, input wire [15:0] replay_delay, input wire [1:0] backdate,
    input wire [63:0] iq, input wire [3:0] sio_in
);
    initial assume (!rst_n);
    always @(posedge clk) if (past) assume (rst_n);          // single reset at t=0
    reg past; initial past = 0; always @(posedge clk) past <= 1;
    // dcr_valid: exactly one pulse per 64 clocks, free phase
    (* anyconst *) reg [5:0] ph0;
    reg [5:0] ph; always @(posedge clk or negedge rst_n) if (!rst_n) ph <= ph0; else ph <= ph + 6'd1;
    wire dcr_valid = rst_n && (ph == 6'd0);
    reg [31:0] iq_samp_cnt;
    always @(posedge clk or negedge rst_n) if (!rst_n) iq_samp_cnt <= 0; else if (dcr_valid) iq_samp_cnt <= iq_samp_cnt + 1;
    wire [1:0] sample_shift = bw_sel ? 2'd2 : 2'd1;
    wire packet_active, packet_active_ps;
    // reg_bank gating of PSRAM_EN (0x70[0]) and static config while a packet is active
    reg psram_en; reg [3:0] sf_r; reg bw_r;
    always @(posedge clk or negedge rst_n) if (!rst_n) begin psram_en <= 0; end else if (!packet_active) psram_en <= psram_en_w;
    always @(posedge clk) begin assume (sf >= 7 && sf <= 12); if (past) assume ($stable(sf) && $stable(bw_sel) && $stable(replay_delay) && $stable(backdate) && $stable(pkt_timeout_syms) && $stable(tacc_window_syms)); end
    reg packet_active_r, packet_done_pulse;
    always @(posedge clk or negedge rst_n) if (!rst_n) packet_active_r <= 0; else packet_active_r <= packet_active;
    always @(posedge clk or negedge rst_n) if (!rst_n) packet_done_pulse <= 0; else packet_done_pulse <= packet_active_r && !packet_active;
    // sc_detector contract: sc_lock is a level, cleared by sc_clr = packet_done_pulse | (packet_active && !sc_lock)
    reg sc_lock_q; always @(posedge clk or negedge rst_n) if (!rst_n) sc_lock_q <= 0; else sc_lock_q <= sc_lock;
    always @(posedge clk) if (rst_n) begin
        if (sc_lock_q && !packet_done_pulse) assume (sc_lock);          // held until packet end
        if (packet_done_pulse || (packet_active && !sc_lock_q)) assume (!sc_lock || sc_lock_q);
        if (sc_lock && !sc_lock_q) assume ((iq_samp_cnt - timing_ref) <= 32'd131072);
    end
    packet_ctrl_fsm u_f (.clk(clk), .rst_n(rst_n), .sample_count(iq_samp_cnt), .iq_tick(dcr_valid), .sf(sf), .sample_shift(sample_shift),
        .sc_lock(sc_lock), .timing_ref(timing_ref), .training_done(training_done), .W_commit(W_commit), .mode_shadow(2'd0),
        .antenna_en_shadow(4'hF), .pkt_timeout_syms(pkt_timeout_syms), .tacc_window_syms(tacc_window_syms),
        .W_valid_set(), .W_valid(), .W_missed_packet(), .W_missed_q(), .packet_phase(), .packet_active(packet_active),
        .packet_active_ps(packet_active_ps), .active_mode(), .active_antenna_en());
    wire ce_n, sck_en, buf_active, replay_active, overflow, sample_skip, replay_missed; wire [3:0] sio_oe, sio_out; wire [2:0] st;
    psram_buf_ctrl u_p (.clk_32m(clk), .rst_n(rst_n), .psram_en(psram_en), .init_start(psram_en), .qspi_owner(1'b0), .sf(sf),
        .sample_shift(sample_shift), .sc_ant_sel(2'd0),
        .iq_i0(iq[7:0]), .iq_i1(iq[15:8]), .iq_i2(iq[23:16]), .iq_i3(iq[31:24]), .iq_q0(iq[39:32]), .iq_q1(iq[47:40]), .iq_q2(iq[55:48]), .iq_q3(iq[63:56]),
        .iq_valid(dcr_valid), .sc_lock(sc_lock), .timing_ref(timing_ref), .iq_sample_cnt(iq_samp_cnt), .training_done(training_done),
        .replay_delay_samples(replay_delay), .replay_backdate_syms(backdate), .W_commit(W_commit), .packet_end(packet_done_pulse),
        .packet_active(packet_active_ps), .blind_en(1'b0), .clr_err(1'b0), .sck(), .sck_en_o(sck_en), .ce_n(ce_n), .sio_out(sio_out),
        .sio_in(sio_in), .sio_oe(sio_oe), .cur_i0(), .cur_q0(), .del_i0(), .del_q0(), .del_valid(),
        .rpl_i0(), .rpl_i1(), .rpl_i2(), .rpl_i3(), .rpl_q0(), .rpl_q1(), .rpl_q2(), .rpl_q3(), .rpl_valid(),
        .buf_active(buf_active), .replay_active(replay_active), .qe_init_done(), .replay_missed(replay_missed), .w_commit_late(),
        .overflow(overflow), .sample_skip(sample_skip), .state_dbg(st), .del_rdy_dbg(), .dbg_addr(23'd0), .dbg_auto_inc(1'b0),
        .dbg_rd_trig(1'b0), .dbg_data_pop(1'b0), .dbg_busy(), .dbg_data(), .dbg_wdata(8'd0), .dbg_wdata_push(1'b0), .dbg_wr_trig(1'b0),
        .rd_wait_trim(4'd0));
    // observers
    reg [6:0] low_cnt, sck_cnt; reg ce_q, ra_q, ba_q, pa_q, pa_q2;
    always @(posedge clk or negedge rst_n) if (!rst_n) begin low_cnt <= 0; sck_cnt <= 0; ce_q <= 1; ra_q <= 0; ba_q <= 0; pa_q <= 0; pa_q2 <= 0; end else begin
        ce_q <= ce_n; ra_q <= replay_active; ba_q <= buf_active; pa_q <= packet_active; pa_q2 <= pa_q;
        low_cnt <= ce_n ? 7'd0 : low_cnt + 7'd1;
        sck_cnt <= ce_n ? 7'd0 : sck_cnt + {6'd0, sck_en};
    end
    wire burst_end = ce_n && !ce_q;           // CE# just rose; sck_cnt = SCK pulses inside the burst
    wire in_replay_q = ra_q;
    always @(posedge clk) if (rst_n && past) begin
        // (1) buf_active implies packet_active: false on the real glue for 2 clocks at packet end (issue #74)
`ifdef STRICT
        g_buf_active_implies_packet_active: assert (!buf_active || packet_active);
`endif
        // (1b) the form both PSRAM proofs assume (m_buf_active_implies_packet_active): at most 2 clocks late
`ifdef RELAXED
        g_buf_active_within_2: assert (!buf_active || packet_active || pa_q || pa_q2);
`endif
        // (2) every CE#-low burst outside QE init carries a legal SCK count (write 24, del-read 20, replay-read 32).
        // False when packet end cuts a replay read (issue #74).
`ifdef BURST
        if (burst_end && st != 3'd1 && st != 3'd0)
            g_burst_len_legal: assert (sck_cnt == 7'd24 || sck_cnt == 7'd20 || sck_cnt == 7'd32);
`endif
        c_abort_any:  cover (burst_end && ra_q && !replay_active);                 // packet end cut a burst
        c_abort_data: cover (burst_end && ra_q && !replay_active && sck_cnt >= 7'd9 && sck_cnt < 7'd24);
        c_replay_done: cover (burst_end && sck_cnt == 7'd32);
    end
endmodule
