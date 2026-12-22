# RISC-V + Scalable INT8 CNN SoC

A System-on-Chip pairing a 5-stage RV32I core with a configurable `4x4` or `8x8` INT8 systolic CNN accelerator, an autonomous DMA engine, and hardware performance counters. It runs a quantized MNIST classifier bit-exact against Python and closes timing at 90 MHz out-of-context on an Artix-7 `xc7a100tcsg324-1` FPGA.

## Features

- 5-stage in-order RV32I CPU with forwarding, hazard stalling, branch flushing, and 37 base instructions
- Parameterized `4x4` (16 PEs) and `8x8` (64 PEs) systolic array selected with `-DCNN_ARRAY_N`
- INT8 multiply, INT32 accumulate, bias, requantization, ReLU, and `2x2` max pooling
- Autonomous DMA streaming images at 1 word/cycle instead of a CPU byte loop
- Triple-bank buffering so DMA loads the next image while compute runs
- Memory-mapped performance counters for execution, stalls, DMA, and overlap
- Reproducible PyTorch QAT pipeline with augmentation, corruption testing, and `N=4`/`N=8` export
- Python golden model, 91-test Icarus Verilog suite, and Vivado 2026.1 post-route reports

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

The CPU runs firmware from `imem` and accesses `dmem`, peripherals, `soc_dma`, and `accel_adapter` over `bus_interconnect`. `accel_adapter` bridges register accesses to `accel_top` over AXI4-Lite with a bus watchdog. During inference, firmware detects the array size, starts DMA into the spare staging bank, and launches compute with an atomic bank swap so the next image loads concurrently. It then reads the 10 INT8 logits, finds the argmax class, and reports the result via `host_interface`.

## Model and Quantization

`Conv(1->8, 3x3, pad=1) + ReLU -> MaxPool(2x2) -> Conv(8->8, 3x3, pad=1) + ReLU -> MaxPool(2x2) -> FC(392->10)`

Training uses PyTorch with a fixed seed, batch-norm folding, affine/noise/occlusion augmentations, post-training calibration, and 6 epochs of QAT, keeping the MNIST test set untouched. Versus the original INT8 model, clean MNIST accuracy rose from 96.44% to 98.67% (matching FP32), 11-corruption mean rose from 89.60% to 97.51%, and unseen USPS test accuracy rose from 80.72% to 95.37%. `N=4` and `N=8` produce identical logits.

## Results

### SoC Performance Comparison

Cycle counts come from Icarus Verilog simulation. Original baseline timing and GOPS are normalized to the same verified **90.001 MHz** clock (`1 MAC = 2 ops`, 173,264 unpadded MACs). See [docs/VERIFICATION.md](docs/VERIFICATION.md) for the four-configuration table.

| Metric | Type | Original `4x4` (CPU loop) | Upgraded `4x4` (DMA) | Upgraded `8x8` (DMA) |
| :--- | :--- | :---: | :---: | :---: |
| MNIST INT8 accuracy | Golden model | 96.44% | 98.67% | 98.67% |
| End-to-end / accel cycles | Simulation | 80,874 / 53,836 | 55,034 / 53,834 | 30,458 / 28,479 |
| Latency / speedup @ 90 MHz | Normalized sim | 898.6 µs / 1.00x | 611.5 µs / 1.47x | 338.4 µs / 2.66x |
| Throughput @ 90.001 MHz | Normalized sim | 1,112.9 inf/s | 1,635.4 inf/s | 2,954.9 inf/s |
| Peak / eff. accel / eff. e2e | Theo. / sim | 2.88 / 0.579 / 0.386 GOPS | 2.88 / 0.579 / 0.567 GOPS | 11.52 / 1.095 / 1.024 GOPS |
| Wavefront / logical PE util | Simulation | — / 20.1% | 39.9% / 20.1% | 31.3% / 9.5% |

Three-image runs hide steady-state DMA inside compute (`1,570` / `3,138` overlap cycles). Unpadded Conv2 reaches 44.2% (`4x4`) and 32.7% (`8x8`) PE utilization.

### FPGA Post-Route Results (Vivado 2026.1, `xc7a100tcsg324-1`, OOC)

Timing is post-route signoff; power and energy are vectorless Vivado estimates (not measured on a board).

| Metric | `4x4` (`soc_n4_ooc`) | `8x8` (`soc_n8_ooc`) | Available |
| :--- | :---: | :---: | :---: |
| Timing @ 90.001 MHz | Met (WNS +0.227 ns, WHS +0.135 ns) | Met (WNS +0.172 ns, WHS +0.097 ns) | 0 failing |
| LUTs / Flip-Flops | 14,974 / 12,908 | 18,342 / 16,890 | 63,400 / 126,800 |
| BRAM tiles / DSP48E1 | 80 / 33 | 16 / 89 | 135 / 240 |
| Est. power / energy (e2e) | 0.304 W / 185.9 µJ | 0.301 W / 101.9 µJ | Vectorless est. |

All four 16 KB accelerator memories infer as BRAM; `8x8` uses 5x fewer tiles via `RAMB36E1` packing.

## Repository Structure

```text
rtl/       RV32I core, memories, bus, DMA, accelerator, and FPGA wrapper
tb/        CPU, accelerator, DMA overlap, perf-monitor, and SoC testbenches
software/  RV32I assembler and inference firmware
ml/        Model, dataset/augmentation code, QAT training, golden model, checkpoint
vectors/   Baseline and upgraded N=4/N=8 test vectors
scripts/   Multi-sample SoC benchmark and regression wrapper
fpga/      Vivado TCL script, constraints, and post-route reports
docs/      Register/memory maps, architecture, verification, FPGA, and limitation docs
```

## Getting Started

Requires Icarus Verilog 12+ and Python 3.10+ (`torch`, `torchvision`, `numpy`, `scipy`, `scikit-learn` for ML). Vivado 2026.1 is optional.

```powershell
python -u run_all.py --rebuild
python ml/golden_model.py
python scripts/run_mnist_benchmark.py --model baseline --array-n 4 --samples 10
python scripts/run_mnist_benchmark.py --model upgraded --array-n 4 --samples 10
python scripts/run_mnist_benchmark.py --model upgraded --array-n 8 --samples 10
python software/assembler/riscv_assembler.py software/asm/soc_cnn_inference.s software/asm/soc_cnn_inference.hex
python -u ml/train.py --seed 42 --epochs 20 --qat-epochs 6
vivado -mode batch -nojournal -nolog -source fpga/scripts/run_soc_impl.tcl -tclargs 4 ooc 11.111
vivado -mode batch -nojournal -nolog -source fpga/scripts/run_soc_impl.tcl -tclargs 8 ooc 11.111
```

## Limitations

- Physical FPGA testing is pending (no Nexys A7-100T board attached for bitstream testing or measured power).
- Deployment initialization is pending: simulation backdoor-loads weights, biases, and instructions; hardware needs a firmware bootloader.
- Timing is closed at 90.001 MHz OOC; 100 MHz closure (and updating the board wrapper clock/UART divider) remains open.
- Fixed tile size and Conv1/FC zero-padding limit PE utilization, especially on `8x8`.

Docs: [Register Map](docs/REGISTER_MAP.md) | [Memory Map](docs/MEMORY_MAP.md) | [Architecture](docs/ARCHITECTURE.md) | [Verification](docs/VERIFICATION.md) | [FPGA Results](docs/FPGA_RESULTS.md) | [Limitations](docs/KNOWN_LIMITATIONS.md) | [Changelog](docs/CHANGELOG.md)

## References and License

References: [arxnav18/RISCV-EDGE-AI-CNN](https://github.com/arxnav18/RISCV-EDGE-AI-CNN), [KakeruVon/RVCCC](https://github.com/KakeruVon/RVCCC), [Kunaalr11/RISC-V-based-Accelerated-CNN-inference](https://github.com/Kunaalr11/RISC-V-based-Accelerated-Coprocesser-for-CNN-inference), and [Rishi192004/TPU-Lite-Systolic-Array-ML-Inference-Accelerator-SoC](https://github.com/Rishi192004/TPU-Lite-Systolic-Array-ML-Inference-Accelerator-SoC).

MIT License — see [LICENSE](LICENSE).
