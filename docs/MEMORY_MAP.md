# System Memory Map: Scalable RISC-V + INT8 CNN SoC

> **Authoritative Pointer:** For bit-level register definitions (including `soc_dma`, `accel_top`, and `accel_perf_mon` `0x8000_1040..0x8000_1064`), see [REGISTER_MAP.md](REGISTER_MAP.md).

## Global Address Decoding (`rtl/interconnect/bus_interconnect.sv`)

| Address Range | Size | Access | Target Module | Notes |
| :--- | :---: | :---: | :--- | :--- |
| `0x0000_0000 - 0x0000_3FFF` | 16 KB | R/W | `imem.sv` | Instruction memory (RV32I firmware) |
| `0x0000_4000 - 0x0000_7FFF` | 16 KB | R/W | `dmem.sv` | Data memory (`BUF_IMAGE = 0x5000`, `BUF_SCORES = 0x7000`, stack top `0x7FF0`); CPU stalls only if accessing DMEM while `dma_busy=1` |
| `0x8000_0000 - 0x8000_001F` | 32 B | R/W | `host_interface.sv` | Host command/result mailbox |
| `0x8000_0020 - 0x8000_003F` | 32 B | R/W | `timer.sv` | 64-bit cycle counter + CPU HPMU |
| `0x8000_0040 - 0x8000_005F` | 32 B | R/W | `uart_lite.sv` | Character debug TX/status |
| `0x8000_0060 - 0x8000_007F` | 32 B | R/W | `soc_dma.sv` | Autonomous streaming DMA (`s_addr[3:2]` decode) |
| `0x8000_1000 - 0x8000_10FF` | 256 B | R/W | `accel_adapter.sv` → `accel_top.sv` | Control (`0x00..0x30`) + Perf Monitor (`0x40..0x64`) |
| All other addresses | — | — | Unmapped | Returns `0x0000_0000`, zero stall |

## On-Chip Accelerator Memory Sizing (`rtl/accelerator/cnn_pkg.sv`)

Total byte capacity is held constant across `N=4` and `N=8`:

| Buffer | Capacity | `N=4` Organization | `N=8` Organization | FPGA Inference (Vivado 2026.1) |
| :--- | :---: | :---: | :---: | :--- |
| `weights` | 16 KB | `4,096 × 32-bit` | `2,048 × 64-bit` | Block RAM (`ram_style="block"`) |
| `feature_a` | 16 KB | `4,096 × 32-bit` | `2,048 × 64-bit` | Block RAM (3-bank ring bank 0) |
| `feature_b` | 16 KB | `4,096 × 32-bit` | `2,048 × 64-bit` | Block RAM (3-bank ring bank 1) |
| `feature_c` | 16 KB | `4,096 × 32-bit` | `2,048 × 64-bit` | Block RAM (3-bank ring bank 2, concurrent DMA staging) |
| `biases` | 4 KB | `256 × 128-bit` | `128 × 256-bit` | Distributed RAM / Registers |
