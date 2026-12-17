`timescale 1ns/1ps
// Pin-level APS6404L command checker. Device mode deliberately survives rst_n.
// Match trouper_top's negedge pad relaunch; decode only forwarded SCK edges.
module tb_psram_reset_recovery;
    parameter integer DIV = 1;
    reg clk = 0;
    always #15.625 clk = ~clk;
    reg rst_n = 0, init_start = 0, iq_valid = 0;
    wire ce_c, sck_en_c, done;
    wire [3:0] out_c, oe_c;
    reg ce = 1, sck_en = 0;
    reg [3:0] sio = 0, oe = 0;
    wire sck = sck_en & clk;
    always @(negedge clk or negedge rst_n) begin
        if (!rst_n) begin ce <= 1; sck_en <= 0; sio <= 0; oe <= 0; end
        else begin ce <= ce_c; sck_en <= sck_en_c; sio <= out_c; oe <= oe_c; end
    end
    psram_buf_ctrl #(.QPI_CLK_DIV(DIV)) dut (
        .clk_32m(clk), .rst_n(rst_n), .psram_en(1'b1),
        .init_start(init_start), .qspi_owner(1'b0), .sf(4'd7),
        .sample_shift(2'd1), .sc_ant_sel(2'd0),
        .iq_i0(8'h12), .iq_q0(8'h34), .iq_i1(8'h56), .iq_q1(8'h78),
        .iq_i2(8'h9A), .iq_q2(8'hBC), .iq_i3(8'hDE), .iq_q3(8'hF0),
        .iq_valid(iq_valid), .sc_lock(1'b0), .timing_ref(32'd0),
        .iq_sample_cnt(32'd0), .training_done(1'b0),
        .replay_delay_samples(16'd1500), .replay_backdate_syms(2'd0),
        .W_commit(1'b0), .packet_end(1'b0), .packet_active(1'b0),
        .blind_en(1'b0), .clr_err(1'b0), .sio_in(4'd0),
        .ce_n(ce_c), .sck_en_o(sck_en_c), .sio_out(out_c), .sio_oe(oe_c),
        .qe_init_done(done), .dbg_addr(23'd0), .dbg_auto_inc(1'b0),
        .dbg_rd_trig(1'b0), .dbg_data_pop(1'b0), .dbg_wdata(8'd0),
        .dbg_wdata_push(1'b0), .dbg_wr_trig(1'b0), .rd_wait_trim(4'd0)
    );

    reg quad = 0, armed = 0;
    reg [3:0] nibbles [0:127];
    reg [7:0] serial_cmd, cmd;
    integer clocks = 0, exits = 0, resets = 0, entries = 0, writes = 0;
    integer i;
    reg frame_quad;
    time reset_end = 0;
    always @(negedge ce) begin
        clocks = 0;
        serial_cmd = 0;
        frame_quad = quad;
    end
    always @(posedge sck) if (!ce) begin
        if (clocks >= 128) $fatal(1, "overlong transaction");
        nibbles[clocks] = sio;
        serial_cmd = {serial_cmd[6:0], sio[0]};
        // Check command direction, not the read-data phase.
        if ((frame_quad && clocks < 2 && oe !== 4'hF) ||
            (!frame_quad && oe !== 4'h1 && !(clocks < 2 && oe === 4'hF)))
            $fatal(1, "incorrect command output enables");
        clocks = clocks + 1;
    end
    always @(posedge ce) if (clocks > 0) begin
        if (frame_quad && clocks >= 2) begin
            cmd = {nibbles[0], nibbles[1]};
            case (cmd)
                8'hF5: begin
                    if (clocks != 2) $fatal(1, "QPI exit must be two clocks");
                    quad = 0; armed = 0; exits = exits + 1;
                end
                8'h02: if (rst_n) begin
                    if (clocks < 24) $fatal(1, "short capture write");
                    for (i = 0; i < 16; i = i + 1)
                        if (nibbles[8+i] !== ((64'h123456789ABCDEF0 >> (60-4*i)) & 4'hF))
                            $fatal(1, "capture data mismatch at nibble %0d", i);
                    writes = writes + 1;
                end
                8'hEB: ;
                default: if (rst_n) $fatal(1, "unexpected QPI command %h", cmd);
            endcase
        end else if (!frame_quad && clocks == 8) begin
            case (serial_cmd)
                8'h66: armed = 1;
                8'h99: begin
                    if (!armed) $fatal(1, "reset without RSTEN");
                    armed = 0; quad = 0; resets = resets + 1; reset_end = $time;
                end
                8'h35: begin
                    if ($time - reset_end < 50) $fatal(1, "tRST violated");
                    quad = 1; entries = entries + 1;
                end
                default: $fatal(1, "unexpected SPI command %h", serial_cmd);
            endcase
        end else if (!frame_quad && clocks != 2 && rst_n)
            $fatal(1, "unexpected SPI frame length %0d", clocks);
        clocks = 0;
    end

    task chip_reset;
        begin
            @(negedge clk); #1;
            rst_n = 0; init_start = 0; iq_valid = 0;
            repeat (4) @(negedge clk);
            #1 rst_n = 1;
        end
    endtask
    task initialize;
        integer old_resets, old_entries;
        begin
            old_resets = resets; old_entries = entries;
            @(negedge clk); #1 init_start = 1;
            wait(done); repeat (3) @(negedge clk);
            if (!quad || resets != old_resets+1 || entries != old_entries+1)
                $fatal(1, "INIT_DONE without successful device initialization");
        end
    endtask
    task capture;
        integer old_writes;
        begin
            old_writes = writes;
            @(negedge clk); #1 iq_valid = 1;
            @(negedge clk); #1 iq_valid = 0;
            repeat (80*DIV) @(negedge clk);
            if (writes != old_writes+1) $fatal(1, "capture failed after init");
        end
    endtask
    integer cut;
    initial begin
        chip_reset; initialize; capture; // cold power-on, SPI
        chip_reset; initialize; capture; // chip-only reset, device still QPI
        // Abort a live write, then recover while the external device stays powered.
        @(negedge clk); #1 iq_valid = 1;
        @(negedge clk); #1 iq_valid = 0;
        wait(!ce); repeat (4*DIV) @(negedge clk);
        chip_reset; initialize; capture;
        // Reset at every initialization cycle, including partial exit/reset/entry.
        for (cut = 0; cut < 38*DIV; cut = cut + 1) begin
            chip_reset;
            @(negedge clk); #1 init_start = 1;
            repeat (cut) @(negedge clk);
            chip_reset; initialize;
        end
        capture;
        $display("PASS DIV=%0d: cold/warm reset, interrupted write, %0d init reset points; exits=%0d resets=%0d entries=%0d",
                 DIV, 38*DIV, exits, resets, entries);
        $finish;
    end
    initial begin #2000000; $fatal(1, "timeout"); end
endmodule
