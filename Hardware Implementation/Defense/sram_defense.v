// =============================================================================
// Staged XOR SRAM Scrambling - Advanced Implementation
// Based on: pso_defense_combo_a32.py staged address mapping
// =============================================================================

// =============================================================================
// Module: staged_xor_addr_mapper
// Description: Stage-based address mapping (FIX-A attack defense)
// Maps addresses based on low bits (stage/group) with cumulative XOR
// =============================================================================
module staged_xor_addr_mapper #(
    parameter ADDR_WIDTH = 32,
    parameter LOW_BITS = 2,        // Number of bits for stage selection
    parameter TRNG_WIDTH = 128     // TRNG width (must be divisible by 4)
)(
    input  [ADDR_WIDTH-1:0] addr_in,
    input  [TRNG_WIDTH-1:0] trng,
    output [ADDR_WIDTH-1:0] addr_out
);
    localparam NUM_STAGES = 1 << LOW_BITS;  // 4 stages for 2-bit
    localparam HIGH_BITS = ADDR_WIDTH - LOW_BITS;
    localparam PART_WIDTH = TRNG_WIDTH / 4;  // Split TRNG into 4 parts
    
    // Extract stage selector (low bits) and high address bits
    wire [LOW_BITS-1:0] stage_sel;
    wire [HIGH_BITS-1:0] addr_high;
    
    assign stage_sel = addr_in[LOW_BITS-1:0];
    assign addr_high = addr_in[ADDR_WIDTH-1:LOW_BITS];
    
    // Extract TRNG parts (v0, v1, v2, v3)
    wire [PART_WIDTH-1:0] v0, v1, v2, v3;
    assign v0 = trng[PART_WIDTH-1:0];
    assign v1 = trng[2*PART_WIDTH-1:PART_WIDTH];
    assign v2 = trng[3*PART_WIDTH-1:2*PART_WIDTH];
    assign v3 = trng[TRNG_WIDTH-1:3*PART_WIDTH];
    
    // Truncate to HIGH_BITS if needed
    wire [HIGH_BITS-1:0] v0_trunc, v1_trunc, v2_trunc, v3_trunc;
    assign v0_trunc = v0[HIGH_BITS-1:0];
    assign v1_trunc = v1[HIGH_BITS-1:0];
    assign v2_trunc = v2[HIGH_BITS-1:0];
    assign v3_trunc = v3[HIGH_BITS-1:0];
    
    // Staged XOR computation
    // Stage 0: XOR with v0, v1, v2, v3
    // Stage 1: XOR with v1, v2, v3
    // Stage 2: XOR with v2, v3
    // Stage 3: XOR with v3
    wire [HIGH_BITS-1:0] stage_result [0:NUM_STAGES-1];
    
    // Stage 0: addr_high ^ v0 ^ v1 ^ v2 ^ v3
    assign stage_result[0] = addr_high ^ v0_trunc ^ v1_trunc ^ v2_trunc ^ v3_trunc;
    
    // Stage 1: addr_high ^ v1 ^ v2 ^ v3
    assign stage_result[1] = addr_high ^ v1_trunc ^ v2_trunc ^ v3_trunc;
    
    // Stage 2: addr_high ^ v2 ^ v3
    assign stage_result[2] = addr_high ^ v2_trunc ^ v3_trunc;
    
    // Stage 3: addr_high ^ v3
    assign stage_result[3] = addr_high ^ v3_trunc;
    
    // Select result based on stage
    wire [HIGH_BITS-1:0] mapped_high;
    assign mapped_high = (stage_sel == 2'd0) ? stage_result[0] :
                         (stage_sel == 2'd1) ? stage_result[1] :
                         (stage_sel == 2'd2) ? stage_result[2] :
                                               stage_result[3];
    
    // Reconstruct output address: {stage_sel, mapped_high}
    assign addr_out = {stage_sel, mapped_high};

endmodule

// =============================================================================
// Module: data_xor_mapper
// Description: Data mapping/demapping with folded TRNG
// =============================================================================
module data_xor_mapper #(
    parameter DATA_WIDTH = 32,
    parameter TRNG_WIDTH = 128
)(
    input  [DATA_WIDTH-1:0] data_in,
    input  [TRNG_WIDTH-1:0] trng,
    output [DATA_WIDTH-1:0] data_out
);
    // Fold TRNG to DATA_WIDTH by XORing chunks
    localparam NUM_CHUNKS = (TRNG_WIDTH + DATA_WIDTH - 1) / DATA_WIDTH;
    
    wire [DATA_WIDTH-1:0] trng_chunks [0:NUM_CHUNKS-1];
    wire [DATA_WIDTH-1:0] folded_trng;
    
    genvar i;
    generate
        for (i = 0; i < NUM_CHUNKS; i = i + 1) begin : gen_chunks
            if (i == NUM_CHUNKS - 1) begin
                // Last chunk might be partial
                localparam REMAINING = TRNG_WIDTH - (i * DATA_WIDTH);
                if (REMAINING >= DATA_WIDTH) begin
                    assign trng_chunks[i] = trng[(i+1)*DATA_WIDTH-1:i*DATA_WIDTH];
                end else begin
                    assign trng_chunks[i] = {{(DATA_WIDTH-REMAINING){1'b0}}, trng[TRNG_WIDTH-1:i*DATA_WIDTH]};
                end
            end else begin
                assign trng_chunks[i] = trng[(i+1)*DATA_WIDTH-1:i*DATA_WIDTH];
            end
        end
    endgenerate
    
    // XOR all chunks together
    generate
        if (NUM_CHUNKS == 1)
            assign folded_trng = trng_chunks[0];
        else if (NUM_CHUNKS == 2)
            assign folded_trng = trng_chunks[0] ^ trng_chunks[1];
        else if (NUM_CHUNKS == 3)
            assign folded_trng = trng_chunks[0] ^ trng_chunks[1] ^ trng_chunks[2];
        else if (NUM_CHUNKS == 4)
            assign folded_trng = trng_chunks[0] ^ trng_chunks[1] ^ trng_chunks[2] ^ trng_chunks[3];
    endgenerate
    
    // Final XOR with data
    assign data_out = data_in ^ folded_trng;

endmodule

// =============================================================================
// Module: staged_sram_controller
// Description: SRAM controller with staged address and data scrambling
// =============================================================================
module staged_sram_controller #(
    parameter ADDR_WIDTH = 32,
    parameter DATA_WIDTH = 32,
    parameter LOW_BITS = 2,
    parameter TRNG_A_WIDTH = 128,
    parameter TRNG_D_WIDTH = 128
)(
    input  clk,
    input  rst_n,
    input  dcr,
    
    // TRNG inputs
    input  [TRNG_A_WIDTH-1:0] trng_a_in,
    input  [TRNG_D_WIDTH-1:0] trng_d_in,
    
    // Memory interface from master
    input  [ADDR_WIDTH-1:0] addr_in,
    input  [DATA_WIDTH-1:0] data_in,
    input  we,
    input  re,
    input  cs,
    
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

    // TRNG storage registers
    reg [TRNG_A_WIDTH-1:0] trng_a_r;
    reg [TRNG_D_WIDTH-1:0] trng_d_r;
    
    // Mapped/demapped signals
    wire [ADDR_WIDTH-1:0] addr_mapped;
    wire [DATA_WIDTH-1:0] data_mapped;
    wire [DATA_WIDTH-1:0] data_demapped;
    
    // Pipeline registers
    reg [ADDR_WIDTH-1:0] addr_mapped_reg;
    reg [DATA_WIDTH-1:0] data_mapped_reg;
    reg                  we_reg;
    reg                  re_reg;
    reg                  cs_reg;
    
    reg [DATA_WIDTH-1:0] data_demapped_reg;
    reg                  data_valid_int;
    
    // =============================================================================
    // TRNG Register Update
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
    // Staged Address Mapping
    // =============================================================================
    staged_xor_addr_mapper #(
        .ADDR_WIDTH(ADDR_WIDTH),
        .LOW_BITS(LOW_BITS),
        .TRNG_WIDTH(TRNG_A_WIDTH)
    ) addr_mapper (
        .addr_in(addr_in),
        .trng(trng_a_r),
        .addr_out(addr_mapped)
    );
    
    // =============================================================================
    // Data Mapping (write)
    // =============================================================================
    data_xor_mapper #(
        .DATA_WIDTH(DATA_WIDTH),
        .TRNG_WIDTH(TRNG_D_WIDTH)
    ) data_mapper (
        .data_in(data_in),
        .trng(trng_d_r),
        .data_out(data_mapped)
    );
    
    // =============================================================================
    // Data Demapping (read)
    // =============================================================================
    data_xor_mapper #(
        .DATA_WIDTH(DATA_WIDTH),
        .TRNG_WIDTH(TRNG_D_WIDTH)
    ) data_demapper (
        .data_in(sram_data_out),
        .trng(trng_d_r),
        .data_out(data_demapped)
    );
    
    // =============================================================================
    // Input Pipeline Stage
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
    // Output Pipeline Stage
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
// Module: staged_sram_top
// Description: Top-level with staged scrambling
// =============================================================================
module staged_sram_top #(
    parameter ADDR_WIDTH = 32,
    parameter DATA_WIDTH = 32,
    parameter LOW_BITS = 2,
    parameter TRNG_A_WIDTH = 128,
    parameter TRNG_D_WIDTH = 128
)(
    input  clk,
    input  rst_n,
    input  dcr,
    
    input  [TRNG_A_WIDTH-1:0] trng_a_in,
    input  [TRNG_D_WIDTH-1:0] trng_d_in,
    
    input  [ADDR_WIDTH-1:0] addr_in,
    input  [DATA_WIDTH-1:0] data_in,
    input  we,
    input  re,
    input  cs,
    
    output [DATA_WIDTH-1:0] data_out,
    output                  data_valid
);

    wire [ADDR_WIDTH-1:0] sram_addr;
    wire [DATA_WIDTH-1:0] sram_data_in;
    wire                  sram_we;
    wire                  sram_re;
    wire                  sram_cs;
    wire [DATA_WIDTH-1:0] sram_data_out;
    
    staged_sram_controller #(
        .ADDR_WIDTH(ADDR_WIDTH),
        .DATA_WIDTH(DATA_WIDTH),
        .LOW_BITS(LOW_BITS),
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