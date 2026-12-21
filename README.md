# Scalable RISC-V RV32I + INT8 CNN Accelerator SoC

> **Engineering & Hardware Disclaimer**  
> *All functional, accuracy, and cycle-count metrics below were directly executed in this repository using Icarus Verilog v12.0 cycle-accurate RTL simulation, PyTorch 2.14.1+cpu, and our bit-accurate Python golden model (`ml/golden_model.py`). FPGA resource, timing, and vectorless power metrics come directly from AMD Vivado v2026.1 post-route reports targeting Artix-7 `xc7a100tcsg324-1` (`fpga/reports/soc_n4_ooc/`, `fpga/reports/soc_n8_ooc/`). **No physical FPGA board was connected**; bitstream programming and physical board power/inference validation remain pending.*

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
6. **Vivado 2026.1 Post-Route Signoff Analysis (`GS-06`):** Reproducible batch script `fpga/scripts/run_soc_impl.tcl` ran full synthesis, placement, routing, timing, and power estimates for both `N=4` and `N=8` on `xc7a100tcsg324-1`.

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

### 2.2 Accelerator, DMA Overlap & SoC Latency (Icarus Verilog v12.0 Simulation)

| Metric | Baseline `main` (`N=4`, CPU loop) | Upgraded `N=4` (16 PEs, `soc_dma`) | Upgraded `N=8` (64 PEs, `soc_dma`) |
| :--- | :---: | :---: | :---: |
| **Capability ID (`0x8000_1008`)** | `0x01040408` | `0x01040408` | `0x01080808` |
| **End-to-End SoC MNIST Latency** | **80,874 cyc** | **55,034 cyc** (`1.47×`) | **30,458 cyc** (`2.66×`) |
| **Accelerator Compute (`PERF_EXEC`)** | 53,836 cyc | 53,834 cyc | **28,479 cyc** (`1.89×`) |
| **DMA Active (1 image)** | N/A (CPU loop: 27,038 cyc overhead) | **785 cyc** (784 words) | **1,569 cyc** (1,568 words) |
| **Legacy AXI Byte-DMA (real stalls)** | *(mock only: 982 cyc / 196 words)* | 13,333 cyc (784 words) | 26,661 cyc (1,568 words) |
| **CPU Setup + Argmax Overhead** | Included in 27,038 cyc | 415 cyc | 410 cyc |
| **3-Image Sequential vs. Overlapped** | Not supported | 164,294 → **162,694 cyc** | 90,581 → **87,413 cyc** |
| **Measured Overlap Cycles (3 imgs)** | 0 cyc | **1,570 cyc** (100% hidden) | **3,138 cyc** (100% hidden) |
| **Wavefront Active Ratio (`MAC/EXEC`)** | N/A | **39.87%** (`21,462/53,834`) | **31.31%** (`8,918/28,479`) |
| **Throughput @ 100 MHz (ideal sim)** | 1,236.5 inf/s | 1,817.1 inf/s | **3,283.2 inf/s** |
| **Throughput @ Post-Route $F_{\max}$** | — | **1,735.5 inf/s** (@ 95.51 MHz) | **2,991.3 inf/s** (@ 91.11 MHz) |
| **Per-Layer Cycles (`L0/L1/L2/L3/L4`)** | — | `29017 / 2360 / 15956 / 596 / 5888` | `18433 / 1184 / 5399 / 302 / 3144` |

### 2.3 FPGA Post-Route Results (AMD Vivado v2026.1, Artix-7 `xc7a100tcsg324-1`, OOC @ 100 MHz Target)

| Resource / Metric | `soc_n4_ooc` (`4×4`, 16 PEs) | `soc_n8_ooc` (`8×8`, 64 PEs) | Available |
| :--- | :---: | :---: | :---: |
| **Slice LUTs** | 15,093 (23.81%) | 18,510 (29.20%) | 63,400 |
| ├─ LUT as Logic | 8,942 (14.10%) | 11,175 (17.63%) | 63,400 |
| └─ LUT as Distributed RAM | 6,144 (32.34%) | 7,168 (37.73%) | 19,000 |
| **Slice Registers (FFs)** | 12,891 (10.17%) | 16,925 (13.35%) | 126,800 |
| **Inferred Latches** | **0** | **0** | 0 |
| **Block RAM Tiles** | 80 (59.26%; `16 RAMB36 + 128 RAMB18`) | **16 (11.85%; `16 RAMB36E1`)** | 135 |
| **DSP48E1 Slices** | 32 (13.33%) | 88 (36.67%) | 240 |
| **Routed Nets / Errors** | 21,809 / 21,809 (0 err) | 29,602 / 29,602 (0 err) | 100% |
| **Post-Route Setup WNS** | **-0.470 ns** (257 / 50,572 fail) | **-0.976 ns** (604 / 69,495 fail) | ≥ 0.000 ns |
| **Post-Route Hold WHS** | **+0.046 ns** (0 fail) | **+0.097 ns** (0 fail) | ≥ 0.000 ns |
| **Est. Post-Route $F_{\max}$** | **95.51 MHz** | **91.11 MHz** | — |
| **Est. Power (vectorless, NOT measured)** | **0.307 W** (0.217 dyn + 0.090 stat) | **0.340 W** (0.254 dyn + 0.085 stat) | — |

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

# 6. Reproduce Vivado 2026.1 synthesis & full place-and-route
vivado -mode batch -nojournal -nolog -source fpga/scripts/run_soc_impl.tcl -tclargs 4 ooc 10.000
vivado -mode batch -nojournal -nolog -source fpga/scripts/run_soc_impl.tcl -tclargs 8 ooc 10.000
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
