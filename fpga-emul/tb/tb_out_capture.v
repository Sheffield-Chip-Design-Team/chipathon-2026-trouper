`timescale 1ns/1ps
`default_nettype none
// out_capture through axi_inj_ctrl: trigger on replay start, delay/len,
// CIC-3 /64 scale on exact duty-cycle patterns, OUT_DATA auto-increment,
// one capture per arm.
module tb_out_capture;
    reg clk = 0, rst_n = 0;
    always #5 clk = ~clk;
    reg [7:0] awaddr = 0, araddr = 0;
    reg awvalid = 0, wvalid = 0, arvalid = 0;
    reg [31:0] wdata = 0;
    wire awready, wready, bvalid, arready, rvalid;
    wire [1:0] bresp, rresp;
    wire [31:0] rdata;
    reg rem_i = 0, rem_q = 0;
    reg [5:0] pc = 0;
    reg toggle_mode = 0;
    always @(posedge clk) begin
        pc <= pc + 1;
        if (toggle_mode) begin rem_i <= ~rem_i; rem_q <= ~rem_q; end
        else begin rem_i <= (pc < 48); rem_q <= (pc < 16); end
    end

    axi_inj_ctrl #(.CAPTURE_ADDR_W(4)) dut (
      .s_axi_aclk(clk), .s_axi_aresetn(rst_n), .s_axi_awaddr(awaddr), .s_axi_awprot(3'd0),
      .s_axi_awvalid(awvalid), .s_axi_awready(awready), .s_axi_wdata(wdata), .s_axi_wstrb(4'hf),
      .s_axi_wvalid(wvalid), .s_axi_wready(wready), .s_axi_bresp(bresp), .s_axi_bvalid(bvalid),
      .s_axi_bready(1'b1), .s_axi_araddr(araddr), .s_axi_arprot(3'd0), .s_axi_arvalid(arvalid),
      .s_axi_arready(arready), .s_axi_rdata(rdata), .s_axi_rresp(rresp), .s_axi_rvalid(rvalid),
      .s_axi_rready(1'b1), .inj_en(), .inj_valid(), .inj_sync(),
      .inj_i0(), .inj_q0(), .inj_i1(), .inj_q1(), .inj_i2(), .inj_q2(), .inj_i3(), .inj_q3(),
      .ddr_calib(1'b0), .ddr_arm(), .ddr_base(), .ddr_ring(), .ddr_stream(), .ddr_limit(),
      .ddr_s_data(16'd0), .ddr_s_valid(1'b0), .ddr_s_pop(), .ddr_level(8'd0),
      .ddr_fetched(32'd0), .ddr_resp_err(1'b0), .remod_i(rem_i), .remod_q(rem_q));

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

    integer errors = 0, k;
    initial begin
      repeat (3) @(posedge clk); rst_n = 1;
      wr(8'h14, 0); wr(8'h18, 16'h1020); wr(8'h18, 16'h3040); wr(8'h18, 16'h5060);
      wr(8'h1c, 3); wr(8'h10, 64);
      wr(8'h88, 5); wr(8'h8C, 10);
      wr(8'h80, 0); wr(8'h80, 1);
      rd(8'h84);
      if (rd_val[1:0] !== 2'b00) begin $display("FAIL status before trigger %h", rd_val); errors = errors + 1; end
      wr(8'h20, 1);                          // replay start = trigger
      repeat (64 * 20) @(posedge clk);
      rd(8'h84);
      if (rd_val[1:0] !== 2'b10 || rd_val[30:16] !== 10) begin
        $display("FAIL status after capture %h", rd_val); errors = errors + 1; end
      wr(8'h90, 0);
      for (k = 0; k < 10; k = k + 1) begin
        rd(8'h94);
        if (rd_val !== {16'sd16384, -16'sd16384}) begin
          $display("FAIL word %0d = %h (want 4000c000)", k, rd_val); errors = errors + 1; end
      end
      rd(8'h90);
      if (rd_val !== 10) begin $display("FAIL OUT_ADDR after 10 reads = %0d", rd_val); errors = errors + 1; end
      // No re-arm: a second replay start must not capture again.
      toggle_mode = 1;
      wr(8'h20, 1); repeat (64 * 20) @(posedge clk);
      wr(8'h90, 0); rd(8'h94);
      if (rd_val !== {16'sd16384, -16'sd16384}) begin
        $display("FAIL captured without re-arm: %h", rd_val); errors = errors + 1; end
      // Re-arm: 50% toggling -> zero.
      wr(8'h80, 0); wr(8'h80, 1); wr(8'h8C, 4);
      wr(8'h20, 1); repeat (64 * 20) @(posedge clk);
      rd(8'h84);
      if (rd_val[30:16] !== 4) begin $display("FAIL re-arm count %0d", rd_val[30:16]); errors = errors + 1; end
      wr(8'h90, 0);
      for (k = 0; k < 4; k = k + 1) begin
        rd(8'h94);
        if (rd_val !== 32'd0) begin $display("FAIL toggle word %0d = %h", k, rd_val); errors = errors + 1; end
      end
      // Looped replay: re-arming mid-loop captures from the next pass start.
      toggle_mode = 0;
      wr(8'h20, 2); repeat (4) @(posedge clk);
      wr(8'h58, 2); wr(8'h54, 32'h1);           // GAP 2, LOOP_EN: pass = 5 samples
      wr(8'h80, 0); wr(8'h8C, 3); wr(8'h88, 3);   // skip CIC warm-up after the phase restart
      wr(8'h20, 1);                             // loop start (also a trigger; not armed)
      repeat (64 * 7) @(posedge clk);
      rd(8'h84);
      if (rd_val[0] !== 1'b0) begin $display("FAIL captured while disarmed"); errors = errors + 1; end
      wr(8'h80, 1);                             // arm mid-loop
      repeat (64 * 16) @(posedge clk);
      rd(8'h84);
      if (rd_val[1:0] !== 2'b10 || rd_val[30:16] !== 3) begin
        $display("FAIL pass-start capture: status %h", rd_val); errors = errors + 1; end
      wr(8'h90, 0); rd(8'h94);
      if (rd_val !== {16'sd16384, -16'sd16384}) begin
        $display("FAIL pass-start capture data %h", rd_val); errors = errors + 1; end
      wr(8'h20, 2);
      if (errors == 0) $display("PASS tb_out_capture");
      else             $display("FAIL tb_out_capture: %0d errors", errors);
      $finish;
    end
    initial begin #5_000_000; $display("FAIL timeout"); $finish; end
endmodule
`default_nettype wire
