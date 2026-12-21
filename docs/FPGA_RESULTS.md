# FPGA Synthesis, Implementation & Timing Report (Vivado v2026.1)

> **Mandatory Hardware Disclaimer**  
> *All metrics below are directly extracted from AMD Vivado v2026.1 (64-bit, SW Build 6511674) batch non-project runs targeting **Artix-7 `xc7a100tcsg324-1`** (`fpga/scripts/run_soc_impl.tcl`). Power and energy figures are **vectorless post-route tool estimates (Medium confidence)**, NOT measured board power. **No physical FPGA board was attached**; board-wrapper bitstream programming and physical hardware inference validation remain pending.*

---

## 1. Timing-Closed Post-Route Results (`riscv_cnn_soc_top`, OOC @ 90.001 MHz / 11.111 ns)

Reports archived under [fpga/reports/soc_n4_ooc/](../fpga/reports/soc_n4_ooc/) and [fpga/reports/soc_n8_ooc/](../fpga/reports/soc_n8_ooc/).

| Metric | `soc_n4_ooc` (`4×4`, 16 PEs + 3-Bank + PerfMon) | `soc_n8_ooc` (`8×8`, 64 PEs + 3-Bank + PerfMon) | Artix-7 100T Available |
| :--- | :---: | :---: | :---: |
| **Implementation Stage** | Synthesized, Placed & Routed | Synthesized, Placed & Routed | — |
| **Timing Signoff Status** | **MET (all constraints met)** | **MET (all constraints met)** | — |
| **Slice LUTs** | **14,974** (23.62%) | **18,342** (28.93%) | 63,400 |
| ├─ LUT as Logic | 8,823 (13.92%) | 11,007 (17.36%) | 63,400 |
| ├─ LUT as Distributed RAM | 6,144 (32.34%) | 7,168 (37.73%) | 19,000 |
| └─ LUT as Shift Register | 7 | 167 | 19,000 |
| **Slice Registers (FFs)** | **12,908** (10.18%) | **16,890** (13.32%) | 126,800 |
| **Inferred Latches** | **0 (CLEAN)** | **0 (CLEAN)** | 0 |
| **Block RAM Tiles** | **80** (59.26%: `16 RAMB36E1 + 128 RAMB18E1`) | **16** (11.85%: `16 RAMB36E1`) | 135 |
| **DSP48E1 Slices** | **33** (13.75%) | **89** (37.08%) | 240 |
| **Routed Nets / Errors** | 21,831 / 21,831 (**0 errors**) | 29,592 / 29,592 (**0 errors**) | 100% |
| **Verified Clock Period / Freq** | **11.111 ns (90.001 MHz)** | **11.111 ns (90.001 MHz)** | — |
| **Post-Route Setup WNS** | **+0.227 ns** | **+0.172 ns** | ≥ 0.000 ns |
| **Post-Route Setup TNS (Failing/Total)** | **0.000 ns** (`0 / 50,643`) | **0.000 ns** (`0 / 69,461`) | 0.000 ns |
| **Post-Route Hold WHS** | **+0.135 ns** | **+0.097 ns** | ≥ 0.000 ns |
| **Post-Route Hold THS (Failing/Total)** | **0.000 ns** (`0 / 50,643`) | **0.000 ns** (`0 / 69,461`) | 0.000 ns |
| **Pulse Width WPWS / TPWS** | **+4.305 ns / 0.000 ns** (`0 / 19,372`) | **+4.305 ns / 0.000 ns** (`0 / 24,334`) | ≥ 0.000 ns |
| **Estimated Post-Route Fmax** *(informational only)* | 91.88 MHz | 91.42 MHz | — |
| **Throughput @ Verified 90.001 MHz** | **1,635.4 inf/s** (55,034 cyc) | **2,954.9 inf/s** (30,458 cyc) | — |
| **Est. On-Chip Power** *(vectorless, NOT measured)* | **0.304 W** (0.215 W dyn + 0.090 W stat) | **0.301 W** (0.216 W dyn + 0.085 W stat) | — |
| **Est. Energy / Inference (E2E)** *(vectorless)* | **185.9 µJ/inf** | **101.9 µJ/inf** | — |

*(Note: Individual power components in `post_route_power.rpt` are rounded to 3 decimals by Vivado, so `0.215 + 0.090` prints total `0.304 W`.)*

---

## 2. GS-08 100.00 MHz Closure Investigation (Why 90.001 MHz Is the Verified Operating Target)

Three zero-cycle-penalty RTL timing optimizations were applied in GS-08:
1. **`rtl/accelerator/mem_ctrl.sv`:** Registered `plan_in_y_q`, `plan_in_x_q`, and `plan_row_start_in_x_q` in `PLAN` and moved the `DSP48E1` address multiply (`plan_in_y_q * row_pitch + icg_count`) into `LOAD_W` cycle 0 (`+1` DSP slice, **0 extra cycles**).
2. **`rtl/core/pipe_reg_id_ex.sv`:** Split flushable control bits (7 FFs, gated with `id_valid`) from datapath FFs (stall-only CE), slashing `flush_id_ex` fanout from **192 → 7 FFs**.
3. **`rtl/core/pipe_reg_if_id.sv`:** Split `id_valid` (flushable, 1 FF) from `id_pc`/`id_pc_plus4`/`id_inst` (stall-only CE).

| 100.00 MHz Trial Run | WNS (ns) | TNS (ns) | Failing / Total | WHS (ns) | THS (ns) | Top Remaining Critical Path |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| GS-06 `N=4` (before GS-08 edits) | -0.470 | -37.276 | 257 / 50,572 | +0.046 | 0.000 | `mem_ctrl` `stride_val -> plan_in_y -> DSP48E1 -> cur_row_base` |
| GS-08 `N=4` (after GS-08 edits) | -0.577 | **-15.781** | **117 / 50,643** | +0.104 | 0.000 | `rv32i_core` `mem_rd -> fwd -> barrel shift -> mem_alu_out[2]/D` (83.9% route); #2 `u_dmem -> u_dma -> BRAM` |
| GS-06 `N=8` (before GS-08 edits) | -0.976 | -226.660 | 604 / 69,495 | +0.097 | 0.000 | `rv32i_core` `ex_rs2 -> fwd -> branch -> ex_pc_plus4/CE` (`fo=192`) |
| GS-08 `N=8` (after GS-08 edits) | -0.674 | **-44.379** | **192 / 69,461** | +0.097 | 0.000 | `rv32i_core` `mem_reg_write -> fwd -> branch -> id_inst[20]/CE` (`fo=97`, via `hazard_unit` priority) |

**Result:** Both the `mem_ctrl` `plan_in_y * row_pitch` DSP path and the `pipe_reg_id_ex/CE` (`fo=192`) path were **completely eliminated**, cutting TNS by **2.4× (`N=4`)** and **5.1× (`N=8`)**. Closing strict 100.00 MHz cleanly would require redesigning `rv32i_core`'s forwarding/ALU/branch stages and converting `dmem` to synchronous read (outside minimal safe GS-08 scope). Therefore, **90.001 MHz (`11.111 ns`)** is the verified timing-closed signoff target for both configurations.

### DRC & Resource Notes
- **DRC (`post_route_drc.rpt`):** **0 Errors, 0 Critical Warnings.** Benign warnings only: `N=4` has 244 warnings (`CHECK-3=2`, `DPIP-1=80`, `DPOP-1=8`, `DPOP-2=33`, `DPOR-1=80`, `REQP-1839=20`, `REQP-1840=20`, `RTSTAT-10=1`); `N=8` has 507 warnings (`CHECK-3=1`, `DPIP-1=236`, `DPOP-1=12`, `DPOP-2=89`, `DPOR-1=148`, `REQP-1839=20`, `RTSTAT-10=1`). `DPIP-1`/`DPOP-*`/`DPOR-1` reflect unpipelined DSP48E1 I/O registers and async resets inside `pe.sv`/`post_proc.sv`/`mem_ctrl.sv`; `REQP-1839/1840` reflect BRAM read-address/enable routing from async-reset FSMs.
- **BRAM Packing Efficiency:** All 4 accelerator buffers (`weights`, `feature_a`, `feature_b`, `feature_c`, 64 KB total) map to Block RAM in both configs. `N=8` (`2048 × 64b`) packs optimally into **16 `RAMB36E1` tiles (11.85%)** — **5× fewer BRAM tiles** than `N=4` (`4096 × 32b` byte-lane splitting: `16 RAMB36E1 + 128 RAMB18E1` = **80 tiles, 59.26%**).
- **DSP Scaling:** `N=4` uses **33 DSP48E1** (16 PEs + post_proc/addressing); `N=8` uses **89 DSP48E1** (64 PEs + post_proc/addressing).

---

## 3. Reproduction Commands

```powershell
# Verified timing-closed 90.001 MHz (11.111 ns) post-route flow
vivado -mode batch -nojournal -nolog -source fpga/scripts/run_soc_impl.tcl -tclargs 4 ooc 11.111
vivado -mode batch -nojournal -nolog -source fpga/scripts/run_soc_impl.tcl -tclargs 8 ooc 11.111
```

## 4. Historical Baseline Note (`main` @ `e7041b2`)
The original repository documented historical Vivado numbers (`15,348` LUTs, `12,551` FFs, `76` BRAM tiles, `16` DSP48E1, `+0.060 ns` WNS @ 100 MHz, no power report), but did **not** commit the `.tcl` scripts or `.rpt` text reports required to reproduce them (only two 242-byte `.pb` files were present). The results in Section 1 supersede those historical figures with reproducible scripts and full archived text reports for both `N=4` and `N=8`.
