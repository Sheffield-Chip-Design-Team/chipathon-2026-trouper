    // The detector against its definition: prefilter, correlation and energy sums over M samples, scaling, decision, lock
    // after HITS+1 hits in a row, timing_ref = first hit window, and never before the last clear.
    // P is any function of two bytes in place of the 8x8 products (see combiner.inc.sv). The serial multiplier is proven in
    // mul13.sby. Assumed: one iq_valid then one delayed_valid per 64 clocks, set-up changes only during
    // sc_clr (RX_HOLD), no forced or peer lock.
    reg signed [15:0] P [0:65535];
    initial assume (!rst_n);
    // ---- environment ----
    reg [5:0] ph; initial ph = 10;
    reg [24:0] cp; wire [24:0] c = {sf, sample_shift, filt_en, sc_thr, sc_hits_req};
    always @(posedge clk) begin ph <= ph + 1; cp <= c; end
    always @(*) begin
        assume (iq_valid == (ph == 0)); assume (!delayed_valid || ph == 44);
        assume (sf >= 6 && sf <= 12 && sample_shift <= 2); assume (!sc_lock_force && !sc_lock_sync);
        if (!sc_clr || !clp) assume (c == cp);
        if (!rst_n) assume (sc_clr && ph == 10);
    end
    // ---- reference ----
    wire signed [31:0] D = filt_on ? 1 << sample_shift : 1;
    reg signed [31:0] q0, q1, q2, q3;                       // running sums of the prefilter, without rounding
    reg signed [7:0] x0, x1, x2, x3;                        // sample in the burst: cur i, q, delayed i, q
    reg signed [31:0] ci, cq, ec, ed;                       // sums before the sample in the burst
    wire signed [31:0] ci1 = ci + P[{x0, x2}] + P[{x1, x3}], cq1 = cq + P[{x1, x2}] - P[{x0, x3}];
    wire signed [31:0] ec1 = ec + P[{x0, x0}] + P[{x1, x1}], ed1 = ed + P[{x2, x2}] + P[{x3, x3}];
    reg [14:0] nb; reg [4:0] tb;                            // samples in this symbol; clocks into the burst (31 = none)
    wire start = delayed_valid_r && !tdm_busy, last = tb == 23, symend = last && nb == (15'd1 << (sf + sample_shift)) - 1;
    wire [1:0] fph = nb[1:0] & (D - 1);
    wire signed [31:0] b0 = (fph == 0 ? 0 : q0) + cur_i0_r, b1 = (fph == 0 ? 0 : q1) + cur_q0_r;
    wire signed [31:0] b2 = (fph == 0 ? 0 : q2) + del_i0_r, b3 = (fph == 0 ? 0 : q3) + del_q0_r;
    function signed [7:0] avg; input signed [31:0] s; input [1:0] p; input signed [31:0] d;
        avg = p != d - 1 ? 0 : d == 1 ? s : d == 2 ? (s + 1) >>> 1 : (s + 2) >>> 2; endfunction
    function signed [12:0] f13; input signed [31:0] v; f13 = v > 4095 ? 13'sd4095 : v < -4096 ? -13'sd4096 : v[12:0]; endfunction
    reg signed [12:0] e0, e1, e2, e3; reg [6:0] te; reg [2:0] streak; reg [16:0] age, agem; reg [31:0] mark;
    reg [31:0] base; reg [16:0] iqs, iqm; reg [4:0] fc;     // sample_count at the last clear, samples since, clocks since
    wire [31:0] M = 32'd1 << (sf + sample_shift);           // te: clocks into the evaluation (127 = none)
    // The four products of an evaluation: any values, fixed at its start. s_mulops proves which operands each one has.
    (* anyseq *) wire signed [25:0] a0, a1, a2, a3; reg signed [25:0] r0, r1, r2, r3;
    always @(posedge clk) if (symend) begin r0 <= a0; r1 <= a1; r2 <= a2; r3 <= a3; end
    assign eval_prod = te < 15 ? r0 : te < 30 ? r1 : te < 45 ? r2 : r3;
    wire signed [27:0] g0 = r0, g1 = r1, en = r2, mag = g0 + g1;
    wire signed [12:0] thr = {1'b0, sc_thr[11:0]}, enh = en >>> 13;
    wire signed [27:0] lim = r3;
    always @(*) begin assume (g0 >= 0 && g1 >= 0); if (enh > 0) assume (lim >= 0); end   // true of products
    wire hit = enh > 0 && (mag >>> 1) >= lim;
    always @(posedge clk) begin
        if (sc_clr) begin base <= sample_count; iqs <= 0; fc <= 0; end
        else begin if (fc != 31) fc <= fc + 1; if (f_inc && iqs != 17'h1FFFF) iqs <= iqs + 1; end
        if (sc_clr && f_inc) base <= sample_count + 1;
        if (symend) iqm <= iqs;
    end
    wire f_inc = (iq_valid_r || iq_inc_pending) && !tdm_busy;
    always @(posedge clk) if (sc_clr) begin
        {ci, cq, ec, ed} <= 0; nb <= 0; tb <= 31; te <= 127; streak <= 0; age <= 0;
    end else begin
        if (start) begin
            q0 <= b0; q1 <= b1; q2 <= b2; q3 <= b3; tb <= 0;
            x0 <= avg(b0, fph, D); x1 <= avg(b1, fph, D); x2 <= avg(b2, fph, D); x3 <= avg(b3, fph, D);
        end else if (tb != 31) tb <= last ? 31 : tb + 1;
        if (last) begin
            {ci, cq, ec, ed} <= symend ? 128'd0 : {ci1, cq1, ec1, ed1}; nb <= symend ? 0 : nb + 1;
            if (age != 17'h1FFFF) age <= age + 1;
        end
        if (symend) begin
            e0 <= f13(ci1 >>> snap_sh); e1 <= f13(cq1 >>> snap_sh); e2 <= f13(ec1 >>> snap_sh); e3 <= f13(ed1 >>> snap_sh);
            mark <= sample_count; agem <= age == 17'h1FFFF ? age : age + 1; te <= 0;
        end else if (te != 127) te <= te == 61 ? 127 : te + 1;
        if (te == 60 && !sc_lock) streak <= hit && streak != sc_hits_req ? streak + 1 : 0;
    end
    wire inb = tb != 31; wire [2:0] k = tb / 3;
    wire signed [7:0] oa = k == 0 ? x0 : k == 1 ? x1 : k == 2 ? x1 : k == 3 ? x0 : k == 4 ? x0 : k == 5 ? x1 : k == 6 ? x2 : x3;
    wire signed [7:0] ob = k == 0 ? x2 : k == 1 ? x3 : k == 2 ? x2 : k == 3 ? x3 : k == 4 ? x0 : k == 5 ? x1 : k == 6 ? x2 : x3;
    wire signed [7:0] pa = k == 1 ? x0 : k == 2 ? x1 : k == 3 ? x1 : k == 4 ? x0 : k == 5 ? x0 : k == 6 ? x1 : x2;
    wire signed [7:0] pb = k == 1 ? x2 : k == 2 ? x3 : k == 3 ? x2 : k == 4 ? x3 : k == 5 ? x0 : k == 6 ? x1 : x2;
    wire [5:0] d46 = ph - 6'd46;
    wire signed [31:0] nq = inb ? fph + 1 : fph;            // samples in the prefilter sums
    reg lk, hp, clp; reg [31:0] mp; reg [1:0] rq; reg [16:0] ap, ip; reg [31:0] first;
    always @(posedge clk) begin
        lk <= sc_lock; clp <= sc_clr; hp <= te == 60 && hit && streak == sc_hits_req && !sc_lock; mp <= mark; rq <= sc_hits_req;
        ap <= agem; ip <= iqm;
        if (te == 60 && !sc_lock && hit && streak == 0) first <= mark;
    end
    always @(posedge clk) if (rst_n) begin
        s_burst: assert (tdm_busy == inb && (tb <= 23 || tb == 31) && (!inb || (tdm_step == k && tdm_wait == tb % 3)));
        s_phase: assert (!inb || tb == d46); s_dv: assert (!delayed_valid_r || ph == 45); s_iv: assert (iq_valid_r == (ph == 1));
        s_pend: assert (!iq_inc_pending || (ph >= 2 && ph <= 6)); if (ph >= 2 && ph <= 5 && inb) s_pend2: assert (iq_inc_pending);
        s_count: assert (sym_cnt == nb && nb < (15'd1 << (sf + sample_shift)));
        s_sums: assert (acc_ci0 == (inb && k >= 2 ? ci1 : ci) && acc_cq0 == (inb && k >= 4 ? cq1 : cq) &&
                        acc_E0cur == (inb && k >= 6 ? ec1 : ec) && acc_E0del == ed);
        if (inb) s_lat: assert (tlat_ci0 == x0 && tlat_qi0 == x1 && tlat_di0 == x2 && tlat_dq0 == x3);
        if (inb) s_ops: assert (tdm_a_r == oa && tdm_b_r == ob && (k == 0 || tdm_mul_r == P[{pa, pb}]));
        if (filt_on && (nb[1:0] & (D - 1)) != 0 && !inb)
            s_box: assert (box_ci == q0 + D / 2 && box_cq == q1 + D / 2 && box_di == q2 + D / 2 && box_dq == q3 + D / 2);
        if (filt_on && inb) s_box2: assert (box_ci == q0 + D / 2 && box_cq == q1 + D / 2 && box_di == q2 + D / 2 && box_dq == q3 + D / 2);
        if (filt_on && nq != 0) s_rng: assert (q0 >= -128*nq && q0 <= 127*nq && q1 >= -128*nq && q1 <= 127*nq &&
                                               q2 >= -128*nq && q2 <= 127*nq && q3 >= -128*nq && q3 <= 127*nq);
        // ---- evaluation: four products of 15 clocks each ----
        s_eval: assert (eval_busy == (te <= 59) && metric_valid_pulse == (te == 60) && (te <= 61 || te == 127));
        if (te <= 59) begin
            s_estep: assert (eval_step == te / 15 && mul_start == (te % 15 == 0) && f_n == (te % 15 == 0 ? 31 : te % 15 - 1));
            if (te % 15 != 0) s_mulops: assert (te < 15 ? f_la == e0 && f_lb == e0 : te < 30 ? f_la == e1 && f_lb == e1 :
                                                te < 45 ? f_la == e2 && f_lb == e3 : f_la == thr && f_lb == enh);
            s_mag: assert (eval_mag_acc == (te < 15 ? 0 : te < 30 ? g0 : mag)); s_en: assert (eval_e_acc == (te < 45 ? 0 : en));
        end else s_mulidle: assert (!mul_start && (f_n == 31 || (te == 127 && nb == 0 && f_n >= fc)));
        s_nrange: assert (f_n <= 13 || f_n == 31);
        s_fc: assert (nb == 0 || fc >= 24); s_fc2: assert (!inb || fc >= tb);
        if (te <= 61) s_gap: assert (nb == 0 && d46 == ((te + 24) & 63) && (te >= 40 || !inb));
        if (te <= 60) s_snap: assert (eval_ci0 == e0 && eval_cq0 == e1 && eval_E0cur == e2 && eval_E0del == e3 && eval_sample_mark == mark);
        if (te == 60) s_decision: assert (eval_hit == hit);
        // ---- lock ----
        s_hits: assert (hit_count == streak && streak <= sc_hits_req && (!sc_lock || streak == 0));
        if (streak != 0) s_first: assert (first_hit_sample == first);
        s_lock: assert (sc_lock == (!clp && (lk || hp)));
        if (hp && !clp) begin
            s_tref: assert (timing_ref == mp + 1 - ((rq + 32'd1) << (sf + sample_shift)));
            s_not_before_clear: assert (((rq + 32'd1) << (sf + sample_shift)) <= ap && ap <= ip + 32'd1);
        end
        // ---- samples since the clear: a lock needs (HITS+1)*M of them, so timing_ref is never before it ----
        s_age: assert (age <= iqs + (ph == 6 && iq_inc_pending ? 32'd1 : 32'd0)); s_age2: assert (age >= (streak + (te <= 60)) * M + nb);
        if (te <= 60) s_agem: assert (agem >= (streak + 1) * M && agem <= iqm + 32'd1);
        s_base: assert (iqs == 17'h1FFFF || sample_count == base + iqs);
        if (te <= 60) s_mark: assert (iqm == 17'h1FFFF || mark == base + iqm);
        s_cov: cover (nb == 1 && filt_on && !inb && ci != 0);
    end
