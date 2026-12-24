// psram_model.v
// Synthesizable BRAM-backed behavioral model of the APS6404L PSRAM, sufficient
// for the subset of QPI transactions that psram_buf_ctrl issues. Used on the
// Arty A7 FPGA emulation in place of a real PSRAM chip (the PSRAM PMOD board is
// not yet available). Drop-in for the psram_buf_ctrl QPI pad interface.
//
// Modelled QPI commands (the only ones psram_buf_ctrl uses after QE init):
//   0x02  quad write : cmd(2 nib) + addr(6 nib) + data(N×2 nib)
//   0xEB  fast read  : cmd(2 nib) + addr(6 nib) + 6 dummy + data(N×2 nib)
// SPI-mode init bytes (0x66/0x99/0x35) are ignored — in SPI mode sio carries a
// single bit (nibble 0x0/0x1), so the 0x2/0xE/0xB nibbles of the QPI commands
// can never appear and the model never mis-triggers on init.
//
// Same clock domain as psram_buf_ctrl (clk_32m). psram_buf_ctrl gates
// sck = sck_en & clk_32m and drives/samples on clk_32m edges; this model is
// clocked on clk_32m too and tracks the transaction by counting cycles from the
// ce_n falling edge, so there is no asynchronous sck sampling. `sck` is left
// unconnected here (only needed for a real chip).
//
// Storage: 2^ADDR_BITS bytes, addresses masked to that size. The default is the
// real part's 8 MB. Do not shrink it below 2^19: the SC delay distance is
// 8 << (SF + sample_shift) bytes, up to 128 KB (SF12/125 kHz), and a memory no
// larger than that reads the delayed sample back from the address just written,
// so SC lock passes trivially (issue #82; the old 64 KB default did this at
// SF11/125, SF12/250 and SF12/125).

`default_nettype none
module psram_model #(
    parameter ADDR_BITS = 23,                 // 2^23 = 8 MB (APS6404L)
    // Cycles to wait after the controller releases the bus (sio_oe→0) before the
    // model launches read data, so the first data nibble is stable at the
    // controller's first sio_in sampling edge. Tuned in simulation against
    // psram_buf_ctrl's 6-dummy-cycle read timing.
    parameter RD_LAUNCH_SKIP = 5,
    // Open Risks #72: CE# must not rise until the last read-data nibble the
    // controller USES has been held for this many forwarded-SCK cycles (cycle
    // count, not ns; psram_model_pins.v checks ns timing). The model cannot
    // see which nibble is used, so it relies on psram_buf_ctrl's two read
    // lengths, RD_NIB_DEL and RD_NIB_BURST, plus the RD_CAPTURE_LAG nibble
    // still in trouper_top's pad capture flop when the last one is consumed.
    // CE# rising with at least `length` nibbles launched but fewer than
    // length + RD_CAPTURE_LAG + CE_HOLD_CYCLES is the #72 pattern and is
    // fatal. The current RTL launches length + 2; the last is spare and a CE#
    // rise may cut it short (Open Risks #90). Lower counts are aborted bursts.
    // 0 disables the check.
    parameter CE_HOLD_CYCLES = 1,
    parameter RD_NIB_DEL   = 4,    // SC delay read: 2 bytes
    parameter RD_NIB_BURST = 16,   // replay and debug reads: 8 bytes
    parameter RD_CAPTURE_LAG = 1
) (
    input  wire        clk_32m,
    input  wire        rst_n,
    input  wire        ce_n,        // from psram_buf_ctrl
    input  wire [3:0]  sio_out,     // controller → model (valid when sio_oe=1)
    input  wire [3:0]  sio_oe,      // 1 = controller driving, 0 = model drives
    output reg  [3:0]  sio_in,      // model → controller (read data)
    input  wire        sck,         // real gated PSRAM clock (Open Risk #69 guardrail only)
    input  wire        sck_en       // raw (non-clock-gated) SCK enable -- see
                                     // the 2026-09-14 fix comment below for why
                                     // the main transaction logic gates on this
                                     // instead of `sck`
);
    // Nibble-addressed memory: every QPI access moves exactly one 4-bit nibble,
    // so a single full-word read/write per cycle keeps this a clean, inferable
    // simple-dual-port BRAM (byte-addressed sub-field reads do not infer).
    localparam NADDR = ADDR_BITS + 1;          // nibble-address width
    reg [3:0] mem [0:(1<<NADDR)-1];

    // Transaction tracking.
    reg        active;          // ce_n low (a transaction in progress)
    reg [7:0]  cmd;             // assembled command byte
    reg [22:0] addr;            // assembled 23-bit address (masked on access)
    reg [5:0]  nib;             // nibble index since ce_n fell
    reg        is_write;
    reg        is_read;
    reg        oe_released;     // saw sio_oe go to 0 during a read
    reg [5:0]  rd_skip;         // countdown after bus release before driving data
    reg [5:0]  rd_started;      // read-data nibbles launched (0 = not yet)

    // 2026-09-14 fix: `sck` (as wired from the testbench) is a live
    // `sck_en_q & clk` signal derived combinationally from the exact same
    // clock this model's own main always block triggers on -- a
    // self-referential gated-clock race (the same class of hazard as the
    // real-hardware `ps_sck` aliasing found in Open Risks #72's ILA
    // captures this session, but here causing a simulator race: Icarus was
    // observed to never see `sck` go high in this block, so `active` never
    // asserted and writes/reads silently never touched `mem[]`). A first
    // attempt to fix this by capturing `sck` on the opposite (negedge)
    // clock edge was itself wrong: `clk` is deterministically 0 at its own
    // negedge, so `sck_en_q & clk` sampled there is *always* 0, not merely
    // racy. The real fix needs the raw enable, not the clock-gated pin --
    // `sck_en` (new port, see the port list) is wired by the testbench to
    // a hierarchical peek at trouper_top's internal `psram_sck_en_q`
    // register (a plain registered value, not clock-derived, so race-free
    // against this model's own posedge clk_32m sampling). The original
    // `sck` port is left untouched for the Open Risk #69 guardrail below,
    // which needs the true gated-clock level, not the enable.

    wire [ADDR_BITS-1:0] amask = addr[ADDR_BITS-1:0];

    // Nibble addresses: byte address × 2 + nibble-within-transaction. Width
    // NADDR so the carry-out gives the (power-of-two) circular wrap for free.
    wire [NADDR-1:0] wr_naddr = ({amask, 1'b0}) + (nib - 6'd8);
    wire [NADDR-1:0] rd_naddr = ({amask, 1'b0}) + rd_started;

    integer i;
    always @(posedge clk_32m or negedge rst_n) begin
        if (!rst_n) begin
            active      <= 1'b0;
            cmd         <= 8'h0;
            addr        <= 23'h0;
            nib         <= 6'd0;
            is_write    <= 1'b0;
            is_read     <= 1'b0;
            oe_released <= 1'b0;
            rd_skip     <= 6'd0;
            rd_started  <= 6'd0;
            sio_in      <= 4'h0;
        end else begin
            if (ce_n) begin
                // Idle / between transactions.
`ifndef SYNTHESIS
                if (active && is_read && oe_released && CE_HOLD_CYCLES != 0 &&
                    ((rd_started >= RD_NIB_DEL &&
                      rd_started <  RD_NIB_DEL + RD_CAPTURE_LAG + CE_HOLD_CYCLES) ||
                     (rd_started >= RD_NIB_BURST &&
                      rd_started <  RD_NIB_BURST + RD_CAPTURE_LAG + CE_HOLD_CYCLES))) begin
                    $display("%0t %m: PSRAM_MODEL CE_HOLD VIOLATION -- ce_n rose after %0d read nibbles, no %0d-cycle hold on the last used one",
                             $time, rd_started, CE_HOLD_CYCLES);
                    $fatal(1, "psram_model: CE# hold violation");
                end
`endif
                active      <= 1'b0;
                nib         <= 6'd0;
                is_write    <= 1'b0;
                is_read     <= 1'b0;
                oe_released <= 1'b0;
                rd_started  <= 6'd0;
            end else if (sck_en) begin
                // Only advance on a forwarded-SCK rising edge.  CE# may stay
                // low while the controller deliberately holds SCK low during
                // the write-termination interval.
                active <= 1'b1;
                nib    <= nib + 6'd1;

                // ---- Command + address assembly (first 8 nibbles) ----
                if (nib == 6'd0) cmd[7:4] <= sio_out;
                if (nib == 6'd1) begin
                    cmd[3:0] <= sio_out;
                    is_write <= ({cmd[7:4], sio_out} == 8'h02);
                    is_read  <= ({cmd[7:4], sio_out} == 8'hEB);
                end
                // address nibbles 2..7 (MSN first)
                if (nib >= 6'd2 && nib <= 6'd7)
                    addr <= {addr[18:0], sio_out};

                // ---- WRITE: one nibble per cycle from nib==8 onward ----
                if (is_write && nib >= 6'd8)
                    mem[wr_naddr] <= sio_out;

                // ---- READ: wait for bus release, then drive one nibble/cycle ----
                if (is_read) begin
                    if (sio_oe == 4'h0) begin
                        if (!oe_released) begin
                            oe_released  <= 1'b1;
                            rd_skip      <= RD_LAUNCH_SKIP[5:0];
                        end else if (rd_skip != 6'd0) begin
                            rd_skip      <= rd_skip - 6'd1;
                        end else begin
                            sio_in       <= mem[rd_naddr];   // clean registered read
                            rd_started   <= rd_started + 6'd1;
                        end
                    end
                end
            end
        end
    end

    // ---- Open Risk #69 guardrail -------------------------------------------
    // The data path above is posedge-clk_32m and is unaffected by the launch
    // edge, so it cannot catch a regression to same-edge (posedge) SIO/CE#
    // launch.  This check uses the REAL gated SCK: the controller must move
    // CE#, SIO data and OE only while SCK is low, so a real PSRAM samples a
    // stable bus on the SCK rising edge.  Simulation-only.
`ifndef SYNTHESIS
    always @(sio_out or ce_n or sio_oe) begin
        if (rst_n === 1'b1 && $time > 0 && sck === 1'b1)
            $fatal(1, "psram_model: PSRAM pad changed while SCK high @ %0t (same-edge launch regression?)", $time);
    end
`endif

endmodule
`default_nettype wire
