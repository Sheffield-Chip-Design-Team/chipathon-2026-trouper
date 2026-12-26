// serial_mul13 with its operands visible: same timing (mul13.sby), the product itself is an arbitrary function outside.
module sc_mul_any (input wire clk, rst_n, start, input wire signed [12:0] a, b, output wire done,
                   output reg signed [12:0] la, lb, output reg [4:0] n);
    always @(posedge clk or negedge rst_n) if (!rst_n) n <= 31;
        else if (start) begin la <= a; lb <= b; n <= 0; end else if (n <= 13) n <= n == 13 ? 31 : n + 1;
    assign done = n == 13;
endmodule
