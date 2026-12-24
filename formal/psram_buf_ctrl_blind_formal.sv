// psram_buf_ctrl_blind_formal.sv
// Blind-mode (BLIND_EN, reg 0x27[4]) properties of psram_buf_ctrl's
// continuous fixed-delay replay. Instantiated from inside psram_buf_ctrl.v
// under `ifdef FORMAL / `ifdef BLIND_FORMAL (same no-bind pattern as
// psram_buf_ctrl_formal.sv). blind_en is a FREE input here: it may rise or
// fall at any cycle, and the packet path (sc_lock / packet_end) stays free
// too, so the proof also covers blind/packet interaction.
//
// Run: cd formal && sby -f psram_buf_ctrl_blind.sby   (run_formal_both.sh)
module psram_buf_ctrl_blind_formal (
    input  wire        clk_32m,
    input  wire        rst_n,
    input  wire        psram_en,
    input  wire        qspi_owner,
    input  wire        packet_active,
    input  wire [3:0]  sf,
    input  wire [1:0]  sample_shift,
    input  wire        sc_lock,
    input  wire        sc_lock_prev,
    input  wire        buf_base_valid,
    input  wire        blind_en,
    input  wire        blind_r,
    input  wire [22:0] blind_off,
    input  wire [2:0]  state,
    input  wire [22:0] wr_ptr,
    input  wire [22:0] rd_ptr,
    input  wire        buf_active,
    input  wire        replay_active,
    input  wire        qe_init_done,
    input  wire        qpi_busy,
    input  wire [5:0]  sub,
    input  wire        overflow
);
    localparam S_WRITE  = 3'd2;
    localparam S_REPLAY = 3'd3;

    // ---- Environment (same facts as psram_buf_ctrl_formal.sv) ----
    initial assume (!rst_n);

    reg psram_en_q;
    // Issue #74: packet_active may fall up to 2 clocks before buf_active.
    reg packet_active_q1, packet_active_q2;
    always @(posedge clk_32m or negedge rst_n)
        if (!rst_n) {packet_active_q2, packet_active_q1} <= 2'b00;
        else        {packet_active_q2, packet_active_q1} <= {packet_active_q1, packet_active};

    always @(posedge clk_32m or negedge rst_n)
        if (!rst_n) psram_en_q <= 1'b0; else psram_en_q <= psram_en;

    always @(posedge clk_32m)
        if (rst_n) begin
            m_sf_valid_range: assume (sf >= 4'd7 && sf <= 4'd12);
            m_sample_shift_valid_range: assume (sample_shift == 2'd1 || sample_shift == 2'd2);
            if (buf_active)     m_buf_active_implies_packet_active: assume (packet_active || packet_active_q1 || packet_active_q2);
            if (packet_active)  m_psram_en_stable_in_packet: assume (psram_en == psram_en_q);
            if (buf_base_valid) m_sc_lock_level_held: assume (!(sc_lock && !sc_lock_prev));
            // Blind mode needs a non-zero delay (Register Map 0x77/0x78):
            // REPLAY_DELAY=0 makes rd_ptr == wr_ptr, which is the overflow
            // condition by construction, not a design fault.
            m_blind_delay_nonzero: assume (blind_off != 23'd0);
        end

    // ---- Trackers ----
    reg        rst_seen2, overflow_q, rst_seen, blind_q, blind_en_q, buf_active_q, psram_en_qq, qe_q, owner_q, busy_q;
    reg [22:0] off_q, off_d;
    always @(posedge clk_32m or negedge rst_n)
        if (!rst_n) begin
            rst_seen2 <= 1'b0; overflow_q <= 1'b0; rst_seen <= 1'b0; blind_q <= 1'b0; blind_en_q <= 1'b0; buf_active_q <= 1'b0;
            psram_en_qq <= 1'b0; qe_q <= 1'b0; owner_q <= 1'b0; busy_q <= 1'b0;
            off_q <= 23'd0; off_d <= 23'd0;
        end else begin
            rst_seen <= 1'b1; rst_seen2 <= rst_seen; overflow_q <= overflow;
            blind_q <= blind_r; blind_en_q <= blind_en; buf_active_q <= buf_active;
            psram_en_qq <= psram_en; qe_q <= qe_init_done; owner_q <= qspi_owner; busy_q <= qpi_busy;
            off_d <= blind_off;
            off_q <= off_ent;
        end
    // Delay distance latched at entry (the cycle blind_r rises, the RTL used
    // last cycle's blind_off); later REPLAY_DELAY writes must not move it.
    wire [22:0] off_ent = (blind_r && !blind_q) ? off_d : off_q;
    wire [22:0] gap_now = (wr_ptr - rd_ptr) & 23'h7FFFFF;

    always @(posedge clk_32m)
        if (rst_n && rst_seen) begin
            // Blind residency is exactly an S_REPLAY with no packet context.
            if (blind_r) begin
                b_in_replay:   assert (state == S_REPLAY && replay_active);
                b_no_buf:      assert (!buf_active);
            end
            // Entry only on BLIND_EN with PSRAM up, idle bus, no packet.
            if (blind_r && !blind_q)
                b_entry_cause: assert (blind_en_q && !buf_active_q && psram_en_qq &&
                                       qe_q && !owner_q && !busy_q);
            // Stays in blind replay while enabled (packet_end/sc_lock ignored).
            if (blind_q && blind_en_q)
                b_holds:       assert (blind_r);
            // Leaves cleanly, back to capture, when BLIND_EN drops.
            if (blind_q && !blind_en_q)
                b_exit:        assert (!blind_r && state == S_WRITE && !replay_active);
            // Fixed delay line: gap == entry delay between the write advance
            // (sub 25) and the read advance (sub 58), +8 in between.
            if (blind_r && state == S_REPLAY && qpi_busy)
                b_sub_bound:   assert (sub <= 6'd58 || sub == 6'd63);
            if (blind_r && (!qpi_busy || sub <= 6'd25))
                b_gap_phase1:  assert (gap_now == off_ent);
            if (blind_r && qpi_busy && sub >= 6'd26)
                b_gap_phase2:  assert (gap_now == ((off_ent + 23'd8) & 23'h7FFFFF));
            // Induction strengthening: the latched delay is always a legal
            // REPLAY_DELAY x 512 B value (non-zero, 512-aligned), so the
            // phase-2 gap (delay + 8) can never wrap to 0 (the overflow
            // condition rd_ptr == wr_ptr at sub 58).
            if (rst_seen2)
                b_offd_legal:  assert (off_d != 23'd0 && off_d[8:0] == 9'd0);
            if (blind_r)
                b_off_legal:   assert (off_ent != 23'd0 && off_ent[8:0] == 9'd0);
            // Replay never laps the writer while blind (delay != 0).
            if (blind_r && blind_q)
                b_no_overflow_set: assert (!overflow || overflow_q);
        end
endmodule
