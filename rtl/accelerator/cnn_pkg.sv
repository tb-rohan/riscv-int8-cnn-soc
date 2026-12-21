`timescale 1ns/1ps

`ifndef CNN_ARRAY_N
`define CNN_ARRAY_N 4
`endif

package cnn_pkg;
  parameter int DATA_W = 8;
  parameter int ACC_W = 32;
  parameter int N = `CNN_ARRAY_N;
  parameter int N_W = $clog2(N);
  parameter int ACT_W = N * DATA_W;
  parameter int BIAS_W = N * ACC_W;
  parameter int WORD_BYTES = N;
  parameter int BYTE_OFF_W = $clog2(WORD_BYTES);
  parameter int MEM_BYTES = 16384;
  parameter int MEM_WORDS = MEM_BYTES / WORD_BYTES;
  parameter int WORD_ADDR_W = $clog2(MEM_WORDS);
  parameter int BIAS_MEM_BYTES = 4096;
  parameter int BIAS_BYTES = N * (ACC_W / 8);
  parameter int BIAS_BYTE_W = $clog2(BIAS_BYTES);
  parameter int BIAS_DEPTH = BIAS_MEM_BYTES / BIAS_BYTES;
  parameter int TILE_P = 16;
  parameter int TILE_W = 4;
  parameter int ADDR_W = 14;
  parameter int PC_W = 6;
  parameter int INSTR_W = 128;
  parameter int CFG_W = 90;
  // Exact pipeline drain wait: 1 (mem_ctrl stream reg) + (2*N-1) (pe_array) + 5 (post_proc) = 2*N+5
  parameter int DRAIN_WAIT = 2 * N + 5;
  // Capability ID: [31:24]=major(1), [23:16]=rows(N), [15:8]=cols(N), [7:0]=precision(8)
  parameter logic [31:0] CAP_ID = 32'h0100_0008 | (N << 16) | (N << 8);

  typedef enum logic [1:0] {OP_CONV = 2'd0, OP_POOL = 2'd1, OP_FC = 2'd2, OP_HALT = 2'd3} op_e;

  typedef struct packed {
    op_e op;
    logic [7:0] in_h;
    logic [7:0] in_w;
    logic [9:0] in_c;
    logic [7:0] out_c;
    logic [3:0] kernel;
    logic [3:0] stride;
    logic [3:0] pad;
    logic relu_en;
    logic [11:0] w_base;
    logic [7:0] b_base;
    logic [15:0] quant_mult;
    logic [4:0] quant_shift;
  } layer_cfg_t;
endpackage
