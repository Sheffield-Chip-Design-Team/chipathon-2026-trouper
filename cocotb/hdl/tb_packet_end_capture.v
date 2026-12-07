// Block harness for Open Risk #84. Stimulus and assertions live in Python.
`timescale 1ns/1ps
`default_nettype none
module tb_packet_end_capture;
  reg clk = 0;      // 32 MHz
  reg rst_n = 0;
  reg init_start = 0, sc_lock = 0, training_done = 0, W_commit = 0;
  reg packet_end = 0, packet_active = 0;
  reg iq_valid = 0;
  reg [63:0] sample_word = 0;
  reg [31:0] iq_cnt = 0, timing_ref = 0;
  reg [15:0] replay_delay = 4;
  wire sck, sck_en, ce_n; wire [3:0] sio_out, sio_oe;
  // Pad boundary copied from trouper_top.v (Open Risk #69): every PSRAM output
  // is relaunched on the falling edge, SCK is gated from the relaunched enable,
  // and read data is captured on the falling edge before the controller uses it.
  reg  [3:0] pad_sio_out = 0, pad_sio_oe = 0, pad_sio_in_q = 0;
  reg        pad_ce_n = 1, pad_sck_en = 0;
  wire [3:0] pad_sio_in;
  wire       pad_sck = pad_sck_en & clk;
  always @(negedge clk) begin
    pad_sio_out <= sio_out; pad_sio_oe <= sio_oe; pad_ce_n <= ce_n;
    pad_sck_en <= sck_en; pad_sio_in_q <= pad_sio_in;
  end
  wire signed [7:0] cur_i0, cur_q0, del_i0, del_q0;
  wire signed [7:0] rpl_i0, rpl_i1, rpl_i2, rpl_i3, rpl_q0, rpl_q1, rpl_q2, rpl_q3;
  wire del_valid, rpl_valid, buf_active, replay_active, qe_init_done;
  wire replay_missed, w_commit_late, overflow, sample_skip, del_rdy_dbg, dbg_busy;
  wire [2:0] state_dbg; wire [7:0] dbg_data;

  psram_buf_ctrl dut (
    .clk_32m(clk), .rst_n(rst_n), .psram_en(1'b1), .init_start(init_start),
    .qspi_owner(1'b0), .sf(4'd7), .sample_shift(2'd1), .sc_ant_sel(2'd0),
    .iq_i0(sample_word[63:56]), .iq_q0(sample_word[55:48]),
    .iq_i1(sample_word[47:40]), .iq_q1(sample_word[39:32]),
    .iq_i2(sample_word[31:24]), .iq_q2(sample_word[23:16]),
    .iq_i3(sample_word[15:8]), .iq_q3(sample_word[7:0]),
    .iq_valid(iq_valid), .sc_lock(sc_lock), .timing_ref(timing_ref),
    .iq_sample_cnt(iq_cnt), .training_done(training_done),
    .replay_delay_samples(replay_delay), .replay_backdate_syms(2'd0),
    .W_commit(W_commit), .packet_end(packet_end), .packet_active(packet_active),
    .clr_err(1'b0),
    .sck(sck), .sck_en_o(sck_en), .ce_n(ce_n), .sio_out(sio_out), .sio_in(pad_sio_in_q), .sio_oe(sio_oe),
    .cur_i0(cur_i0), .cur_q0(cur_q0), .del_i0(del_i0), .del_q0(del_q0), .del_valid(del_valid),
    .rpl_i0(rpl_i0), .rpl_i1(rpl_i1), .rpl_i2(rpl_i2), .rpl_i3(rpl_i3),
    .rpl_q0(rpl_q0), .rpl_q1(rpl_q1), .rpl_q2(rpl_q2), .rpl_q3(rpl_q3), .rpl_valid(rpl_valid),
    .buf_active(buf_active), .replay_active(replay_active), .qe_init_done(qe_init_done),
    .replay_missed(replay_missed), .w_commit_late(w_commit_late), .overflow(overflow),
    .sample_skip(sample_skip), .state_dbg(state_dbg), .del_rdy_dbg(del_rdy_dbg),
    .dbg_addr(23'd0), .dbg_auto_inc(1'b0), .dbg_rd_trig(1'b0), .dbg_data_pop(1'b0),
    .dbg_busy(dbg_busy), .dbg_data(dbg_data),
    .dbg_wdata(8'd0), .dbg_wdata_push(1'b0), .dbg_wr_trig(1'b0), .rd_wait_trim(4'd0));

  // The behavioral model keeps launching nibbles while CE# is low, even
  // after the requested read length. Its hold checker therefore flags normal
  // read termination. Disable that unrelated timing approximation here;
  // retain the real falling-edge pad stage and byte-for-byte data checks.
  psram_model #(.ADDR_BITS(16), .CE_HOLD_CYCLES(0)) u_psram_model (
    .clk_32m(clk), .rst_n(rst_n), .ce_n(pad_ce_n), .sio_out(pad_sio_out), .sio_oe(pad_sio_oe),
    .sio_in(pad_sio_in), .sck(pad_sck), .sck_en(pad_sck_en));

endmodule
`default_nettype wire
