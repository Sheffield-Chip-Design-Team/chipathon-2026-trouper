// Multicycle operand-age checker (2026-12 gap review): pasted into a generated copy of the RTL by run.sh.
`ifdef R3FORMAL
    `define R3_AGE(nm, sig, W) \
        reg [W-1:0] nm``_q; reg [1:0] nm``_dr; \
        wire nm``_chg = (sig != nm``_q); \
        wire [1:0] nm``_d = nm``_chg ? 2'd1 : nm``_dr; \
        always @(posedge clk_32m or negedge rst_n) \
            if (!rst_n) begin nm``_q <= {W{1'b0}}; nm``_dr <= 2'd3; end \
            else begin nm``_q <= sig; nm``_dr <= (nm``_d == 2'd3) ? 2'd3 : nm``_d + 2'd1; end
    `R3_AGE(a_h1in, {h1a0,h1a1,h1a2,h1a3,h1a4,h1a5,h1bc}, 56)             // HB1 MAC inputs (after the stream mux)
    `R3_AGE(a_h2in, {h2a0,h2a1,h2a2,h2a3,h2a4,h2a5,h2a6,h2a7,h2bc}, 72)   // HB2 MAC inputs
    `R3_AGE(a_int3, {int_i3[0],int_q3[0],int_i3[1],int_q3[1],int_i3[2],int_q3[2],int_i3[3],int_q3[3]}, 112)
    `R3_AGE(a_cz,   {comb_i1_z[0],comb_i2_z[0],comb_i3_z[0]}, 42)
    `R3_AGE(a_w1,   hb1_wait, 2)
    `R3_AGE(a_w2,   hb2_wait, 2)
    wire [5:0] r3_T  = {hb1_phase, cic_count} + 6'd1;            // clocks since the last phase-A CIC insert (1..32)
    wire [5:0] r3_T2 = (r3_T >= 6'd25) ? (r3_T - 6'd24) : (r3_T + 6'd8); // clocks since the HB2 burst start
    reg r3_init = 1'b0;
    always @(posedge clk_32m) r3_init <= 1'b1;
    always @(posedge clk_32m) begin
        if (!r3_init) assume (!rst_n);
        if (rst_n && r3_init) begin
        `ifdef R3_PROVE
            // ---- induction strengthening (asserted = proved) ----
            j_wait_range: assert (hb1_wait != 2'd3 && hb2_wait != 2'd3);
            if (!hb1_busy) j_idle1: assert (hb1_wait == 2'd0);
            if (!hb2_busy) j_idle2: assert (hb2_wait == 2'd0);
            // HB1 burst position is a pure function of the CIC phase (phase-A insert at T=0, one stream per 3 clocks)
            if (hb1_busy) begin
                j1_pos:  assert (r3_T == 6'd3 * {3'b0, hb1_stream} + {4'b0, hb1_wait} + 6'd1);
                j1_age:  assert (a_h1in_d >= ((hb1_wait == 2'd2) ? 2'd3 : hb1_wait + 2'd1));
            end
            if (hb2_busy) begin
                j2_pos:  assert (r3_T2 == 6'd3 * {3'b0, hb2_stream} + {4'b0, hb2_wait} + 6'd1);
                j2_age:  assert (a_h2in_d >= ((hb2_wait == 2'd2) ? 2'd3 : hb2_wait + 2'd1));
            end
            if (hb1_busy && hb1_mac_ready) p_hb1_operands_3: assert (a_h1in_d == 2'd3);   // store_hb1_result / insert_hb2_frame capture
            if (hb2_busy && hb2_mac_ready) p_hb2_operands_3: assert (a_h2in_d == 2'd3);   // store_hb2_result capture
        `endif
        `ifdef R3_COVER
            c_cic_capture_int3_1: cover (cic_count == CIC_LAST && a_int3_d == 2'd1);      // int3 -> comb -> h1a/h1b/comb_z: single-cycle
            c_cic_capture_never_older: cover (cic_count == CIC_LAST && a_int3_d != 2'd1 && a_cz_d == 2'd3 && hb1_phase);
            c_hb1_enable_from_wait_1: cover (hb1_busy && hb1_mac_ready && a_w1_d == 2'd1); // hb1_wait -> capture enables: single-cycle
            c_hb2_enable_from_wait_1: cover (hb2_busy && hb2_mac_ready && a_w2_d == 2'd1);
            c_hb2_store_last: cover (hb2_busy && hb2_mac_ready && hb2_stream_last);
        `endif
        end
    end
`endif
