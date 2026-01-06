module tb_sram_scrambling;

    parameter ADDR_WIDTH = 32;
    parameter DATA_WIDTH = 32;
    parameter TRNG_A_WIDTH = 128;  // 4 stages for address: 128/32=4
    parameter TRNG_D_WIDTH = 128;  // 4 stages for data: 128/32=4
    
    reg clk;
    reg rst_n;
    reg dcr;
    reg [TRNG_A_WIDTH-1:0] trng_a_in;
    reg [TRNG_D_WIDTH-1:0] trng_d_in;
    reg [ADDR_WIDTH-1:0] addr_in;
    reg [DATA_WIDTH-1:0] data_in;
    reg we, re, cs;
    wire [DATA_WIDTH-1:0] data_out;
    wire data_valid;
    
    // Clock generation
    initial clk = 0;
    always #5 clk = ~clk;
    
    // DUT instantiation
    sram_scrambling_top #(
        .ADDR_WIDTH(ADDR_WIDTH),
        .DATA_WIDTH(DATA_WIDTH),
        .TRNG_A_WIDTH(TRNG_A_WIDTH),
        .TRNG_D_WIDTH(TRNG_D_WIDTH)
    ) dut (
        .clk(clk),
        .rst_n(rst_n),
        .dcr(dcr),
        .trng_a_in(trng_a_in),
        .trng_d_in(trng_d_in),
        .addr_in(addr_in),
        .data_in(data_in),
        .we(we),
        .re(re),
        .cs(cs),
        .data_out(data_out),
        .data_valid(data_valid)
    );
    
    // Test sequence
    initial begin
        $dumpfile("sram_scrambling.vcd");
        $dumpvars(0, tb_sram_scrambling);
        
        // Initialize
        rst_n = 0;
        dcr = 0;
        we = 0;
        re = 0;
        cs = 0;
        addr_in = 0;
        data_in = 0;
        trng_a_in = 128'hCA263D5AB29875C6_41089A9020150D65;
        trng_d_in = 128'hCB3615EC18040523_FAD7B7CF59BC4A6E;
        
        #20 rst_n = 1;
        #10 dcr = 1;
        #10 dcr = 0;
        
        // Write operation
        #10;
        addr_in = 32'h0000_0010;
        data_in = 32'hDEAD_BEEF;
        we = 1;
        cs = 1;
        #10 we = 0;
        
        // Read back same address (should get same data)
        #10;
        re = 1;
        #30;
        $display("Read data at addr 0x00000010: 0x%h (expected 0xDEADBEEF)", data_out);
        re = 0;
        cs = 0;
        
        // Write another location
        #10;
        addr_in = 32'h0000_0020;
        data_in = 32'hCAFE_BABE;
        we = 1;
        cs = 1;
        #10 we = 0;
        
        // Read back
        #10;
        re = 1;
        #30;
        $display("Read data at addr 0x00000020: 0x%h (expected 0xCAFEBABE)", data_out);
        re = 0;
        cs = 0;
        
        // Change TRNG (simulate boot/reset cycle) and read again
        // Should get different/corrupted data
        #10;
        trng_a_in = 128'h978269D5A6CAA14E_41089A9020150D65;
        trng_d_in = 128'h59BC4A6E8410213B_B75FF3E7FAD7B7CF;
        dcr = 1;
        #10 dcr = 0;
        
        #10;
        addr_in = 32'h0000_0010;
        re = 1;
        cs = 1;
        #30;
        $display("Read addr 0x00000010 after TRNG change: 0x%h (expected different from 0xDEADBEEF)", data_out);
        re = 0;
        
        #10;
        addr_in = 32'h0000_0020;
        re = 1;
        cs = 1;
        #30;
        $display("Read addr 0x00000020 after TRNG change: 0x%h (expected different from 0xCAFEBABE)", data_out);
        
        #50 $finish;
    end

endmodule