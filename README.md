# RISC-V + Scalable INT8 CNN SoC

A System-on-Chip that pairs a 5-stage RV32I processor with a configurable `4x4` or `8x8` INT8 systolic CNN accelerator, an autonomous DMA engine, and hardware performance counters. It runs a quantized MNIST digit classifier with bit-exact agreement between the Python reference model and RTL simulation, and closes post-route timing at 90 MHz on an Artix-7 `xc7a100tcsg324-1` FPGA (out-of-context).

## Key Features

- **RV32I processor:** 5-stage in-order pipeline with forwarding, load-use stalling, branch flushing, and 37 RV32I instructions.
- **Configurable systolic array:** Single parameterized SystemVerilog design selected at build time with `-DCNN_ARRAY_N=4` (16 PEs) or `-DCNN_ARRAY_N=8` (64 PEs).
- **INT8 inference datapath:** Signed INT8 multiplication, INT32 accumulation, bias addition, fixed-point requantization, rounding, saturation, ReLU, and `2x2` max pooling.
- **Autonomous DMA:** Transfers input tensors directly from data memory into the accelerator at 1 word/cycle, replacing the original byte-by-byte CPU loop.
- **Triple-bank buffering:** A 3-bank ring (`feature_a`, `feature_b`, `feature_c`) lets DMA load the next image while the accelerator computes the current one without overwriting active data.
- **Performance counters:** Memory-mapped 32-bit saturating counters at `0x8000_1040..0x8000_1064` track execution, wavefront activity, stalls, pooling, DMA cycles, and overlap.
- **Quantization-aware training:** Reproducible PyTorch pipeline with batch-norm folding, data augmentation, corruption testing, and dual `N=4`/`N=8` vector export.
- **Bit-accurate verification:** Python golden model matches RTL across all layers, plus a 91-test Icarus Verilog regression suite and Vivado 2026.1 post-route reports.

## Architecture

```mermaid
flowchart LR
    CPU["rv32i_core (5-Stage RV32I)"] --> IMEM["imem (16 KB)"]
    CPU --> BUS["bus_interconnect"]
    BUS --> DMEM["dmem (16 KB)"]
    BUS --> PERIPH["host / timer / uart_lite"]
    BUS --> DMA["soc_dma (0x8000_0060)"]
    BUS --> AD["accel_adapter (0x8000_1000)"]
    DMEM --> DMA
    DMA -- "Legacy byte mode" --> AD
    DMA -- "32-bit staging stream" --> ACC["accel_top (4x4 or 8x8)"]
    AD -- "AXI4-Lite" --> ACC
    ACC --- PM["accel_perf_mon (0x40..0x64)"]
    ACC --- RING["3-Bank Ring: feature_a / b / c"]
```

The RV32I core executes firmware from `imem` and talks to `dmem`, basic peripherals, the DMA controller, and the accelerator through `bus_interconnect`. An AXI4-Lite adapter (`accel_adapter`) bridges CPU register accesses to `accel_top` and includes a 65,535-cycle transaction watchdog.

During inference, firmware reads the array dimension from `ACCEL_VERSION` (`0x0104_0408` for `4x4`, `0x0108_0808` for `8x8`), triggers `soc_dma` to stream the input image from `dmem` into the spare staging bank, and starts the accelerator with `USE_STAGED=1`. That atomically swaps the staged image into the read bank so the next image can stream in while compute runs. When the accelerator finishes, firmware reads the 10 INT8 logits, finds the argmax class, and reports the result and cycle count through `host_interface`.

All four 16 KB accelerator memories (`weights`, `feature_a`, `feature_b`, `feature_c`) infer as Block RAM in Vivado. Note that the SoC testbench backdoor-loads weights, biases, and layer microcode into accelerator SRAM for fast simulation; the real hardware interfaces (`soc_dma` `WR_SEL=00/10` and `ACCEL_INSTR_*`) exist and are tested, though board firmware would need a bootloader to populate them on real silicon.

## Model and Quantization

The network keeps the original accelerator-compatible topology with no extra operators:

`Conv(1->8, 3x3, pad=1) + ReLU -> MaxPool(2x2) -> Conv(8->8, 3x3, pad=1) + ReLU -> MaxPool(2x2) -> FC(392->10)`

Batch normalization is used only during training and folded into the convolution weights and biases before export. Training uses a fixed seed (`42`), a 54,000 / 6,000 train/validation split of MNIST train, and leaves the 10,000-image MNIST test set untouched. Augmentation covers affine shifts, rotation, scaling, blur, Gaussian noise, salt-and-pepper noise, contrast/brightness jitter, and small occlusions. After post-training calibration, 6 epochs of QAT (`QAT_6ep_pct_99.9`) exported symmetric INT8 parameters with `quant_mults = [63918, 44320, 41710]` and `quant_shifts = [24, 23, 24]`.

Compared with the original exported INT8 model (`vectors/smoke/`), clean MNIST test accuracy increased from **96.44%** to **98.67%** (0.00 pp drop from FP32 **98.67%**). Mean accuracy across 11 deterministic corruptions rose from **89.60%** to **97.51%** (including translation `±3 px` from **65.16%** to **96.79%**), and accuracy on the unseen USPS test set (2,007 images, not used in training) rose from **80.72%** to **95.37%**. The `N=4` and `N=8` exports produce identical integer logits across all tested samples.

## Results

### SoC and Model Comparison

Cycle counts come from Icarus Verilog v12.0 RTL simulation. Latency, throughput, and effective GOPS use the verified post-route clock of **90.001 MHz** (`11.111 ns` period). Operation counts use **`1 MAC = 2 ops`** (one multiply and one accumulate); the unpadded network has `173,264` MACs (`346,528` ops).

| Metric | Original `4x4` (`main`, CPU loop) | Upgraded `4x4` (DMA, orig. model) | Upgraded `4x4` (DMA, new model) | Upgraded `8x8` (DMA, new model) |
| :--- | :---: | :---: | :---: | :---: |
| MNIST INT8 accuracy (10k test) | 96.44% | 96.44% | **98.67%** | **98.67%** |
| End-to-end cycles (sim) | 80,874 | 55,034 | 55,034 | **30,458** |
| Accelerator cycles (sim) | 53,836 | 53,834 | 53,834 | **28,479** |
| DMA active cycles (1 image) | N/A (27,038 CPU loop) | 785 | 785 | 1,569 |
| Latency @ 90.001 MHz | 898.6 µs | 611.5 µs | 611.5 µs | **338.4 µs** |
| Speedup vs. original SoC | 1.00× | 1.47× | 1.47× | **2.66×** (1.81× vs. upgr. `4x4`) |
| Throughput @ 90.001 MHz | 1,112.9 inf/s | 1,635.4 inf/s | 1,635.4 inf/s | **2,954.9 inf/s** |
| Theoretical peak (2 ops/MAC) | 2.880 GOPS | 2.880 GOPS | 2.880 GOPS | **11.520 GOPS** |
| Effective logical (accel / e2e) | 0.579 / 0.386 GOPS | 0.579 / 0.567 GOPS | 0.579 / 0.567 GOPS | **1.095 / 1.024 GOPS** |
| Wavefront active / logical PE util | — / 20.1% | 39.9% / 20.1% | 39.9% / 20.1% | 31.3% / 9.5% |

- The **80,874 → 55,034** drop comes from replacing the original byte-by-byte CPU store loop (`e7041b2` firmware) with direct 32-bit DMA (`STAGE_EN=1`). The **55,034 → 30,458** drop (**1.81×**) comes from scaling the systolic array from `4x4` to `8x8`. Combined, the upgraded `8x8` SoC is **2.66×** faster end-to-end than the original `main` SoC.
- With the 3-bank ring running 3 images back-to-back, `N=4` drops from `164,294` to `162,694` cycles (`1,570` overlap cycles) and `N=8` drops from `90,581` to `87,413` cycles (`3,138` overlap cycles). That hides the steady-state staging DMA transfer completely inside compute time, though overall accelerator efficiency is still limited by tiling and padding.
- `PERF_MAC_ACTIVE / PERF_EXEC_CYCLES` (`39.9%` / `31.3%`) measures **wavefront issue cycles**, not true PE utilization. Because Conv1 zero-pads 1 input channel to `N` and FC pads 10 outputs to `12`/`16`, true logical PE utilization is **20.1%** (`N=4`) and **9.5%** (`N=8`). On unpadded Conv2 (`8→8`), PE utilization is **44.2%** (`N=4`) and **32.7%** (`N=8`).

### FPGA Post-Route Results (Vivado v2026.1, `xc7a100tcsg324-1`, OOC)

All timing constraints are met at **90.001 MHz** (`11.111 ns`). Power and energy values are **vectorless Vivado estimates (Medium confidence)**, not physical board measurements.

| Metric | `4x4` (`soc_n4_ooc`) | `8x8` (`soc_n8_ooc`) | Device Total |
| :--- | :---: | :---: | :---: |
| Verified clock / timing | 90.001 MHz (**MET**) | 90.001 MHz (**MET**) | — |
| Setup WNS / TNS | +0.227 ns / 0.000 ns | +0.172 ns / 0.000 ns | 0 failing |
| Hold WHS / THS | +0.135 ns / 0.000 ns | +0.097 ns / 0.000 ns | 0 failing |
| Slice LUTs (logic / LUTRAM) | 14,974 (23.62%) | 18,342 (28.93%) | 63,400 |
| Flip-Flops / latches | 12,908 (10.18%) / 0 | 16,890 (13.32%) / 0 | 126,800 |
| Block RAM tiles | 80 (59.26%) | **16 (11.85%)** | 135 |
| DSP48E1 slices | 33 (13.75%) | 89 (37.08%) | 240 |
| Routed nets / DRC errors | 21,831 / 0 errors | 29,592 / 0 errors | 100% |
| Est. power *(vectorless)* | 0.304 W | 0.301 W | — |
| Est. energy / inference *(e2e)* | 185.9 µJ | **101.9 µJ** | — |

The `8x8` build uses 5× fewer BRAM tiles than `4x4` because its `2048 x 64-bit` banks map directly onto `16 RAMB36E1` tiles without byte-lane splitting across `RAMB18E1`.

## Repository Structure

```text
rtl/         RV32I core, memories, bus, DMA, accelerator, and SoC/FPGA wrappers
tb/          CPU, accelerator, DMA overlap, perf-monitor, and SoC testbenches
software/    RV32I Python assembler and inference firmware (.s / .hex)
ml/          PyTorch model, dataset/corruption code, QAT training, golden model, best checkpoint
vectors/     Original baseline vectors (smoke, mnist_rtl_subset) and upgraded N=4/N=8 vectors
scripts/     Multi-sample SoC benchmark and regression wrapper
fpga/        Vivado TCL flow, clock/board XDC constraints, and archived post-route reports
docs/        Register map, memory map, architecture, verification, FPGA, and limitation references
```

## Getting Started

Prerequisites: Icarus Verilog 12+ (`iverilog` / `vvp`), Python 3.10+ (standard library for RTL regression; `torch`, `torchvision`, `numpy`, `scipy`, `scikit-learn` for ML training/eval), and Vivado 2026.1 (optional, for FPGA implementation).

```powershell
# 1. Run the full 91-test hardware regression (auto-rebuilds binaries)
python -u run_all.py --rebuild

# 2. Verify the Python golden model against exported baseline vectors
python ml/golden_model.py

# 3. Run 10-sample end-to-end SoC MNIST benchmarks (300/300 bit-exact logits)
python scripts/run_mnist_benchmark.py --model baseline --array-n 4 --samples 10
python scripts/run_mnist_benchmark.py --model upgraded --array-n 4 --samples 10
python scripts/run_mnist_benchmark.py --model upgraded --array-n 8 --samples 10

# 4. Reassemble firmware if you edit software/asm/soc_cnn_inference.s
python software/assembler/riscv_assembler.py software/asm/soc_cnn_inference.s software/asm/soc_cnn_inference.hex

# 5. Reproduce training, QAT, robustness evaluation, and dual N=4/N=8 export
python -u ml/train.py --seed 42 --epochs 20 --qat-epochs 6

# 6. Reproduce Vivado synthesis and post-route timing closure at 90.001 MHz
vivado -mode batch -nojournal -nolog -source fpga/scripts/run_soc_impl.tcl -tclargs 4 ooc 11.111
vivado -mode batch -nojournal -nolog -source fpga/scripts/run_soc_impl.tcl -tclargs 8 ooc 11.111
```

## Limitations and Future Work

- **No physical FPGA board tested:** Vivado synthesis, placement, routing, and DRC completed cleanly, but Nexys A7-100T bitstream programming, on-hardware inference, and measured board power are pending.
- **90 MHz timing closure:** Both builds close cleanly at 90.001 MHz OOC. Strict 100 MHz closure remains open (remaining paths are inside the RV32I forwarding/ALU/branch logic and combinational `dmem`). The board wrapper (`riscv_cnn_soc_fpga_top.sv`) also assumes a 100 MHz oscillator for `BAUD_DIV=868`, so a 90 MHz board build should add an MMCM and adjust `BAUD_DIV`.
- **PE utilization:** Fixed `TILE_P=16` streaming plus Conv1/FC zero-padding leave significant room to raise logical PE utilization (especially at `N=8`).
- **Deployment initialization:** The SoC testbench backdoor-loads weights, biases, and layer instructions; a small firmware bootloader is still needed to load them via `soc_dma` / `ACCEL_INSTR_*` on hardware.
- **Legacy 10-sample subset:** On the 10-image RTL subset, upgraded sample `#18` (`label=3`) predicts `2` (score `11` vs `9`, 9/10 labels) while still matching all 100/100 RTL logits bit-for-bit.

## Detailed Documentation

[Register Map](docs/REGISTER_MAP.md) | [Memory Map](docs/MEMORY_MAP.md) | [Architecture](docs/ARCHITECTURE.md) | [Verification](docs/VERIFICATION.md) | [FPGA Results](docs/FPGA_RESULTS.md) | [Known Limitations](docs/KNOWN_LIMITATIONS.md) | [Changelog](docs/CHANGELOG.md)

## License

MIT License — see [LICENSE](LICENSE).
