module alu8_formal;
    (* anyconst *) reg [7:0] a;
    (* anyconst *) reg [7:0] b;
    (* anyconst *) reg [2:0] op;
    wire [7:0] y;
    wire carry;
    reg [8:0] expected;

    alu8 dut (.a(a), .b(b), .op(op), .y(y), .carry(carry));

    always @* begin
        expected = 9'b0;
        case (op)
            3'b000: expected = {1'b0, a} + {1'b0, b};
            3'b001: expected = {1'b0, a} - {1'b0, b};
            3'b010: expected = {1'b0, (a & b)};
            3'b011: expected = {1'b0, (a | b)};
            3'b100: expected = {1'b0, (a ^ b)};
            3'b101: expected = {1'b0, (~a)};
            3'b110: expected = {1'b0, a};
            default: expected = 9'b0;
        endcase
        assert ({carry, y} == expected);
    end
endmodule
