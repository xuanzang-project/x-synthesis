module alu8_tb;
    reg [7:0] a;
    reg [7:0] b;
    reg [2:0] op;
    wire [7:0] y;
    wire carry;

    alu8 dut (.a(a), .b(b), .op(op), .y(y), .carry(carry));

    initial begin
        a = 8'h25;
        b = 8'h13;
        op = 3'b000;
        #1;
        if ({carry, y} !== 9'h038) $fatal(1, "addition failed");
        op = 3'b010;
        #1;
        if (y !== (a & b)) $fatal(1, "and failed");
        op = 3'b100;
        #1;
        if (y !== (a ^ b)) $fatal(1, "xor failed");
        $display("alu8 simulation passed");
        $finish;
    end
endmodule
