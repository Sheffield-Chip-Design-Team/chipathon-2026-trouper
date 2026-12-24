`default_nettype none
module rb_fv (
    input wire clk, input wire clk_en, input wire rst_n,
    input wire [7:0] addr, input wire [7:0] wdata, input wire we,
    input wire packet_active, input wire w_valid_rb,
    input wire [7:0] irq_set, input wire noise_trig_rejected,
    input wire [1:0] active_mode_rb, input wire [3:0] active_antenna_en_rb, input wire [2:0] packet_phase,
    input wire training_done_rb, w_pending_rb, w_missed_rb, w_commit_late_rb, training_armed,
    input wire [7:0] psram_status_rb, input wire psram_dbg_busy, input wire [7:0] psram_dbg_data,
    input wire [1:0] dbg_pad_value
);
    (* anyconst *) reg [7:0] A;
    wire [7:0] pk;
    wire [1:0] mimo_mode; wire [3:0] antenna_en, sf_cfg; wire bw_sel; wire [1:0] sc_ant_sel; wire sc_filt, array_sync_en;
    wire [15:0] sc_thr; wire [1:0] sc_hits_req; wire [7:0] pkt_timeout_syms; wire w_commit_pulse;
    wire [2:0] comb_post_gain_shift; wire [1:0] remod_backoff_shift; wire [127:0] w_shadow; wire [3:0] psram_ctrl;
    wire [22:0] psram_dbg_addr; wire psram_dbg_auto_inc, psram_dbg_rd_trig, psram_dbg_wr_trig; wire [3:0] psram_rd_trim;
    wire [7:0] dbg_ctrl0, dbg_ctrl1, irq_status_dbg, bringup_ctrl, bringup_ampl;
    wire sc_force_lock, rx_hold, noise_trig; wire [3:0] tacc_window_syms; wire blind_en, tacc_filt;
    wire [15:0] replay_delay_samples; wire [1:0] replay_backdate_syms; wire irq_out;
    reg_bank dut (.clk(clk), .clk_en(clk_en), .rst_n(rst_n), .addr(addr), .raddr(A), .wdata(wdata), .we(we), .re(1'b0),
        .rdata(), .peek_rdata(pk), .ready(),
        .active_mode_rb(active_mode_rb), .active_antenna_en_rb(active_antenna_en_rb), .packet_active(packet_active),
        .packet_phase(packet_phase), .training_done_rb(training_done_rb), .w_pending_rb(w_pending_rb), .w_valid_rb(w_valid_rb),
        .w_missed_rb(w_missed_rb), .w_commit_late_rb(w_commit_late_rb), .irq_set(irq_set), .sc_stat(16'd0),
        .training_armed(training_armed), .noise_trig_rejected(noise_trig_rejected), .n_acc(18'd0),
        .zpair_i0(0), .zpair_q0(0), .zpair_i1(0), .zpair_q1(0), .zpair_i2(0), .zpair_q2(0), .zpair_i3(0), .zpair_q3(0),
        .zpair_i4(0), .zpair_q4(0), .zpair_i5(0), .zpair_q5(0), .zdiag_0(0), .zdiag_1(0), .zdiag_2(0), .zdiag_3(0),
        .sc_hit_dbg(1'b0), .sc_hit_count_dbg(2'd0), .sc_lock_dbg(1'b0), .sc_first_hit_dbg(0), .sc_lock_snap_dbg(0),
        .psram_status_rb(psram_status_rb), .psram_dbg_busy(psram_dbg_busy), .psram_dbg_data(psram_dbg_data),
        .mimo_mode(mimo_mode), .antenna_en(antenna_en), .sf_cfg(sf_cfg), .bw_sel(bw_sel), .sc_ant_sel(sc_ant_sel), .sc_filt(sc_filt),
        .array_sync_en(array_sync_en), .sc_thr(sc_thr), .sc_hits_req(sc_hits_req), .pkt_timeout_syms(pkt_timeout_syms),
        .w_commit_pulse(w_commit_pulse), .comb_post_gain_shift(comb_post_gain_shift), .remod_backoff_shift(remod_backoff_shift),
        .w_shadow(w_shadow), .psram_ctrl(psram_ctrl), .psram_dbg_addr(psram_dbg_addr), .psram_dbg_auto_inc(psram_dbg_auto_inc),
        .psram_dbg_rd_trig(psram_dbg_rd_trig), .psram_dbg_wr_trig(psram_dbg_wr_trig), .psram_rd_trim(psram_rd_trim),
        .dbg_ctrl0(dbg_ctrl0), .dbg_ctrl1(dbg_ctrl1), .dbg_pad_value(dbg_pad_value), .irq_status_dbg(irq_status_dbg),
        .bringup_ctrl(bringup_ctrl), .bringup_ampl(bringup_ampl), .sc_force_lock(sc_force_lock), .rx_hold(rx_hold),
        .noise_trig(noise_trig), .tacc_window_syms(tacc_window_syms), .blind_en(blind_en), .tacc_filt(tacc_filt),
        .replay_delay_samples(replay_delay_samples), .replay_backdate_syms(replay_backdate_syms), .irq_out(irq_out));

    initial assume (!rst_n);

    // ---- spec tables, written from planning/Register Map.md ----
    function [7:0] smask(input [7:0] a);   // bits that are plain storage
        casez (a)
            8'h04, 8'h06, 8'h0B, 8'h0C, 8'h0D, 8'h11, 8'h72, 8'h73, 8'h77, 8'h78: smask = 8'hFF;
            8'h08: smask = 8'hF3;  8'h09: smask = 8'hFF;  8'h0A: smask = 8'hFF;  8'h0E: smask = 8'hFF;
            8'h0F: smask = 8'hFF;  8'h10: smask = 8'hFF;  8'h18: smask = 8'hFF;  8'h1A: smask = 8'hFD;
            8'h1B: smask = 8'hFF;  8'h27: smask = 8'hFF;  8'h3?: smask = 8'hFF;
            8'h70: smask = 8'hFD;  8'h74: smask = 8'hFF;  8'h75: smask = 8'h7E;
            8'h7A: smask = 8'hFF;  8'h7B: smask = 8'hFF;
            default: smask = 8'h00;
        endcase
    endfunction
    function [7:0] rstv(input [7:0] a);
        case (a)
            8'h08: rstv = 8'hF0; 8'h09: rstv = 8'h07; 8'h0B: rstv = 8'h50; 8'h0C: rstv = 8'h01; 8'h0E: rstv = 8'h02;
            8'h0F: rstv = 8'h10; 8'h1A: rstv = 8'h01; 8'h27: rstv = 8'h08; 8'h77: rstv = 8'hDC; 8'h78: rstv = 8'h05;
            8'h7B: rstv = 8'h01; default: rstv = 8'h00;
        endcase
    endfunction
    // value stored by an accepted write
    function [7:0] wval(input [7:0] a, input [7:0] d, input [7:0] old, input pa);
        casez (a)
            8'h08: wval = d & 8'hF1;  8'h09: wval = d & 8'h0F;  8'h0A: wval = d & 8'h01;  8'h0E: wval = d & 8'h03;
            8'h0F: wval = d & 8'h37;  8'h10: wval = d & 8'h07;  8'h18: wval = d & 8'h01;  8'h1A: wval = d & 8'h01;
            8'h1B: wval = d & 8'h07;  8'h27: wval = {2'b00, d[5:4], (d[3:0] < 4'd8) ? 4'd8 : d[3:0]};
            8'h70: wval = {4'h0, d[3], 2'b00, pa ? old[0] : d[0]};
            8'h74: wval = d & 8'h7F;  8'h75: wval = d & 8'h02;  8'h7A: wval = d & 8'h0F;  8'h7B: wval = d & 8'h03;
            default: wval = d;
        endcase
    endfunction
    function gate(input [7:0] a, input pa, input hold, input wv, input bl);
        casez (a)
            8'h09, 8'h0A, 8'h0B, 8'h0E, 8'h10, 8'h11, 8'h18, 8'h1B, 8'h27: gate = hold && !pa;
            8'h04, 8'h06, 8'h77, 8'h78, 8'h7A, 8'h7B: gate = !pa;
            8'h3?: gate = !wv || bl;
            default: gate = 1'b1;
        endcase
    endfunction

    reg past, rstn_q, wr_q, pa_q, hold_q, wv_q, bl_q, cken_q, we_q; reg [7:0] pk_q, wd_q, ad_q, irq_q, irqset_q;
    initial past = 0;
    always @(posedge clk) begin
        past <= 1; rstn_q <= rst_n; pk_q <= pk; wd_q <= wdata; ad_q <= addr; cken_q <= clk_en; we_q <= we;
        wr_q <= we && clk_en && (addr == A); pa_q <= packet_active; hold_q <= rx_hold; wv_q <= w_valid_rb; bl_q <= blind_en;
        irq_q <= irq_status_dbg; irqset_q <= irq_set;
    end
    wire wrq_any = we_q && cken_q;
    wire [7:0] m = smask(A);

    always @(posedge clk) if (past) begin
        // reset values
        if (!rstn_q) begin
            r_reset: assert ((pk & m) == (rstv(A) & m));
            r_reset_irq: assert (irq_status_dbg == 8'h00 && !irq_out);
            r_reset_hold: assert (rx_hold && !blind_en && psram_ctrl == 4'h0 && sf_cfg == 4'd7 && !bw_sel);
        end
        if (rst_n && rstn_q) begin
            // write-readback, gate, and frame (no other write / no clk_en changes it)
            if (wr_q && gate(A, pa_q, hold_q, wv_q, bl_q))
                r_write: assert ((pk & m) == (wval(A, wd_q, pk_q, pa_q) & m));
            else
                r_frame: assert ((pk & m) == (pk_q & m));
            // W1P strobes: exactly the accepted write of a 1, one clk_en period
            if (cken_q) begin
                r_w1p_commit: assert (w_commit_pulse    == (we_q && ad_q == 8'h1E && wd_q[0]));
                r_w1p_clr:    assert (psram_ctrl[1]     == (we_q && ad_q == 8'h70 && wd_q[1]));
                r_w1p_rd:     assert (psram_dbg_rd_trig == (we_q && ad_q == 8'h75 && wd_q[0]));
                r_w1p_wr:     assert (psram_dbg_wr_trig == (we_q && ad_q == 8'h75 && wd_q[2]));
                r_w1p_force:  assert (sc_force_lock     == (we_q && ad_q == 8'h19 && wd_q[0] && !pa_q));
                r_w1p_noise:  assert (noise_trig        == (we_q && ad_q == 8'h1F && wd_q[0]));
                r_irq: assert (irq_status_dbg == ((we_q && ad_q == 8'h03) ? ((irq_q & ~wd_q) | irqset_q) : (irq_q | irqset_q)));
            end else
                r_irq_hold: assert (irq_status_dbg == irq_q);
            r_irq_out: assert (irq_out == (irq_status_dbg != 8'h00));
            r_mode1: assert (mimo_mode[1] == 1'b0);
        end
        // read map: constants, status, and that each config output IS what reads back
        if (rst_n) begin
            case (A)
                8'h00: r_id:  assert (pk == 8'hA7);
                8'h01: r_rev: assert (pk == 8'h01);
                8'h02: r_irqrd: assert (pk == irq_status_dbg);
                8'h05: r_05: assert (pk == {6'h0, dbg_pad_value});
                8'h04: r_o04: assert (pk == dbg_ctrl0);
                8'h06: r_o06: assert (pk == dbg_ctrl1);
                8'h08: r_o08: assert (pk == {antenna_en, 2'b00, mimo_mode});
                8'h09: r_o09: assert (pk == {4'h0, sf_cfg});
                8'h0A: r_o0a: assert (pk == {7'h0, bw_sel});
                8'h0B: r_o0b: assert (pk == pkt_timeout_syms);
                8'h0C: r_o0c: assert (pk == sc_thr[15:8]);
                8'h0D: r_o0d: assert (pk == sc_thr[7:0]);
                8'h0E: r_o0e: assert (pk == {6'h0, sc_hits_req});
                8'h0F: r_o0f: assert (pk == {2'h0, remod_backoff_shift, 1'b0, comb_post_gain_shift});
                8'h10: r_o10: assert (pk == bringup_ctrl);
                8'h11: r_o11: assert (pk == bringup_ampl);
                8'h18: r_o18: assert (pk == {7'h0, array_sync_en});
                8'h1A: r_o1a: assert (pk[0] == rx_hold && pk[7:2] == 6'h0);
                8'h1B: r_o1b: assert (pk == {5'h0, sc_filt, sc_ant_sel});
                8'h1C: r_o1c: assert (pk == {w_missed_rb, w_valid_rb, w_pending_rb, training_done_rb, packet_phase, packet_active});
                8'h1D: r_o1d: assert (pk == {active_antenna_en_rb, 2'h0, active_mode_rb});
                8'h20: r_o20: assert (pk == {6'h0, training_armed, training_done_rb});
                8'h27: r_o27: assert (pk == {2'h0, tacc_filt, blind_en, tacc_window_syms} && tacc_window_syms >= 4'd8);
                8'h70: r_o70: assert (pk == {4'h0, psram_ctrl[3], 1'b0, psram_ctrl[1:0]});
                8'h71: r_o71: assert (pk == psram_status_rb);
                8'h72: r_o72: assert (pk == psram_dbg_addr[7:0]);
                8'h73: r_o73: assert (pk == psram_dbg_addr[15:8]);
                8'h74: r_o74: assert (pk == {1'b0, psram_dbg_addr[22:16]});
                8'h75: r_o75: assert (pk == {psram_dbg_busy, 5'h0, psram_dbg_auto_inc, 1'b0});
                8'h76: r_o76: assert (pk == (psram_dbg_busy ? 8'h00 : psram_dbg_data));
                8'h77: r_o77: assert (pk == replay_delay_samples[7:0]);
                8'h78: r_o78: assert (pk == replay_delay_samples[15:8]);
                8'h7A: r_o7a: assert (pk == {4'h0, psram_rd_trim});
                8'h7B: r_o7b: assert (pk == {6'h0, replay_backdate_syms});
                8'h03, 8'h07, 8'h12, 8'h13, 8'h14, 8'h15, 8'h16, 8'h17, 8'h19, 8'h79, 8'h7C, 8'h7D, 8'h7E, 8'h7F:
                       r_rsvd: assert (pk == 8'h00);
                default: if (A[7]) r_hi: assert (pk == 8'h00);
            endcase
            if (A[7:4] == 4'h3) r_wsh: assert (pk == w_shadow[127 - 8*A[3:0] -: 8]);
        end
        c_wr:   cover (rst_n && rstn_q && wr_q && gate(A, pa_q, hold_q, wv_q, bl_q) && A == 8'h27 && pk == 8'h3F);
        c_rej:  cover (rst_n && rstn_q && wr_q && !gate(A, pa_q, hold_q, wv_q, bl_q) && A == 8'h09);
    end
endmodule
