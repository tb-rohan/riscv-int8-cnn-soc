`timescale 1ns/1ps

module tb_scalable_array import cnn_pkg::*; ();
  logic clk = 0;
  logic rst_n = 0;
  always #5 clk = ~clk;

  logic w_load_en = 0;
  logic [N_W-1:0] w_load_row = '0;
  logic [ACT_W-1:0] w_load_data = '0;
  logic act_valid = 0;
  logic [ACT_W-1:0] act_in = '0;
  logic act_first = 0;
  logic act_last = 0;
  logic [TILE_W-1:0] act_idx = '0;
  logic psum_valid;
  logic [N*ACC_W-1:0] psum_out;
  logic psum_first;
  logic psum_last;
  logic [TILE_W-1:0] psum_idx;

  pe_array dut (.*);

  // Reference matrix storage: w_mat[row][col], act_vec[t][row]
  integer w_mat [0:N-1][0:N-1];
  integer act_seq [0:31][0:N-1];
  integer exp_seq [0:31][0:N-1];
  integer seed = 32'h2026_0000 + N;
  integer cycle_cnt = 0;
  integer drive_cycle, first_valid_cycle, measured_lat;
  integer r, c, t, trial, len;
  integer out_ptr, checks_done;
  integer rand_v;

  always @(posedge clk) cycle_cnt <= cycle_cnt + 1;

  task automatic load_weights();
    integer rr, cc;
    begin
      for (rr = 0; rr < N; rr = rr + 1) begin
        @(negedge clk);
        w_load_en = 1'b1;
        w_load_row = rr[N_W-1:0];
        w_load_data = '0;
        for (cc = 0; cc < N; cc = cc + 1)
          w_load_data[cc*DATA_W +: DATA_W] = w_mat[rr][cc][7:0];
      end
      @(negedge clk);
      w_load_en = 1'b0;
    end
  endtask

  task automatic compute_expected(input integer n_beats);
    integer tt, rr, cc;
    longint acc;
    begin
      for (tt = 0; tt < n_beats; tt = tt + 1) begin
        for (cc = 0; cc < N; cc = cc + 1) begin
          acc = 0;
          for (rr = 0; rr < N; rr = rr + 1)
            acc = acc + longint'(act_seq[tt][rr]) * longint'(w_mat[rr][cc]);
          exp_seq[tt][cc] = int'(acc);
        end
      end
    end
  endtask

  task automatic run_and_check_burst(input integer n_beats, input logic first_flag, input logic last_flag, input string label);
    integer tt, rr, cc, got_val, seen;
    integer expected_idx;
    begin
      compute_expected(n_beats);
      seen = 0;
      fork
        begin
          for (tt = 0; tt < n_beats; tt = tt + 1) begin
            @(negedge clk);
            act_valid = 1'b1;
            act_first = first_flag;
            act_last  = last_flag;
            act_idx   = tt[TILE_W-1:0];
            for (rr = 0; rr < N; rr = rr + 1)
              act_in[rr*DATA_W +: DATA_W] = act_seq[tt][rr][7:0];
            if (tt == 0) drive_cycle = cycle_cnt;
          end
          @(negedge clk);
          act_valid = 1'b0;
          act_first = 1'b0;
          act_last  = 1'b0;
          act_in    = '0;
        end
        begin
          while (seen < n_beats) begin
            @(posedge clk);
            #1;
            if (psum_valid) begin
              if (seen == 0) first_valid_cycle = cycle_cnt;
              expected_idx = seen & ((1 << TILE_W) - 1);
              if (psum_first !== first_flag || psum_last !== last_flag || psum_idx !== expected_idx[TILE_W-1:0])
                $fatal(1, "[%s N=%0d] tag mismatch beat %0d: f=%b/%b l=%b/%b idx=%0d/%0d",
                       label, N, seen, psum_first, first_flag, psum_last, last_flag, psum_idx, expected_idx);
              for (cc = 0; cc < N; cc = cc + 1) begin
                got_val = $signed(psum_out[cc*ACC_W +: ACC_W]);
                if (got_val !== exp_seq[seen][cc])
                  $fatal(1, "[%s N=%0d] beat %0d col %0d mismatch: got %0d exp %0d",
                         label, N, seen, cc, got_val, exp_seq[seen][cc]);
              end
              seen = seen + 1;
              checks_done = checks_done + 1;
            end
          end
        end
      join
      // Drain margin
      repeat (2 * N + 2) @(posedge clk);
    end
  endtask

  initial begin
    checks_done = 0;
    repeat (3) @(posedge clk);
    @(negedge clk);
    rst_n = 1'b1;

    // 1. Identity + pipeline latency check
    for (r = 0; r < N; r = r + 1)
      for (c = 0; c < N; c = c + 1)
        w_mat[r][c] = (r == c) ? 1 : 0;
    load_weights();
    for (r = 0; r < N; r = r + 1)
      act_seq[0][r] = ((r % 2) == 0 ? 1 : -1) * (r * 13 + 7);
    run_and_check_burst(1, 1'b1, 1'b1, "IDENTITY_LATENCY");
    measured_lat = first_valid_cycle - drive_cycle;
    // Note: drive_cycle sampled before next posedge; valid_pipe[2*N-2] updates after 2*N-1 posedges
    if (measured_lat !== (2 * N - 1))
      $fatal(1, "[LATENCY N=%0d] expected %0d cycles, measured %0d", N, 2 * N - 1, measured_lat);
    $display("[PASS] N=%0d Identity & exact pipeline latency = %0d cycles", N, measured_lat);

    // 2. Signed extreme boundary check (-128 * -128 = +16384 per PE, summed over N rows)
    for (r = 0; r < N; r = r + 1)
      for (c = 0; c < N; c = c + 1)
        w_mat[r][c] = (c % 2 == 0) ? -128 : 127;
    load_weights();
    for (r = 0; r < N; r = r + 1) begin
      act_seq[0][r] = -128;
      act_seq[1][r] = 127;
      act_seq[2][r] = (r % 2 == 0) ? -128 : 127;
    end
    run_and_check_burst(3, 1'b1, 1'b0, "BOUNDARIES");
    $display("[PASS] N=%0d Signed extreme boundaries (-128/127, max col sum = %0d)", N, N * 16384);

    // 3. Partial spatial tiles (1, 3, 5, 16) back-to-back without reset
    for (trial = 0; trial < 4; trial = trial + 1) begin
      case (trial)
        0: len = 1;
        1: len = 3;
        2: len = 5;
        default: len = 16;
      endcase
      for (r = 0; r < N; r = r + 1)
        for (c = 0; c < N; c = c + 1) begin
          rand_v = $urandom(seed) % 256;
          w_mat[r][c] = (rand_v >= 128) ? rand_v - 256 : rand_v;
        end
      load_weights();
      for (t = 0; t < len; t = t + 1)
        for (r = 0; r < N; r = r + 1) begin
          rand_v = $urandom(seed) % 256;
          act_seq[t][r] = (rand_v >= 128) ? rand_v - 256 : rand_v;
        end
      run_and_check_burst(len, trial == 0, trial == 3, "PARTIAL_TILE");
    end
    $display("[PASS] N=%0d Partial tiles (1, 3, 5, 16) back-to-back verified", N);

    // 4. 50 randomized matrix tiles
    for (trial = 0; trial < 50; trial = trial + 1) begin
      len = ($urandom(seed) % 16) + 1;
      for (r = 0; r < N; r = r + 1)
        for (c = 0; c < N; c = c + 1) begin
          rand_v = $urandom(seed) % 256;
          w_mat[r][c] = (rand_v >= 128) ? rand_v - 256 : rand_v;
        end
      load_weights();
      for (t = 0; t < len; t = t + 1)
        for (r = 0; r < N; r = r + 1) begin
          rand_v = $urandom(seed) % 256;
          act_seq[t][r] = (rand_v >= 128) ? rand_v - 256 : rand_v;
        end
      run_and_check_burst(len, 1'b1, 1'b1, "RANDOM");
    end
    $display("[PASS] N=%0d 50 randomized tiles verified (%0d total output vectors checked)", N, checks_done);

    // 5. Mid-operation reset recovery
    @(negedge clk);
    act_valid = 1'b1;
    act_in = {N{8'h7F}};
    repeat (2) @(posedge clk);
    @(negedge clk);
    rst_n = 1'b0;
    act_valid = 1'b0;
    repeat (3) @(posedge clk);
    #1;
    if (psum_valid !== 1'b0 || psum_out !== '0)
      $fatal(1, "[RESET N=%0d] outputs not cleared during reset", N);
    @(negedge clk);
    rst_n = 1'b1;
    // Re-verify clean post-reset operation
    for (r = 0; r < N; r = r + 1)
      for (c = 0; c < N; c = c + 1)
        w_mat[r][c] = (r == c) ? -2 : 0;
    load_weights();
    for (r = 0; r < N; r = r + 1) act_seq[0][r] = 10 + r;
    run_and_check_burst(1, 1'b1, 1'b1, "POST_RESET");
    $display("[PASS] N=%0d Mid-operation reset and recovery verified", N);

    $display("PASS: tb_scalable_array N=%0d ALL TESTS PASSED (checks=%0d)", N, checks_done);
    $finish(0);
  end
endmodule
