# Known Limitations & Hardware-Software Boundary Specification

> **Mandatory Hardware Disclaimer**
> *This project was verified using cycle-accurate RTL simulation (Icarus Verilog v12.0), Verilator v5.050 lint, bit-accurate Python golden verification (`ml/golden_model.py`), and AMD Vivado v2026.1 FPGA synthesis and full place-and-route targeting Artix-7 `xc7a100tcsg324-1` (`fpga/scripts/run_soc_impl.tcl`). A board wrapper (`rtl/soc/riscv_cnn_soc_fpga_top.sv`) and master XDC constraint file (`fpga/constraints/riscv_cnn_soc_nexys_a7.xdc`) are provided for the Digilent Nexys A7-100T. **No physical FPGA board was attached**; board programming, physical inference, and measured power remain pending.*

---

## 1. Processor Core Architectural Boundaries
- **RV32I Base Integer Only:** 37 standard unprivileged instructions; no RV32M (software shift-and-add mul / restoring div in `interactive_cpu.s`), no F/D FPU, no privileged CSRs/virtual memory.
- **Pipeline & Branch Resolution:** Single-issue in-order 5-stage pipeline; static not-taken prediction with 2-cycle flush on taken branches/jumps resolved in EX.
- **Memory Subsystem:** Split 16 KB `imem` and 16 KB `dmem` with combinational reads, mapping to Distributed RAM (`6,144` LUTRAM on `N=4`, `7,168` LUTRAM on `N=8` incl. accelerator `biases`). No caches.

## 2. Accelerator, DMA & Watchdog Scope
- **Scalable Array Constraints:** `CNN_ARRAY_N` supports power-of-2 `4` (`CAP_ID=0x01040408`) or `8` (`CAP_ID=0x01080808`). `ctrl_unit.sv` requires `in_c % N == 0` and `out_c % N == 0` (Conv1 input `1` channel zero-padded to `N`; FC output `10` zero-padded to `12`/`16`).
- **Utilization Ceiling:** `PERF_MAC_ACTIVE / PERF_EXEC_CYCLES` reports **wavefront issue ratio** (`39.87%` `N=4`, `31.31%` `N=8`), NOT logical PE utilization. Factoring out zero-padding gives **20.12% (`N=4`)** and **9.51% (`N=8`)** true logical PE utilization across the full CNN (unpadded `Conv2` achieves **44.22%** / **32.67%**, bounded by `TILE_P=16` vs `PLAN+LOAD_W+DRAIN` overhead).
- **Watchdog Timer Scope:** `accel_adapter.sv` (`WATCHDOG_LIMIT = 65,535` cycles) monitors individual AXI4-Lite transactions, NOT full CNN inference duration (`53,834` / `28,479` cycles).
- **DMA Modes:** Legacy AXI4-Lite byte-unpacking mode (`STAGE_EN=0`) takes `13,333` cyc (`N=4`) / `26,661` cyc (`N=8`) under real adapter stalls (the historical `~400 cyc / ~67×` claim was inaccurate). Concurrent direct 32-bit staging DMA (`STAGE_EN=1`) takes **785 cyc (`N=4`)** / **1,569 cyc (`N=8`)** and overlaps 100% of steady-state transfer with compute via the 3-bank permutation ring.

## 3. FPGA Implementation & Timing Status (Artix-7 `xc7a100tcsg324-1`, Vivado v2026.1)
- **Verified Closed Operating Frequency:** **90.001 MHz (`11.111 ns`)** OOC post-route signoff for BOTH `N=4` (`WNS=+0.227 ns`, `TNS=0.000 ns`, `WHS=+0.135 ns`, `THS=0.000 ns`, `0/50,643` fail) and `N=8` (`WNS=+0.172 ns`, `TNS=0.000 ns`, `WHS=+0.097 ns`, `THS=0.000 ns`, `0/69,461` fail).
- **100.00 MHz Status:** Not closed without redesigning `rv32i_core` forwarding/ALU/branch logic and `dmem` combinational reads (GS-08 edits eliminated the `mem_ctrl` `plan_in_y * row_pitch` DSP path and `pipe_reg_id_ex/CE` `fo=192` path, leaving `WNS=-0.577 ns / TNS=-15.781 ns` for `N=4` and `WNS=-0.674 ns / TNS=-44.379 ns` for `N=8` @ 100 MHz).
- **Power / Energy Estimates:** `0.304 W` (`N=4`) / `0.301 W` (`N=8`) are **vectorless Vivado estimates** (Medium confidence), NOT physical board measurements.
- **Physical Board Validation Pending:** No Nexys A7-100T board was connected; board-wrapper bitstream generation, on-hardware inference, and measured power remain pending. Note: `riscv_cnn_soc_fpga_top.sv` uses `BAUD_DIV = 868` assuming a direct 100 MHz oscillator, so a 90 MHz board build should insert an MMCM (100 → 90 MHz) and adjust `BAUD_DIV` accordingly.

## 4. Model, Dataset & Test-Subset Caveats
- **Measured Baseline (`vectors/smoke/`):** Clean MNIST INT8 = **96.44%** (historical docs claimed `~97.6%` INT8 / `~98.2%` FP32 without reproducible scripts).
- **Upgraded Model (`QAT_6ep_pct_99.9`):** Clean MNIST FP32 = **98.67%**, INT8 (`N=4` & `N=8`) = **98.67%** (+2.23 pp); 11-corruption mean = **97.51%** (+7.91 pp); unseen USPS OOD (2,007 test images, `include_usps_train=false`) = **95.37%** (+14.65 pp).
- **Legacy 10-Sample RTL Subset:** Upgraded sample `#18` (`label=3`) predicts `2` (score `11` vs `9`), giving `9/10` label accuracy on that 10-image subset while passing **100/100 bit-exact logits**.
- **EMNIST Digits:** Not downloaded due to CPU-only / dataset-size constraints.
- **Verification Backdoor:** `tb_riscv_cnn_soc.sv` backdoor-loads weights, biases, and instructions into accelerator SRAMs (image tensor moves through DMEM → autonomous `soc_dma` → accelerator staging bank).
