"""End-to-End Multi-Sample MNIST Benchmark on the Integrated RISC-V + INT8 CNN SoC.

Supports both baseline (`vectors/mnist_rtl_subset/`) and upgraded (`vectors/upgraded/n{4,8}/`)
models, both array sizes (`--array-n 4` or `8`), explicit vector paths, auto-recompilation,
and accurate reporting of classification accuracy AND bit-exact golden logit match rate.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import List, Optional

ROOT_DIR = Path(__file__).resolve().parent.parent
TEMP_DIR = ROOT_DIR / "temp_accel_test"

BASELINE_GROUND_TRUTHS = {
    "0": 7, "1": 2, "2": 1, "3": 0, "4": 4,
    "7": 9, "8": 5, "11": 6, "18": 3, "61": 8,
}

SOC_SRCS = [
    "rtl/core/riscv_pkg.sv", "rtl/core/alu.sv", "rtl/core/regfile.sv",
    "rtl/core/imm_gen.sv", "rtl/core/decoder.sv", "rtl/core/branch_unit.sv",
    "rtl/core/forwarding_unit.sv", "rtl/core/hazard_unit.sv",
    "rtl/core/pipe_reg_if_id.sv", "rtl/core/pipe_reg_id_ex.sv",
    "rtl/core/pipe_reg_ex_mem.sv", "rtl/core/pipe_reg_mem_wb.sv",
    "rtl/core/load_store_unit.sv", "rtl/core/rv32i_core.sv",
    "rtl/memory/ram_sync.sv", "rtl/memory/imem.sv", "rtl/memory/dmem.sv",
    "rtl/peripherals/host_interface.sv", "rtl/peripherals/timer.sv",
    "rtl/peripherals/uart_lite.sv", "rtl/peripherals/soc_dma.sv",
    "rtl/interconnect/bus_interconnect.sv", "rtl/accelerator/accel_adapter.sv",
    "rtl/accelerator/cnn_pkg.sv", "rtl/accelerator/pe.sv",
    "rtl/accelerator/pe_array.sv", "rtl/accelerator/post_proc.sv",
    "rtl/accelerator/mem_ctrl.sv", "rtl/accelerator/ctrl_unit.sv",
    "rtl/accelerator/accel_perf_mon.sv", "rtl/accelerator/accel_top.sv",
    "rtl/soc/riscv_cnn_soc_top.sv", "tb/integration/tb_riscv_cnn_soc.sv",
]


def load_golden_logits(gpath: Path, array_n: int) -> Optional[List[int]]:
    if not gpath.exists():
        return None
    with open(gpath, "r", encoding="ascii") as f:
        words = [line.strip() for line in f if line.strip()]
    logits: List[int] = []
    for w in words:
        val = int(w, 16)
        for b in range(array_n):
            bv = (val >> (b * 8)) & 0xFF
            logits.append(bv - 256 if bv >= 128 else bv)
    return logits[:10]


def ensure_soc_binary(array_n: int) -> Path:
    TEMP_DIR.mkdir(exist_ok=True)
    vvp_path = (ROOT_DIR / "bin_riscv_cnn_soc.vvp") if array_n == 4 else (TEMP_DIR / "bin_riscv_cnn_soc_n8.vvp")
    src_paths = [ROOT_DIR / s for s in SOC_SRCS]
    if vvp_path.exists() and all(p.stat().st_mtime <= vvp_path.stat().st_mtime for p in src_paths):
        return vvp_path
    print(f"[*] Compiling {vvp_path.name} (CNN_ARRAY_N={array_n})...")
    cmd = ["iverilog", "-g2012", f"-DCNN_ARRAY_N={array_n}", "-s", "tb_riscv_cnn_soc", "-o", str(vvp_path)] + [str(p) for p in src_paths]
    res = subprocess.run(cmd, cwd=str(ROOT_DIR), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if res.returncode != 0:
        print(f"[ERROR] Compilation failed:\n{res.stderr}")
        sys.exit(1)
    return vvp_path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--samples", type=int, default=10)
    parser.add_argument("--model", choices=["baseline", "upgraded"], default="upgraded")
    parser.add_argument("--array-n", type=int, choices=[4, 8], default=4)
    args = parser.parse_args()

    if args.model == "baseline" and args.array_n != 4:
        print("[ERROR] Baseline exported vectors only exist for --array-n 4.")
        sys.exit(1)

    vvp_path = ensure_soc_binary(args.array_n)
    if args.model == "baseline":
        samples_root = ROOT_DIR / "vectors" / "mnist_rtl_subset"
        w_hex = ROOT_DIR / "vectors/smoke/weights.hex"
        b_hex = ROOT_DIR / "vectors/smoke/biases.hex"
        i_hex = ROOT_DIR / "vectors/smoke/instructions.hex"
        manifest = {k: {"label": v} for k, v in BASELINE_GROUND_TRUTHS.items()}
    else:
        base = ROOT_DIR / "vectors" / "upgraded" / f"n{args.array_n}"
        samples_root = base / "samples"
        w_hex, b_hex, i_hex = base / "weights.hex", base / "biases.hex", base / "instructions.hex"
        with open(base / "samples_manifest.json", "r", encoding="utf-8") as f:
            manifest = json.load(f)

    sample_ids = [s for s in ["0", "1", "2", "3", "4", "7", "8", "11", "18", "61"] if (samples_root / s).exists()][: args.samples]
    print("=" * 88)
    print(f"  MNIST SoC BENCHMARK | model={args.model} | CNN_ARRAY_N={args.array_n} | samples={len(sample_ids)}")
    print("=" * 88)
    print(f"{'Sample':<8} {'Label':<7} {'Pred':<7} {'Score':<8} {'Logits Match':<14} {'Cycles':<10} {'DMA':<7} {'Status':<8}")
    print("-" * 88)

    exact_count = 0
    correct_count = 0
    total_cycles = 0
    t0 = time.time()

    for sid in sample_ids:
        img_hex = samples_root / sid / "input.hex"
        g_hex = samples_root / sid / "golden_layer4.hex"
        cmd = [
            "vvp", str(vvp_path), "+CMD=1",
            f"+WEIGHTS_HEX={w_hex}", f"+BIASES_HEX={b_hex}", f"+INSTR_HEX={i_hex}", f"+IMAGE_HEX={img_hex}",
        ]
        res = subprocess.run(cmd, cwd=str(ROOT_DIR), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=180)
        out = res.stdout
        cyc_m = re.search(r"SOC_CYCLES=(\d+)", out)
        pred_m = re.search(r"SOC_RESULT_DEC=(-?\d+)", out)
        score_m = re.search(r"SOC_WINNING_SCORE=(-?\d+)", out)
        dma_m = re.search(r"PERF_DMA_ACTIVE=(\d+)", out)
        cycles = int(cyc_m.group(1)) if cyc_m else 0
        pred = int(pred_m.group(1)) if pred_m else -1
        score = int(score_m.group(1)) if score_m else 0
        dma_cyc = int(dma_m.group(1)) if dma_m else 0

        golden = load_golden_logits(g_hex, args.array_n)
        hw_logits = {int(m.group(1)): int(m.group(2)) for m in re.finditer(r"LOGIT\[(\d+)\]=(-?\d+)", out)}
        logits_exact = (golden is not None and len(hw_logits) == 10 and all(hw_logits.get(i) == golden[i] for i in range(10)))
        label = manifest[sid]["label"]
        if logits_exact:
            exact_count += 1
        if pred == label:
            correct_count += 1
        total_cycles += cycles
        st = "PASS" if (res.returncode == 0 and logits_exact) else "FAIL"
        l_str = "10/10 EXACT" if logits_exact else "MISMATCH"
        print(f"#{sid:<7} {label:<7} {pred:<7} {score:<8} {l_str:<14} {cycles:<10} {dma_cyc:<7} [{st}]")

    n = len(sample_ids)
    avg_cyc = total_cycles // n if n else 0
    print("=" * 88)
    print(f"Bit-Exact Logits Rate:   {exact_count}/{n} ({100.0 * exact_count / n:.1f}%)")
    print(f"Subset Label Accuracy:   {correct_count}/{n} ({100.0 * correct_count / n:.1f}%)")
    print(f"Average Cycles/Sample:   {avg_cyc:,} cycles ({90.001 * 1e6 / avg_cyc if avg_cyc else 0:.1f} inf/s @ 90.001 MHz)")
    print(f"Wall Clock Time:         {time.time() - t0:.2f} s")
    print("=" * 88)
    sys.exit(0 if exact_count == n else 1)


if __name__ == "__main__":
    main()
