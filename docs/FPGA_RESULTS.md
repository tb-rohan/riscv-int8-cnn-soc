# FPGA Synthesis, Implementation & Timing Report (Vivado v2026.1)

> **Mandatory Hardware Disclaimer**  
> *All metrics below are directly extracted from AMD Vivado v2026.1 (64-bit, SW Build 6511674) batch non-project runs targeting **Artix-7 `xc7a100tcsg324-1`** (`fpga/scripts/run_soc_impl.tcl`). Power figures are **vectorless post-route tool estimates (Medium confidence)**, NOT measured board power. **No physical FPGA board was attached**; board-wrapper bitstream programming and physical hardware inference validation remain pending.*

---

## 1. Upgraded Scalable SoC Post-Route Results (`riscv_cnn_soc_top`, OOC @ 100.00 MHz Target)

Reports archived under [fpga/reports/soc_n4_ooc/](../fpga/reports/soc_n4_ooc/) and [fpga/reports/soc_n8_ooc/](../fpga/reports/soc_n8_ooc/).

| Metric | `soc_n4_ooc` (`4×4`, 16 PEs + 3-Bank + PerfMon) | `soc_n8_ooc` (`8×8`, 64 PEs + 3-Bank + PerfMon) | Artix-7 100T Available |
| :--- | :---: | :---: | :---: |
| **Implementation Stage** | Synthesized, Placed & Routed | Synthesized, Placed & Routed | — |
| **Slice LUTs** | **15,093** (23.81%) | **18,510** (29.20%) | 63,400 |
| ├─ LUT as Logic | 8,942 (14.10%) | 11,175 (17.63%) | 63,400 |
| ├─ LUT as Distributed RAM | 6,144 (32.34%) | 7,168 (37.73%) | 19,000 |
| └─ LUT as Shift Register | 7 | 167 | 19,000 |
| **Slice Registers (FFs)** | **12,891** (10.17%) | **16,925** (13.35%) | 126,800 |
| **Inferred Latches** | **0 (CLEAN)** | **0 (CLEAN)** | 0 |
| **Block RAM Tiles** | **80** (59.26%: `16 RAMB36E1 + 128 RAMB18E1`) | **16** (11.85%: `16 RAMB36E1`) | 135 |
| **DSP48E1 Slices** | **32** (13.33%) | **88** (36.67%) | 240 |
| **Routed Nets / Errors** | 21,809 / 21,809 (**0 errors**) | 29,602 / 29,602 (**0 errors**) | 100% |
| **Target Clock Period** | 10.000 ns (100.00 MHz) | 10.000 ns (100.00 MHz) | — |
| **Post-Route Setup WNS** | **-0.470 ns** (`TNS=-37.276 ns`, 257/50,572 fail) | **-0.976 ns** (`TNS=-226.660 ns`, 604/69,495 fail) | ≥ 0.000 ns |
| **Post-Route Hold WHS** | **+0.046 ns** (0 fail) | **+0.097 ns** (0 fail) | ≥ 0.000 ns |
| **Pulse Width WPWS** | **+3.750 ns** (0 fail) | **+3.750 ns** (0 fail) | ≥ 0.000 ns |
| **Estimated Post-Route $F_{\max}$** | **95.51 MHz** | **91.11 MHz** | — |
| **Throughput @ Post-Route $F_{\max}$** | **1,735.5 inf/s** (55,034 cyc) | **2,991.3 inf/s** (30,458 cyc) | — |
| **Est. On-Chip Power** *(vectorless)* | **0.307 W** (0.217 W dyn + 0.090 W stat) | **0.340 W** (0.254 W dyn + 0.085 W stat) | — |

### Critical Path Analysis & Timing Notes
- **`soc_n4_ooc` (`-0.470 ns` @ 100 MHz):** `u_accel/memory/stride_val_reg[3]` → `plan_in_y` carry chain → `DSP48E1 (plan_in_y * row_pitch)` → `cur_row_base_reg[9]` (`10.495 ns`, 12 logic levels). Adding a 1-cycle pipeline register between `plan_in_y` and the multiply would close strict 100 MHz with margin.
- **`soc_n8_ooc` (`-0.976 ns` @ 100 MHz):** `u_core/u_pipe_id_ex/ex_rs2_reg[1]` → forwarding → branch comparator → `ex_pc_plus4_reg[28]/CE` (`10.687 ns`, 13 logic levels, 75.7% routing delay due to wider placement spread). Both `N=4` and `N=8` close timing cleanly with margin at **90 MHz**.
- **BRAM Packing Efficiency Discovery:** All 4 accelerator memories (`weights`, `feature_a`, `feature_b`, `feature_c`, 16 KB each = 64 KB total) inferred into Block RAM in both configurations. For `N=8` (`2048 × 64b`), Vivado packed them optimally into **16 `RAMB36E1` tiles (11.85%)** (exact 4 tiles per 16 KB bank), leaving 88% of BRAM free for larger networks, whereas `N=4` (`4096 × 32b`) byte-lane splitting consumed `16 RAMB36E1 + 128 RAMB18E1` = **80 tiles (59.26%)**.
- **DSP Scaling:** `N=4` maps 16 PEs + post_proc/addr multipliers to **32 DSP48E1**; `N=8` maps all 64 PEs + post_proc/addr multipliers to **88 DSP48E1** (36.67% of device).

---

## 2. Reproduction Command

```powershell
vivado -mode batch -nojournal -nolog -source fpga/scripts/run_soc_impl.tcl -tclargs 4 ooc 10.000
vivado -mode batch -nojournal -nolog -source fpga/scripts/run_soc_impl.tcl -tclargs 8 ooc 10.000
```

## 3. Historical Baseline Note (`main` @ `e7041b2`)
The original repository documented historical Vivado numbers (`15,348` LUTs, `12,551` FFs, `76` BRAM tiles, `16` DSP48E1, `+0.060 ns` WNS @ 100 MHz, no power report), but did **not** commit the `.tcl` scripts or `.rpt` text reports required to reproduce them (only two 242-byte `.pb` files were present). The results in Section 1 above supersede those historical figures with fully reproducible scripts and full archived text reports for both `N=4` and `N=8`.
