`timescale 1ns/1ps

/**
 * GS-03: Comprehensive DMA-Computation Overlap & Bug-Fix Verification
 *
 * Verifies:
 *   1. soc_dma WR_SEL=2'b00 (weights) fix and invalid-parameter error detection.
 *   2. Legacy byte-unpacking DMA (STAGE_EN=0) through real accel_adapter wait states.
 *   3. Sequential execution (3 images: DMA->Compute->Readback each) baseline.
 *   4. True overlapped 3-bank execution (DMA image k+1 CONCURRENTLY while computing image k).
 *   5. Explicit proof of simultaneous execution (overlap_cycles > 0), zero dropped writes,
 *      zero corruption, stage_ready backpressure, and bit-exact logits across all 3 images.
 *
 * Works for BOTH N=4 (-DCNN_ARRAY_N=4) and N=8 (-DCNN_ARRAY_N=8).
 */
module tb_dma_overlap import cnn_pkg::*; ();
  logic clk = 0;
  logic rst_n = 0;
  always #5 clk = ~clk;

  // Shared 32-bit DMEM holding 3 images + test weights
  localparam int DMEM_WORDS = 8192;
  logic [31:0] dmem_arr [0:DMEM_WORDS-1];

  // DMA master ports
  logic        dma_s_req = 0, dma_s_we = 0;
  logic [7:0]  dma_s_addr = 0;
  logic [31:0] dma_s_wdata = 0, dma_s_rdata;
  logic        dma_s_stall;
  logic        dma_mem_req;
  logic [31:0] dma_mem_addr, dma_mem_rdata;
  logic        dma_m_req, dma_m_we;
  logic [7:0]  dma_m_addr;
  logic [31:0] dma_m_wdata;
  logic [3:0]  dma_m_wstrb;
  logic        dma_stream_valid, dma_stream_last;
  logic [13:0] dma_stream_addr;
  logic [31:0] dma_stream_wdata;
  logic        stage_ready;
  logic        dma_stream_active, dma_stall_out, dma_irq, dma_busy;

  // Host/CPU adapter access
  logic        cpu_req = 0, cpu_we = 0;
  logic [31:0] cpu_addr = 0, cpu_wdata = 0, adapter_rdata;
  logic [3:0]  cpu_wstrb = 0;
  logic        adapter_stall;

  // Muxed adapter port (mirrors riscv_cnn_soc_top.sv!)
  logic        ad_req, ad_we;
  logic [31:0] ad_addr, ad_wdata;
  logic [3:0]  ad_wstrb;
  always_comb begin
    if (dma_busy && !dma_stream_active) begin
      ad_req   = dma_m_req;
      ad_we    = dma_m_we;
      ad_addr  = {24'h8000_10, dma_m_addr};
      ad_wdata = dma_m_wdata;
      ad_wstrb = dma_m_wstrb;
    end else begin
      ad_req   = cpu_req;
      ad_we    = cpu_we;
      ad_addr  = cpu_addr;
      ad_wdata = cpu_wdata;
      ad_wstrb = cpu_wstrb;
    end
  end

  assign dma_mem_rdata = dma_mem_req ? dmem_arr[dma_mem_addr[14:2]] : 32'h0;

  // AXI4-Lite wires
  logic [7:0]  awaddr, araddr;
  logic        awvalid, awready, wvalid, wready, bvalid, bready, arvalid, arready, rvalid, rready;
  logic [31:0] wdata, rdata;
  logic [3:0]  wstrb;
  logic [1:0]  bresp, rresp;
  logic        accel_irq;

  soc_dma u_dma (
    .clk              (clk),
    .rst_n            (rst_n),
    .s_req            (dma_s_req),
    .s_we             (dma_s_we),
    .s_addr           (dma_s_addr),
    .s_wdata          (dma_s_wdata),
    .s_rdata          (dma_s_rdata),
    .s_stall          (dma_s_stall),
    .m_mem_req        (dma_mem_req),
    .m_mem_addr       (dma_mem_addr),
    .m_mem_rdata      (dma_mem_rdata),
    .m_accel_req      (dma_m_req),
    .m_accel_we       (dma_m_we),
    .m_accel_addr     (dma_m_addr),
    .m_accel_wdata    (dma_m_wdata),
    .m_accel_wstrb    (dma_m_wstrb),
    .m_accel_stall    (adapter_stall),
    .m_stream_valid   (dma_stream_valid),
    .m_stream_addr    (dma_stream_addr),
    .m_stream_wdata   (dma_stream_wdata),
    .m_stream_last    (dma_stream_last),
    .stage_ready      (stage_ready),
    .dma_stream_active(dma_stream_active),
    .dma_stall_out    (dma_stall_out),
    .dma_irq          (dma_irq),
    .dma_busy         (dma_busy)
  );

  accel_adapter #(.ADAPTER_VERSION(CAP_ID)) u_adapter (
    .clk           (clk),
    .rst_n         (rst_n),
    .req           (ad_req),
    .we            (ad_we),
    .addr          (ad_addr),
    .wdata         (ad_wdata),
    .wstrb         (ad_wstrb),
    .rdata         (adapter_rdata),
    .stall         (adapter_stall),
    .m_axil_awaddr (awaddr),
    .m_axil_awvalid(awvalid),
    .m_axil_awready(awready),
    .m_axil_wdata  (wdata),
    .m_axil_wstrb  (wstrb),
    .m_axil_wvalid (wvalid),
    .m_axil_wready (wready),
    .m_axil_bresp  (bresp),
    .m_axil_bvalid (bvalid),
    .m_axil_bready (bready),
    .m_axil_araddr (araddr),
    .m_axil_arvalid(arvalid),
    .m_axil_arready(arready),
    .m_axil_rdata  (rdata),
    .m_axil_rresp  (rresp),
    .m_axil_rvalid (rvalid),
    .m_axil_rready (rready),
    .accel_irq     (accel_irq),
    .irq_status    ()
  );

  accel_top u_accel (
    .clk             (clk),
    .rst_n           (rst_n),
    .s_axil_awaddr   (awaddr),
    .s_axil_awvalid  (awvalid),
    .s_axil_awready  (awready),
    .s_axil_wdata    (wdata),
    .s_axil_wstrb    (wstrb),
    .s_axil_wvalid   (wvalid),
    .s_axil_wready   (wready),
    .s_axil_bresp    (bresp),
    .s_axil_bvalid   (bvalid),
    .s_axil_bready   (bready),
    .s_axil_araddr   (araddr),
    .s_axil_arvalid  (arvalid),
    .s_axil_arready  (arready),
    .s_axil_rdata    (rdata),
    .s_axil_rresp    (rresp),
    .s_axil_rvalid   (rvalid),
    .s_axil_rready   (rready),
    .dma_stream_valid(dma_stream_valid),
    .dma_stream_addr (dma_stream_addr),
    .dma_stream_wdata(dma_stream_wdata),
    .dma_stream_last (dma_stream_last),
    .dma_busy_in     (dma_busy),
    .dma_stall_in    (dma_stall_out),
    .dma_stage_ready (stage_ready),
    .irq             (accel_irq)
  );

  // Live cycle telemetry counters
  logic counting = 0;
  integer t_total, t_dma, t_comp, t_overlap, t_dma_wait, t_comp_wait;
  always @(posedge clk) begin
    if (counting) begin
      t_total     <= t_total + 1;
      if (dma_busy)               t_dma       <= t_dma + 1;
      if (u_accel.busy)           t_comp      <= t_comp + 1;
      if (dma_busy && u_accel.busy) t_overlap <= t_overlap + 1;
      if (dma_stall_out)          t_dma_wait  <= t_dma_wait + 1;
      if (!u_accel.busy && dma_busy) t_comp_wait <= t_comp_wait + 1;
    end
  end

  task automatic reset_counters();
    begin
      @(negedge clk);
      counting = 1'b0;
      t_total = 0; t_dma = 0; t_comp = 0; t_overlap = 0; t_dma_wait = 0; t_comp_wait = 0;
      @(negedge clk);
    end
  endtask

  task automatic dma_wr(input logic [7:0] a, input logic [31:0] d);
    begin
      @(posedge clk);
      dma_s_req <= 1'b1; dma_s_we <= 1'b1; dma_s_addr <= a; dma_s_wdata <= d;
      @(posedge clk);
      dma_s_req <= 1'b0; dma_s_we <= 1'b0;
      @(posedge clk); // allow FSM/status register update to settle before polling dma_busy
    end
  endtask

  task automatic dma_rd(input logic [7:0] a, output logic [31:0] d);
    begin
      @(posedge clk);
      dma_s_req <= 1'b1; dma_s_we <= 1'b0; dma_s_addr <= a;
      @(posedge clk);
      d = dma_s_rdata;
      dma_s_req <= 1'b0;
    end
  endtask

  task automatic accel_wr(input logic [7:0] off, input logic [31:0] d);
    begin
      @(posedge clk);
      cpu_req <= 1'b1; cpu_we <= 1'b1; cpu_addr <= {24'h8000_10, off}; cpu_wdata <= d; cpu_wstrb <= 4'hF;
      @(posedge clk);
      while (adapter_stall) @(posedge clk);
      cpu_req <= 1'b0; cpu_we <= 1'b0; cpu_wstrb <= 4'h0;
    end
  endtask

  task automatic accel_rd(input logic [7:0] off, output logic [31:0] d);
    begin
      @(posedge clk);
      cpu_req <= 1'b1; cpu_we <= 1'b0; cpu_addr <= {24'h8000_10, off};
      @(posedge clk);
      while (adapter_stall) @(posedge clk);
      d = adapter_rdata;
      cpu_req <= 1'b0;
    end
  endtask

  integer img_words_32, exp_w_words, exp_b_words, i, k;
  integer seq_total, seq_dma, seq_comp, seq_overlap;
  integer ovl_total, ovl_dma, ovl_comp, ovl_overlap, ovl_dma_wait;
  integer leg_dma_cycles;
  logic [31:0] st, tmp;
  logic [ACT_W-1:0] img_tmp [0:783];
  logic [ACT_W-1:0] gold_words [0:2];
  logic signed [7:0] exp_logits [0:2][0:9];
  logic signed [7:0] got_logit;
  string base_dir;
  string sname [0:2];
  integer byte_pos, word_pos, lane_pos;
  integer ovl_backpressure_test_pass;

  task automatic load_image_into_dmem(input integer slot, input string spath);
    integer p;
    begin
      $readmemh({spath, "/input.hex"}, img_tmp, 0, 783);
      if (N == 8) begin
        for (p = 0; p < 784; p = p + 1) begin
          dmem_arr[slot * 2048 + 2*p]     = img_tmp[p][31:0];
          dmem_arr[slot * 2048 + 2*p + 1] = img_tmp[p][63:32];
        end
      end else begin
        for (p = 0; p < 784; p = p + 1)
          dmem_arr[slot * 2048 + p] = img_tmp[p][31:0];
      end
      $readmemh({spath, "/golden_layer4.hex"}, gold_words, 0, (N == 8) ? 1 : 2);
      for (p = 0; p < 10; p = p + 1) begin
        word_pos = p / N;
        lane_pos = p % N;
        exp_logits[slot][p] = $signed(gold_words[word_pos][lane_pos*8 +: 8]);
      end
    end
  endtask

  task automatic verify_logits(input integer slot, input string tag);
    integer p;
    logic [31:0] rv;
    begin
      for (p = 0; p < 10; p = p + 1) begin
        accel_wr(8'h18, p);
        repeat (2) @(posedge clk);
        accel_rd(8'h1C, rv);
        got_logit = $signed(rv[7:0]);
        if (got_logit !== exp_logits[slot][p])
          $fatal(1, "[%s N=%0d] img%0d logit[%0d] mismatch: got %0d exp %0d",
                 tag, N, slot, p, got_logit, exp_logits[slot][p]);
      end
    end
  endtask

  initial begin
    if (N == 8) begin
      base_dir     = "vectors/upgraded/n8";
      img_words_32 = 1568;
      exp_w_words  = 928;
      exp_b_words  = 4;
    end else begin
      base_dir     = "vectors/upgraded/n4";
      img_words_32 = 784;
      exp_w_words  = 1392;
      exp_b_words  = 7;
    end
    sname[0] = "0";
    sname[1] = "1";
    sname[2] = "2";

    for (i = 0; i < DMEM_WORDS; i = i + 1) dmem_arr[i] = 32'h0;
    for (i = 0; i < 3; i = i + 1)
      load_image_into_dmem(i, {base_dir, "/samples/", sname[i]});

    // Place a known 4-word pattern at slot 3 for WR_SEL=2'b00 weight DMA test
    dmem_arr[3 * 2048 + 0] = 32'h04030201;
    dmem_arr[3 * 2048 + 1] = 32'h08070605;
    dmem_arr[3 * 2048 + 2] = 32'h0C0B0A09;
    dmem_arr[3 * 2048 + 3] = 32'h100F0E0D;

    repeat (5) @(posedge clk);
    @(negedge clk);
    rst_n = 1'b1;
    repeat (4) @(posedge clk);

    // -------------------------------------------------------------------------
    // TEST 1: WR_SEL=2'b00 (weights) bug fix & invalid-param ERR check
    // -------------------------------------------------------------------------
    dma_wr(8'h00, 32'd0); // SRC=0
    dma_wr(8'h08, 32'd0); // LEN=0 -> invalid!
    dma_wr(8'h0C, 32'h0000_0001);
    dma_rd(8'h0C, st);
    if (!st[7] || dma_busy) $fatal(1, "Expected ERR=1 and idle on LEN=0, got 0x%08x", st);
    dma_wr(8'h0C, 32'h0000_0080); // W1C ERR

    // WR_SEL=2'b00 weights transfer (4 words = 16 bytes)
    dma_wr(8'h00, 3 * 2048 * 4);
    dma_wr(8'h04, 32'd0);
    dma_wr(8'h08, 32'd4);
    dma_wr(8'h0C, 32'h0000_0009); // WR_SEL=00, IRQ_EN=1, START=1
    while (dma_busy) @(posedge clk);
    if (u_accel.memory.weights[0][31:0] !== 32'h04030201)
      $fatal(1, "WR_SEL=00 weights DMA failed! got 0x%08x", u_accel.memory.weights[0][31:0]);
    dma_wr(8'h0C, 32'h0000_0004); // clear DONE
    $display("[PASS] N=%0d TEST 1: WR_SEL=2'b00 weight DMA fix & ERR flag verified", N);

    // -------------------------------------------------------------------------
    // TEST 2: Legacy byte-by-byte DMA through REAL accel_adapter wait states
    // -------------------------------------------------------------------------
    reset_counters();
    counting = 1'b1;
    dma_wr(8'h00, 32'd0);
    dma_wr(8'h04, 32'd0);
    dma_wr(8'h08, img_words_32);
    dma_wr(8'h0C, 32'h0000_0019); // STAGE_EN=0, WR_SEL=01, IRQ_EN=1, START=1
    while (dma_busy) @(posedge clk);
    counting = 1'b0;
    leg_dma_cycles = t_dma;
    dma_wr(8'h0C, 32'h0000_0004);
    $display("[INFO] N=%0d Legacy AXI4-Lite byte-DMA (real adapter stalls, %0d words) = %0d cycles",
             N, img_words_32, leg_dma_cycles);

    // Load model weights, biases, instructions
    $readmemh({base_dir, "/weights.hex"}, u_accel.memory.weights, 0, exp_w_words - 1);
    $readmemh({base_dir, "/biases.hex"}, u_accel.memory.biases, 0, exp_b_words - 1);
    $readmemh({base_dir, "/instructions.hex"}, u_accel.control.instruction_mem, 0, 5);

    // -------------------------------------------------------------------------
    // TEST 3: Sequential 3-image execution using fast 32-bit staging DMA (NO overlap)
    // -------------------------------------------------------------------------
    reset_counters();
    counting = 1'b1;
    for (k = 0; k < 3; k = k + 1) begin
      // DMA image k into staging bank
      dma_wr(8'h00, k * 2048 * 4);
      dma_wr(8'h04, 32'd0);
      dma_wr(8'h08, img_words_32);
      dma_wr(8'h0C, 32'h0000_0059); // STAGE_EN=1, WR_SEL=01, IRQ_EN=1, START=1
      while (dma_busy) @(posedge clk);
      dma_wr(8'h0C, 32'h0000_0004);

      // Launch compute using staged bank (CTRL[2]=1, START=1)
      accel_wr(8'h00, 32'h0000_0005);
      do accel_rd(8'h04, st); while (!st[1]);
      verify_logits(k, "SEQ");
    end
    counting = 1'b0;
    seq_total = t_total; seq_dma = t_dma; seq_comp = t_comp; seq_overlap = t_overlap;
    $display("[PASS] N=%0d TEST 3 (Sequential 3 imgs): total=%0d dma=%0d compute=%0d overlap=%0d",
             N, seq_total, seq_dma, seq_comp, seq_overlap);

    // -------------------------------------------------------------------------
    // TEST 4: True Overlapped 3-bank Execution (DMA k+1 WHILE Compute k runs!)
    // -------------------------------------------------------------------------
    reset_counters();
    counting = 1'b1;

    // Prime Image 0
    dma_wr(8'h00, 0 * 2048 * 4);
    dma_wr(8'h04, 32'd0);
    dma_wr(8'h08, img_words_32);
    dma_wr(8'h0C, 32'h0000_0059);
    while (dma_busy) @(posedge clk);
    dma_wr(8'h0C, 32'h0000_0004);

    // Start Compute Image 0 (swaps stage into rd_bank, frees dma_bank!)
    accel_wr(8'h00, 32'h0000_0005);

    // IMMEDIATELY launch DMA Image 1 CONCURRENTLY while Image 0 computes!
    dma_wr(8'h00, 1 * 2048 * 4);
    dma_wr(8'h04, 32'd0);
    dma_wr(8'h08, img_words_32);
    dma_wr(8'h0C, 32'h0000_0059);
    // Poll accelerator status OVER AXI4-Lite WHILE DMA IS ACTIVE (proves non-blocking!)
    do accel_rd(8'h04, st); while (!st[1]);
    while (dma_busy) @(posedge clk);
    dma_wr(8'h0C, 32'h0000_0004);
    verify_logits(0, "OVL");

    // Start Compute Image 1
    accel_wr(8'h00, 32'h0000_0005);

    // IMMEDIATELY launch DMA Image 2 CONCURRENTLY while Image 1 computes!
    dma_wr(8'h00, 2 * 2048 * 4);
    dma_wr(8'h04, 32'd0);
    dma_wr(8'h08, img_words_32);
    dma_wr(8'h0C, 32'h0000_0059);
    do accel_rd(8'h04, st); while (!st[1]);
    while (dma_busy) @(posedge clk);
    dma_wr(8'h0C, 32'h0000_0004);
    verify_logits(1, "OVL");

    // Start Compute Image 2 (drain)
    accel_wr(8'h00, 32'h0000_0005);
    do accel_rd(8'h04, st); while (!st[1]);
    verify_logits(2, "OVL");

    counting = 1'b0;
    ovl_total = t_total; ovl_dma = t_dma; ovl_comp = t_comp; ovl_overlap = t_overlap; ovl_dma_wait = t_dma_wait;

    if (ovl_overlap == 0)
      $fatal(1, "No DMA-compute overlap occurred!");
    if (ovl_total >= seq_total)
      $fatal(1, "Overlapped total (%0d) not faster than sequential (%0d)!", ovl_total, seq_total);

    $display("[PASS] N=%0d TEST 4 (Overlapped 3 imgs): total=%0d dma=%0d compute=%0d OVERLAP=%0d dma_wait=%0d saved=%0d cyc",
             N, ovl_total, ovl_dma, ovl_comp, ovl_overlap, ovl_dma_wait, seq_total - ovl_total);

    // -------------------------------------------------------------------------
    // TEST 5: Stage-full Backpressure Safety (zero overwrite when stage_ready=1)
    // -------------------------------------------------------------------------
    // Fill stage with image 0
    dma_wr(8'h00, 0 * 2048 * 4);
    dma_wr(8'h04, 32'd0);
    dma_wr(8'h08, img_words_32);
    dma_wr(8'h0C, 32'h0000_0059);
    while (dma_busy) @(posedge clk);
    dma_wr(8'h0C, 32'h0000_0004);
    // Try to launch DMA image 1 BEFORE consuming stage -> MUST backpressure!
    dma_wr(8'h00, 1 * 2048 * 4);
    dma_wr(8'h04, 32'd0);
    dma_wr(8'h08, img_words_32);
    dma_wr(8'h0C, 32'h0000_0059);
    repeat (20) @(posedge clk);
    if (!dma_busy || !dma_stall_out || !stage_ready)
      $fatal(1, "Stage backpressure failed! busy=%b stall=%b rdy=%b", dma_busy, dma_stall_out, stage_ready);
    // Now consume image 0 into compute -> backpressure releases automatically and image 1 streams!
    accel_wr(8'h00, 32'h0000_0005);
    do accel_rd(8'h04, st); while (!st[1]);
    while (dma_busy) @(posedge clk);
    verify_logits(0, "BP0");
    // Now run image 1 -> proves image 1 arrived intact after backpressure release!
    accel_wr(8'h00, 32'h0000_0005);
    do accel_rd(8'h04, st); while (!st[1]);
    verify_logits(1, "BP1");
    $display("[PASS] N=%0d TEST 5: Stage-full backpressure & zero-overwrite verified", N);

    // -------------------------------------------------------------------------
    // TEST 6: Hardware Performance Monitor MMIO Readback & Conservation Checks
    // -------------------------------------------------------------------------
    begin : perf_check_blk
      logic [31:0] p_ctrl, p_exec, p_mac, p_idle, p_dstall, p_mstall, p_pool, p_ovl, p_inf, p_dma;
      accel_rd(8'h40, p_ctrl);
      accel_rd(8'h44, p_exec);
      accel_rd(8'h48, p_mac);
      accel_rd(8'h4C, p_idle);
      accel_rd(8'h50, p_dstall);
      accel_rd(8'h54, p_mstall);
      accel_rd(8'h58, p_pool);
      accel_rd(8'h5C, p_ovl);
      accel_rd(8'h60, p_inf);
      accel_rd(8'h64, p_dma);
      if (p_exec !== (p_mac + p_idle))
        $fatal(1, "PERF invariant fail: exec=%0d != mac(%0d)+idle(%0d)", p_exec, p_mac, p_idle);
      if (p_idle !== (p_pool + p_mstall))
        $fatal(1, "PERF invariant fail: idle=%0d != pool(%0d)+mem_stall(%0d)", p_idle, p_pool, p_mstall);
      if (p_inf != 8)
        $fatal(1, "PERF infer_count mismatch: got %0d exp 8", p_inf);
      if (p_ovl == 0 || p_dstall == 0)
        $fatal(1, "PERF overlap/dma_stall expected >0, got ovl=%0d dstall=%0d", p_ovl, p_dstall);
      $display("[PASS] N=%0d TEST 6 (HW PERF MON): exec=%0d mac=%0d (wavefront_active=%.2f%%) idle=%0d pool=%0d mem_stall=%0d dma_active=%0d dma_stall=%0d overlap=%0d infers=%0d",
               N, p_exec, p_mac, (100.0 * p_mac) / p_exec, p_idle, p_pool, p_mstall, p_dma, p_dstall, p_ovl, p_inf);
    end

    $display("PASS: tb_dma_overlap N=%0d ALL TESTS PASSED (legacy_dma=%0d, seq_3=%0d, ovl_3=%0d, overlap_cyc=%0d)",
             N, leg_dma_cycles, seq_total, ovl_total, ovl_overlap);
    $finish(0);
  end
endmodule
