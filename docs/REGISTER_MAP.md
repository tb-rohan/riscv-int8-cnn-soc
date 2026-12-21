# System Register Map: Scalable RISC-V + INT8 CNN Accelerator SoC

> **Authoritative RTL Reference**  
> *Every address and bitfield below has been verified directly against `bus_interconnect.sv`, `host_interface.sv`, `timer.sv`, `uart_lite.sv`, `soc_dma.sv`, `accel_adapter.sv`, `accel_top.sv`, and `accel_perf_mon.sv` on branch `feature/scalable-int8-soc`.*

---

## 1. Global SoC Address Space

| Region | Base Address | End Address | Size | Module |
| :--- | :--- | :--- | :---: | :--- |
| **IMEM** | `0x0000_0000` | `0x0000_3FFF` | 16 KB | `imem.sv` (instruction memory) |
| **DMEM** | `0x0000_4000` | `0x0000_7FFF` | 16 KB | `dmem.sv` (data, stack, DMA buffers; stalls CPU only if `dma_busy`) |
| **Host Interface** | `0x8000_0000` | `0x8000_001F` | 32 B | `host_interface.sv` |
| **CPU Timer / HPMU** | `0x8000_0020` | `0x8000_003F` | 32 B | `timer.sv` |
| **UART Lite** | `0x8000_0040` | `0x8000_005F` | 32 B | `uart_lite.sv` |
| **Autonomous Streaming DMA** | `0x8000_0060` | `0x8000_007F` | 32 B | `soc_dma.sv` |
| **INT8 CNN Accelerator** | `0x8000_1000` | `0x8000_10FF` | 256 B | `accel_adapter.sv` → `accel_top.sv` + `accel_perf_mon.sv` |

---

## 2. Host Interface (`0x8000_0000`) & CPU Timer / HPMU (`0x8000_0020`)

| Address | Name | Access | Description |
| :--- | :--- | :---: | :--- |
| `0x8000_0000` | `HOST_CTRL` | R/W | `[0]` `REQ_START`, `[1]` `ACK_DONE`, `[15:8]` command (`1`=MNIST, `2`=3-layer test) |
| `0x8000_0004` | `HOST_OP_A` | R/W | 32-bit operand A |
| `0x8000_0008` | `HOST_OP_B` | R/W | 32-bit operand B |
| `0x8000_000C` | `HOST_RESULT` | R/W | Result / predicted class `[0..9]` |
| `0x8000_0010` | `HOST_RESULT_HI` | R/W | Upper result / remainder / winning score |
| `0x8000_0014` | `HOST_STATUS` | R/W | Cycle count or status word |
| `0x8000_0020` | `TIMER_LO` | R/W | Free-running 64-bit cycle counter `[31:0]` |
| `0x8000_0024` | `TIMER_HI` | R/W | Free-running 64-bit cycle counter `[63:32]` |
| `0x8000_0028` | `INSTRET` | R/W | Instructions retired at WB |
| `0x8000_002C` | `LOAD_USE_STALLS` | R/W | Load-use RAW stall cycles |
| `0x8000_0030` | `BRANCH_FLUSHES` | R/W | Taken branch/jump flush events |
| `0x8000_0034` | `BUS_STALLS` | R/W | CPU `dmem_stall` wait cycles |

---

## 3. UART Lite (`0x8000_0040`)

| Address | Name | Access | Description |
| :--- | :--- | :---: | :--- |
| `0x8000_0040` | `UART_TX_DATA` | W | `[7:0]` byte to transmit |
| `0x8000_0044` | `UART_STATUS` | R | `[0]` `TX_READY` (`1`) |

---

## 4. Autonomous Streaming DMA (`0x8000_0060`, `soc_dma.sv`)

Decoded using `s_addr[3:2]` (supports both base-relative offsets `0x00..0x0C` and SoC MMIO addresses `0x8000_0060..0x8000_006C`).

| Address | Name | Access | Reset | Description |
| :--- | :--- | :---: | :---: | :--- |
| `0x8000_0060` | `DMA_SRC_ADDR` | R/W | `0x0000_5000` | Word-aligned DMEM source byte address |
| `0x8000_0064` | `DMA_DST_ADDR` | R/W | `0x0000_0000` | Destination byte offset in accelerator SRAM |
| `0x8000_0068` | `DMA_LEN_WORDS` | R/W | `196` | Transfer count in 32-bit words (`784` for `N=4` MNIST, `1568` for `N=8` MNIST) |
| `0x8000_006C` | `DMA_CTRL_STATUS` | R/W | `0x0000_0018` | `[0]` `START` (WO, auto-clear)<br>`[1]` `BUSY` (RO)<br>`[2]` `DONE` (R/W1C)<br>`[3]` `IRQ_EN` (RW, reset `1`)<br>`[5:4]` `WR_SEL` (RW: `00`=weights, `01`=features, `10`=biases)<br>`[6]` `STAGE_EN` (RW: `1`=direct 32-bit overlapped staging stream @ 1 word/cyc; `0`=legacy AXI byte mode)<br>`[7]` `ERR` (R/W1C: zero length or unaligned address)<br>`[8]` `STAGE_RDY` (RO: mirrors accelerator `stage_ready`)<br>`[31:16]` `WORD_CNT` (RO: transferred words) |

---

## 5. INT8 CNN Accelerator (`0x8000_1000`, `accel_adapter.sv` + `accel_top.sv`)

| Offset | Name | Access | Reset | Description |
| :---: | :--- | :---: | :---: | :--- |
| `0x00` | `ACCEL_CTRL` | R/W | `0x0` | `[0]` `START` (WO pulse; transitions `IDLE/DONE/ERR → FETCH`)<br>`[1]` `IRQ_EN`<br>`[2]` `USE_STAGED` (`1` = atomically swap `dma_bank ↔ rd_bank` on `START` when `STAGE_READY=1`) |
| `0x04` | `ACCEL_STATUS` | RO | `0x0` | `[0]` `BUSY`, `[1]` `DONE`, `[2]` `ERR`, `[3]` `STAGE_READY` |
| `0x08` | `ACCEL_VERSION` | RO | `CAP_ID` | `0x0104_0408` (`N=4`) or `0x0108_0808` (`N=8`): `[31:24]=1`, `[23:16]=N`, `[15:8]=N`, `[7:0]=8` |
| `0x0C` | `ADAPTER_STATUS` | R/W | `0x0` | `[0]` `TIMEOUT_ERR` (W1C), `[1]` `BUSY` (`state != ST_IDLE`), `[2]` `IRQ_STATUS`, `[31:16]` watchdog counter (`WATCHDOG_LIMIT = 65535`) |
| `0x10` | `ACCEL_DMA_ADDR` | R/W | `0x0` | `[13:0]` legacy DMA byte pointer |
| `0x14` | `ACCEL_DMA_DATA` | WO | — | `[7:0]` byte data, `[9:8]` `dma_wr_sel` (`0`=weights, `1`=features, `2`=biases); auto-increments pointer |
| `0x18` | `ACCEL_RES_ADDR` | R/W | `0x0` | `[13:0]` output byte read pointer (triggers synchronous read from `rd_bank`) |
| `0x1C` | `ACCEL_RES_DATA` | RO | — | `[7:0]` signed INT8 output activation/logit |
| `0x20..0x2C` | `ACCEL_INSTR_W0..W3` | R/W | `0x0` | 128-bit microcode layer descriptor words |
| `0x30` | `ACCEL_INSTR_ADDR` | R/W | `0x0` | `[5:0]` commits `{W3,W2,W1,W0}` to instruction RAM |

---

## 6. Accelerator Hardware Performance Monitor (`0x8000_1040..0x8000_1064`, `accel_perf_mon.sv`)

All counters are **32-bit saturating** (hold at `0xFFFF_FFFF` and latch their sticky overflow bit in `PERF_CTRL[16:8]`).

| Offset | Name | Access | Reset | Exact Hardware Event Condition |
| :---: | :--- | :---: | :---: | :--- |
| `0x40` | `PERF_CTRL` | R/W | `0x1` | `[0]` `EN` (reset `1`), `[1]` `CLR` (WO self-clearing pulse), `[2]` `AUTO_CLR_ON_START`, `[16:8]` sticky overflow flags (`[8]`=exec .. `[16]`=dma_active) |
| `0x44` | `PERF_EXEC_CYCLES` | RO | `0` | `busy == 1` |
| `0x48` | `PERF_MAC_ACTIVE` | RO | `0` | `busy == 1 && act_valid == 1` (systolic wavefront issue cycles) |
| `0x4C` | `PERF_PE_IDLE` | RO | `0` | `busy == 1 && !act_valid` |
| `0x50` | `PERF_DMA_STALL` | RO | `0` | `dma_stall_out == 1` (adapter wait or `stage_ready` backpressure) |
| `0x54` | `PERF_MEM_STALL` | RO | `0` | `busy == 1 && !act_valid && !pool_valid` (`CONF`, `CHECK_ZERO`, `PLAN`, `LOAD_W`, `DRAIN`) |
| `0x58` | `PERF_POOL_ACTIVE` | RO | `0` | `busy == 1 && pool_valid == 1` |
| `0x5C` | `PERF_OVERLAP_CYCLES` | RO | `0` | `busy == 1 && dma_busy == 1` (true simultaneous DMA + compute) |
| `0x60` | `PERF_INFER_COUNT` | RO | `0` | Rising edges of `done` |
| `0x64` | `PERF_DMA_ACTIVE` | RO | `0` | `dma_busy == 1` |

### Conservation Invariants
- `PERF_EXEC_CYCLES == PERF_MAC_ACTIVE + PERF_PE_IDLE`
- `PERF_PE_IDLE == PERF_POOL_ACTIVE + PERF_MEM_STALL`
- `PERF_OVERLAP_CYCLES <= min(PERF_EXEC_CYCLES, PERF_DMA_ACTIVE)`
