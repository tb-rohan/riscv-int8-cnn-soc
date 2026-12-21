"""Master Automated Regression Suite for the RISC-V RV32I + Scalable INT8 CNN SoC.

Always recompiles simulation binaries cleanly when sources change (or via --rebuild),
prints actual parsed outputs (never hardcoded), and verifies:
  1. Mode 1 (Standalone RV32I Core): 67 tests (16 directed, 37-instr ISA, 50 random seed 42)
  2. Mode 2 (Scalable INT8 CNN Accelerator): 14 tests (legacy unit suite + directed arith
     + repeated inference + perf monitor + scalable array N=4/N=8 + full 5-layer CNN N=4/N=8)
  3. Mode 3 (Integrated SoC & DMA Overlap): 9 tests (adapter, legacy DMA, overlap N=4/N=8,
     CMD=2 3-layer, baseline MNIST #0/#1, upgraded MNIST #0 N=4 & N=8)
"""

from __future__ import annotations

import argparse
import json
import random
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import List, Optional, Tuple

ROOT_DIR = Path(__file__).resolve().parent
TEMP_DIR = ROOT_DIR / "temp_accel_test"
BASE_VECTORS_DIR = ROOT_DIR / "vectors" / "mnist_rtl_subset"
UPGR_N4_DIR = ROOT_DIR / "vectors" / "upgraded" / "n4"
UPGR_N8_DIR = ROOT_DIR / "vectors" / "upgraded" / "n8"

CPU_SRCS = [
    "rtl/core/riscv_pkg.sv", "rtl/core/alu.sv", "rtl/core/regfile.sv",
    "rtl/core/imm_gen.sv", "rtl/core/decoder.sv", "rtl/core/branch_unit.sv",
    "rtl/core/forwarding_unit.sv", "rtl/core/hazard_unit.sv",
    "rtl/core/pipe_reg_if_id.sv", "rtl/core/pipe_reg_id_ex.sv",
    "rtl/core/pipe_reg_ex_mem.sv", "rtl/core/pipe_reg_mem_wb.sv",
    "rtl/core/load_store_unit.sv", "rtl/core/rv32i_core.sv",
]

ACCEL_SRCS = [
    "rtl/accelerator/cnn_pkg.sv", "rtl/accelerator/pe.sv",
    "rtl/accelerator/pe_array.sv", "rtl/accelerator/post_proc.sv",
    "rtl/accelerator/mem_ctrl.sv", "rtl/accelerator/ctrl_unit.sv",
    "rtl/accelerator/accel_perf_mon.sv", "rtl/accelerator/accel_top.sv",
]

SOC_SRCS = (
    CPU_SRCS
    + [
        "rtl/memory/ram_sync.sv", "rtl/memory/imem.sv", "rtl/memory/dmem.sv",
        "rtl/peripherals/host_interface.sv", "rtl/peripherals/timer.sv",
        "rtl/peripherals/uart_lite.sv", "rtl/peripherals/soc_dma.sv",
        "rtl/interconnect/bus_interconnect.sv",
        "rtl/accelerator/accel_adapter.sv",
    ]
    + ACCEL_SRCS
    + ["rtl/soc/riscv_cnn_soc_top.sv"]
)

sys.path.insert(0, str(ROOT_DIR / "scripts"))
from run_interactive_cpu import python_reference  # noqa: E402


def load_golden_logits(hex_path: Path, array_n: int = 4) -> List[int]:
    with open(hex_path, "r", encoding="ascii") as f:
        words = [line.strip() for line in f if line.strip()]
    logits: List[int] = []
    for w in words:
        val = int(w, 16)
        for b in range(array_n):
            bv = (val >> (b * 8)) & 0xFF
            logits.append(bv - 256 if bv >= 128 else bv)
    return logits[:10]


def run_cmd(cmd: List[str], cwd: Path = ROOT_DIR, timeout: int = 300) -> Tuple[bool, str, str, float]:
    t0 = time.time()
    try:
        proc = subprocess.run(cmd, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=timeout)
        return (proc.returncode == 0, proc.stdout, proc.stderr, time.time() - t0)
    except subprocess.TimeoutExpired:
        return (False, "", f"Timeout after {timeout} seconds", time.time() - t0)


def compile_if_needed(top: str, sources: List[str], out_vvp: Path, defines: Optional[List[str]] = None, force: bool = False) -> None:
    src_paths = [ROOT_DIR / s for s in sources]
    needs_build = force or (not out_vvp.exists())
    if not needs_build:
        out_mtime = out_vvp.stat().st_mtime
        if any(p.stat().st_mtime > out_mtime for p in src_paths):
            needs_build = True
    if not needs_build:
        return
    cmd = ["iverilog", "-g2012"]
    if defines:
        cmd.extend(defines)
    cmd.extend(["-s", top, "-o", str(out_vvp)] + [str(p) for p in src_paths])
    ok, _, err, _ = run_cmd(cmd)
    if not ok:
        print(f"[ERROR] Failed to compile {top}:\n{err}")
        sys.exit(1)


def run_cpu_suite(cpu_vvp: Path):
    results = []
    print("\n" + "=" * 80)
    print("MODE 1: STANDALONE RISC-V RV32I CPU VERIFICATION SUITE")
    print("=" * 80)

    directed_cases = [
        {"cmd": 1, "a": 25, "b": 17, "exp_res": 42, "name": "Addition (25 + 17)"},
        {"cmd": 2, "a": -15, "b": 8, "exp_res": -23, "name": "Subtraction (-15 - 8)"},
        {"cmd": 3, "a": 15, "b": 20, "exp_res": 300, "name": "Multiplication (15 * 20)"},
        {"cmd": 3, "a": -7, "b": 9, "exp_res": -63, "name": "Multiplication (-7 * 9)"},
        {"cmd": 4, "a": 100, "b": 7, "exp_res": 14, "exp_hi": 2, "name": "Division (100 / 7 -> Q:14, R:2)"},
        {"cmd": 4, "a": 42, "b": 0, "exp_res": -1, "exp_hi": 42, "name": "Division by Zero (42 / 0 -> Q:-1, R:42)"},
        {"cmd": 4, "a": -2147483648, "b": -1, "exp_res": -2147483648, "exp_hi": 0, "name": "Overflow Division (INT_MIN / -1)"},
        {"cmd": 5, "a": 0xFF, "b": 0x0F, "exp_res": 0x0F, "name": "Bitwise AND (0xFF & 0x0F)"},
        {"cmd": 6, "a": 0xF0, "b": 0x0F, "exp_res": 0xFF, "name": "Bitwise OR (0xF0 | 0x0F)"},
        {"cmd": 7, "a": 12, "b": 10, "exp_res": 6, "name": "Bitwise XOR (12 ^ 10)"},
        {"cmd": 8, "a": 0, "b": 0, "exp_res": -1, "name": "Bitwise NOT (~0)"},
        {"cmd": 9, "a": 1, "b": 4, "exp_res": 16, "name": "Shift Left Logical (1 << 4)"},
        {"cmd": 10, "a": 64, "b": 3, "exp_res": 8, "name": "Shift Right Logical (64 >> 3)"},
        {"cmd": 11, "a": -64, "b": 3, "exp_res": -8, "name": "Shift Right Arithmetic (-64 >> 3)"},
        {"cmd": 12, "a": -5, "b": 5, "exp_res": 1, "name": "Signed Comparison (-5 < 5)"},
        {"cmd": 13, "a": 5, "b": 10, "exp_res": 1, "name": "Unsigned Comparison (5 < 10)"},
    ]

    for tc in directed_cases:
        ok, out, _, elapsed = run_cmd(["vvp", str(cpu_vvp), f"+CMD={tc['cmd']}", f"+OP_A={tc['a']}", f"+OP_B={tc['b']}"])
        res_m = re.search(r"CPU_RESULT_DEC=(-?\d+)", out)
        hi_m = re.search(r"CPU_RESULT_HI_DEC=(-?\d+)", out)
        cyc_m = re.search(r"CPU_CYCLES=(\d+)", out)
        res_val = int(res_m.group(1)) if res_m else None
        hi_val = int(hi_m.group(1)) if hi_m else None
        cycles = int(cyc_m.group(1)) if cyc_m else None
        match = (res_val == tc["exp_res"]) and ("exp_hi" not in tc or hi_val == tc["exp_hi"])
        status = "PASS" if (ok and match) else "FAIL"
        results.append({"suite": "CPU", "name": tc["name"], "status": status, "cycles": cycles, "time_ms": round(elapsed * 1000, 2), "details": f"Result={res_val}, Expected={tc['exp_res']}"})
        print(f"  [{status}] {tc['name']:<45} Result={str(res_val):<12} Cycles={str(cycles):<6} ({elapsed*1000:.1f} ms)")

    ok, out, _, elapsed = run_cmd(["vvp", str(cpu_vvp), "+CMD=14", "+OP_A=0", "+OP_B=0"])
    res_m = re.search(r"CPU_RESULT_DEC=(-?\d+)", out)
    hi_m = re.search(r"CPU_RESULT_HI_HEX=(0x[0-9A-Fa-f]+)", out)
    cyc_m = re.search(r"CPU_CYCLES=(\d+)", out)
    res_val = int(res_m.group(1)) if res_m else None
    hi_hex = hi_m.group(1) if hi_m else ""
    cycles = int(cyc_m.group(1)) if cyc_m else None
    status = "PASS" if (ok and res_val == 37 and hi_hex.upper() == "0X50415353") else "FAIL"
    results.append({"suite": "CPU", "name": "Full RV32I ISA 37-Instruction Hardware Verification", "status": status, "cycles": cycles, "time_ms": round(elapsed * 1000, 2), "details": f"Instructions Verified: {res_val}/37, StatusWord={hi_hex}"})
    print(f"  [{status}] Full RV32I ISA ({res_val}/37 Instructions Verified)     Cycles={str(cycles):<6} ({elapsed*1000:.1f} ms)")

    rng = random.Random(42)
    rand_pass = 0
    for i in range(50):
        op = rng.randint(1, 13)
        a = rng.randint(-1000, 1000)
        b = rng.randint(-1000, 1000)
        exp_lo, _ = python_reference(op, a, b)
        ok, out, _, el = run_cmd(["vvp", str(cpu_vvp), f"+CMD={op}", f"+OP_A={a}", f"+OP_B={b}"])
        res_m = re.search(r"RESULT_DEC=(-?\d+)", out)
        cyc_m = re.search(r"CPU_CYCLES=(\d+)", out)
        res_val = int(res_m.group(1)) if res_m else None
        cycles = int(cyc_m.group(1)) if cyc_m else None
        matched = (ok and res_val == exp_lo)
        if matched:
            rand_pass += 1
        results.append({"suite": "CPU", "name": f"Randomized Op #{i+1:02d} (CMD={op}, A={a}, B={b})", "status": "PASS" if matched else "FAIL", "cycles": cycles, "time_ms": round(el * 1000, 2), "details": f"Result={res_val}, Expected={exp_lo}"})
    print(f"  [{'PASS' if rand_pass == 50 else 'FAIL'}] Randomized Arithmetic Suite (50 Tests)          Score={rand_pass}/50 PASS")
    return results


def run_cnn_suite(force_rebuild: bool):
    results = []
    print("\n" + "=" * 80)
    print("MODE 2: SCALABLE INT8 CNN ACCELERATOR UNIT & SUBSYSTEM TESTS")
    print("=" * 80)

    specs = [
        ("tb_pe", "tb_pe", ["rtl/accelerator/pe.sv", "tb/accel_unit/tb_pe.sv"], []),
        ("tb_pe_array", "tb_pe_array", ["rtl/accelerator/cnn_pkg.sv", "rtl/accelerator/pe.sv", "rtl/accelerator/pe_array.sv", "tb/accel_unit/tb_pe_array.sv"], []),
        ("tb_post_proc", "tb_post_proc", ["rtl/accelerator/cnn_pkg.sv", "rtl/accelerator/post_proc.sv", "tb/accel_unit/tb_post_proc.sv"], []),
        ("tb_directed_arith", "tb_directed_arith", ["rtl/accelerator/cnn_pkg.sv", "rtl/accelerator/pe.sv", "rtl/accelerator/post_proc.sv", "tb/accel_unit/tb_directed_arith.sv"], []),
        ("tb_mem_ctrl_random", "tb_mem_ctrl_random", ["rtl/accelerator/cnn_pkg.sv", "rtl/accelerator/mem_ctrl.sv", "tb/accel_unit/tb_mem_ctrl_random.sv"], []),
        ("tb_mem_ctrl_zero_scan", "tb_mem_ctrl_zero_scan", ["rtl/accelerator/cnn_pkg.sv", "rtl/accelerator/mem_ctrl.sv", "tb/accel_unit/tb_mem_ctrl_zero_scan.sv"], []),
        ("tb_ctrl_unit", "tb_ctrl_unit", ["rtl/accelerator/cnn_pkg.sv", "rtl/accelerator/ctrl_unit.sv", "tb/accel_unit/tb_ctrl_unit.sv"], []),
        ("tb_accel_perf_mon", "tb_accel_perf_mon", ["rtl/accelerator/accel_perf_mon.sv", "tb/accelerator/tb_accel_perf_mon.sv"], []),
        ("tb_top", "tb_top", ACCEL_SRCS + ["tb/accel_unit/tb_top.sv"], []),
        ("tb_full_cnn", "tb_full_cnn", ACCEL_SRCS + ["tb/accel_unit/tb_full_cnn.sv"], []),
        ("tb_repeated_inference", "tb_repeated_inference", ACCEL_SRCS + ["tb/accel_unit/tb_repeated_inference.sv"], []),
        ("tb_scalable_array_n4", "tb_scalable_array", ["rtl/accelerator/cnn_pkg.sv", "rtl/accelerator/pe.sv", "rtl/accelerator/pe_array.sv", "tb/accel_unit/tb_scalable_array.sv"], ["-DCNN_ARRAY_N=4"]),
        ("tb_scalable_array_n8", "tb_scalable_array", ["rtl/accelerator/cnn_pkg.sv", "rtl/accelerator/pe.sv", "rtl/accelerator/pe_array.sv", "tb/accel_unit/tb_scalable_array.sv"], ["-DCNN_ARRAY_N=8"]),
        ("tb_scalable_cnn_n4", "tb_scalable_cnn", ACCEL_SRCS + ["tb/accel_unit/tb_scalable_cnn.sv"], ["-DCNN_ARRAY_N=4"]),
        ("tb_scalable_cnn_n8", "tb_scalable_cnn", ACCEL_SRCS + ["tb/accel_unit/tb_scalable_cnn.sv"], ["-DCNN_ARRAY_N=8"]),
    ]

    for label, top, srcs, defs in specs:
        vvp_out = TEMP_DIR / f"{label}.vvp"
        compile_if_needed(top, srcs, vvp_out, defs, force=force_rebuild)
        ok, out, err, elapsed = run_cmd(["vvp", str(vvp_out)])
        cyc_m = re.search(r"total_cycles=(\d+)", out) or re.search(r"cycles=(\d+)", out)
        cycles = int(cyc_m.group(1)) if cyc_m else None
        status = "PASS" if (ok and "PASS" in out and "FATAL" not in out and "FAIL" not in out) else "FAIL"
        results.append({"suite": "CNN", "name": label, "status": status, "cycles": cycles, "time_ms": round(elapsed * 1000, 2), "details": "Simulation passed cleanly" if status == "PASS" else (err or out[-200:])})
        cyc_str = f"Cycles={cycles}" if cycles is not None else ""
        print(f"  [{status}] {label:<30} {cyc_str:<16} ({elapsed:.2f} s)")
    return results


def _run_soc_mnist(soc_vvp: Path, label: str, img_hex: Path, w_hex: Path, b_hex: Path, i_hex: Path, g_hex: Path, exp_class: int, array_n: int):
    args = [
        "vvp", str(soc_vvp), "+CMD=1",
        f"+WEIGHTS_HEX={w_hex}",
        f"+BIASES_HEX={b_hex}",
        f"+INSTR_HEX={i_hex}",
        f"+IMAGE_HEX={img_hex}",
    ]
    ok, out, err, elapsed = run_cmd(args)
    cyc_m = re.search(r"SOC_CYCLES=(\d+)", out)
    pred_m = re.search(r"SOC_RESULT_DEC=(-?\d+)", out)
    score_m = re.search(r"SOC_WINNING_SCORE=(-?\d+)", out)
    cycles = int(cyc_m.group(1)) if cyc_m else None
    pred = int(pred_m.group(1)) if pred_m else None
    score = int(score_m.group(1)) if score_m else None
    golden = load_golden_logits(g_hex, array_n=array_n)
    hw_logits = {int(m.group(1)): int(m.group(2)) for m in re.finditer(r"LOGIT\[(\d+)\]=(-?\d+)", out)}
    logits_ok = (len(hw_logits) == 10 and all(hw_logits.get(i) == golden[i] for i in range(10)))
    status_ok = ("SOC_STATUS=PASS" in out) and (pred == exp_class) and logits_ok
    status = "PASS" if (ok and status_ok) else "FAIL"
    lstr = "10/10 EXACT" if logits_ok else "MISMATCH"
    print(f"  [{status}] {label:<34} Pred={str(pred):<2} Score={str(score):<4} Logits={lstr:<11} Cycles={str(cycles):<7} ({elapsed:.2f} s)")
    return {
        "suite": "SoC",
        "name": label,
        "status": status,
        "cycles": cycles,
        "time_ms": round(elapsed * 1000, 2),
        "details": f"Pred={pred} (exp {exp_class}), Score={score}, Logits={lstr}",
    }


def run_soc_suite(soc_n4_vvp: Path, soc_n8_vvp: Path, adapter_vvp: Path, dma_vvp: Path, ovl_n4_vvp: Path, ovl_n8_vvp: Path):
    results = []
    print("\n" + "=" * 80)
    print("MODE 3: INTEGRATED RISC-V + INT8 CNN SoC & DMA OVERLAP SUITE")
    print("=" * 80)

    ok, out, err, elapsed = run_cmd(["vvp", str(adapter_vvp)])
    st = "PASS" if (ok and "PASS" in out and "FATAL" not in out and "FAIL" not in out) else "FAIL"
    results.append({"suite": "SoC", "name": "tb_accel_adapter", "status": st, "cycles": None, "time_ms": round(elapsed * 1000, 2), "details": "Capability reg, watchdog timeout abort, W1C status"})
    print(f"  [{st}] {'tb_accel_adapter':<34} ({elapsed:.2f} s)")

    ok, out, err, elapsed = run_cmd(["vvp", str(dma_vvp)])
    cm = re.search(r"completed in (\d+) clock cycles", out)
    cyc = int(cm.group(1)) if cm else None
    st = "PASS" if (ok and "ALL SOC DMA TESTS PASSED CLEANLY" in out) else "FAIL"
    results.append({"suite": "SoC", "name": "tb_soc_dma (legacy mock)", "status": st, "cycles": cyc, "time_ms": round(elapsed * 1000, 2), "details": f"196-word burst in {cyc} cycles (mock stall=0)"})
    print(f"  [{st}] {'tb_soc_dma (legacy mock)':<34} Cycles={str(cyc):<7} ({elapsed:.2f} s)")

    for label, vvp_bin in [("tb_dma_overlap N=4", ovl_n4_vvp), ("tb_dma_overlap N=8", ovl_n8_vvp)]:
        ok, out, err, elapsed = run_cmd(["vvp", str(vvp_bin)])
        cm = re.search(r"ovl_3=(\d+)", out)
        om = re.search(r"overlap_cyc=(\d+)", out)
        cyc = int(cm.group(1)) if cm else None
        ovl = int(om.group(1)) if om else None
        st = "PASS" if (ok and "ALL TESTS PASSED" in out and "FATAL" not in out) else "FAIL"
        results.append({"suite": "SoC", "name": label, "status": st, "cycles": cyc, "time_ms": round(elapsed * 1000, 2), "details": f"3-img overlapped={cyc} cyc, overlap={ovl} cyc"})
        print(f"  [{st}] {label:<34} Ovl3={str(cyc):<7} Overlap={str(ovl):<6} ({elapsed:.2f} s)")

    ok, out, err, elapsed = run_cmd(["vvp", str(soc_n4_vvp), "+CMD=2"])
    cm = re.search(r"SOC_CYCLES=(\d+)", out)
    cyc = int(cm.group(1)) if cm else None
    st = "PASS" if (ok and "0x50084607" in out and "SOC_STATUS=PASS" in out) else "FAIL"
    results.append({"suite": "SoC", "name": "SoC Small 3-Layer (CMD=2, N=4)", "status": st, "cycles": cyc, "time_ms": round(elapsed * 1000, 2), "details": "Output 0x50084607 verified"})
    print(f"  [{st}] {'SoC Small 3-Layer (CMD=2, N=4)':<34} Cycles={str(cyc):<7} ({elapsed:.2f} s)")

    results.append(_run_soc_mnist(
        soc_n4_vvp, "SoC Base MNIST #0 (N=4, DMA)",
        BASE_VECTORS_DIR / "0" / "input.hex", ROOT_DIR / "vectors/smoke/weights.hex",
        ROOT_DIR / "vectors/smoke/biases.hex", ROOT_DIR / "vectors/smoke/instructions.hex",
        BASE_VECTORS_DIR / "0" / "golden_layer4.hex", 7, 4,
    ))
    results.append(_run_soc_mnist(
        soc_n4_vvp, "SoC Base MNIST #1 (N=4, DMA)",
        BASE_VECTORS_DIR / "1" / "input.hex", ROOT_DIR / "vectors/smoke/weights.hex",
        ROOT_DIR / "vectors/smoke/biases.hex", ROOT_DIR / "vectors/smoke/instructions.hex",
        BASE_VECTORS_DIR / "1" / "golden_layer4.hex", 2, 4,
    ))
    results.append(_run_soc_mnist(
        soc_n4_vvp, "SoC Upgr MNIST #0 (N=4, DMA)",
        UPGR_N4_DIR / "samples/0/input.hex", UPGR_N4_DIR / "weights.hex",
        UPGR_N4_DIR / "biases.hex", UPGR_N4_DIR / "instructions.hex",
        UPGR_N4_DIR / "samples/0/golden_layer4.hex", 7, 4,
    ))
    results.append(_run_soc_mnist(
        soc_n8_vvp, "SoC Upgr MNIST #0 (N=8, DMA)",
        UPGR_N8_DIR / "samples/0/input.hex", UPGR_N8_DIR / "weights.hex",
        UPGR_N8_DIR / "biases.hex", UPGR_N8_DIR / "instructions.hex",
        UPGR_N8_DIR / "samples/0/golden_layer4.hex", 7, 8,
    ))
    return results


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rebuild", action="store_true", help="Force recompile all simulation binaries")
    args = parser.parse_args()

    TEMP_DIR.mkdir(exist_ok=True)
    t0 = time.time()
    print("=" * 80)
    print("  MASTER HARDWARE REGRESSION SUITE")
    print("  Heterogeneous RISC-V RV32I + Scalable 4x4/8x8 INT8 CNN Accelerator SoC")
    print("=" * 80)

    cpu_vvp = ROOT_DIR / "bin_cpu_interactive.vvp"
    soc_n4_vvp = ROOT_DIR / "bin_riscv_cnn_soc.vvp"
    soc_n8_vvp = TEMP_DIR / "bin_riscv_cnn_soc_n8.vvp"
    adapter_vvp = ROOT_DIR / "bin_accel_adapter.vvp"
    dma_vvp = ROOT_DIR / "bin_soc_dma.vvp"
    ovl_n4_vvp = TEMP_DIR / "tb_dma_overlap_n4.vvp"
    ovl_n8_vvp = TEMP_DIR / "tb_dma_overlap_n8.vvp"

    compile_if_needed("tb_cpu_interactive", CPU_SRCS + [
        "rtl/memory/ram_sync.sv", "rtl/memory/imem.sv", "rtl/memory/dmem.sv",
        "rtl/peripherals/host_interface.sv", "rtl/peripherals/timer.sv",
        "rtl/peripherals/uart_lite.sv", "rtl/interconnect/bus_interconnect.sv",
        "rtl/soc/cpu_standalone_top.sv", "tb/cpu/tb_cpu_interactive.sv",
    ], cpu_vvp, force=args.rebuild)
    compile_if_needed("tb_riscv_cnn_soc", SOC_SRCS + ["tb/integration/tb_riscv_cnn_soc.sv"], soc_n4_vvp, ["-DCNN_ARRAY_N=4"], force=args.rebuild)
    compile_if_needed("tb_riscv_cnn_soc", SOC_SRCS + ["tb/integration/tb_riscv_cnn_soc.sv"], soc_n8_vvp, ["-DCNN_ARRAY_N=8"], force=args.rebuild)
    compile_if_needed("tb_accel_adapter", ACCEL_SRCS + ["rtl/accelerator/accel_adapter.sv", "tb/accelerator/tb_accel_adapter.sv"], adapter_vvp, ["-DCNN_ARRAY_N=4"], force=args.rebuild)
    compile_if_needed("tb_soc_dma", ["rtl/peripherals/soc_dma.sv", "tb/accelerator/tb_soc_dma.sv"], dma_vvp, force=args.rebuild)
    compile_if_needed("tb_dma_overlap", ACCEL_SRCS + ["rtl/accelerator/accel_adapter.sv", "rtl/peripherals/soc_dma.sv", "tb/integration/tb_dma_overlap.sv"], ovl_n4_vvp, ["-DCNN_ARRAY_N=4"], force=args.rebuild)
    compile_if_needed("tb_dma_overlap", ACCEL_SRCS + ["rtl/accelerator/accel_adapter.sv", "rtl/peripherals/soc_dma.sv", "tb/integration/tb_dma_overlap.sv"], ovl_n8_vvp, ["-DCNN_ARRAY_N=8"], force=args.rebuild)

    all_results = (
        run_cpu_suite(cpu_vvp)
        + run_cnn_suite(args.rebuild)
        + run_soc_suite(soc_n4_vvp, soc_n8_vvp, adapter_vvp, dma_vvp, ovl_n4_vvp, ovl_n8_vvp)
    )

    total = len(all_results)
    passed = sum(1 for r in all_results if r["status"] == "PASS")
    failed = total - passed
    wall = time.time() - t0

    data = {
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "total_tests": total,
        "passed": passed,
        "failed": failed,
        "pass_rate_pct": round((passed / total) * 100, 2) if total else 0.0,
        "total_wall_time_s": round(wall, 2),
        "tests": all_results,
    }
    with open(ROOT_DIR / "regression_results.json", "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)

    print("\n" + "=" * 80)
    print(f"MASTER REGRESSION SUMMARY: {passed}/{total} PASS ({failed} FAIL) in {wall:.2f} s")
    print("=" * 80)
    sys.exit(0 if failed == 0 else 1)


if __name__ == "__main__":
    main()
