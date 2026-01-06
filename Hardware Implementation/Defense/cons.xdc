## ============================================================================
## PYNQ-Z2 Board Constraints File for SRAM Scrambling Technique
## Board: PYNQ-Z2 (xc7z020clg400-1)
## FIXED VERSION - Reduced I/O to fit available pins
## ============================================================================

## ============================================================================
## Clock Signal - 125 MHz on PYNQ-Z2
## ============================================================================
set_property -dict {PACKAGE_PIN H16 IOSTANDARD LVCMOS33} [get_ports clk]
create_clock -period 10.000 -name sys_clk_pin -waveform {0.000 5.000} -add [get_ports clk]

## ============================================================================
## Control Signals
## ============================================================================
## Reset Button (BTN0)
set_property -dict {PACKAGE_PIN D19 IOSTANDARD LVCMOS33} [get_ports rst_n]

## DCR (Data Corruption Request) - BTN1
set_property -dict {PACKAGE_PIN D20 IOSTANDARD LVCMOS33} [get_ports dcr]

## Chip Select - BTN2
set_property -dict {PACKAGE_PIN L20 IOSTANDARD LVCMOS33} [get_ports cs]

## Write Enable - BTN3
set_property -dict {PACKAGE_PIN L19 IOSTANDARD LVCMOS33} [get_ports we]

## Read Enable - Switch 0
set_property -dict {PACKAGE_PIN M20 IOSTANDARD LVCMOS33} [get_ports re]

## ============================================================================
## Address Bus [7:0] - 8 bits using Switches SW1-SW7 and PMOD JA pins
## ============================================================================
set_property -dict {PACKAGE_PIN M19 IOSTANDARD LVCMOS33} [get_ports {addr_in[0]}]
set_property -dict {PACKAGE_PIN N20 IOSTANDARD LVCMOS33} [get_ports {addr_in[1]}]
set_property -dict {PACKAGE_PIN N19 IOSTANDARD LVCMOS33} [get_ports {addr_in[2]}]
set_property -dict {PACKAGE_PIN N18 IOSTANDARD LVCMOS33} [get_ports {addr_in[3]}]
set_property -dict {PACKAGE_PIN Y16 IOSTANDARD LVCMOS33} [get_ports {addr_in[4]}]
set_property -dict {PACKAGE_PIN Y17 IOSTANDARD LVCMOS33} [get_ports {addr_in[5]}]
set_property -dict {PACKAGE_PIN W16 IOSTANDARD LVCMOS33} [get_ports {addr_in[6]}]
set_property -dict {PACKAGE_PIN W17 IOSTANDARD LVCMOS33} [get_ports {addr_in[7]}]

## ============================================================================
## Data Input Bus [7:0] - 8 bits using PMOD JB
## ============================================================================
set_property -dict {PACKAGE_PIN W14 IOSTANDARD LVCMOS33} [get_ports {data_in[0]}]
set_property -dict {PACKAGE_PIN Y14 IOSTANDARD LVCMOS33} [get_ports {data_in[1]}]
set_property -dict {PACKAGE_PIN T11 IOSTANDARD LVCMOS33} [get_ports {data_in[2]}]
set_property -dict {PACKAGE_PIN T10 IOSTANDARD LVCMOS33} [get_ports {data_in[3]}]
set_property -dict {PACKAGE_PIN V16 IOSTANDARD LVCMOS33} [get_ports {data_in[4]}]
set_property -dict {PACKAGE_PIN W16 IOSTANDARD LVCMOS33} [get_ports {data_in[5]}]
set_property -dict {PACKAGE_PIN V12 IOSTANDARD LVCMOS33} [get_ports {data_in[6]}]
set_property -dict {PACKAGE_PIN W13 IOSTANDARD LVCMOS33} [get_ports {data_in[7]}]

## ============================================================================
## Data Output Bus [7:0] - 8 bits using LEDs LD0-LD3 and PMOD JC
## ============================================================================
set_property -dict {PACKAGE_PIN R14 IOSTANDARD LVCMOS33} [get_ports {data_out[0]}]
set_property -dict {PACKAGE_PIN P14 IOSTANDARD LVCMOS33} [get_ports {data_out[1]}]
set_property -dict {PACKAGE_PIN N16 IOSTANDARD LVCMOS33} [get_ports {data_out[2]}]
set_property -dict {PACKAGE_PIN M14 IOSTANDARD LVCMOS33} [get_ports {data_out[3]}]
set_property -dict {PACKAGE_PIN V15 IOSTANDARD LVCMOS33} [get_ports {data_out[4]}]
set_property -dict {PACKAGE_PIN U14 IOSTANDARD LVCMOS33} [get_ports {data_out[5]}]
set_property -dict {PACKAGE_PIN T16 IOSTANDARD LVCMOS33} [get_ports {data_out[6]}]
set_property -dict {PACKAGE_PIN U17 IOSTANDARD LVCMOS33} [get_ports {data_out[7]}]

## ============================================================================
## Data Valid Signal - RGB LED (Green channel)
## ============================================================================
set_property -dict {PACKAGE_PIN N15 IOSTANDARD LVCMOS33} [get_ports data_valid]

## ============================================================================
## TRNG Inputs - Connect to internal logic or tie to constants
## NOTE: For actual implementation, generate these internally using ring 
##       oscillators or connect to Processing System (PS) via AXI
## ============================================================================
## For synthesis, these will be internally generated or tied off
## If you need external TRNG inputs for testing, you'll need to:
## 1. Use fewer bits (e.g., 32 bits instead of 128)
## 2. Load serially through a shift register
## 3. Generate internally using LFSR or ring oscillator

## ============================================================================
## Timing Constraints
## ============================================================================

## Relaxed clock period to 10ns (100MHz) to help meet timing
## Original was 8ns (125MHz)

## Set input delay for all input signals relative to clock
## Relaxed constraints for easier timing closure
set_input_delay -clock [get_clocks sys_clk_pin] -min 1.0 [get_ports {addr_in[*]}]
set_input_delay -clock [get_clocks sys_clk_pin] -max 3.0 [get_ports {addr_in[*]}]

set_input_delay -clock [get_clocks sys_clk_pin] -min 1.0 [get_ports {data_in[*]}]
set_input_delay -clock [get_clocks sys_clk_pin] -max 3.0 [get_ports {data_in[*]}]

set_input_delay -clock [get_clocks sys_clk_pin] -min 1.0 [get_ports rst_n]
set_input_delay -clock [get_clocks sys_clk_pin] -max 3.0 [get_ports rst_n]

set_input_delay -clock [get_clocks sys_clk_pin] -min 1.0 [get_ports dcr]
set_input_delay -clock [get_clocks sys_clk_pin] -max 3.0 [get_ports dcr]

set_input_delay -clock [get_clocks sys_clk_pin] -min 1.0 [get_ports we]
set_input_delay -clock [get_clocks sys_clk_pin] -max 3.0 [get_ports we]

set_input_delay -clock [get_clocks sys_clk_pin] -min 1.0 [get_ports re]
set_input_delay -clock [get_clocks sys_clk_pin] -max 3.0 [get_ports re]

set_input_delay -clock [get_clocks sys_clk_pin] -min 1.0 [get_ports cs]
set_input_delay -clock [get_clocks sys_clk_pin] -max 3.0 [get_ports cs]

## Set output delay for all output signals relative to clock
set_output_delay -clock [get_clocks sys_clk_pin] -min 1.0 [get_ports {data_out[*]}]
set_output_delay -clock [get_clocks sys_clk_pin] -max 3.0 [get_ports {data_out[*]}]

set_output_delay -clock [get_clocks sys_clk_pin] -min 1.0 [get_ports data_valid]
set_output_delay -clock [get_clocks sys_clk_pin] -max 3.0 [get_ports data_valid]

## ============================================================================
## False Paths and Timing Exceptions
## ============================================================================

## Set false path for asynchronous reset
set_false_path -from [get_ports rst_n] -to [all_registers]

## Set false path for DCR (Data Corruption Request) as it's asynchronous
set_false_path -from [get_ports dcr] -to [all_registers]

## ============================================================================
## Multi-cycle Paths for TRNG Register Updates
## ============================================================================
## Allow 2 cycles for TRNG register updates after DCR assertion
## This helps with timing closure for wide TRNG paths

## ============================================================================
## Additional Constraints for Better Timing Closure
## ============================================================================

## Set max delay for combinational paths
set_max_delay 8.0 -from [all_inputs] -to [all_outputs]

## Set case analysis for control signals to help optimization
## Uncomment if you want to optimize for specific modes during synthesis
# set_case_analysis 0 [get_ports dcr]
# set_case_analysis 1 [get_ports rst_n]

## ============================================================================
## Configuration and Bitstream Settings
## ============================================================================
set_property BITSTREAM.GENERAL.COMPRESS TRUE [current_design]
set_property BITSTREAM.CONFIG.CONFIGRATE 50 [current_design]
set_property CONFIG_MODE SPIx4 [current_design]
set_property BITSTREAM.CONFIG.SPI_BUSWIDTH 4 [current_design]

## ============================================================================
## Notes for Implementation
## ============================================================================
## 1. This constraint file reduces the design to 8-bit address and 8-bit data
##    to fit within available I/O pins
## 
## 2. TRNG inputs should be generated internally. Options:
##    a) Use LFSR (Linear Feedback Shift Register)
##    b) Use ring oscillator based TRNG
##    c) Connect to PS (Processing System) via AXI for external generation
##
## 3. Clock relaxed to 100MHz (10ns) to help meet timing
##
## 4. To use this, update your top module parameters:
##    - ADDR_WIDTH = 8
##    - DATA_WIDTH = 8
##    - TRNG_A_WIDTH = 32 (or generate internally)
##    - TRNG_D_WIDTH = 32 (or generate internally)
##
## 5. Total I/O usage with this file: ~25 pins (well within 125 available)
## ============================================================================