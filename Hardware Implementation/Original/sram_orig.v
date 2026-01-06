// =============================================================================
// SRAM Scrambling Technique - 4-Stage XOR Implementation
// Based on: "On-chip SRAM Disclosure Attack Prevention Technique for SoC"
// =============================================================================

// =============================================================================
// Module: xor_mapper
// Description: Generic XOR-based mapping/de-mapping function
// The same circuit works for both mapping and de-mapping due to XOR properties
// =============================================================================
module xor_mapper #(
    parameter N = 8,      // Width of data/address to be mapped
    parameter T = 32      // Width of TRNG (must be integer multiple of N)
)(
    input  [N-1:0] data_in,
    input  [T-1:0] trng,
    output [N-1:0] data_out
);
    localparam STAGES = T / N;
    
    wire [N-1:0] stage_xor [0:STAGES-1];
    
    genvar i;
    generate
        for (i = 0; i < STAGES; i = i + 1) begin : xor_stages
            assign stage_xor[i] = trng[i*N +: N];
        end
    endgenerate
    
    // Multi-stage XOR reduction
    wire [N-1:0] xor_result;
    generate
        if (STAGES == 1)
            assign xor_result = stage_xor[0];
        else if (STAGES == 2)
            assign xor_result = stage_xor[0] ^ stage_xor[1];
        else if (STAGES == 3)
            assign xor_result = stage_xor[0] ^ stage_xor[1] ^ stage_xor[2];
        else if (STAGES == 4)
            assign xor_result = stage_xor[0] ^ stage_xor[1] ^ stage_xor[2] ^ stage_xor[3];
        else if (STAGES == 8)
            assign xor_result = stage_xor[0] ^ stage_xor[1] ^ stage_xor[2] ^ stage_xor[3] ^
                               stage_xor[4] ^ stage_xor[5] ^ stage_xor[6] ^ stage_xor[7];
    endgenerate
    
    assign data_out = data_in ^ xor_result;

endmodule

// =============================================================================
// Module: sram_controller_with_scrambling
// Description: SRAM controller with address and data scrambling
// Implements the technique from Figure 5 of the paper
// =============================================================================
module sram_controller_with_scrambling #(
    parameter ADDR_WIDTH = 32,    // Address bus width (P bits in paper)
    parameter DATA_WIDTH = 32,    // Data bus width (Q bits in paper)
    parameter TRNG_A_WIDTH = 128, // TRNG for address (R bits, 4 stages: 128/32=4)
    parameter TRNG_D_WIDTH = 128  // TRNG for data (S bits, 4 stages: 128/32=4)
)(
    input  clk,
    input  rst_n,
    
    // Data Corruption Request (DCR) - from tamper detection or reset
    input  dcr,
    
    // TRNG inputs - loaded on DCR assertion
    input  [TRNG_A_WIDTH-1:0] trng_a_in,
    input  [TRNG_D_WIDTH-1:0] trng_d_in,
    
    // Memory interface from master
    input  [ADDR_WIDTH-1:0] addr_in,
    input  [DATA_WIDTH-1:0] data_in,
    input  we,                     // Write enable
    input  re,                     // Read enable
    input  cs,                     // Chip select
    
    // Interface to SRAM array
    output reg [ADDR_WIDTH-1:0] sram_addr,
    output reg [DATA_WIDTH-1:0] sram_data_in,
    output reg                  sram_we,
    output reg                  sram_re,
    output reg                  sram_cs,
    input  [DATA_WIDTH-1:0]     sram_data_out,
    
    // Output to master
    output reg [DATA_WIDTH-1:0] data_out,
    output reg                  data_valid
);

    // TRNG storage registers (TRNG_A_R and TRNG_D_R in paper)
    reg [TRNG_A_WIDTH-1:0] trng_a_r;
    reg [TRNG_D_WIDTH-1:0] trng_d_r;
    
    // Mapped/de-mapped signals
    wire [ADDR_WIDTH-1:0] addr_mapped;
    wire [DATA_WIDTH-1:0] data_mapped;
    wire [DATA_WIDTH-1:0] data_demapped;
    
    // Pipeline registers (Input Regs1, Output Regs1 in paper)
    reg [ADDR_WIDTH-1:0] addr_mapped_reg;
    reg [DATA_WIDTH-1:0] data_mapped_reg;
    reg                  we_reg;
    reg                  re_reg;
    reg                  cs_reg;
    
    reg [DATA_WIDTH-1:0] data_demapped_reg;
    reg                  data_valid_int;
    
    // =============================================================================
    // TRNG Register Update - loads new TRNGs on DCR assertion (1 cycle latency)
    // =============================================================================
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            trng_a_r <= {TRNG_A_WIDTH{1'b0}};
            trng_d_r <= {TRNG_D_WIDTH{1'b0}};
        end else if (dcr) begin
            trng_a_r <= trng_a_in;
            trng_d_r <= trng_d_in;
        end
    end
    
    // =============================================================================
    // Address Mapping using function f
    // =============================================================================
    xor_mapper #(
        .N(ADDR_WIDTH),
        .T(TRNG_A_WIDTH)
    ) addr_mapper (
        .data_in(addr_in),
        .trng(trng_a_r),
        .data_out(addr_mapped)
    );
    
    // =============================================================================
    // Data Mapping using function g (for write operations)
    // =============================================================================
    xor_mapper #(
        .N(DATA_WIDTH),
        .T(TRNG_D_WIDTH)
    ) data_mapper (
        .data_in(data_in),
        .trng(trng_d_r),
        .data_out(data_mapped)
    );
    
    // =============================================================================
    // Data De-mapping using function g (for read operations)
    // g is reversible, so same XOR function works for de-mapping
    // =============================================================================
    xor_mapper #(
        .N(DATA_WIDTH),
        .T(TRNG_D_WIDTH)
    ) data_demapper (
        .data_in(sram_data_out),
        .trng(trng_d_r),
        .data_out(data_demapped)
    );
    
    // =============================================================================
    // Input Pipeline Stage - Register mapped address and data
    // =============================================================================
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            addr_mapped_reg <= {ADDR_WIDTH{1'b0}};
            data_mapped_reg <= {DATA_WIDTH{1'b0}};
            we_reg <= 1'b0;
            re_reg <= 1'b0;
            cs_reg <= 1'b0;
        end else begin
            addr_mapped_reg <= addr_mapped;
            data_mapped_reg <= data_mapped;
            we_reg <= we;
            re_reg <= re;
            cs_reg <= cs;
        end
    end
    
    // =============================================================================
    // SRAM Array Interface
    // =============================================================================
    always @(*) begin
        sram_addr    = addr_mapped_reg;
        sram_data_in = data_mapped_reg;
        sram_we      = we_reg;
        sram_re      = re_reg;
        sram_cs      = cs_reg;
    end
    
    // =============================================================================
    // Output Pipeline Stage - Register de-mapped data
    // =============================================================================
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            data_demapped_reg <= {DATA_WIDTH{1'b0}};
            data_valid_int    <= 1'b0;
        end else begin
            data_demapped_reg <= data_demapped;
            data_valid_int    <= re_reg & cs_reg;
        end
    end
    
    // =============================================================================
    // Output Assignment
    // =============================================================================
    always @(*) begin
        data_out   = data_demapped_reg;
        data_valid = data_valid_int;
    end

endmodule

// =============================================================================
// Module: simple_sram_array
// Description: Simple SRAM array model for testing
// =============================================================================
module simple_sram_array #(
    parameter ADDR_WIDTH = 32,
    parameter DATA_WIDTH = 32,
    parameter DEPTH = 1024  // Reduced depth for simulation (instead of 2^32)
)(
    input  clk,
    input  [ADDR_WIDTH-1:0] addr,
    input  [DATA_WIDTH-1:0] data_in,
    input  we,
    input  re,
    input  cs,
    output reg [DATA_WIDTH-1:0] data_out
);

    reg [DATA_WIDTH-1:0] mem [0:DEPTH-1];
    
    always @(posedge clk) begin
        if (cs) begin
            if (we) begin
                mem[addr[9:0]] <= data_in;  // Use lower 10 bits for 1024 depth
            end
            if (re) begin
                data_out <= mem[addr[9:0]];
            end
        end
    end

endmodule

// =============================================================================
// Module: sram_scrambling_top
// Description: Top-level module integrating controller and SRAM array
// =============================================================================
module sram_scrambling_top #(
    parameter ADDR_WIDTH = 32,
    parameter DATA_WIDTH = 32,
    parameter TRNG_A_WIDTH = 128,  // 4 stages for address: 128/32=4
    parameter TRNG_D_WIDTH = 128   // 4 stages for data: 128/32=4
)(
    input  clk,
    input  rst_n,
    input  dcr,
    
    // TRNG inputs
    input  [TRNG_A_WIDTH-1:0] trng_a_in,
    input  [TRNG_D_WIDTH-1:0] trng_d_in,
    
    // Master interface
    input  [ADDR_WIDTH-1:0] addr_in,
    input  [DATA_WIDTH-1:0] data_in,
    input  we,
    input  re,
    input  cs,
    
    output [DATA_WIDTH-1:0] data_out,
    output                  data_valid
);

    // Internal SRAM array interface
    wire [ADDR_WIDTH-1:0] sram_addr;
    wire [DATA_WIDTH-1:0] sram_data_in;
    wire                  sram_we;
    wire                  sram_re;
    wire                  sram_cs;
    wire [DATA_WIDTH-1:0] sram_data_out;
    
    // Controller with scrambling
    sram_controller_with_scrambling #(
        .ADDR_WIDTH(ADDR_WIDTH),
        .DATA_WIDTH(DATA_WIDTH),
        .TRNG_A_WIDTH(TRNG_A_WIDTH),
        .TRNG_D_WIDTH(TRNG_D_WIDTH)
    ) controller (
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
        .sram_addr(sram_addr),
        .sram_data_in(sram_data_in),
        .sram_we(sram_we),
        .sram_re(sram_re),
        .sram_cs(sram_cs),
        .sram_data_out(sram_data_out),
        .data_out(data_out),
        .data_valid(data_valid)
    );
    
    // SRAM array
    simple_sram_array #(
        .ADDR_WIDTH(ADDR_WIDTH),
        .DATA_WIDTH(DATA_WIDTH)
    ) sram (
        .clk(clk),
        .addr(sram_addr),
        .data_in(sram_data_in),
        .we(sram_we),
        .re(sram_re),
        .cs(sram_cs),
        .data_out(sram_data_out)
    );

endmodule