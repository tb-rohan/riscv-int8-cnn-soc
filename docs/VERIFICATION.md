# Hardware Verification & Regression Specification

> **Disclaimer:** *All results below come from actual executions on branch `feature/scalable-int8-soc` using Icarus Verilog v12.0, Verilator v5.050 lint, and `ml/golden_model.py`. No physical FPGA board was attached.*

## 1. Master Regression Summary (`python run_all.py`)

**Result:** **91 / 91 PASS (100.0%, 0 FAIL)** in **173.81 s** (GS-08 clean `--rebuild`; auto-rebuilds stale `.vvp` binaries; `scripts/run_all_regressions.py` delegates directly to `run_all.py`).

*(Updated from the earlier GS-05 `157.58 s` run and GS-07 `174.33 s` run; matches `regression_results.json`.)*

| Tier | Test / Suite | Count | Status | Measured Cycles / Metric |
| :--- | :--- | :---: | :---: | :--- |
| **CPU** | Directed RV32I tests (`tb_cpu_interactive.sv`) | 16 | **PASS** | 18–483 cycles (incl. div-by-zero, INT_MIN/-1) |
| **CPU** | Full 37-Instruction RV32I ISA (`CMD=14`) | 1 | **PASS** | 249 cycles (`0x50415353`) |
| **CPU** | Randomized arithmetic stress (seed 42) | 50 | **PASS** | 50 / 50 exact vs Python reference |
| **CNN** | `tb_pe`, `tb_pe_array`, `tb_post_proc` | 3 | **PASS** | MAC, skew/deskew, requant/ReLU/pool |
| **CNN** | `tb_directed_arith` | 1 | **PASS** | Extremes, 33-bit bias sum, rounding, signed pool |
| **CNN** | `tb_mem_ctrl_random`, `tb_mem_ctrl_zero_scan` | 2 | **PASS** | 600 writes / 200 reads; zero-lane row skip |
| **CNN** | `tb_ctrl_unit` | 1 | **PASS** | Illegal descriptor rejection |
| **CNN** | `tb_accel_perf_mon` | 1 | **PASS** | Counts, conservation, freeze, auto-clr, sat/ovf, CLR |
| **CNN** | `tb_top`, `tb_full_cnn`, `tb_repeated_inference` | 3 | **PASS** | `tb_full_cnn`: **53,836 cycles** (5/5 layers exact) |
| **CNN** | `tb_scalable_array` (`N=4` & `N=8`) | 2 | **PASS** | Latency **7** (`N=4`) / **15** (`N=8`), 427 / 460 checks |
| **CNN** | `tb_scalable_cnn` (`N=4` & `N=8`) | 2 | **PASS** | 5/5 layers exact: **53,836** (`N=4`) / **28,481** (`N=8`) |
| **SoC** | `tb_accel_adapter` | 1 | **PASS** | `CAP_ID=0x01040408`, watchdog abort, W1C status |
| **SoC** | `tb_soc_dma` (legacy mock, `stall=0`) | 1 | **PASS** | 982 cycles / 196 words |
| **SoC** | `tb_dma_overlap` (`N=4` & `N=8`, 6 tests each) | 2 | **PASS** | `WR_SEL=00`, `ERR`, legacy stall DMA, overlap, backpressure, live `PERF_*` |
| **SoC** | Small 3-layer (`CMD=2`, `N=4`) | 1 | **PASS** | 1,073 cycles (`0x50084607`) |
| **SoC** | Baseline MNIST `#0` & `#1` (`N=4`, DMA) | 2 | **PASS** | **55,034 cycles** each, 10/10 logits exact |
| **SoC** | Upgraded MNIST `#0` (`N=4` & `N=8`, DMA) | 2 | **PASS** | **55,034** (`N=4`) / **30,458** (`N=8`), 10/10 logits exact |
| **Total** | — | **91** | **100% PASS** | **0 failures** |

## 2. Verified Output Logits (Bit-Exact vs. `ml/golden_model.py`)

### Baseline Sample #0 (`vectors/mnist_rtl_subset/0/`, Label `7`, Pred `7`, Score `47`)
`[-17, -36, -3, 8, -53, -13, -65, 47, -16, 1]` — **10/10 EXACT** (max diff `0`).

### Baseline Sample #1 (`vectors/mnist_rtl_subset/1/`, Label `2`, Pred `2`, Score `34`)
`[-4, 3, 34, -5, -60, -22, -15, -67, -11, -69]` — **10/10 EXACT** (max diff `0`).

### Upgraded Sample #0 (`vectors/upgraded/n4/` & `n8/`, Label `7`, Pred `7`, Score `86`)
`[-35, -26, -7, 1, -77, -25, -77, 86, -37, -8]` — **10/10 EXACT** on both `N=4` and `N=8` (max diff `0`).

## 3. Multi-Sample Full-SoC Benchmarks & Baseline Disambiguation (`scripts/run_mnist_benchmark.py --samples 10`)

The original `main` (`e7041b2`) firmware wrote input bytes via a CPU MMIO loop (no `soc_dma`), whereas the upgraded firmware drives autonomous 32-bit staging DMA (`STAGE_EN=1`). All four configurations are distinct:

| Configuration | Firmware / Model | Bit-Exact Logits | Subset Label Acc | Avg Cycles/Sample | DMA / Ingest Cycles | Throughput @ Closed 90.001 MHz |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| Original `main` `N=4` (`e7041b2`) | CPU loop / `vectors/smoke/` | 10/10 (#0 verified live) | — | **80,874** | 27,038 (CPU loop) | 1,112.9 inf/s |
| Upgraded `N=4` (orig. model) | `STAGE_EN=1` DMA / `vectors/smoke/` | **100 / 100 (100.0%)** | 10 / 10 (100.0%) | **55,034** (`1.47×`) | 785 | 1,635.4 inf/s |
| Upgraded `N=4` (new model) | `STAGE_EN=1` DMA / `vectors/upgraded/n4/` | **100 / 100 (100.0%)** | 9 / 10 (90.0%)* | **55,034** (`1.47×`) | 785 | 1,635.4 inf/s |
| Upgraded `N=8` (new model) | `STAGE_EN=1` DMA / `vectors/upgraded/n8/` | **100 / 100 (100.0%)** | 9 / 10 (90.0%)* | **30,458** (`2.66×` vs orig., `1.81×` vs upgr. `N=4`) | 1,569 | 2,954.9 inf/s |

*\*On the legacy 10-sample subset, sample `#18` (`label=3`) is predicted `2` (score `11` vs `9`); across the full 10,000-image MNIST test set, Upgraded INT8 scores **98.67%** vs Baseline INT8 **96.44%** (+2.23 pp).*

## 4. DMA-Computation Overlap Verification (`tb_dma_overlap.sv`)

| Metric | `N=4` | `N=8` |
| :--- | :---: | :---: |
| Legacy AXI byte-DMA (real adapter wait states) | 13,333 cyc (784 words) | 26,661 cyc (1,568 words) |
| Fast direct 32-bit staging DMA (`STAGE_EN=1`) | **785 cyc/img** (17.0× faster) | **1,569 cyc/img** (17.0× faster) |
| 3-image sequential (`overlap=0`) | 164,294 cyc | 90,581 cyc |
| 3-image overlapped (3-bank ring) | **162,694 cyc** (saved 1,600) | **87,413 cyc** (saved 3,168) |
| Measured `overlap_cycles` (`busy && dma_busy`) | **1,570 cyc** (100% hidden) | **3,138 cyc** (100% hidden) |
| Live `PERF_*` invariants (8 inferences) | `430,672 = 171,696 + 258,976` (39.87% wavefront active; 20.12% logical PE util) | `227,832 = 71,344 + 156,488` (31.31% wavefront active; 9.51% logical PE util) |

## 5. Independent Audit Checks (GS-08)
- **No weakened/skipped/hardcoded tests:** `run_all.py` hardened to reject outputs containing `FAIL` alongside `PASS`; `tb_dma_overlap.sv` relabeled `util=` → `wavefront_active=`.
- **Golden model parity:** `ml/golden_model.py` verified **11/11** baseline vector dirs + **20/20** deduplicated upgraded sample dirs (`N=4` & `N=8`) bit-exact across all 5 layers.
- **ML split & USPS separation:** Verified `include_usps_train=false`, `seed=42`, checkpoint SHA-256 `7e5610b24c8aaef7...` matches `training_report.json`, and `N=4`/`N=8` accuracies are identical across all 14 evaluation sets.
