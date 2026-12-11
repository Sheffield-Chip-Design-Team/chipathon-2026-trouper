`timescale 1ns/1ps
`default_nettype none

// Mode A loop extension of axi_inj_ctrl: continuous passes of
// CAP_LENGTH + GAP_LEN samples, exact pacing across pass boundaries,
// per-pass noise reseed, LOOP_COUNT / SAMPLE_COUNT, and abort.
module tb_axi_inj_loop;
    reg clk = 0, rst_n = 0;
    always #5 clk = ~clk;
    reg [7:0] awaddr = 0, araddr = 0;
    reg [2:0] awprot = 0, arprot = 0;
    reg awvalid = 0, wvalid = 0, bready = 1, arvalid = 0, rready = 1;
    reg [31:0] wdata = 0;
    reg [3:0] wstrb = 4'hf;
    wire awready, wready, bvalid, arready, rvalid;
    wire [1:0] bresp, rresp;
    wire [31:0] rdata;
    wire inj_en, inj_valid, inj_sync;
    wire signed [7:0] i0,q0,i1,q1,i2,q2,i3,q3;

    axi_inj_ctrl #(.CAPTURE_ADDR_W(4)) dut (
      .s_axi_aclk(clk), .s_axi_aresetn(rst_n), .s_axi_awaddr(awaddr), .s_axi_awprot(awprot),
      .s_axi_awvalid(awvalid), .s_axi_awready(awready), .s_axi_wdata(wdata), .s_axi_wstrb(wstrb),
      .s_axi_wvalid(wvalid), .s_axi_wready(wready), .s_axi_bresp(bresp), .s_axi_bvalid(bvalid),
      .s_axi_bready(bready), .s_axi_araddr(araddr), .s_axi_arprot(arprot), .s_axi_arvalid(arvalid),
      .s_axi_arready(arready), .s_axi_rdata(rdata), .s_axi_rresp(rresp), .s_axi_rvalid(rvalid),
      .s_axi_rready(rready), .inj_en(inj_en), .inj_valid(inj_valid), .inj_sync(inj_sync), .inj_i0(i0), .inj_q0(q0),
      .inj_i1(i1), .inj_q1(q1), .inj_i2(i2), .inj_q2(q2), .inj_i3(i3), .inj_q3(q3));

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

    localparam CAP = 3, GAP = 2, L = CAP + GAP, PASSES = 4;
    integer errors = 0;
    integer n = 0;              // samples seen
    integer cyc = 0, last_cyc = -1;
    reg [63:0] seen [0:PASSES*L-1];
    reg checking = 0;
    always @(posedge clk) cyc = cyc + 1;
    integer syncs = 0, sync_bad = 0;
    always @(posedge clk) if (inj_sync) begin
        syncs = syncs + 1;
        // must coincide with the last sample (index L-1) of a pass
        if (!inj_valid || (n % L) != L - 1) sync_bad = sync_bad + 1;
    end

    always @(posedge clk) if (inj_valid && checking) begin
        if (last_cyc >= 0 && cyc - last_cyc != 64) begin
            $display("FAIL pacing: sample %0d spacing %0d clk", n, cyc - last_cyc);
            errors = errors + 1;
        end
        last_cyc = cyc;
        if (n < PASSES*L) seen[n] = {i0,q0,i1,q1,i2,q2,i3,q3};
        n = n + 1;
    end

    integer k, j;
    initial begin
      repeat (3) @(posedge clk); rst_n=1;
      // Three distinct samples.
      wr(8'h14, 0);
      wr(8'h18, {16'd0, 8'sd40, -8'sd12});
      wr(8'h18, {16'd0, -8'sd64, 8'sd20});
      wr(8'h18, {16'd0, 8'sd8, 8'sd100});
      wr(8'h1c, CAP);
      wr(8'h58, GAP);          // GAP_LEN
      wr(8'h54, 32'h3);        // LOOP_EN | RESEED
      wr(8'h40, 32);           // noise on branch 0 only, branch 1 stays clean
      wr(8'h50, 16'h1234);
      checking = 1;
      wr(8'h20, 1);
      while (n < PASSES*L) @(posedge clk);
      checking = 0;
      rd(8'h5C);
      if (rd_val < PASSES - 1 || rd_val > PASSES) begin
        $display("FAIL LOOP_COUNT=%0d after %0d samples", rd_val, n); errors = errors + 1;
      end
      rd(8'h60);
      if (rd_val < PASSES*L || rd_val > PASSES*L + 1) begin
        $display("FAIL SAMPLE_COUNT=%0d", rd_val); errors = errors + 1;
      end
      rd(8'h24);
      if (rd_val[0] !== 1'b1) begin $display("FAIL replay not active while looping"); errors = errors + 1; end

      // Every pass bit-identical (noise reseeded), and branch 1 (no noise)
      // equals the clean sequence after Q1.15 unity gain (0x7FFF floors
      // positives down by one): 39,-12 / -64,19 / 7,99 / 0,0 / 0,0.
      for (k = 1; k < PASSES; k = k + 1)
        for (j = 0; j < L; j = j + 1)
          if (seen[k*L+j] !== seen[j]) begin
            $display("FAIL pass %0d sample %0d differs: %h vs %h", k, j, seen[k*L+j], seen[j]);
            errors = errors + 1;
          end
      if (seen[0][47:32] !== {8'sd39, -8'sd12} || seen[1][47:32] !== {-8'sd64, 8'sd19} ||
          seen[2][47:32] !== {8'sd7, 8'sd99} || seen[3][47:32] !== 16'h0 || seen[4][47:32] !== 16'h0) begin
        $display("FAIL branch1 pass0: %h %h %h %h %h", seen[0][47:32], seen[1][47:32],
                 seen[2][47:32], seen[3][47:32], seen[4][47:32]);
        errors = errors + 1;
      end
      if (seen[3][63:48] === 16'h0 && seen[4][63:48] === 16'h0) begin
        $display("FAIL branch0 gap has no noise"); errors = errors + 1;
      end
      // Bit-exact noise (seed 0x1234, ch0, scale 32 -> output = approx_gauss):
      // 32-bit LFSR stepped 32x/sample, I = gauss([15:0]), Q = gauss([31:16]).
      // Golden from the Python model (fpga-emul/TODO.md 2026-12-09); I != Q.
      if (seen[3][63:48] !== 16'h0afe || seen[4][63:48] !== 16'h0800) begin
        $display("FAIL branch0 gap noise %h %h, want 0afe 0800", seen[3][63:48], seen[4][63:48]);
        errors = errors + 1;
      end

      if (syncs != 0) begin $display("FAIL inj_sync pulsed %0d times with MOD_SYNC off", syncs); errors = errors + 1; end
      // MOD_SYNC on: one inj_sync per pass, on the last sample's inj_valid.
      wr(8'h20, 2); repeat (4) @(posedge clk);
      wr(8'h54, 32'h7);
      n = 0; last_cyc = -1; syncs = 0; sync_bad = 0; checking = 1;
      wr(8'h20, 1);
      while (n < 3*L) @(posedge clk);
      repeat (2) @(posedge clk);
      checking = 0;
      if (syncs != 3 || sync_bad != 0) begin
        $display("FAIL MOD_SYNC: %0d pulses (want 3), %0d misplaced", syncs, sync_bad); errors = errors + 1;
      end
      rd(8'h54);
      if (rd_val[2:0] !== 3'b111) begin $display("FAIL LOOP_CTRL readback %b", rd_val[2:0]); errors = errors + 1; end

      // Abort stops the loop.
      wr(8'h20, 2);
      repeat (4) @(posedge clk);
      rd(8'h24);
      if (rd_val[0] !== 1'b0) begin $display("FAIL abort did not stop loop"); errors = errors + 1; end

      // One-shot with loop off and gap 0 keeps the old behaviour: 3 samples, done.
      wr(8'h54, 0); wr(8'h58, 0); wr(8'h40, 0);
      n = 0; last_cyc = -1; checking = 1;
      wr(8'h20, 1);
      repeat (64*CAP + 80) @(posedge clk);
      checking = 0;
      rd(8'h24);
      if (n != CAP || rd_val[1:0] !== 2'b10) begin
        $display("FAIL one-shot: n=%0d stat=%b", n, rd_val[1:0]); errors = errors + 1;
      end

      if (errors == 0) $display("TB PASS loop: %0d passes of %0d bit-identical, 64-clk pacing, abort, one-shot", PASSES, L);
      else $display("TB FAIL loop: %0d errors", errors);
      $finish;
    end
endmodule
`default_nettype wire
