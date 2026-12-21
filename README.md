# Scalable RISC-V RV32I + INT8 CNN Accelerator SoC

> **Engineering & Hardware Disclaimer**  
> *All functional, accuracy, and cycle-count metrics below were directly executed in this repository using Icarus Verilog v12.0 cycle-accurate RTL simulation, PyTorch 2.14.1+cpu, and our bit-accurate Python golden model (`ml/golden_model.py`). FPGA resource, timing-closure, and vectorless power/energy metrics come directly from AMD Vivado v2026.1 post-route reports targeting Artix-7 `xc7a100tcsg324-1` (`fpga/reports/soc_n4_ooc/`, `fpga/reports/soc_n8_ooc/`). **No physical FPGA board was connected**; bitstream programming, physical inference, and measured board power remain pending.*

A reproducible, verified System-on-Chip integrating a 5-stage pipelined **RV32I** core, a **3-bank concurrent autonomous streaming DMA engine** (`soc_dma.sv`), a **parameterizable `4×4` / `8×8` weight-stationary INT8 systolic CNN accelerator** (`CNN_ARRAY_N = 4 | 8`), and a **saturating hardware performance monitoring unit** (`accel_perf_mon.sv`) over an AXI4-Lite memory-mapped interconnect.

---

## 1. Architecture Overview

```mermaid
flowchart LR
    CPU["rv32i_core (5-Stage RV32I)"] --> IMEM["imem (16 KB)"]
    CPU --> BUS["bus_interconnect"]
    BUS --> DMEM["dmem (16 KB)"]
    BUS --> PERIPH["host / timer / uart_lite"]
    BUS --> DMA["soc_dma (0x8000_0060)"]
    BUS --> AD["accel_adapter (0x8000_1000)"]
    DMEM --> DMA
    DMA -- "Legacy AXI byte mode" --> AD
    DMA -- "Fast 32-bit staging stream (1 word/cyc)" --> ACC["accel_top (N=4 or N=8)"]
    AD -- "AXI4-Lite" --> ACC
    ACC --- PM["accel_perf_mon (0x40..0x64)"]
    ACC --- RING["3-Bank Ring: feature_a / feature_b / feature_c"]
```

### Key Upgrades on `feature/scalable-int8-soc` (vs. baseline `main` @ `e7041b2`)
1. **Robust AI Model & QAT (`ml/`, `GS-01`):** Exact hardware-compatible `CompactCNN` (`Conv 1→8 3×3`, `Pool 2×2`, `Conv 8→8 3×3`, `Pool 2×2`, `FC 392→10`) with foldable BatchNorm, vectorized label-preserving augmentation, PTQ calibration tuning, and QAT fine-tuning — raising clean MNIST INT8 accuracy **96.44% → 98.67%** (`0.00 pp` quant drop), 11-corruption mean **89.60% → 97.51%** (`+7.91 pp`), and unseen USPS OOD **80.72% → 95.37%** (`+14.65 pp`).
2. **Scalable `4×4` / `8×8` Systolic Architecture (`GS-02`):** Single parameterized RTL codebase controlled by `-DCNN_ARRAY_N=4` (16 PEs, `CAP_ID=0x01040408`) or `-DCNN_ARRAY_N=8` (64 PEs, `CAP_ID=0x01080808`), with synchronous `weights` BRAM inference (no async reset on `weight_read_q`).
3. **True 3-Bank DMA-Computation Overlap (`GS-03`):** Circular permutation ring `{rd_bank, wr_bank, dma_bank}` guarantees compute read, compute write, and concurrent direct 32-bit staging DMA write target disjoint banks with zero dropped writes and automatic `stage_ready` backpressure. Fixed pre-existing `soc_dma.sv` bugs (`WR_SEL=2'b00` silent remap and `s_addr[5:2]` SoC decode bug) and `ctrl_unit.sv` back-to-back `DONE -> IDLE` bug.
4. **Accelerator Performance Monitor (`GS-04`):** Dedicated 32-bit saturating counters at `0x8000_1040..0x8000_1064` with sticky overflow flags and exact conservation invariants (`exec == mac + idle`, `idle == pool + mem_stall`). Fixed `accel_adapter.sv` hardcoded `ADAPTER_STATUS[1]` (`busy`).
5. **End-to-End Firmware & Verification (`GS-05`):** Updated `soc_cnn_inference.s` to dynamically discover `N` from `ACCEL_VERSION[23:16]` and drive `soc_dma` autonomously. Unified `run_all.py` (**91/91 PASS**), fixed `scripts/run_all_regressions.py` and `scripts/run_mnist_benchmark.py`, and achieved **300/300 bit-exact output logits** across 30 full SoC inferences.
6. **Vivado 2026.1 Post-Route Timing Closure (`GS-06` + `GS-08`):** Reproducible batch script `fpga/scripts/run_soc_impl.tcl` achieved full post-route timing closure at **90.001 MHz (`11.111 ns`)** with `0` failing endpoints and `0` latches for both `N=4` and `N=8` on `xc7a100tcsg324-1` (after GS-08 zero-cycle-penalty `mem_ctrl` `PLAN` pipelining and `pipe_reg_id_ex`/`pipe_reg_if_id` flush splits).

---

## 2. Final Benchmark Comparison (Baseline vs. Upgraded)

### 2.1 Model Quality & Robustness (PyTorch FP32 / Bit-Exact INT8 Python Golden Model)

| Benchmark | Baseline INT8 (`vectors/smoke/`) | Upgraded FP32 | Upgraded INT8 (`N=4` & `N=8`) | Delta vs. Baseline INT8 |
| :--- | :---: | :---: | :---: | :---: |
| **MNIST Clean Test (10,000)** | 96.44% | 98.67% | **98.67%** | **+2.23 pp** |
| **MNIST Validation (6,000)** | 95.87% | 98.65% | **98.62%** | +2.75 pp |
| Gaussian Noise (`σ=0.15`) | 94.09% | 98.49% | **98.45%** | +4.36 pp |
| Gaussian Noise (`σ=0.25`) | 87.83% | 97.48% | **97.43%** | +9.60 pp |
| Salt & Pepper (`p=0.05`) | 90.28% | 98.14% | **98.09%** | +7.81 pp |
| Gaussian Blur (`σ=1.0`) | 95.90% | 98.63% | **98.60%** | +2.70 pp |
| Rotation (`±15°`) | 94.64% | 97.74% | **97.67%** | +3.03 pp |
| Translation (`±3 px`) | 65.16% | 96.81% | **96.79%** | **+31.63 pp** |
| Scaling (`0.8×–1.2×`) | 93.97% | 98.19% | **98.24%** | +4.27 pp |
| Contrast (`0.6×`) | 95.51% | 98.44% | **98.46%** | +2.95 pp |
| Brightness (`+0.2`) | 86.23% | 98.12% | **98.13%** | +11.90 pp |
| Occlusion (`6×6`) | 87.55% | 93.18% | **93.01%** | +5.46 pp |
| Elastic Mild (2,000 subset) | 94.40% | 97.70% | **97.70%** | +3.30 pp |
| **Mean Across 11 Corruptions** | **89.60%** | 97.54% | **97.51%** | **+7.91 pp** |
| **USPS OOD Test (2,007)** | **80.72%** | 95.27% | **95.37%** | **+14.65 pp** |

*Note:* Clean MNIST macro P/R/F1 for Upgraded INT8 = `0.9866 / 0.9867 / 0.9866`. On the legacy 10-image RTL subset (`0,1,2,3,4,7,8,11,18,61`), sample `#18` (`label=3`) is predicted `2` (logit `11` vs `9`), giving `9/10` on that tiny subset while achieving **100/100 bit-exact logits** and **+2.23 pp** across all 10,000 test images.

### 2.2 Accelerator, DMA Overlap, Throughput & Efficiency (Icarus Verilog v12.0 Sim @ Verified 90.001 MHz)

*Operation-counting convention:* **`1 MAC = 2 Operations`** (1 INT8×INT8 multiply + 1 INT32 accumulate). Under `1 OP/MAC`, divide GOPS by 2 (`= GMAC/s`). Exact unpadded `CompactCNN` MACs = `56,448 (L0) + 112,896 (L2) + 3,920 (L4) = 173,264 MACs` (`346,528 OPs`).

| Metric | Baseline `main` (`N=4`, CPU loop) | Upgraded `N=4` (16 PEs, `soc_dma`) | Upgraded `N=8` (64 PEs, `soc_dma`) |
| :--- | :---: | :---: | :---: |
| **Capability ID (`0x8000_1008`)** | `0x01040408` | `0x01040408` | `0x01080808` |
| **Peak Theoretical @ 90.001 MHz** | 1.440 GMAC/s (2.880 GOPS) | 1.440 GMAC/s (2.880 GOPS) | **5.760 GMAC/s (11.520 GOPS)** |
| **End-to-End SoC Latency** | 80,874 cyc (898.59 µs) | **55,034 cyc (611.48 µs, `1.47×`)** | **30,458 cyc (338.42 µs, `2.66×`)** |
| **Accelerator-Only Latency (`PERF_EXEC`)** | 53,836 cyc (598.17 µs) | 53,834 cyc (598.15 µs, `1.00×`) | **28,479 cyc (316.43 µs, `1.89×`)** |
| **Effective Logical Rate (Accel / E2E)** | 289.7 / 192.8 MMAC/s (0.579 / 0.386 GOPS) | 289.7 / 283.4 MMAC/s (0.579 / 0.567 GOPS) | **547.6 / 512.0 MMAC/s (1.095 / 1.024 GOPS)** |
| **Effective Padded Array Rate (Accel)** | 1.148 GOPS | 1.148 GOPS | **3.607 GOPS** |
| **Throughput @ Verified 90.001 MHz** | 1,112.9 inf/s | **1,635.4 inf/s** | **2,954.9 inf/s** |
| **Wavefront Active (`MAC_ACTIVE / EXEC`)** | N/A | 39.87% (`21,462 / 53,834`) | 31.31% (`8,918 / 28,479`) |
| **True Logical PE Util (Full CNN / Conv2)** | 20.11% / 44.22% | **20.12% / 44.22%** | **9.51% / 32.67%** *(zero-pad + tile overhead)* |
| **DMA Active (1 img, direct 32-bit stream)** | N/A (CPU loop: 27,038 cyc) | **785 cyc** (784 words) | **1,569 cyc** (1,568 words) |
| **Legacy AXI Byte-DMA (real stalls)** | *(mock only: 982 cyc / 196 words)* | 13,333 cyc (784 words) | 26,661 cyc (1,568 words) |
| **CPU Setup + Argmax Overhead** | Included in 27,038 cyc | 415 cyc | 410 cyc |
| **3-Image Sequential → Overlapped** | Not supported | 164,294 → **162,694 cyc** (1,570 overlap) | 90,581 → **87,413 cyc** (3,138 overlap) |
| **Est. Energy/Inf (E2E / Accel)** *(vectorless)* | — | **185.9 / 181.8 µJ** *(NOT measured)* | **101.9 / 95.2 µJ** *(NOT measured)* |
| **Resource Efficiency (E2E @ 90.001 MHz)** | — | 109.2 inf/s/kLUT · 20.4 inf/s/BRAM · 49.6 inf/s/DSP | **161.1 inf/s/kLUT · 184.7 inf/s/BRAM** · 33.2 inf/s/DSP |
| **Resource Efficiency (Accel GOPS)** | — | 0.0387 GOPS/kLUT · 0.0176 GOPS/DSP | **0.0597 GOPS/kLUT** · 0.0123 GOPS/DSP |
| **Per-Layer Cycles (`L0/L1/L2/L3/L4`)** | — | `29017 / 2360 / 15956 / 596 / 5888` | `18433 / 1184 / 5399 / 302 / 3144` |

### 2.3 FPGA Post-Route Timing-Closed Results (Vivado v2026.1, `xc7a100tcsg324-1`, OOC @ 90.001 MHz)

| Resource / Metric | `soc_n4_ooc` (`4×4`, 16 PEs) | `soc_n8_ooc` (`8×8`, 64 PEs) | Available |
| :--- | :---: | :---: | :---: |
| **Timing Signoff (`11.111 ns` / 90.001 MHz)** | **MET (all constraints met)** | **MET (all constraints met)** | — |
| **Slice LUTs** | 14,974 (23.62%) | 18,342 (28.93%) | 63,400 |
| ├─ LUT as Logic | 8,823 (13.92%) | 11,007 (17.36%) | 63,400 |
| └─ LUT as Distributed RAM | 6,144 (32.34%) | 7,168 (37.73%) | 19,000 |
| **Slice Registers (FFs)** | 12,908 (10.18%) | 16,890 (13.32%) | 126,800 |
| **Inferred Latches** | **0** | **0** | 0 |
| **Block RAM Tiles** | 80 (59.26%; `16 RAMB36 + 128 RAMB18`) | **16 (11.85%; `16 RAMB36E1`)** | 135 |
| **DSP48E1 Slices** | 33 (13.75%) | 89 (37.08%) | 240 |
| **Routed Nets / Errors** | 21,831 / 21,831 (0 err) | 29,592 / 29,592 (0 err) | 100% |
| **Setup WNS / TNS (Fail / Total)** | **+0.227 ns / 0.000 ns** (`0 / 50,643`) | **+0.172 ns / 0.000 ns** (`0 / 69,461`) | ≥ 0.000 ns |
| **Hold WHS / THS (Fail / Total)** | **+0.135 ns / 0.000 ns** (`0 / 50,643`) | **+0.097 ns / 0.000 ns** (`0 / 69,461`) | ≥ 0.000 ns |
| **Pulse Width WPWS / TPWS** | **+4.305 ns / 0.000 ns** | **+4.305 ns / 0.000 ns** | ≥ 0.000 ns |
| **Est. Power (vectorless, NOT measured)** | **0.304 W** (0.215 dyn + 0.090 stat) | **0.301 W** (0.216 dyn + 0.085 stat) | — |

*100.00 MHz trial note:* GS-08 optimizations eliminated both the `mem_ctrl` `plan_in_y * row_pitch` DSP path and `pipe_reg_id_ex/CE` (`fo=192`), cutting 100 MHz TNS to `-15.781 ns` (`N=4`) and `-44.379 ns` (`N=8`), but strict 100 MHz would require RV32I core / `dmem` redesign. See [docs/FPGA_RESULTS.md](docs/FPGA_RESULTS.md) for full details.

---

## 3. Reproducibility Commands

```powershell
# 1. Verify Python golden model against exported vectors (baseline + upgraded N=4/N=8)
python ml/golden_model.py

# 2. Reproduce training, QAT, robustness evaluation, and dual N=4/N=8 vector export
python -u ml/train.py --seed 42 --epochs 20 --qat-epochs 6

# 3. Reassemble firmware (if editing software/asm/soc_cnn_inference.s)
python software/assembler/riscv_assembler.py software/asm/soc_cnn_inference.s software/asm/soc_cnn_inference.hex

# 4. Run full 91-test master hardware regression (auto-rebuilds stale binaries)
python run_all.py

# 5. Run 10-sample end-to-end SoC MNIST benchmarks (baseline, upgraded N=4, upgraded N=8)
python scripts/run_mnist_benchmark.py --model baseline --array-n 4 --samples 10
python scripts/run_mnist_benchmark.py --model upgraded --array-n 4 --samples 10
python scripts/run_mnist_benchmark.py --model upgraded --array-n 8 --samples 10

# 6. Reproduce Vivado 2026.1 synthesis & full place-and-route (timing-closed @ 90.001 MHz)
vivado -mode batch -nojournal -nolog -source fpga/scripts/run_soc_impl.tcl -tclargs 4 ooc 11.111
vivado -mode batch -nojournal -nolog -source fpga/scripts/run_soc_impl.tcl -tclargs 8 ooc 11.111
```

---

## 4. Documentation Index

- [docs/CHANGELOG.md](docs/CHANGELOG.md) — Complete **GS-00 → GS-07** Goal Stamp audit & milestone ledger
- [docs/REGISTER_MAP.md](docs/REGISTER_MAP.md) — Authoritative MMIO register map (including `soc_dma` & `accel_perf_mon` `0x40..0x64`)
- [docs/MEMORY_MAP.md](docs/MEMORY_MAP.md) — Global SoC physical address map
- [docs/VERIFICATION.md](docs/VERIFICATION.md) — 91/91 regression breakdown & exact verified logits
- [docs/FPGA_RESULTS.md](docs/FPGA_RESULTS.md) — Vivado 2026.1 post-route `N=4` vs `N=8` analysis
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — Processor, bus, and accelerator microarchitecture
- [docs/KNOWN_LIMITATIONS.md](docs/KNOWN_LIMITATIONS.md) — Architectural boundaries & board-pending notes

---

## 5. License

Open-source hardware and software under the **MIT License** — see [LICENSE](LICENSE).
