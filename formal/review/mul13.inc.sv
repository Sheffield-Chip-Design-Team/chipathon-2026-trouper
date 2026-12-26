    // Control only: done comes 14 clocks after the last start, whatever ran before. Every register is loaded at start, so
    // the products can be checked one by one: mul13_all.cpp does that for all 2^26 operand pairs.
    initial assume (!rst_n);
    reg [4:0] fn; reg fs; reg signed [12:0] fa, fb;         // fn: clocks since start, 31 when idle
    always @(posedge clk) begin
        fs <= rst_n && start; fa <= a; fb <= b;
        if (!rst_n) fn <= 31; else if (start) fn <= 0; else if (fn <= 13) fn <= fn == 13 ? 31 : fn + 1;
        if (rst_n) begin
            m_ctl: assert (running == (fn <= 12) && done == (fn == 13) && (fn <= 13 || fn == 31));
            if (running) m_cnt: assert (cnt == fn);
            if (fs) m_load: assert (p == 0 && a_sh == fa && b_sh == $unsigned(fb) && fn == 0);
            m_cov: cover (done && p < 0);
        end
    end
