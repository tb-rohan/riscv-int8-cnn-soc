# Engineering Changelog: RV32I Processor & Integrated CNN Accelerator SoC

> **Mandatory Hardware Disclaimer**  
> *This project was validated using software-based RTL simulation and FPGA toolchain flows. No physical FPGA board was used for hardware testing.*

---

## Goal Stamp Ledger (`feature/scalable-int8-soc`)

### GS-00 — Repository Cloned, Complete Audit & Original Baseline Established
- **Date:** 2026-12-21
- **Baseline Reference (`main`):** `e7041b229c8d63507ecfa7eb223401cfe78811b1`
- **Working Copy / Branch:** `INT8 CNN/` on branch `feature/scalable-int8-soc` (remote untouched, local-only)
- **Files Modified:** `docs/CHANGELOG.md` (this Goal Stamp record only; RTL, tests, and scripts unmodified for baseline)
- **Toolchain & Environment Audited:**
  - Icarus Verilog `12.0` (`iverilog` / `vvp`), Verilator `5.050`, Yosys `0.66`
  - AMD Vivado `v2026.1 (64-bit, SW Build 6511674)` at `Z:\2026.1\Vivado\bin\vivado.bat`
  - Python `3.13.11` (`torch 2.14.1+cpu`, `torchvision 0.29.1+cpu`, `numpy 2.4.4`, `scikit-learn 1.9.0`, `scipy 1.18.1`, `matplotlib 3.10.9`, `pytest 9.1.1`)
  - Host: 12 logical CPU cores, 7.3 GB RAM; no physical FPGA board connected; no `riscv32-unknown-elf-gcc` (uses `software/assembler/riscv_assembler.py`)
- **Actual Baseline Verification Results (Unmodified `main`):**
  - `python run_all.py`: **78 / 80 PASS, 2 FAIL** (182.77 s)
    - CPU suite: **67 / 67 PASS** (16 directed, 37/37 RV32I ISA in 249 cycles, 50/50 random seed 42)
    - Standalone CNN suite: **8 / 8 PASS** (`tb_pe`, `tb_pe_array`, `tb_post_proc`, `tb_mem_ctrl_random`, `tb_mem_ctrl_zero_scan`, `tb_ctrl_unit`, `tb_top`, `tb_full_cnn`)
    - SoC suite: `tb_accel_adapter` **PASS**, `tb_soc_dma` **PASS** (982 cycles, mock `m_accel_stall=0`), `CMD=2` 3-layer **PASS** (1,073 cycles); `CMD=1` MNIST #0 & #1 **FAIL (timeout @ 500,000 cycles)** because `tb_riscv_cnn_soc.sv:105-107` defaults to nonexistent `../INT8/vectors/smoke/...`
  - `tb_riscv_cnn_soc.sv` with explicit `+WEIGHTS_HEX=vectors/smoke/weights.hex +BIASES_HEX=vectors/smoke/biases.hex +INSTR_HEX=vectors/smoke/instructions.hex`:
    - MNIST Sample #0 (`label=7`): **PASS**, pred=7, score=47, 10/10 logits exact, **80,874 total cycles** (**53,836** accel compute cycles, **27,038** CPU overhead cycles)
    - MNIST Sample #1 (`label=2`): **PASS**, pred=2, score=34, 10/10 logits exact, **80,874 total cycles** (**53,836** accel compute cycles, **27,038** CPU overhead cycles)
  - `scripts/run_all_regressions.py`: **FAIL on startup** (`ROOT_DIR = Path(__file__).resolve().parent` resolves to `scripts/` instead of repo root)
  - `scripts/run_mnist_benchmark.py`: **FAIL / stalled** (does not pass `+WEIGHTS_HEX`/`+BIASES_HEX`/`+INSTR_HEX`; hardcodes `"100.0%"` in summary)
  - `tb_directed_arith.sv`: **PASS** (not included in `run_all.py`)
  - `tb_repeated_inference.sv`: **PASS** (resets between runs; does not test back-to-back without reset; not included in `run_all.py`)
  - Vector consistency: all 10 `vectors/mnist_rtl_subset/*` folders have identical SHA-256 hashes for `weights.hex`, `biases.hex`, and `instructions.hex` matching `vectors/smoke/`.
- **Key Audit Findings & Gaps vs. Docs:**
  1. No Python training script, quantization pipeline, golden reference model, or Vivado `.tcl` scripts exist in the repository (`fpga/reports/` contains only 2 `.pb` files, no `.rpt` files).
  2. `software/asm/soc_cnn_inference.s` does **not** use `soc_dma`; it still runs a CPU MMIO loop (`784` words = `3,136` bytes).
  3. `soc_dma.sv:127` silently remaps `WR_SEL=2'b00` (weights) to `2'b01` (feature buffer) when `START=1`, preventing weight DMA; `REGISTER_MAP.md` disagrees with RTL (`[3]` is `IRQ_EN`, `[5:4]` is `WR_SEL`).
  4. `mem_ctrl.sv` does **not** achieve true DMA-compute overlap: line 245 uses `else if (dma_wr_en && dma_wr_sel == 2'd1)` (drops DMA writes on `out_wr_en` collision) and writes to `input_select ? fb : fa` (the active input bank being read during compute).
  5. `mem_ctrl.sv` hardcodes `N=4` assumptions (`load_count[1:0]`, `drain_count >= 13`, `{tile_count, 4'b0}`, 32-bit `weights[0:4095]`, 128-bit `biases[0:255]`, `CHECK_ZERO` matching `in_c==N && out_c==8`); `ctrl_unit.sv` requires `in_c % N == 0 && out_c % N == 0`; `accel_top.sv` and `accel_adapter.sv` hardcode capability ID `0x01040408`.
  6. `accel_adapter.sv:82` hardcodes `ADAPTER_STATUS[1]` (`busy`) to `1'b0`.
  7. `mem_ctrl.sv` still uses `(* nomem2reg *)` on `weights` with async reset on `weight_read_q` (the referenced `soc_mem_ctrl.sv` / `soc_accel_top.sv` in `docs/MEMORY_ARCHITECTURE_AUDIT.md` do not exist in the repo).
  8. `run_all.py` prints hardcoded `"Predicted=7 Score=47 Logits=10/10 EXACT"` even when those tests fail.
  9. `README.md` contains conflicting DMA cycle claims (`~400` / `~67x` vs `982` / `~17x`) and test counts (`79` vs `80`); baseline FP32 (~98.2%) and INT8 (~97.6%) accuracy claims cannot yet be independently reproduced until Task 1 training & Task 2 golden model are built.
  10. `tb_riscv_cnn_soc.sv` backdoor-loads weights, biases, and instructions directly into `dut.u_accel.*`.
- **Known Blockers:** No physical Nexys A7-100T FPGA board is attached (physical board validation will remain pending). Baseline commit `e7041b2` has `regression_results.json` unchanged after `git checkout -- regression_results.json`.
- **Local Commit Hash:** `6031b6b`

### GS-01 — Robust AI Model Training, Evaluation & Dual (`N=4` / `N=8`) Export Completed
- **Date:** 2026-12-21
- **Files Created / Modified:**
  - `.gitignore` (ignore `ml/data/`)
  - `ml/golden_model.py` (bit-accurate Python golden reference matching `pe_array.sv`/`mem_ctrl.sv`/`post_proc.sv` for `N=4` and `N=8`; verified 11/11 baseline vector sets + 10/10 upgraded `N=4` & `N=8` sets bit-exact across all 5 layers)
  - `ml/model.py` (hardware-compatible `CompactCNN` with training-only foldable BatchNorm + Dropout and STE `CompactCNNQAT`)
  - `ml/datasets.py` (leak-free 54k/6k/10k MNIST split seed 42, USPS OOD loader formatted to 28×28, vectorized label-preserving batch augmentation, 11 deterministic corruptions)
  - `ml/quantize_export.py` (symmetric INT8 PTQ calibration, optimal uint16/uint5 `quant_mult`/`quant_shift` selection, dual `N=4`/`N=8` RTL vector export, sklearn metrics)
  - `ml/train.py` (reproducible end-to-end training + QAT + evaluation CLI)
  - `ml/artifacts/compact_cnn_best.pt`, `ml/artifacts/training_report.json`
  - `vectors/upgraded/n4/` and `vectors/upgraded/n8/` (shared weights/biases/instructions + 10 canonical samples with per-layer goldens)
- **Measured Results (Full 10,000-image MNIST Test Set, 11 Corruptions, 2,007-image USPS OOD):**
  - Network topology unchanged (`Conv 1->8 3x3`, `Pool 2x2`, `Conv 8->8 3x3`, `Pool 2x2`, `FC 392->10`; BN folded into Conv weights/biases, zero unsupported ops).
  - Selected checkpoint: `QAT_6ep_pct_99.9` (`quant_mults = [63918, 44320, 41710]`, `quant_shifts = [24, 23, 24]`).
  - Clean MNIST test: Baseline INT8 **96.44%** → Upgraded FP32 **98.67%** → Upgraded INT8 (`N=4` & `N=8`) **98.67%** (**+2.23 pp**, **0.00 pp** quant drop; macro P/R/F1 = 0.9866 / 0.9867 / 0.9866).
  - MNIST val (6,000): **95.87%** → **98.62%** (+2.75 pp).
  - Mean across 11 corruptions: **89.60%** → **97.51%** (+7.91 pp), including `translate_pm3px` **65.16% → 96.79% (+31.63 pp)**, `brightness_p02` **86.23% → 98.13% (+11.90 pp)**, `gaussian_noise_025` **87.83% → 97.43% (+9.60 pp)**, `salt_pepper_005` **90.28% → 98.09% (+7.81 pp)**, `occlusion_6x6` **87.55% → 93.01% (+5.46 pp)**.
  - USPS OOD test (never seen in training): **80.72%** → **95.37%** (+14.65 pp).
- **Note / Limitation:** On the fixed 10-sample legacy RTL subset (`0,1,2,3,4,7,8,11,18,61`), sample `18` (`label=3`) is predicted `2` (logit `11` vs `9`), giving 9/10 on that small subset despite +2.23 pp improvement across all 10,000 test images (both `N=4` and `N=8` produce identical logits for all 10 samples). EMNIST Digits was not downloaded due to CPU-only / 560 MB size constraints; USPS OOD + 11 deterministic corruptions cover generalization and robustness.
- **Local Commit Hash:** `96608e9`

### GS-02 — Scalable `4×4` / `8×8` Systolic Architecture Completed
- **Date:** 2026-12-21
- **Files Created / Modified:**
  - `rtl/accelerator/cnn_pkg.sv` (added `CNN_ARRAY_N` define defaulting to `4`, derived `N_W`, `ACT_W`, `BIAS_W`, `WORD_BYTES`, `BYTE_OFF_W`, `MEM_BYTES=16384`, `MEM_WORDS`, `WORD_ADDR_W`, `BIAS_MEM_BYTES=4096`, `BIAS_BYTES`, `BIAS_BYTE_W`, `BIAS_DEPTH`, `DRAIN_WAIT = 2*N + 5`, and dynamic `CAP_ID = 0x0100_0008 | (N<<16) | (N<<8)`)
  - `rtl/accelerator/mem_ctrl.sv` (parameterized all arrays/widths/byte-enables/`load_count`/`drain_count`/`zero_scan_addr`/`res_rd_data` for arbitrary power-of-2 `N`; added `(* ram_style = "block" *)` on `weights` and moved `weight_read_q` into the dedicated synchronous RAM block without async reset for clean BRAM inference)
  - `rtl/accelerator/accel_top.sv` (capability register `0x08` now returns `CAP_ID`)
  - `rtl/soc/riscv_cnn_soc_top.sv` (passes `.ADAPTER_VERSION(cnn_pkg::CAP_ID)` to `accel_adapter`)
  - `tb/accel_unit/tb_scalable_array.sv` (parameterized `N=4`/`N=8` systolic testbench: exact latency, signed boundaries, partial tiles, 50 randomized tiles, mid-operation reset recovery)
  - `tb/accel_unit/tb_scalable_cnn.sv` (parameterized `N=4`/`N=8` full 5-layer CNN golden-verified benchmark)
- **Verification Results:**
  - `tb_scalable_array` (`N=4`): **PASS** (exact latency = **7** cycles, max col sum = 65,536, partial tiles `1/3/5/16`, 50 random tiles / 427 checks, mid-op reset recovery).
  - `tb_scalable_array` (`N=8`): **PASS** (exact latency = **15** cycles, max col sum = 131,072, partial tiles `1/3/5/16`, 50 random tiles / 460 checks, mid-op reset recovery).
  - `tb_scalable_cnn` (`N=4`, `CAP_ID=0x01040408`, upgraded sample #0): **PASS**, 5/5 layers bit-exact, **53,836 cycles** (`L0=29,017`, `L1=2,360`, `L2=15,956`, `L3=596`, `L4=5,888`).
  - `tb_scalable_cnn` (`N=8`, `CAP_ID=0x01080808`, upgraded samples #0 & #1): **PASS**, 5/5 layers bit-exact, **28,481 cycles** (`L0=18,433`, `L1=1,184`, `L2=5,399`, `L3=302`, `L4=3,144`) — **1.89× end-to-end speedup** (`L2=2.96×`, `L1=1.99×`, `L3=1.97×`, `L4=1.87×`, `L0=1.57×`; bounded by `CHECK_ZERO` 784 cyc, `LOAD_W`, and `DRAIN_WAIT` 13→21 cyc).
  - Legacy `N=4` regression: `tb_mem_ctrl_random` **PASS**, `tb_mem_ctrl_zero_scan` **PASS**, `tb_full_cnn` **PASS** (53,836 cycles — zero regression).
  - Verilator `5.050` lint (`-Wall`) for `N=4` and `N=8`: zero syntax/latch/logic errors (style warnings `GENUNNAMED`/`WIDTHEXPAND`/`WIDTHTRUNC` from legacy RTL noted).
- **Local Commit Hash:** `ee232c5`

### GS-03 — True 3-Bank Ring DMA-Computation Overlap & `soc_dma` / `ctrl_unit` Bug Fixes Completed
- **Date:** 2026-12-21
- **Audit Finding on Original Design:** Original `feature_a`/`feature_b` only ping-ponged between layers of a single inference. `mem_ctrl.sv` dropped `dma_wr_en` whenever `out_wr_en` was high (`else if`) and wrote into the active input bank (`input_select ? fb : fa`), making true concurrent DMA-compute overlap impossible. `soc_dma.sv:127` silently remapped `WR_SEL=2'b00` (weights) to `2'b01`, and `ctrl_unit.sv:109` dropped the first back-to-back `start` pulse (`DONE -> IDLE` instead of `DONE -> FETCH`).
- **Files Created / Modified:**
  - `rtl/accelerator/mem_ctrl.sv` (added `feature_c` and 3-bank permutation ring `{rd_bank, wr_bank, dma_bank}` guaranteeing mutual exclusion between compute read, compute write, and concurrent staging DMA write; supports `N=4` full 32-bit writes and `N=8` low/high 32-bit half-word byte-enable writes; keeps `input_select` compatibility)
  - `rtl/accelerator/accel_top.sv` (wired dedicated `dma_stream_*` port, added `ACCEL_CTRL[2]` `USE_STAGED` atomic bank swap, exposed `ACCEL_STATUS[3]` `STAGE_READY`)
  - `rtl/accelerator/ctrl_unit.sv` (fixed `DONE`/`ERR` transitions to launch `FETCH` immediately on `start` pulse instead of requiring a dummy second `START`)
  - `rtl/peripherals/soc_dma.sv` (fixed `WR_SEL=2'b00` weight DMA bug, added `CTRL[6]` `STAGE_EN` 1-word/cycle direct staging stream mode with `stage_ready` backpressure, `CTRL[7]` W1C `ERR` flag for zero-length/unaligned transfers, `CTRL[8]` `STAGE_RDY` mirror, and `dma_stall_out` / `dma_stream_active` outputs)
  - `rtl/soc/riscv_cnn_soc_top.sv` (only muxes `accel_adapter` to DMA in legacy byte-unpacking mode so CPU retains full AXI4-Lite access during overlapped streaming DMA)
  - `tb/integration/tb_dma_overlap.sv` (5-test overlap, backpressure, `WR_SEL=2'b00`, error flag, and sequential-vs-overlapped benchmark for both `N=4` and `N=8`)
  - Updated port tie-offs in `tb_soc_dma.sv`, `tb_accel_adapter.sv`, `tb_mem_ctrl_random.sv`, `tb_mem_ctrl_zero_scan.sv`, `tb_full_cnn.sv`, `tb_top.sv`, `tb_repeated_inference.sv`, `tb_scalable_cnn.sv`
- **Measured Results:**
  - `tb_dma_overlap` (`N=4`): **ALL 5 TESTS PASS** — `WR_SEL=2'b00` & `ERR` pass; legacy byte-DMA w/ real `accel_adapter` stalls = **13,333 cyc** (784 words); fast direct staging DMA = **785 cyc/img** (17.0× faster); 3-image sequential = **164,294 cyc** (`overlap=0`); 3-image overlapped = **162,694 cyc** (**`overlap=1,570` cyc = 100.0% of steady-state DMA hidden**, `dma_wait=0`, saved **1,600 cyc**, compute util **99.27%**); stage-full backpressure & zero-overwrite **PASS**.
  - `tb_dma_overlap` (`N=8`): **ALL 5 TESTS PASS** — legacy byte-DMA w/ real adapter stalls = **26,661 cyc** (1,568 words); fast staging DMA = **1,569 cyc/img** (17.0× faster); 3-image sequential = **90,581 cyc** (`overlap=0`); 3-image overlapped = **87,413 cyc** (**`overlap=3,138` cyc = 100.0% of steady-state DMA hidden**, `dma_wait=0`, saved **3,168 cyc**, compute util **97.74%**); stage-full backpressure & zero-overwrite **PASS**.
  - Legacy regressions: `tb_soc_dma` **PASS** (982 cyc mock), `tb_accel_adapter` **PASS**, `tb_ctrl_unit` **PASS**, `tb_top` **PASS**.
- **Local Commit Hash:** `905d16e`

### GS-04 — Accelerator-Specific Hardware Performance Monitoring Completed
- **Date:** 2026-12-21
- **Files Created / Modified:**
  - `rtl/accelerator/accel_perf_mon.sv` (new 32-bit saturating HPMU with sticky overflow flags in `PERF_CTRL[16:8]`, `EN`/`CLR`/`AUTO_CLR_ON_START`, and strictly partitioned non-overlapping counters: `exec_cycles == mac_active + pe_idle` and `pe_idle == pool_active + mem_stall`, plus `dma_active`, `dma_stall`, `overlap_cycles`, and `infer_count`)
  - `rtl/accelerator/accel_top.sv` (mapped `PERF_CTRL..PERF_DMA_ACTIVE` at free offsets `0x40..0x64` inside `0x8000_1000..0x8000_10FF`)
  - `rtl/accelerator/accel_adapter.sv` (fixed GS-00 audit bug: `ADAPTER_STATUS[1]` `busy` now reflects `state != ST_IDLE` instead of hardcoded `1'b0`)
  - `rtl/soc/riscv_cnn_soc_top.sv` (wired `dma_busy_in` and `dma_stall_in` from `soc_dma` into `accel_top`)
  - `tb/accelerator/tb_accel_perf_mon.sv` (7-test unit suite: reset, exact event counts, conservation invariants, disable freeze, `AUTO_CLR_ON_START`, multi-inference count, saturation + sticky overflow, manual `CLR`)
  - `tb/integration/tb_dma_overlap.sv` (added Test 6 reading all 10 live `PERF_*` registers via AXI4-Lite and asserting invariants across 8 real CNN inferences)
  - Updated port tie-offs in `tb_accel_adapter.sv`, `tb_full_cnn.sv`, `tb_top.sv`, `tb_repeated_inference.sv`, `tb_scalable_cnn.sv`
- **Measured Results:**
  - `tb_accel_perf_mon`: **ALL 7 TESTS PASS**.
  - `tb_accel_adapter`: **PASS**.
  - `tb_dma_overlap` Test 6 live MMIO readback (8 inferences + DMAs):
    - `N=4`: `exec=430,672`, `mac=171,696` (**39.87%** active ratio), `idle=258,976`, `pool=15,680`, `mem_stall=243,296`, `dma_active=19,711`, `dma_stall=9,487`, `overlap=2,355`, `infers=8`.
    - `N=8`: `exec=227,832`, `mac=71,344` (**31.31%** active ratio), `idle=156,488`, `pool=7,840`, `mem_stall=148,648`, `dma_active=39,311`, `dma_stall=18,895`, `overlap=4,707`, `infers=8`.
    - Conservation invariants `exec == mac + idle` and `idle == pool + mem_stall` hold exactly for both `N=4` and `N=8`.
- **Local Commit Hash:** `8c119f4`

### GS-05 — Model-to-RTL Integration & End-to-End Bit-Accurate SoC Verification Completed
- **Date:** 2026-12-21
- **Critical Pre-Existing Bug Found & Fixed:** `soc_dma.sv` decoded `s_addr[5:2]` instead of `s_addr[3:2]`, causing all CPU writes to `0x8000_0060..0x8000_006C` to map to indices `8..11` (ignored!) inside the real SoC. Caught instantly by our hardware `PERF_DMA_ACTIVE=0` telemetry; fixed via `{2'b00, s_addr[3:2]}` (compatible with both base-relative offsets and SoC MMIO addresses).
- **Files Created / Modified:**
  - `rtl/peripherals/soc_dma.sv` (fixed `s_reg_idx` address decode bug)
  - `software/asm/soc_cnn_inference.s` & reassembled `software/asm/soc_cnn_inference.hex` (233 instructions; dynamically reads `N` from `ACCEL_VERSION[23:16]`, clears/enables accel perf counters, launches autonomous direct 32-bit staging DMA `0x59`, launches compute with `USE_STAGED=1` `0x05`)
  - `tb/integration/tb_riscv_cnn_soc.sv` (fixed broken `../INT8/vectors/smoke/...` default paths, added `cnn_pkg` parameterization for `N=4`/`N=8`, zeros `feature_c`, unpacks 64-bit `N=8` input images to DMEM, prints live `PERF_*` counters)
  - `run_all.py` (auto-rebuilds stale `.vvp` binaries, removes hardcoded summary strings, integrates `tb_directed_arith`, `tb_repeated_inference`, `tb_accel_perf_mon`, `tb_scalable_array N=4/N=8`, `tb_scalable_cnn N=4/N=8`, `tb_dma_overlap N=4/N=8`, and upgraded SoC `N=4`/`N=8` -> **91 tests**)
  - `scripts/run_all_regressions.py` (fixed broken `ROOT_DIR`; now thin wrapper calling `run_all.py`)
  - `scripts/run_mnist_benchmark.py` (removed hardcoded `"100.0%"`, added `--model {baseline,upgraded}` and `--array-n {4,8}`, passes explicit hex paths)
  - `regression_results.json` (updated from actual 91/91 run)
- **Measured End-to-End Verification Results:**
  - Master regression (`python run_all.py`): **91 / 91 PASS (0 FAIL)** in **157.58 s** (CPU 67/67, CNN 15/15, SoC 9/9).
  - Baseline `N=4` 10-sample SoC benchmark (`vectors/mnist_rtl_subset/`): **10/10 (100.0%) bit-exact logits (100/100)**, 10/10 labels, **55,034 avg cycles** (**785 DMA cycles**, down from 80,874 baseline = **1.47× faster** / -31.95%).
  - Upgraded `N=4` 10-sample SoC benchmark (`vectors/upgraded/n4/`): **10/10 (100.0%) bit-exact logits (100/100)**, 9/10 subset labels (sample #18: 3→2; full 10k test = **98.67%**), **55,034 avg cycles** (**1,817.1 inf/s @ 100 MHz**).
  - Upgraded `N=8` 10-sample SoC benchmark (`vectors/upgraded/n8/`): **10/10 (100.0%) bit-exact logits (100/100)**, 9/10 subset labels, **30,458 avg cycles** (**1,569 DMA cycles**, **28,479 accel cycles**, **3,283.2 inf/s @ 100 MHz** = **2.66× faster** than 80,874 baseline / **-62.34%** latency).
  - Note: Upgraded `N=4` and `N=8` produced identical integer logits on all 100/100 class scores (`max diff = 0`).
- **Local Commit Hash:** `0d2f4a7`

### GS-06 — Vivado 2026.1 FPGA Synthesis & Full Place-and-Route Completed (`N=4` & `N=8`)
- **Date:** 2026-12-21 / 2026-12-22
- **Tool / Device:** AMD Vivado `v2026.1 (64-bit, SW Build 6511674)` targeting Artix-7 `xc7a100tcsg324-1` (Digilent Nexys A7-100T), non-project OOC flow @ 100.00 MHz (`10.000 ns` period), `maxThreads=4`.
- **Files Created / Modified:**
  - `fpga/scripts/run_soc_impl.tcl` (reproducible parameterized batch Vivado script supporting `array_n` `4|8` and `mode` `ooc|board`)
  - `fpga/reports/soc_n4_ooc/*` and `fpga/reports/soc_n8_ooc/*` (full synth + post-route utilization, timing summary, max paths, route status, power estimate, DRC, latch count, `summary.txt`)
- **Measured Post-Route Results (`riscv_cnn_soc_top`, Out-of-Context):**
  - **`soc_n4_ooc` (`4×4`, 16 PEs, 3-bank ring + PerfMon):** `15,093` Slice LUTs (23.81%; `6,144` LUTRAM = 32.34%), `12,891` FFs (10.17%), `0` latches, `80/135` BRAM tiles (59.26%: `16 RAMB36E1 + 128 RAMB18E1`), `32/240` DSP48E1 (13.33%), `21,809/21,809` nets routed (0 errors), `WNS=-0.470 ns` (`TNS=-37.276 ns`, 257/50,572 failing), `WHS=+0.046 ns` (0 failing), `WPWS=+3.750 ns`, **$F_{\max} = 95.51\text{ MHz}$**, est. vectorless power **0.307 W** (0.217 W dyn + 0.090 W stat). Critical path: `u_accel/memory/stride_val_reg[3]` → `DSP48E1` → `cur_row_base_reg[9]` (`10.495 ns`, 12 levels).
  - **`soc_n8_ooc` (`8×8`, 64 PEs, 3-bank ring + PerfMon):** `18,510` Slice LUTs (29.20%; `7,168` LUTRAM = 37.73%), `16,925` FFs (13.35%), `0` latches, **`16/135` BRAM tiles (11.85%: `16 RAMB36E1`, optimal 64b×2048 packing)**, `88/240` DSP48E1 (36.67%), `29,602/29,602` nets routed (0 errors), `WNS=-0.976 ns` (`TNS=-226.660 ns`, 604/69,495 failing), `WHS=+0.097 ns` (0 failing), `WPWS=+3.750 ns`, **$F_{\max} = 91.11\text{ MHz}$**, est. vectorless power **0.340 W** (0.254 W dyn + 0.085 W stat). Critical path: `u_core/u_pipe_id_ex/ex_rs2_reg[1]` → forwarding → branch → `ex_pc_plus4_reg[28]/CE` (`10.687 ns`, 13 levels, 75.7% routing).
- **Honest Blockers / Pending Items:**
  - Neither `soc_n4_ooc` nor `soc_n8_ooc` closed strict 100.00 MHz timing in this pass (`-0.470 ns` / `-0.976 ns` WNS; both close cleanly with margin at **90 MHz** or with 1-stage pipelining on `mem_ctrl` `PLAN` / RV32I branch-forwarding path).
  - Power numbers are **vectorless Vivado post-route estimates** (Medium confidence), NOT measured board power.
  - No physical Digilent Nexys A7-100T FPGA board is connected, so board-wrapper (`riscv_cnn_soc_fpga_top`) bitstream programming and physical hardware inference remain pending.
- **Local Commit Hash:** `9b6243c`

### GS-07 — Final Benchmarking, Documentation Synchronization & Full Audit Completed
- **Date:** 2026-12-22
- **Files Updated:**
  - `README.md` (complete rewrite reflecting upgraded `N=4`/`N=8` architecture, Mermaid diagram, exact GS-01 accuracy/robustness table, GS-02..GS-05 simulation & DMA-overlap table, GS-06 Vivado 2026.1 post-route table, reproduction commands, honest board-pending disclaimer)
  - `docs/REGISTER_MAP.md` (authoritative MMIO map incl. `soc_dma` `s_addr[3:2]`/`STAGE_EN`/`ERR`/`STAGE_RDY`, `ACCEL_CTRL[2]` `USE_STAGED`, `ACCEL_STATUS[3]` `STAGE_READY`, dynamic `CAP_ID`, `ADAPTER_STATUS[1]` `busy`, and `PERF_CTRL..PERF_DMA_ACTIVE` `0x40..0x64` with invariants)
  - `docs/MEMORY_MAP.md` (replaced stale/fictitious register table with accurate map & `N=4`/`N=8` accelerator buffer sizing)
  - `docs/VERIFICATION.md` (replaced stale 79-test table and incorrect logits with exact 91/91 regression, verified logits, 30-sample SoC benchmarks, and DMA overlap metrics)
  - `docs/FPGA_RESULTS.md` (promoted reproduced Vivado 2026.1 post-route `soc_n4_ooc` & `soc_n8_ooc` results; noted historical baseline lacked committed `.tcl`/`.rpt` scripts)
  - `docs/CHANGELOG.md` (this GS-07 record)
- **Final Cross-Check & Repository Audit:**
  - Re-ran full 91-test master regression (`python run_all.py`) and verified `0` failures, `0` stale binaries, clean diff vs `main` (`e7041b2`).
  - Confirmed zero temporary build artifacts (`.vvp`, `.vcd`, `.dcp`, `.jou`, `.log`, `ml/data/`) tracked by Git.
  - Confirmed zero credentials, tokens, or pushes performed; remote untouched; `main` untouched at `e7041b2`.
- **Remaining Pending Items (Honestly Documented):**
  - Physical Digilent Nexys A7-100T board validation & board power measurement (no hardware board connected).
  - Optional 1-stage pipelining of `mem_ctrl` `PLAN` (`-0.470 ns` @ 100 MHz for `N=4`) and RV32I branch-forwarding path (`-0.976 ns` @ 100 MHz for `N=8`) if strict 100 MHz closure is desired (both close cleanly at 90 MHz today).
- **Local Commit Hash:** `b85d413`

### GS-08 — Final Independent Engineering Sign-Off, 90.001 MHz Timing Closure & Repo Cleanup
- **Date:** 2026-12-22
- **Timing Closure Optimization & Signoff (Vivado v2026.1, `xc7a100tcsg324-1`, OOC):**
  - Applied three zero-cycle-penalty RTL optimizations:
    - `rtl/accelerator/mem_ctrl.sv`: pipelined `plan_in_y_q`, `plan_in_x_q`, `plan_row_start_in_x_q` in `PLAN` → moved `DSP48E1` multiply into `LOAD_W` cycle 0 (`+1` DSP slice, `0` extra cycles).
    - `rtl/core/pipe_reg_id_ex.sv`: split 7 flushable control bits (gated by `id_valid`) from stall-only datapath FFs (`flush_id_ex` fanout **192 → 7**).
    - `rtl/core/pipe_reg_if_id.sv`: split `id_valid` (1 flushable FF) from stall-only `id_pc`/`id_pc_plus4`/`id_inst`.
  - **100.00 MHz Trial Result (not closed):** Completely eliminated both `mem_ctrl` `plan_in_y * row_pitch` DSP path and `pipe_reg_id_ex/CE` (`fo=192`); TNS dropped **2.4×** on `N=4` (`-37.276 → -15.781 ns`, `117/50,643` fail, `WNS=-0.577 ns`, `WHS=+0.104 ns`, `THS=0.000 ns`) and **5.1×** on `N=8` (`-226.660 → -44.379 ns`, `192/69,461` fail, `WNS=-0.674 ns`, `WHS=+0.097 ns`, `THS=0.000 ns`). Remaining paths sit in `rv32i_core` forwarding/ALU/branch and combinational `dmem -> soc_dma` (left untouched to avoid core redesign).
  - **Verified Closed 90.001 MHz (`11.111 ns`) Post-Route Signoff:**
    - `soc_n4_ooc`: **MET** — `WNS=+0.227 ns`, `TNS=0.000 ns` (`0/50,643`), `WHS=+0.135 ns`, `THS=0.000 ns` (`0/50,643`), `WPWS=+4.305 ns`, `TPWS=0.000 ns`, `14,974` LUTs (23.62%), `12,908` FFs, `80` BRAM (59.26%), `33` DSP48E1, `0` latches, `21,831/21,831` nets routed (`0` errors), vectorless est. power `0.304 W` (**NOT measured**).
    - `soc_n8_ooc`: **MET** — `WNS=+0.172 ns`, `TNS=0.000 ns` (`0/69,461`), `WHS=+0.097 ns`, `THS=0.000 ns` (`0/69,461`), `WPWS=+4.305 ns`, `TPWS=0.000 ns`, `18,342` LUTs (28.93%), `16,890` FFs, **`16` BRAM (11.85%)**, `89` DSP48E1, `0` latches, `29,592/29,592` nets routed (`0` errors), vectorless est. power `0.301 W` (**NOT measured**).
- **Repository Cleanliness:**
  - Verified byte-for-byte SHA-256 identity and removed **100 redundant duplicate files (340.0 KB)** under `vectors/upgraded/n{4,8}/samples/*/` (`weights.hex`, `biases.hex`, `instructions.hex`, `layer_configs.json`, `quantization.json`); updated `ml/quantize_export.py`, `ml/golden_model.py` (parent fallback), and `tb/accel_unit/tb_scalable_cnn.sv` (`MODEL_DIR`). Original baseline `vectors/mnist_rtl_subset/` preserved untouched.
  - Updated `.gitignore` to also ignore `*.bit`, `*.bin`, `*.ltx`.
- **Performance, Utilization & Efficiency Audit (`1 MAC = 2 OPs`, verified `90.001 MHz`, exact `173,264` logical MACs):**
  - Peak theoretical: `N=4` `1.440 GMAC/s (2.880 GOPS)` | `N=8` `5.760 GMAC/s (11.520 GOPS)`.
  - Effective logical (Accel / E2E): `N=4` `289.7 / 283.4 MMAC/s (0.579 / 0.567 GOPS)` | `N=8` `547.6 / 512.0 MMAC/s (1.095 / 1.024 GOPS)`.
  - Wavefront active (`MAC_ACTIVE / EXEC`) vs. true logical PE util (Full CNN / unpadded `Conv2`): `N=4` `39.87%` vs `20.12% / 44.22%` | `N=8` `31.31%` vs `9.51% / 32.67%`.
  - E2E latency & throughput @ `90.001 MHz`: `N=4` `55,034 cyc = 611.48 µs` (`1,635.4 inf/s`, `1.47×` vs baseline `80,874 cyc`) | `N=8` `30,458 cyc = 338.42 µs` (`2,954.9 inf/s`, `2.66×` E2E / `1.89×` accel).
  - Est. energy/inf (E2E, vectorless, **NOT measured**): `N=4` `185.9 µJ/inf` | `N=8` `101.9 µJ/inf`.
  - Resource efficiency (E2E @ `90.001 MHz`): `N=4` `109.2 inf/s/kLUT · 20.4 inf/s/BRAM · 49.6 inf/s/DSP` | `N=8` `161.1 inf/s/kLUT · 184.7 inf/s/BRAM · 33.2 inf/s/DSP`.
- **Independent Verification Results:**
  - `python -u run_all.py --rebuild`: **91 / 91 PASS (0 FAIL)** in **173.81 s** (identical cycle counts; hardened `run_all.py` to reject `"FAIL"` alongside `"PASS"`).
  - `scripts/run_mnist_benchmark.py --samples 10` (all 3 configs): **300 / 300 bit-exact output logits** (`baseline N=4`: 10/10 exact, 10/10 labels, 55,034 cyc; `upgraded N=4`: 10/10 exact, 9/10 labels, 55,034 cyc; `upgraded N=8`: 10/10 exact, 9/10 labels, 30,458 cyc).
  - `ml/golden_model.py`: **11/11** baseline + **20/20** deduplicated upgraded sample dirs bit-exact across 5 layers; verified `include_usps_train=false`, `seed=42`, checkpoint SHA-256 match (`7e5610b24c8aaef7...`), and zero `N=4`/`N=8` accuracy drift across all 14 evaluation sets.
- **Files Modified / Removed (GS-08):** `.gitignore`, `README.md`, `regression_results.json`, `rtl/accelerator/mem_ctrl.sv`, `rtl/accelerator/accel_perf_mon.sv` (comment `[16:8]`), `rtl/core/pipe_reg_id_ex.sv`, `rtl/core/pipe_reg_if_id.sv`, `ml/quantize_export.py`, `ml/golden_model.py`, `tb/accel_unit/tb_scalable_cnn.sv`, `tb/integration/tb_dma_overlap.sv` (label `wavefront_active=`), `run_all.py`, `fpga/reports/soc_n4_ooc/*`, `fpga/reports/soc_n8_ooc/*`, `docs/ARCHITECTURE.md`, `docs/KNOWN_LIMITATIONS.md`, `docs/FPGA_RESULTS.md`, `docs/VERIFICATION.md`, `docs/CHANGELOG.md`, and 100 duplicate files removed under `vectors/upgraded/n{4,8}/samples/*/`.
- **Remaining Limitations:** Physical Nexys A7-100T board validation & board power measurement pending; vectorless power/energy estimates only; strict 100.00 MHz not closed without core/`dmem` redesign (`90.001 MHz` verified closed); legacy 10-sample subset sample `#18` (`3→2`); EMNIST Digits not downloaded; `tb_riscv_cnn_soc.sv` backdoor-loads weights/biases/instructions.
- **Local Commit Hash:** Recorded as the final GS-08 commit on `feature/scalable-int8-soc` (`git log -1`).

---

## [Release 4.0.0] - Integrated SoC Full Audit, Watchdog Observability, 10-Class Golden Verification & Multi-Tier Signoff

### Summary
- **Accelerator Adapter Watchdog Observability & Status Register (`accel_adapter.sv`)**:
  - Parameterized `WATCHDOG_LIMIT` with default 65,535 clock cycles (~655.35 µs @ 100 MHz).
  - Implemented `ADAPTER_STATUS` register at MMIO offset `0x0C`:
    - Bit `[0]`: `timeout_err` (Sticky bus transaction timeout flag; write 1 to clear).
    - Bit `[1]`: `busy` (Active AXI4-Lite transaction indicator).
    - Bit `[2]`: `irq_status` (Latched accelerator interrupt line).
    - Bits `[31:16]`: `watchdog_cnt` (Live 16-bit transaction cycle counter).
  - Clarified architectural distinction: watchdog timer monitors **individual AXI4-Lite bus transactions** (2–4 cycles), not the full 53,836-cycle CNN inference.
- **Accelerator Adapter Unit Testbench (`tb_accel_adapter.sv`)**:
  - Added comprehensive verification of slave muting on read: confirms transaction abort, returns `32'hDEAD_DEAD`, releases `dmem_stall`, and sets `timeout_err`.
  - Added slave muting on write: confirms bus recovery without pipeline freeze.
  - Added write-1-to-clear verification: confirms writing `1` to `0x0C` resets `timeout_err` back to `0`.
  - Added back-to-back bus write verification.
- **Full 10-Class Golden Model Verification (`run_all.py`, `run_all_regressions.py`)**:
  - Upgraded regression runners to capture all 10 hardware output logits from `tb_soc_top.sv`.
  - Verified every single class logit against `INT8/golden_layer4.hex` (100% bit-exact across test samples #0 and #1, 20/20 logits matched).
- **Consolidated Hardware Parameter Audit (`docs/PARAMETER_AUDIT.md`)**:
  - Established authoritative Single Source of Truth (SSoT) for all parameters, register maps, and metrics.
  - Disproved conceptual registers (`ACCEL_CFG_LAYER`, etc.); documented true microcode registers (`INSTR_W0..W3`, `DMA_ADDR`, etc.).
  - Resolved historical documentation discrepancies: corrected integrated SoC BRAM utilization (80 BRAM tiles / 160 RAMB18E1 blocks vs. previously claimed 0 BRAM), DSP utilization (19 DSP48E1 slices vs. previously claimed 0 DSP), and TNS (-85,002.680 ns vs. -1,428 ns).
- **Comprehensive Reproducibility & Fresh Checkout Guide (`docs/REPRODUCIBILITY.md`)**:
  - Documented machine-independent relative-path workflows for master regression (79 tests), CPU tests, multi-sample MNIST benchmark (10 samples), adapter testbench, and Vivado synthesis.
- **Comparative Reference Study Update (`docs/REFERENCE_DESIGN_STUDY.md`)**:
  - Expanded 14-dimension comparative matrix to include five reference projects (`arxnav18`, `KakeruVon`, `Kunaalr11`, `Rishi192004`, and `rahulbalakumar`).

---

## [Release 3.0.0] - Standalone FPGA Implementation & Physical Timing Signoff

### Summary
- **Physical FPGA Wrapper (`cpu_fpga_top.sv`)**:
  - Implemented top-level wrapper reducing external physical ports from 291 simulation signals to **17 physical pins**, resolving Vivado DRC `IOCNT-1`.
  - Added 2-stage D flip-flop asynchronous reset synchronizer (`sync_rst_n`) to eliminate push-button metastability.
  - Implemented 26-bit clock divider driving `led_heartbeat` (~1.5 Hz toggle) for visual clock verification.
  - Built autonomous power-on self-test (POST) controller executing the full 37-instruction ISA suite upon reset release.
  - Added push-button trigger debounce and 4-way mode select switches (`sw_mode[1:0]`).
- **Autonomous Boot Firmware (`software/asm/standalone_boot.s`)**:
  - Developed self-contained 62-instruction assembly boot program exercising arithmetic, branches, loops, and memory accesses.
  - Verified in simulation: executes in 88 cycles, computing triangle number $\sum_{i=1}^{10} i = 55$ and writing `0x50415353` ("PASS") to status.
- **Physical Synthesis & Implementation (AMD Vivado 2026.1)**:
  - Fixed relative path handling in `fpga/scripts/run_synthesis.tcl` via `-generic IMEM_INIT_FILE=$HEX_PATH`.
  - Updated `fpga/constraints/clock.xdc` with `CFGBVS VCCO` and `CONFIG_VOLTAGE 3.3` to resolve DRC `CFGBVS-1`.
  - Created automated implementation script `fpga/scripts/run_implementation.tcl` (`opt_design`, `place_design`, `phys_opt_design`, `route_design`).
  - Achieved full timing signoff on Artix-7 `xc7a100tcsg324-1` at 100.00 MHz:
    - Post-Route WNS: **+0.178 ns**, TNS: **0.000 ns** ($F_{max} = 101.81$ MHz).
    - Post-Route WHS: **+0.159 ns**, THS: **0.000 ns**.
    - Routing: 100% completed (4,956 / 4,956 nets, 0 errors).
    - Resource Utilization: 4,834 Slice LUTs (7.62%), 2,051 Slice Registers (1.62%), 0 BRAMs, 0 DSPs.
- **Bitstream Generation Evaluation**:
  - Created `fpga/scripts/run_bitstream.tcl` and `fpga/run_bitstream.ps1`.
  - Evaluated bitstream generation on `post_route.dcp` with documented board-agnostic DRC overrides.
  - Successfully generated `fpga/checkpoints/cpu_fpga_top.bit` (3,825,992 bytes).
- **Verification & Automation Tooling**:
  - Created `scripts/run_cpu_regression.ps1` (66 standalone CPU tests).
  - Created `scripts/run_fpga_smoke_test.ps1` (`tb/cpu/tb_cpu_fpga_top.sv` smoke test).
  - Patched `scripts/run_all_regressions.py` with automatic recompilation via `ensure_compiled()`, preventing stale binary execution.
  - Created `.gitignore` ignoring temporary compilation, telemetry, and waveform artifacts.

---

## [Release 2.0.0] - Comprehensive Core Audit & Microarchitecture Upgrades

### Summary
- Multi-cycle bus stall hazard bug resolved in `hazard_unit.sv` and `pipe_reg_mem_wb.sv`.
- Added 64-bit cycle counter and microarchitectural hardware performance monitoring unit (HPMU) in `timer.sv`.
- Added Capability register (`0x01040408`) and 16-bit transaction watchdog timer in `accel_adapter.sv`.
- Full RV32I base integer 37-instruction hardware verification suite implemented in CPU firmware datapath (`interactive_cpu.s`).
- Unified timescales to `` `timescale 1ns/1ps `` across all RTL source files.
- Wrapped non-synthesizable simulation tasks in `uart_lite.sv` with `` `ifndef SYNTHESIS ``.
- Verified generic synthesis: 0 latches, 0 DRC violations.
