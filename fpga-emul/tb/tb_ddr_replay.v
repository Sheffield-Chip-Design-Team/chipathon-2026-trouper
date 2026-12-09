`timescale 1ns/1ps
`default_nettype none

// axi_inj_ctrl DDR source + ddr_sample_reader against a randomly stalling
// AXI4 memory model: odd lengths, 4 KB crossings, looping with gaps, a long
// one-shot at 4 clocks/sample, abort + re-arm mid-burst, stream-mode limit
// flow control and underrun detection, and QUAD mode (T5: four independent
// per-antenna streams interleaved in DDR, odd length, looped with a gap).
module tb_ddr_replay;
    reg clk = 0, rst_n = 0;
    always #5 clk = ~clk;
    reg [7:0] awaddr = 0, araddr = 0;
    reg awvalid = 0, wvalid = 0, arvalid = 0;
    reg [31:0] wdata = 0;
    wire awready, wready, bvalid, arready, rvalid;
    wire [1:0] bresp, rresp;
    wire [31:0] rdata;
    wire inj_en, inj_valid, inj_sync;
    wire signed [7:0] i0,q0,i1,q1,i2,q2,i3,q3;

    wire        ddr_arm, ddr_stream, s_valid, s_pop, resp_err;
    wire [31:0] ddr_base, ddr_ring, ddr_limit, fetched;
    wire [15:0] s_data;
    wire [7:0]  level;

    axi_inj_ctrl #(.CAPTURE_ADDR_W(4)) dut (
      .s_axi_aclk(clk), .s_axi_aresetn(rst_n), .s_axi_awaddr(awaddr), .s_axi_awprot(3'd0),
      .s_axi_awvalid(awvalid), .s_axi_awready(awready), .s_axi_wdata(wdata), .s_axi_wstrb(4'hf),
      .s_axi_wvalid(wvalid), .s_axi_wready(wready), .s_axi_bresp(bresp), .s_axi_bvalid(bvalid),
      .s_axi_bready(1'b1), .s_axi_araddr(araddr), .s_axi_arprot(3'd0), .s_axi_arvalid(arvalid),
      .s_axi_arready(arready), .s_axi_rdata(rdata), .s_axi_rresp(rresp), .s_axi_rvalid(rvalid),
      .s_axi_rready(1'b1), .inj_en(inj_en), .inj_valid(inj_valid), .inj_sync(inj_sync),
      .inj_i0(i0), .inj_q0(q0), .inj_i1(i1), .inj_q1(q1), .inj_i2(i2), .inj_q2(q2), .inj_i3(i3), .inj_q3(q3),
      .ddr_calib(1'b1), .ddr_arm(ddr_arm), .ddr_base(ddr_base), .ddr_ring(ddr_ring),
      .ddr_stream(ddr_stream), .ddr_limit(ddr_limit), .ddr_s_data(s_data), .ddr_s_valid(s_valid),
      .ddr_s_pop(s_pop), .ddr_level(level), .ddr_fetched(fetched), .ddr_resp_err(resp_err));

    // --- AXI4 read master <-> memory model ---
    wire [31:0] m_araddr; wire [7:0] m_arlen; wire [2:0] m_arsize; wire [1:0] m_arburst;
    wire m_arvalid, m_rready;
    reg  m_arready = 0, m_rvalid = 0, m_rlast = 0;
    reg  [31:0] m_rdata = 0;
    reg  [1:0]  m_rresp = 0;

    ddr_sample_reader rdr (
      .aclk(clk), .aresetn(rst_n),
      .m_axi_araddr(m_araddr), .m_axi_arlen(m_arlen), .m_axi_arsize(m_arsize),
      .m_axi_arburst(m_arburst), .m_axi_arcache(), .m_axi_arprot(), .m_axi_arvalid(m_arvalid),
      .m_axi_arready(m_arready), .m_axi_rdata(m_rdata), .m_axi_rresp(m_rresp),
      .m_axi_rlast(m_rlast), .m_axi_rvalid(m_rvalid), .m_axi_rready(m_rready),
      .m_axi_awaddr(), .m_axi_awlen(), .m_axi_awsize(), .m_axi_awburst(), .m_axi_awcache(),
      .m_axi_awprot(), .m_axi_awvalid(), .m_axi_awready(1'b0), .m_axi_wdata(), .m_axi_wstrb(),
      .m_axi_wlast(), .m_axi_wvalid(), .m_axi_wready(1'b0), .m_axi_bresp(2'b00),
      .m_axi_bvalid(1'b0), .m_axi_bready(),
      .arm(ddr_arm), .cfg_base(ddr_base), .cfg_ring(ddr_ring), .cfg_stream(ddr_stream),
      .cfg_limit(ddr_limit), .s_data(s_data), .s_valid(s_valid), .s_pop(s_pop),
      .level(level), .fetched(fetched), .resp_err(resp_err));

    localparam [31:0] ORG = 32'h8000_0000;
    // Halfword h of the memory (byte ORG + 2h): a pseudo-random sample, never 0.
    function [15:0] hs(input integer h);
        reg signed [7:0] si, sq;
        begin
            si = ((h * 37 + 11) % 251) - 125;
            sq = ((h * 53 + 5) % 241) - 120;
            if (si == 0) si = 1;
            hs = {si, sq};
        end
    endfunction
    // Q1.15 0x7FFF unity gain floors positives down by one.
    function [7:0] ug(input [7:0] x);
        ug = ($signed(x) > 0) ? x - 8'd1 : x;
    endfunction

    integer errors = 0, bursts = 0, x4k = 0, protocol_err = 0;
    reg [31:0] q_addr [0:3]; reg [7:0] q_len [0:3];
    integer q_n = 0;
    integer lat, beat;
    // AR acceptance with random stalls; checks 4 KB and size/burst legality.
    always @(posedge clk) begin
        m_arready <= ($urandom % 3) != 0;
        if (m_arvalid && m_arready && q_n < 4) begin
            if (m_arsize !== 3'd2 || m_arburst !== 2'b01 || m_arlen > 15) protocol_err = protocol_err + 1;
            if (m_araddr[31:12] !== (m_araddr + {m_arlen, 2'b00})>>12) protocol_err = protocol_err + 1;
            if (m_araddr[11:0] == 0 && bursts > 0) x4k = x4k + 1;
            q_addr[q_n] = m_araddr; q_len[q_n] = m_arlen; q_n = q_n + 1;
            bursts = bursts + 1;
        end
    end
    // R channel: random latency 0..40, then beats with random gaps.
    integer k2;
    initial begin
        forever begin
            @(posedge clk);
            if (q_n > 0) begin
                lat = $urandom % 41;
                repeat (lat) @(posedge clk);
                for (beat = 0; beat <= q_len[0]; beat = beat + 1) begin
                    while (($urandom % 4) == 0) begin m_rvalid <= 0; @(posedge clk); end
                    m_rvalid <= 1;
                    m_rdata  <= {hs((q_addr[0] - ORG)/2 + 2*beat + 1), hs((q_addr[0] - ORG)/2 + 2*beat)};
                    m_rresp  <= 2'b00;
                    m_rlast  <= (beat == q_len[0]);
                    @(posedge clk);
                    while (!m_rready) @(posedge clk);
                end
                m_rvalid <= 0; m_rlast <= 0;
                for (k2 = 0; k2 < 3; k2 = k2 + 1) begin q_addr[k2] = q_addr[k2+1]; q_len[k2] = q_len[k2+1]; end
                q_n = q_n - 1;
            end
        end
    end

    task wr(input [7:0] a, input [31:0] d);
      begin
        @(negedge clk); awaddr=a; wdata=d; awvalid=1; wvalid=1;
        while (!(awready && wready)) @(posedge clk);
        @(negedge clk); awvalid=0; wvalid=0;
        while (!bvalid) @(posedge clk);
      end
    endtask
    reg [31:0] rd_val;
    task rd(input [7:0] a);
      begin
        @(negedge clk); araddr=a; arvalid=1;
        while (!arready) @(posedge clk);
        @(negedge clk); arvalid=0;
        while (!rvalid) @(posedge clk);
        rd_val = rdata;
      end
    endtask

    // --- output monitor (branch 1: no noise, unity gain) ---
    integer n = 0, LEN = 1, GAP = 0, RING = 1, BASE_H = 0, bad = 0;
    reg checking = 0;
    integer pos;
    reg [15:0] exp_s;
    always @(posedge clk) if (inj_valid && checking) begin
        pos = n % (LEN + GAP);
        exp_s = (pos < LEN) ? hs(BASE_H + (pos % RING)) : 16'h0;
        if (pos < LEN) exp_s = {ug(exp_s[15:8]), ug(exp_s[7:0])};
        if ({i1, q1} !== exp_s) begin
            if (bad < 8) $display("FAIL sample %0d (pos %0d): got %h want %h", n, pos, {i1,q1}, exp_s);
            bad = bad + 1;
        end
        n = n + 1;
    end

    // --- QUAD monitor: branch k at pass position p = halfword 4p+k ---
    reg quadchk = 0;
    integer nq = 0, badq = 0, kq, qpos;
    reg [15:0] got_q, exp_q;
    always @(posedge clk) if (inj_valid && quadchk) begin
        qpos = nq % (LEN + GAP);
        for (kq = 0; kq < 4; kq = kq + 1) begin
            got_q = (kq == 0) ? {i0,q0} : (kq == 1) ? {i1,q1} : (kq == 2) ? {i2,q2} : {i3,q3};
            exp_q = (qpos < LEN) ? hs(BASE_H + 4 * qpos + kq) : 16'h0;
            if (qpos < LEN) exp_q = {ug(exp_q[15:8]), ug(exp_q[7:0])};
            if (got_q !== exp_q) begin
                if (badq < 8) $display("FAIL quad sample %0d (pos %0d) ant %0d: got %h want %h", nq, qpos, kq, got_q, exp_q);
                badq = badq + 1;
            end
        end
        nq = nq + 1;
    end

    // OUT_AT: record SAMPLE_COUNT when the capture starts (busy rises)
    reg cap_busy_d = 0; integer cap_start_sc = -1;
    always @(posedge clk) begin
        cap_busy_d <= dut.u_out_cap.busy;
        if (dut.u_out_cap.busy && !cap_busy_d && cap_start_sc < 0) cap_start_sc = dut.sample_count;
    end

    task arm_and_wait;
      begin
        wr(8'h6C, 32'h1); repeat (2) @(posedge clk);
        wr(8'h6C, 32'h3);
        rd(8'h70);
        while (rd_val[15:8] < 8) rd(8'h70);
      end
    endtask

    task check_status(input [255:0] tag, input want_under);
      begin
        rd(8'h70);
        if (rd_val[1] !== want_under || rd_val[2] !== 1'b0 || rd_val[0] !== 1'b1) begin
          $display("FAIL %0s: DDR_STATUS %h (want underrun=%0d)", tag, rd_val, want_under);
          errors = errors + 1;
        end
      end
    endtask

    integer lim;
    initial begin
      repeat (3) @(posedge clk); rst_n = 1;

      // T1: odd length 37, gap 5, 4 looped passes, base 32 bytes below a 4 KB
      // boundary, 8 clocks/sample.
      LEN = 37; GAP = 5; RING = 37; BASE_H = (32'hFE0) / 2;
      wr(8'h10, 8); wr(8'h64, ORG + 32'hFE0); wr(8'h68, LEN); wr(8'h74, 0);
      wr(8'h58, GAP); wr(8'h54, 32'h1);
      arm_and_wait;
      n = 0; bad = 0; checking = 1;
      wr(8'h20, 1);
      while (n < 4 * (LEN + GAP)) @(posedge clk);
      checking = 0;
      if (bad) begin $display("FAIL T1: %0d bad samples", bad); errors = errors + 1; end
      check_status("T1", 1'b0);
      if (x4k == 0) begin $display("FAIL T1: no burst started on a 4 KB boundary"); errors = errors + 1; end
      $display("T1 done: %0d samples, %0d bursts", n, bursts);

      // T3: abort mid-pass, re-arm (flush with a burst in flight), restart from sample 0.
      wr(8'h20, 2); repeat (4) @(posedge clk);
      if (ddr_arm !== 1'b0) begin $display("FAIL T3: abort did not clear ARM"); errors = errors + 1; end
      arm_and_wait;
      n = 0; bad = 0; checking = 1;
      wr(8'h20, 1);
      while (n < 2 * (LEN + GAP)) @(posedge clk);
      checking = 0;
      wr(8'h20, 2);
      if (bad) begin $display("FAIL T3: %0d bad samples after re-arm", bad); errors = errors + 1; end
      check_status("T3", 1'b0);
      $display("T3 done");

      // T2: long one-shot, 3001 samples, gap 0, 4 clocks/sample.
      LEN = 3001; GAP = 0; RING = 3001; BASE_H = 32'h40 / 2;
      wr(8'h10, 4); wr(8'h64, ORG + 32'h40); wr(8'h68, LEN); wr(8'h58, 0); wr(8'h54, 0);
      arm_and_wait;
      n = 0; bad = 0; checking = 1;
      wr(8'h20, 1);
      while (n < LEN) @(posedge clk);
      repeat (40) @(posedge clk);
      checking = 0;
      if (bad || n != LEN) begin $display("FAIL T2: %0d bad, n=%0d", bad, n); errors = errors + 1; end
      rd(8'h24);
      if (rd_val[1:0] !== 2'b10) begin $display("FAIL T2: REPLAY_STAT %b", rd_val[1:0]); errors = errors + 1; end
      rd(8'h6C);
      if (rd_val[1] !== 1'b0) begin $display("FAIL T2: ARM not cleared at end"); errors = errors + 1; end
      check_status("T2", 1'b0);
      $display("T2 done: %0d samples", n);

      // T4: stream mode, 64-sample ring, 1200 samples. The TB plays the CPU:
      // the limit starts at 40 and is advanced 16 at a time, staying ahead.
      LEN = 1200; GAP = 0; RING = 64; BASE_H = 32'h2000 / 2;
      wr(8'h10, 8); wr(8'h64, ORG + 32'h2000); wr(8'h68, LEN); wr(8'h74, RING);
      lim = 40; wr(8'h78, lim);
      wr(8'h6C, 32'h5); repeat (2) @(posedge clk);
      wr(8'h6C, 32'h7);
      repeat (600) @(posedge clk);
      rd(8'h7C);
      if (rd_val !== 40) begin $display("FAIL T4: fetched %0d with limit 40", rd_val); errors = errors + 1; end
      n = 0; bad = 0; checking = 1;
      wr(8'h20, 1);
      while (n < LEN) begin
        @(posedge clk);
        if (lim - n < 32 && lim < LEN) begin lim = lim + 16; wr(8'h78, lim); end
      end
      checking = 0;
      if (bad) begin $display("FAIL T4: %0d bad samples", bad); errors = errors + 1; end
      check_status("T4", 1'b0);
      // T4b: limit frozen -> underrun.
      LEN = 2000; wr(8'h68, LEN); lim = 64; wr(8'h78, lim);
      wr(8'h6C, 32'h5); repeat (2) @(posedge clk); wr(8'h6C, 32'h7);
      repeat (300) @(posedge clk);
      wr(8'h20, 1);
      repeat (8 * 100) @(posedge clk);
      wr(8'h20, 2);
      check_status("T4b", 1'b1);
      rd(8'h70);
      if (rd_val[1] !== 1'b0) begin $display("FAIL T4b: underrun not cleared on read"); errors = errors + 1; end
      $display("T4 done");

      // T5: QUAD, odd length 29 sample times (116 halfwords), gap 3, 3 passes,
      // 8 clocks/sample, base crossing a 4 KB boundary. Default ring = 4*LEN.
      LEN = 29; GAP = 3; BASE_H = (32'h3FC0) / 2;
      wr(8'h10, 8); wr(8'h64, ORG + 32'h3FC0); wr(8'h68, LEN); wr(8'h74, 0);
      wr(8'h58, GAP); wr(8'h54, 32'h1);
      wr(8'h6C, 32'h9); repeat (2) @(posedge clk);
      wr(8'h6C, 32'hB);
      rd(8'h70);
      while (rd_val[15:8] < 8) rd(8'h70);
      // OUT_AT: capture 2 samples triggered at SAMPLE_COUNT 50 (in pass 2)
      wr(8'h88, 0); wr(8'h8C, 2); wr(8'h98, 50); wr(8'h80, 0); wr(8'h80, 3);
      cap_start_sc = -1;
      nq = 0; badq = 0; quadchk = 1;
      wr(8'h20, 1);
      while (nq < 3 * (LEN + GAP)) @(posedge clk);
      quadchk = 0;
      wr(8'h20, 2);
      if (badq) begin $display("FAIL T5: %0d bad quad samples", badq); errors = errors + 1; end
      check_status("T5", 1'b0);
      rd(8'h6C);
      if (rd_val[3] !== 1'b1) begin $display("FAIL T5: QUAD bit readback"); errors = errors + 1; end
      // trig on the pop emitting sample 50 -> busy one clock later, count already 51
      if (cap_start_sc != 51) begin $display("FAIL T5: OUT_AT capture began at SAMPLE_COUNT %0d (want 51)", cap_start_sc); errors = errors + 1; end
      repeat (400) @(posedge clk);
      rd(8'h84);
      if (rd_val[1] !== 1'b1) begin $display("FAIL T5: OUT_AT capture not done, status %h", rd_val); errors = errors + 1; end
      $display("T5 done: %0d quad samples, OUT_AT start at count %0d", nq, cap_start_sc);

      if (protocol_err) begin $display("FAIL %0d AXI protocol/4KB violations", protocol_err); errors = errors + 1; end
      if (errors == 0) $display("PASS tb_ddr_replay (%0d bursts)", bursts);
      else             $display("FAIL tb_ddr_replay: %0d errors", errors);
      $finish;
    end
    initial begin #20_000_000; $display("FAIL timeout"); $finish; end
endmodule
`default_nettype wire
