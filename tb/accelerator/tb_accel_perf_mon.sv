`timescale 1ns/1ps

module tb_accel_perf_mon;
  logic clk = 0;
  logic rst_n = 0;
  always #5 clk = ~clk;

  logic        ctrl_wr_en = 0;
  logic [31:0] ctrl_wr_data = 0;
  logic        start_pulse = 0;
  logic        ev_busy = 0, ev_act_valid = 0, ev_pool_valid = 0;
  logic        ev_dma_busy = 0, ev_dma_stall = 0, ev_done = 0;

  logic [31:0] reg_perf_ctrl, cnt_exec_cycles, cnt_mac_active, cnt_pe_idle;
  logic [31:0] cnt_dma_stall, cnt_mem_stall, cnt_pool_active;
  logic [31:0] cnt_overlap_cycles, cnt_infer_count, cnt_dma_active;

  accel_perf_mon dut (.*);

  task automatic step_cycles(input integer n);
    repeat (n) @(posedge clk);
  endtask

  initial begin
    // 1. Reset check
    step_cycles(3);
    @(negedge clk); rst_n = 1;
    #1;
    if (reg_perf_ctrl !== 32'h0000_0001 || cnt_exec_cycles !== 0 || cnt_infer_count !== 0)
      $fatal(1, "Reset mismatch: ctrl=0x%08x exec=%0d", reg_perf_ctrl, cnt_exec_cycles);

    // 2. Known event counts:
    //    - 10 cycles busy + act_valid + dma_busy
    //    -  4 cycles busy + pool_valid
    //    -  6 cycles busy + idle (mem_stall) + dma_stall + dma_busy
    //    -  3 cycles idle (no busy) + dma_busy + dma_stall
    @(negedge clk);
    ev_busy = 1; ev_act_valid = 1; ev_dma_busy = 1;
    step_cycles(10);
    @(negedge clk);
    ev_act_valid = 0; ev_dma_busy = 0; ev_pool_valid = 1;
    step_cycles(4);
    @(negedge clk);
    ev_pool_valid = 0; ev_dma_busy = 1; ev_dma_stall = 1;
    step_cycles(6);
    @(negedge clk);
    ev_busy = 0; ev_done = 1;
    step_cycles(3);
    @(negedge clk);
    ev_done = 0; ev_dma_busy = 0; ev_dma_stall = 0;
    #1;

    if (cnt_exec_cycles !== 20)    $fatal(1, "exec=%0d exp 20", cnt_exec_cycles);
    if (cnt_mac_active !== 10)     $fatal(1, "mac=%0d exp 10", cnt_mac_active);
    if (cnt_pe_idle !== 10)        $fatal(1, "idle=%0d exp 10", cnt_pe_idle);
    if (cnt_pool_active !== 4)     $fatal(1, "pool=%0d exp 4", cnt_pool_active);
    if (cnt_mem_stall !== 6)       $fatal(1, "mem_stall=%0d exp 6", cnt_mem_stall);
    if (cnt_dma_active !== 19)     $fatal(1, "dma_active=%0d exp 19", cnt_dma_active);
    if (cnt_dma_stall !== 9)       $fatal(1, "dma_stall=%0d exp 9", cnt_dma_stall);
    if (cnt_overlap_cycles !== 16) $fatal(1, "overlap=%0d exp 16", cnt_overlap_cycles);
    if (cnt_infer_count !== 1)     $fatal(1, "infer=%0d exp 1", cnt_infer_count);
    if (cnt_exec_cycles !== (cnt_mac_active + cnt_pe_idle)) $fatal(1, "Conservation #1 broken");
    if (cnt_pe_idle !== (cnt_pool_active + cnt_mem_stall))  $fatal(1, "Conservation #2 broken");

    // 3. Disable freeze test (EN=0)
    @(negedge clk);
    ctrl_wr_en = 1; ctrl_wr_data = 32'h0000_0000;
    step_cycles(1);
    @(negedge clk);
    ctrl_wr_en = 0; ev_busy = 1; ev_act_valid = 1;
    step_cycles(5);
    @(negedge clk);
    ev_busy = 0; ev_act_valid = 0;
    #1;
    if (cnt_exec_cycles !== 20 || cnt_mac_active !== 10)
      $fatal(1, "Disable freeze failed: exec=%0d mac=%0d", cnt_exec_cycles, cnt_mac_active);

    // 4. AUTO_CLR_ON_START test (EN=1, AUTO_CLR=1 -> 0x5)
    @(negedge clk);
    ctrl_wr_en = 1; ctrl_wr_data = 32'h0000_0005;
    step_cycles(1);
    @(negedge clk);
    ctrl_wr_en = 0; start_pulse = 1;
    step_cycles(1);
    @(negedge clk);
    start_pulse = 0;
    #1;
    if (cnt_exec_cycles !== 0 || cnt_infer_count !== 0 || cnt_dma_active !== 0)
      $fatal(1, "AUTO_CLR_ON_START failed");

    // 5. Multiple consecutive inferences
    repeat (3) begin
      @(negedge clk); ev_busy = 1; ev_act_valid = 1; step_cycles(5);
      @(negedge clk); ev_busy = 0; ev_act_valid = 0; ev_done = 1; step_cycles(2);
      @(negedge clk); ev_done = 0; step_cycles(1);
    end
    #1;
    if (cnt_infer_count !== 3 || cnt_exec_cycles !== 15)
      $fatal(1, "Multi-inference mismatch: infer=%0d exec=%0d", cnt_infer_count, cnt_exec_cycles);

    // 6. Saturation & sticky overflow test
    dut.cnt_exec_cycles = 32'hFFFF_FFFE;
    @(negedge clk); ev_busy = 1; step_cycles(4);
    @(negedge clk); ev_busy = 0;
    #1;
    if (cnt_exec_cycles !== 32'hFFFF_FFFF || !reg_perf_ctrl[8])
      $fatal(1, "Saturation/overflow fail: val=0x%08x ctrl=0x%08x", cnt_exec_cycles, reg_perf_ctrl);

    // 7. Manual CLR resets counters and sticky overflow flags
    @(negedge clk);
    ctrl_wr_en = 1; ctrl_wr_data = 32'h0000_0003; // EN=1, CLR=1
    step_cycles(1);
    @(negedge clk);
    ctrl_wr_en = 0;
    #1;
    if (cnt_exec_cycles !== 0 || reg_perf_ctrl[16:8] !== 0)
      $fatal(1, "CLR failed: exec=%0d ctrl=0x%08x", cnt_exec_cycles, reg_perf_ctrl);

    $display("PASS: tb_accel_perf_mon ALL 7 TESTS PASSED (counts, conservation, freeze, auto-clr, multi-infer, saturation/ovf, clr)");
    $finish(0);
  end
endmodule
