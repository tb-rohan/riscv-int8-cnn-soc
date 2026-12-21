`timescale 1ns/1ps

/**
 * Module: accel_perf_mon
 * Description: Hardware Performance Monitoring Unit for the INT8 CNN Accelerator.
 *
 * All counters are 32-bit saturating (clamp at 32'hFFFF_FFFF with sticky
 * overflow flag in perf_ctrl[15:8]). Counters are reset by !rst_n, by writing
 * CLR=1 (perf_ctrl[1]), or on start_pulse when AUTO_CLR_ON_START=1 (perf_ctrl[2]).
 *
 * Conservation Invariants (when enabled and not saturated):
 *   exec_cycles == mac_active + pe_idle
 *   pe_idle     == pool_active + mem_stall
 *   overlap_cyc <= min(exec_cycles, dma_active)
 */
module accel_perf_mon (
  input  logic        clk,
  input  logic        rst_n,

  // Control from accel_top MMIO (offset 0x40)
  input  logic        ctrl_wr_en,
  input  logic [31:0] ctrl_wr_data,
  input  logic        start_pulse,

  // Hardware event probes (mutually exclusive where noted)
  input  logic        ev_busy,
  input  logic        ev_act_valid,
  input  logic        ev_pool_valid,
  input  logic        ev_dma_busy,
  input  logic        ev_dma_stall,
  input  logic        ev_done,

  // Register readback outputs (offsets 0x40..0x64)
  output logic [31:0] reg_perf_ctrl,
  output logic [31:0] cnt_exec_cycles,
  output logic [31:0] cnt_mac_active,
  output logic [31:0] cnt_pe_idle,
  output logic [31:0] cnt_dma_stall,
  output logic [31:0] cnt_mem_stall,
  output logic [31:0] cnt_pool_active,
  output logic [31:0] cnt_overlap_cycles,
  output logic [31:0] cnt_infer_count,
  output logic [31:0] cnt_dma_active
);

  logic       en;
  logic       auto_clr;
  logic [8:0] ovf;
  logic       prev_done;

  logic inc_exec;
  logic inc_mac;
  logic inc_idle;
  logic inc_dma_stall;
  logic inc_mem_stall;
  logic inc_pool;
  logic inc_overlap;
  logic inc_infer;
  logic inc_dma_active;
  logic clear_all;

  assign clear_all      = (ctrl_wr_en && ctrl_wr_data[1]) || (auto_clr && start_pulse);
  assign inc_exec       = en && ev_busy;
  assign inc_mac        = en && ev_busy && ev_act_valid;
  assign inc_idle       = en && ev_busy && !ev_act_valid;
  assign inc_dma_stall  = en && ev_dma_stall;
  assign inc_mem_stall  = en && ev_busy && !ev_act_valid && !ev_pool_valid;
  assign inc_pool       = en && ev_busy && ev_pool_valid;
  assign inc_overlap    = en && ev_busy && ev_dma_busy;
  assign inc_infer      = en && ev_done && !prev_done;
  assign inc_dma_active = en && ev_dma_busy;

  assign reg_perf_ctrl = {15'd0, ovf, 5'd0, auto_clr, 1'b0, en};

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      en                 <= 1'b1;
      auto_clr           <= 1'b0;
      ovf                <= 9'd0;
      prev_done          <= 1'b0;
      cnt_exec_cycles    <= 32'd0;
      cnt_mac_active     <= 32'd0;
      cnt_pe_idle        <= 32'd0;
      cnt_dma_stall      <= 32'd0;
      cnt_mem_stall      <= 32'd0;
      cnt_pool_active    <= 32'd0;
      cnt_overlap_cycles <= 32'd0;
      cnt_infer_count    <= 32'd0;
      cnt_dma_active     <= 32'd0;
    end else begin
      prev_done <= ev_done;

      if (ctrl_wr_en) begin
        en       <= ctrl_wr_data[0];
        auto_clr <= ctrl_wr_data[2];
      end

      if (clear_all) begin
        ovf                <= 9'd0;
        cnt_exec_cycles    <= 32'd0;
        cnt_mac_active     <= 32'd0;
        cnt_pe_idle        <= 32'd0;
        cnt_dma_stall      <= 32'd0;
        cnt_mem_stall      <= 32'd0;
        cnt_pool_active    <= 32'd0;
        cnt_overlap_cycles <= 32'd0;
        cnt_infer_count    <= 32'd0;
        cnt_dma_active     <= 32'd0;
      end else begin
        if (inc_exec) begin
          if (cnt_exec_cycles == 32'hFFFF_FFFF) ovf[0] <= 1'b1;
          else cnt_exec_cycles <= cnt_exec_cycles + 32'd1;
        end
        if (inc_mac) begin
          if (cnt_mac_active == 32'hFFFF_FFFF) ovf[1] <= 1'b1;
          else cnt_mac_active <= cnt_mac_active + 32'd1;
        end
        if (inc_idle) begin
          if (cnt_pe_idle == 32'hFFFF_FFFF) ovf[2] <= 1'b1;
          else cnt_pe_idle <= cnt_pe_idle + 32'd1;
        end
        if (inc_dma_stall) begin
          if (cnt_dma_stall == 32'hFFFF_FFFF) ovf[3] <= 1'b1;
          else cnt_dma_stall <= cnt_dma_stall + 32'd1;
        end
        if (inc_mem_stall) begin
          if (cnt_mem_stall == 32'hFFFF_FFFF) ovf[4] <= 1'b1;
          else cnt_mem_stall <= cnt_mem_stall + 32'd1;
        end
        if (inc_pool) begin
          if (cnt_pool_active == 32'hFFFF_FFFF) ovf[5] <= 1'b1;
          else cnt_pool_active <= cnt_pool_active + 32'd1;
        end
        if (inc_overlap) begin
          if (cnt_overlap_cycles == 32'hFFFF_FFFF) ovf[6] <= 1'b1;
          else cnt_overlap_cycles <= cnt_overlap_cycles + 32'd1;
        end
        if (inc_infer) begin
          if (cnt_infer_count == 32'hFFFF_FFFF) ovf[7] <= 1'b1;
          else cnt_infer_count <= cnt_infer_count + 32'd1;
        end
        if (inc_dma_active) begin
          if (cnt_dma_active == 32'hFFFF_FFFF) ovf[8] <= 1'b1;
          else cnt_dma_active <= cnt_dma_active + 32'd1;
        end
      end
    end
  end

endmodule
