`timescale 1ns/1ps

module tb_scalable_cnn import cnn_pkg::*; ();
  logic clk = 0;
  logic rst_n = 0;
  always #5 clk = ~clk;

  logic [7:0] awaddr = 0, araddr = 0;
  logic awvalid = 0, wvalid = 0, bready = 1, arvalid = 0, rready = 1;
  logic [31:0] wdata = 0;
  logic [3:0] wstrb = 0;
  logic awready, wready, bvalid, arready, rvalid, irq;
  logic [1:0] bresp, rresp;
  logic [31:0] rdata;

  accel_top dut (
    .clk(clk), .rst_n(rst_n),
    .s_axil_awaddr(awaddr), .s_axil_awvalid(awvalid), .s_axil_awready(awready),
    .s_axil_wdata(wdata), .s_axil_wstrb(wstrb), .s_axil_wvalid(wvalid), .s_axil_wready(wready),
    .s_axil_bresp(bresp), .s_axil_bvalid(bvalid), .s_axil_bready(bready),
    .s_axil_araddr(araddr), .s_axil_arvalid(arvalid), .s_axil_arready(arready),
    .s_axil_rdata(rdata), .s_axil_rresp(rresp), .s_axil_rvalid(rvalid), .s_axil_rready(rready),
    .dma_stream_valid(1'b0), .dma_stream_addr(14'd0), .dma_stream_wdata(32'd0), .dma_stream_last(1'b0), .dma_busy_in(1'b0), .dma_stall_in(1'b0), .dma_stage_ready(),
    .irq(irq)
  );

  task automatic write_reg(input logic [7:0] addr, input logic [31:0] val);
    begin
      @(negedge clk);
      awaddr = addr; awvalid = 1; wdata = val; wstrb = 4'hF; wvalid = 1;
      do @(posedge clk); while (!(awready && wready));
      @(negedge clk);
      awvalid = 0; wvalid = 0;
      wait (bvalid);
      @(posedge clk);
    end
  endtask

  task automatic read_reg(input logic [7:0] addr, output logic [31:0] val);
    begin
      @(negedge clk);
      araddr = addr; arvalid = 1;
      do @(posedge clk); while (!arready);
      @(negedge clk);
      arvalid = 0;
      wait (rvalid);
      val = rdata;
      @(posedge clk);
    end
  endtask

  string model_dir;
  string vec_dir;
  integer exp_w_words;
  integer exp_b_words;
  integer exp_l0_words, exp_l1_words, exp_l2_words, exp_l3_words, exp_l4_words;
  logic [ACT_W-1:0] gold0 [0:MEM_WORDS-1];
  logic [ACT_W-1:0] gold1 [0:MEM_WORDS-1];
  logic [ACT_W-1:0] gold2 [0:MEM_WORDS-1];
  logic [ACT_W-1:0] gold3 [0:MEM_WORDS-1];
  logic [ACT_W-1:0] gold4 [0:15];
  logic [31:0] cap_val, status_val;
  integer cyc, layer_idx, i, w, mism, total_mism;
  logic [ACT_W-1:0] actual_w;
  integer layer_cycles [0:4];
  integer layer_start_cyc;
  logic [2:0] prev_ctrl_state;

  initial begin
    if (!$value$plusargs("MODEL_DIR=%s", model_dir)) begin
      if (N == 8) model_dir = "vectors/upgraded/n8";
      else        model_dir = "vectors/upgraded/n4";
    end
    if (!$value$plusargs("VEC_DIR=%s", vec_dir)) begin
      if (N == 8) vec_dir = "vectors/upgraded/n8/samples/0";
      else        vec_dir = "vectors/upgraded/n4/samples/0";
    end

    // Word counts match 28x28x8 (N=4: 1568, N=8: 784), 14x14x8 (392/196), 7x7x8 (98/49), FC out (12/16)
    if (N == 8) begin
      exp_w_words  = 928;
      exp_b_words  = 4;
      exp_l0_words = 784;
      exp_l1_words = 196;
      exp_l2_words = 196;
      exp_l3_words = 49;
      exp_l4_words = 2;
    end else begin
      exp_w_words  = 1392;
      exp_b_words  = 7;
      exp_l0_words = 1568;
      exp_l1_words = 392;
      exp_l2_words = 392;
      exp_l3_words = 98;
      exp_l4_words = 3;
    end

    for (i = 0; i < MEM_WORDS; i = i + 1) begin
      dut.memory.weights[i]   = '0;
      dut.memory.feature_a[i] = '0;
      dut.memory.feature_b[i] = '0;
      gold0[i] = '0; gold1[i] = '0; gold2[i] = '0; gold3[i] = '0;
    end
    for (i = 0; i < BIAS_DEPTH; i = i + 1) dut.memory.biases[i] = '0;
    for (i = 0; i < 64; i = i + 1) dut.control.instruction_mem[i] = '0;
    for (i = 0; i < 16; i = i + 1) gold4[i] = '0;

    $readmemh({model_dir, "/weights.hex"}, dut.memory.weights, 0, exp_w_words - 1);
    $readmemh({model_dir, "/biases.hex"}, dut.memory.biases, 0, exp_b_words - 1);
    $readmemh({vec_dir, "/input.hex"}, dut.memory.feature_a, 0, 783);
    $readmemh({vec_dir, "/golden_layer0.hex"}, gold0, 0, exp_l0_words - 1);
    $readmemh({vec_dir, "/golden_layer1.hex"}, gold1, 0, exp_l1_words - 1);
    $readmemh({vec_dir, "/golden_layer2.hex"}, gold2, 0, exp_l2_words - 1);
    $readmemh({vec_dir, "/golden_layer3.hex"}, gold3, 0, exp_l3_words - 1);
    $readmemh({vec_dir, "/golden_layer4.hex"}, gold4, 0, exp_l4_words - 1);

    repeat (4) @(posedge clk);
    @(negedge clk);
    rst_n = 1'b1;
    // ctrl_unit clears instruction_mem on async reset, so load after rst_n=1
    $readmemh({model_dir, "/instructions.hex"}, dut.control.instruction_mem, 0, 5);

    read_reg(8'h08, cap_val);
    if (cap_val !== CAP_ID)
      $fatal(1, "CAP_ID mismatch: got 0x%08x exp 0x%08x", cap_val, CAP_ID);
    $display("[INFO] N=%0d CAP_ID=0x%08x vec_dir=%s", N, cap_val, vec_dir);

    write_reg(8'h00, 32'h0000_0001);
    cyc = 0;
    layer_idx = 0;
    layer_start_cyc = 0;
    total_mism = 0;
    prev_ctrl_state = 0;

    while (!dut.done && !dut.err && cyc < 200000) begin
      @(posedge clk);
      cyc = cyc + 1;
      // Track layer start (RUN=3'd3) and completion (SWAP=3'd5)
      if (dut.control.state == 3'd3 && prev_ctrl_state != 3'd3)
        layer_start_cyc = cyc;
      if (dut.control.state == 3'd5) begin
        @(negedge clk);
        layer_cycles[layer_idx] = cyc - layer_start_cyc;
        mism = 0;
        case (layer_idx)
          0: for (w = 0; w < exp_l0_words; w = w + 1) begin
               actual_w = dut.memory.input_select ? dut.memory.feature_a[w] : dut.memory.feature_b[w];
               if (actual_w !== gold0[w]) mism = mism + 1;
             end
          1: for (w = 0; w < exp_l1_words; w = w + 1) begin
               actual_w = dut.memory.input_select ? dut.memory.feature_a[w] : dut.memory.feature_b[w];
               if (actual_w !== gold1[w]) mism = mism + 1;
             end
          2: for (w = 0; w < exp_l2_words; w = w + 1) begin
               actual_w = dut.memory.input_select ? dut.memory.feature_a[w] : dut.memory.feature_b[w];
               if (actual_w !== gold2[w]) mism = mism + 1;
             end
          3: for (w = 0; w < exp_l3_words; w = w + 1) begin
               actual_w = dut.memory.input_select ? dut.memory.feature_a[w] : dut.memory.feature_b[w];
               if (actual_w !== gold3[w]) mism = mism + 1;
             end
          4: for (w = 0; w < exp_l4_words; w = w + 1) begin
               actual_w = dut.memory.input_select ? dut.memory.feature_a[w] : dut.memory.feature_b[w];
               if (actual_w !== gold4[w]) mism = mism + 1;
             end
        endcase
        total_mism = total_mism + mism;
        if (mism != 0)
          $fatal(1, "N=%0d Layer %0d mismatch: %0d words differ!", N, layer_idx, mism);
        $display("[LAYER %0d] N=%0d EXACT MATCH (cycles=%0d)", layer_idx, N, layer_cycles[layer_idx]);
        layer_idx = layer_idx + 1;
      end
      prev_ctrl_state = dut.control.state;
    end

    if (cyc >= 200000 || dut.err)
      $fatal(1, "N=%0d inference failed: cyc=%0d err=%b", N, cyc, dut.err);

    read_reg(8'h04, status_val);
    if (!status_val[1] || status_val[2])
      $fatal(1, "N=%0d bad status: 0x%08x", N, status_val);

    $display("PASS: tb_scalable_cnn N=%0d 5/5 layers BIT-EXACT, total_cycles=%0d (L0=%0d L1=%0d L2=%0d L3=%0d L4=%0d)",
             N, cyc, layer_cycles[0], layer_cycles[1], layer_cycles[2], layer_cycles[3], layer_cycles[4]);
    $finish(0);
  end
endmodule
