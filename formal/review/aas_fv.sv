`default_nettype none
module aas_fv (input wire clk, rst_n, en, llp, lll, pa, pd, hold, acq);
    wire oe, plp;
    array_acq_sync dut (.clk(clk), .rst_n(rst_n), .array_sync_en(en), .local_lock_pulse(llp), .local_lock_level(lll),
        .packet_active(pa), .packet_done(pd), .rx_hold(hold), .acq_n_async(acq), .drive_oe(oe), .peer_lock_pulse(plp));
    initial assume (!rst_n);
    reg past, rq, en_q, llp_q, lll_q, pa_q, pd_q, hold_q, oe_q, plp_q; reg [3:0] a; reg seen_hi; reg [2:0] up; always @(posedge clk) if (!rst_n) up <= 0; else if (up != 4) up <= up + 1;
    initial past = 0;
    always @(posedge clk) begin past <= 1; rq <= rst_n; en_q <= en; llp_q <= llp; lll_q <= lll; pa_q <= pa; pd_q <= pd; hold_q <= hold;
        oe_q <= oe; plp_q <= plp; a <= {a[2:0], acq}; end
    // line seen released (after 2-FF sync) since the last packet_done / rx_hold / reset
    always @(posedge clk) if (!rst_n) seen_hi <= 0; else if (pd || hold) seen_hi <= 0; else if (a[1] && rq) seen_hi <= 1;
    // the same with the synchroniser's reset value: the line counts as released after a reset
    reg [1:0] m; reg idle, idle_q;
    always @(posedge clk or negedge rst_n) if (!rst_n) begin m <= 2'b11; idle <= 0; idle_q <= 0; end
        else begin m <= {m[0], acq}; idle <= (pd || hold) ? 1'b0 : (idle || m[1]); idle_q <= idle; end
    always @(posedge clk) if (past && rst_n && rq) begin
        if (oe && !oe_q) p_drive_cause: assert (llp_q && en_q && !hold_q && !pa_q && !pd_q);
        if (pd_q || hold_q || !en_q) p_release: assert (!oe);
        if (oe_q && !(pd_q || hold_q || !en_q)) p_drive_held: assert (oe);
        if (plp) begin
            p_peer_cause:   assert (en_q && !hold_q && !pa_q && !lll_q && !llp_q);
            p_peer_oneshot: assert (!plp_q);
            p_peer_idle:    assert (idle_q);   // the line was seen released since the last packet or hold
            if (up == 3'd4) p_peer_edge: assert (a[3:2] == 2'b10);
            else p_peer_edge_rst: assert (a[2] == 1'b0 && hold_q == 1'b0);   // a synchronised 1->0 on the pad
        end
        c_peer: cover (plp); c_drive: cover (oe && !oe_q);
    end
    always @(posedge clk) if (past && !rq) p_rst: assert (!oe && !plp);
endmodule
