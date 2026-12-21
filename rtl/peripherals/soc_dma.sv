`timescale 1ns/1ps

/**
 * ============================================================================
 * Module: soc_dma
 * Description: Autonomous Bus-Mastering DMA Streaming Controller for the
 *              Heterogeneous RISC-V + INT8 CNN Accelerator SoC.
 *
 * Modes:
 *   - Legacy AXI4-Lite Byte-Unpacking Mode (CTRL[6]=0, default):
 *       Streams 32-bit DMEM words as 4 consecutive byte writes to ACCEL_DMA_DATA.
 *       Supports WR_SEL: 2'b00=weights, 2'b01=feature bank, 2'b10=biases.
 *   - Overlapped Direct 32-bit Streaming Mode (CTRL[6]=1):
 *       Streams 32-bit DMEM words directly to the accelerator's dedicated
 *       3rd ping-pong staging bank (dma_bank) at 1 word/cycle concurrently
 *       with systolic array computation and CPU AXI4-Lite access.
 *       Cleanly backpressures whenever stage_ready=1 to prevent overwrite.
 *
 * Register Map (offset from 0x8000_0060):
 *   0x00: DMA_SRC_ADDR    (Source byte address in DMEM, word-aligned)
 *   0x04: DMA_DST_ADDR    (Destination byte address in accelerator SRAM)
 *   0x08: DMA_LEN_WORDS   (Transfer length in 32-bit words)
 *   0x0C: DMA_CTRL_STATUS
 *           [0]    START     (WO: write 1 to start, auto-clears)
 *           [1]    BUSY      (RO: 1 while transfer active)
 *           [2]    DONE      (R/W1C: 1 when complete, write 1 to clear)
 *           [3]    IRQ_EN    (RW: enable dma_irq on completion)
 *           [5:4]  WR_SEL    (RW: 00=weights, 01=features, 10=biases)
 *           [6]    STAGE_EN  (RW: 1=overlapped direct 32-bit staging stream)
 *           [7]    ERR       (R/W1C: 1 if invalid length/alignment)
 *           [8]    STAGE_RDY (RO: mirrors accelerator staging bank ready flag)
 *           [31:16] WORD_CNT (RO: words transferred in current/last burst)
 * ============================================================================
 */

module soc_dma (
  input  logic        clk,
  input  logic        rst_n,

  // Slave MMIO Interface (CPU Configuration Port)
  input  logic        s_req,
  input  logic        s_we,
  input  logic [7:0]  s_addr,
  input  logic [31:0] s_wdata,
  output logic [31:0] s_rdata,
  output logic        s_stall,

  // Master Memory Read Interface (Streams from DMEM)
  output logic        m_mem_req,
  output logic [31:0] m_mem_addr,
  input  logic [31:0] m_mem_rdata,

  // Legacy Master Accelerator AXI4-Lite Adapter Interface
  output logic        m_accel_req,
  output logic        m_accel_we,
  output logic [7:0]  m_accel_addr,
  output logic [31:0] m_accel_wdata,
  output logic [3:0]  m_accel_wstrb,
  input  logic        m_accel_stall,

  // Direct Overlapped 32-bit Staging Stream Interface (optional; tie inputs 0 if unused)
  output logic        m_stream_valid,
  output logic [13:0] m_stream_addr,
  output logic [31:0] m_stream_wdata,
  output logic        m_stream_last,
  input  logic        stage_ready,

  // Status & Interrupt Outputs
  output logic        dma_stream_active,
  output logic        dma_stall_out,
  output logic        dma_irq,
  output logic        dma_busy
);

  logic [31:0] reg_src_addr;
  logic [31:0] reg_dst_addr;
  logic [15:0] reg_len_words;
  logic [1:0]  reg_wr_sel;
  logic        reg_stage_en;
  logic        reg_done;
  logic        reg_err;
  logic        reg_irq_en;
  logic [15:0] word_count;

  typedef enum logic [2:0] {
    DMA_IDLE        = 3'd0,
    DMA_SET_ADDR    = 3'd1,
    DMA_READ_MEM    = 3'd2,
    DMA_WRITE_BYTE  = 3'd3,
    DMA_STREAM_WORD = 3'd4,
    DMA_FINISH      = 3'd5
  } dma_state_e;

  dma_state_e  state;
  logic [1:0]  byte_cnt;
  logic [31:0] latched_data;
  logic [31:0] cur_src_addr;
  logic [31:0] cur_dst_addr;
  logic [7:0]  active_byte;
  logic        start_req;
  logic        start_stage_en;
  logic        start_invalid;

  // Use addr[3:2] so both base-relative offsets (0x00..0x0C) and SoC MMIO addresses (0x8000_0060..0x6C) decode cleanly
  wire [3:0] s_reg_idx = {2'b00, s_addr[3:2]};
  assign start_req      = s_req && s_we && (s_reg_idx == 4'h3) && s_wdata[0];
  assign start_stage_en = s_wdata[6];
  assign start_invalid  = (reg_len_words == 16'd0) || (reg_src_addr[1:0] != 2'b00) ||
                          (start_stage_en && (reg_dst_addr[1:0] != 2'b00));

  assign dma_busy          = (state != DMA_IDLE);
  assign dma_stream_active = (state == DMA_STREAM_WORD);
  assign dma_stall_out     = ((state == DMA_SET_ADDR || state == DMA_WRITE_BYTE) && m_accel_stall) ||
                             ((state == DMA_STREAM_WORD) && stage_ready);
  assign dma_irq           = reg_done & reg_irq_en;
  assign s_stall           = 1'b0;

  assign active_byte = (byte_cnt == 2'd0) ? latched_data[7:0]   :
                       (byte_cnt == 2'd1) ? latched_data[15:8]  :
                       (byte_cnt == 2'd2) ? latched_data[23:16] :
                                            latched_data[31:24];

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      reg_src_addr  <= 32'h0000_5000;
      reg_dst_addr  <= 32'h0000_0000;
      reg_len_words <= 16'd196;
      reg_wr_sel    <= 2'b01;
      reg_stage_en  <= 1'b0;
      reg_done      <= 1'b0;
      reg_err       <= 1'b0;
      reg_irq_en    <= 1'b1;
    end else begin
      if (s_req && s_we) begin
        case (s_reg_idx)
          4'h0: reg_src_addr  <= s_wdata;
          4'h1: reg_dst_addr  <= s_wdata;
          4'h2: reg_len_words <= s_wdata[15:0];
          4'h3: begin
            if (s_wdata[2]) reg_done <= 1'b0; // W1C DONE
            if (s_wdata[7]) reg_err  <= 1'b0; // W1C ERR
            reg_irq_en <= s_wdata[3];
            // Fix GS-00 bug: preserve WR_SEL=2'b00 (weights) when START=1 or WR_SEL explicitly written
            if (s_wdata[0] || s_wdata[5:4] != 2'b00) begin
              reg_wr_sel <= s_wdata[5:4];
            end
            if (s_wdata[0]) begin
              reg_stage_en <= s_wdata[6];
              if (start_invalid)
                reg_err <= 1'b1;
            end
          end
          default: ;
        endcase
      end

      if (state == DMA_FINISH) begin
        reg_done <= 1'b1;
      end
    end
  end

  always_comb begin
    case (s_reg_idx)
      4'h0: s_rdata = reg_src_addr;
      4'h1: s_rdata = reg_dst_addr;
      4'h2: s_rdata = {16'd0, reg_len_words};
      4'h3: s_rdata = {word_count, 7'd0, stage_ready, reg_err, reg_stage_en, reg_wr_sel, reg_irq_en, reg_done, dma_busy, 1'b0};
      default: s_rdata = 32'h0;
    endcase
  end

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      state        <= DMA_IDLE;
      word_count   <= 16'd0;
      byte_cnt     <= 2'd0;
      cur_src_addr <= 32'd0;
      cur_dst_addr <= 32'd0;
      latched_data <= 32'd0;
    end else begin
      case (state)
        DMA_IDLE: begin
          if (start_req && !start_invalid) begin
            word_count   <= 16'd0;
            byte_cnt     <= 2'd0;
            cur_src_addr <= reg_src_addr;
            cur_dst_addr <= reg_dst_addr;
            state        <= start_stage_en ? DMA_STREAM_WORD : DMA_SET_ADDR;
          end
        end

        DMA_SET_ADDR: begin
          if (!m_accel_stall) begin
            state <= DMA_READ_MEM;
          end
        end

        DMA_READ_MEM: begin
          latched_data <= m_mem_rdata;
          byte_cnt     <= 2'd0;
          state        <= DMA_WRITE_BYTE;
        end

        DMA_WRITE_BYTE: begin
          if (!m_accel_stall) begin
            if (byte_cnt == 2'd3) begin
              byte_cnt     <= 2'd0;
              cur_src_addr <= cur_src_addr + 32'd4;
              word_count   <= word_count + 16'd1;

              if (word_count + 16'd1 >= reg_len_words) begin
                state <= DMA_FINISH;
              end else begin
                state <= DMA_READ_MEM;
              end
            end else begin
              byte_cnt <= byte_cnt + 2'd1;
            end
          end
        end

        DMA_STREAM_WORD: begin
          // Backpressure safely if staging bank is already full (stage_ready=1)
          if (!stage_ready) begin
            cur_src_addr <= cur_src_addr + 32'd4;
            cur_dst_addr <= cur_dst_addr + 32'd4;
            word_count   <= word_count + 16'd1;
            if (word_count + 16'd1 >= reg_len_words) begin
              state <= DMA_FINISH;
            end
          end
        end

        DMA_FINISH: begin
          state <= DMA_IDLE;
        end

        default: state <= DMA_IDLE;
      endcase
    end
  end

  always_comb begin
    m_mem_req      = (state == DMA_READ_MEM) || (state == DMA_STREAM_WORD && !stage_ready);
    m_mem_addr     = cur_src_addr;

    m_accel_req    = (state == DMA_SET_ADDR) || (state == DMA_WRITE_BYTE);
    m_accel_we     = 1'b1;
    m_accel_wstrb  = 4'b1111;

    if (state == DMA_SET_ADDR) begin
      m_accel_addr  = 8'h10;
      m_accel_wdata = cur_dst_addr;
    end else if (state == DMA_WRITE_BYTE) begin
      m_accel_addr  = 8'h14;
      m_accel_wdata = {22'd0, reg_wr_sel, active_byte};
    end else begin
      m_accel_addr  = 8'h00;
      m_accel_wdata = 32'h0;
    end

    m_stream_valid = (state == DMA_STREAM_WORD) && !stage_ready;
    m_stream_addr  = cur_dst_addr[13:0];
    m_stream_wdata = m_mem_rdata;
    m_stream_last  = (state == DMA_STREAM_WORD) && (word_count + 16'd1 >= reg_len_words);
  end

endmodule
