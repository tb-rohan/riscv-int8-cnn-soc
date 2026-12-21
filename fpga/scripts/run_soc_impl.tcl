# Non-project batch Vivado 2026.1 synthesis & implementation script (GS-06)
# Usage:
#   vivado -mode batch -nojournal -nolog -source fpga/scripts/run_soc_impl.tcl -tclargs <array_n: 4|8> <mode: ooc|board> [period_ns]
#
# Targets AMD Artix-7 xc7a100tcsg324-1 (Digilent Nexys A7-100T).

set array_n   [expr {[llength $argv] >= 1 ? [lindex $argv 0] : 4}]
set mode      [expr {[llength $argv] >= 2 ? [lindex $argv 1] : "ooc"}]
set period_ns [expr {[llength $argv] >= 3 ? [lindex $argv 2] : 10.000}]

set part      "xc7a100tcsg324-1"
set tag       "soc_n${array_n}_${mode}"
set repo_root [file normalize [file join [file dirname [info script]] .. ..]]
cd $repo_root
set rpt_dir   "fpga/reports/$tag"
file mkdir $rpt_dir

# Keep peak memory comfortable on 7.3 GB host
set_param general.maxThreads 4

puts "=== Vivado GS-06 Run: tag=$tag array_n=$array_n mode=$mode period=${period_ns}ns part=$part ==="

# Use relative paths so parent directory spaces never trip Vivado file parsers
set rtl_files [list \
  "rtl/core/riscv_pkg.sv" \
  "rtl/core/alu.sv" \
  "rtl/core/regfile.sv" \
  "rtl/core/imm_gen.sv" \
  "rtl/core/decoder.sv" \
  "rtl/core/branch_unit.sv" \
  "rtl/core/forwarding_unit.sv" \
  "rtl/core/hazard_unit.sv" \
  "rtl/core/pipe_reg_if_id.sv" \
  "rtl/core/pipe_reg_id_ex.sv" \
  "rtl/core/pipe_reg_ex_mem.sv" \
  "rtl/core/pipe_reg_mem_wb.sv" \
  "rtl/core/load_store_unit.sv" \
  "rtl/core/rv32i_core.sv" \
  "rtl/memory/ram_sync.sv" \
  "rtl/memory/imem.sv" \
  "rtl/memory/dmem.sv" \
  "rtl/peripherals/host_interface.sv" \
  "rtl/peripherals/timer.sv" \
  "rtl/peripherals/uart_lite.sv" \
  "rtl/peripherals/soc_dma.sv" \
  "rtl/interconnect/bus_interconnect.sv" \
  "rtl/accelerator/cnn_pkg.sv" \
  "rtl/accelerator/pe.sv" \
  "rtl/accelerator/pe_array.sv" \
  "rtl/accelerator/post_proc.sv" \
  "rtl/accelerator/mem_ctrl.sv" \
  "rtl/accelerator/ctrl_unit.sv" \
  "rtl/accelerator/accel_perf_mon.sv" \
  "rtl/accelerator/accel_top.sv" \
  "rtl/accelerator/accel_adapter.sv" \
  "rtl/soc/riscv_cnn_soc_top.sv" \
]

if {$mode eq "board"} {
  lappend rtl_files "rtl/soc/riscv_cnn_soc_fpga_top.sv"
  set top_mod "riscv_cnn_soc_fpga_top"
  set xdc_file "fpga/constraints/riscv_cnn_soc_nexys_a7.xdc"
  set synth_extra [list -generic IMEM_INIT_FILE=software/asm/soc_cnn_inference.hex]
} else {
  set top_mod "riscv_cnn_soc_top"
  set xdc_file "fpga/constraints/clock.xdc"
  set synth_extra [list -mode out_of_context]
}

foreach f $rtl_files {
  read_verilog -sv $f
}
read_xdc $xdc_file

synth_design -top $top_mod -part $part -verilog_define "CNN_ARRAY_N=${array_n}" -verilog_define "SYNTHESIS=1" {*}$synth_extra
if {$period_ns != 10.000 && $mode eq "ooc"} {
  create_clock -period $period_ns -name clk [get_ports clk]
}

report_utilization -file "$rpt_dir/synth_utilization.rpt"
report_timing_summary -file "$rpt_dir/synth_timing_summary.rpt"
report_timing -max_paths 5 -sort_by slack -file "$rpt_dir/synth_max_paths.rpt"

set latch_cells [get_cells -hier -filter {PRIMITIVE_SUBGROUP == latch}]
set fp [open "$rpt_dir/synth_latches.rpt" w]
puts $fp "Inferred latch count: [llength $latch_cells]"
foreach c $latch_cells { puts $fp $c }
close $fp

opt_design
place_design
phys_opt_design
route_design

report_utilization -file "$rpt_dir/post_route_utilization.rpt"
report_timing_summary -file "$rpt_dir/post_route_timing_summary.rpt"
report_timing -max_paths 5 -sort_by slack -file "$rpt_dir/post_route_max_paths.rpt"
report_route_status -file "$rpt_dir/post_route_status.rpt"
report_power -file "$rpt_dir/post_route_power.rpt"
report_drc -file "$rpt_dir/post_route_drc.rpt"

set wns [get_property SLACK [get_timing_paths -max_paths 1 -nworst 1 -setup]]
set whs [get_property SLACK [get_timing_paths -max_paths 1 -nworst 1 -hold]]
set fmax [expr {$period_ns - $wns > 0 ? 1000.0 / ($period_ns - $wns) : 0.0}]
set fp [open "$rpt_dir/summary.txt" w]
puts $fp "tag=$tag"
puts $fp "array_n=$array_n"
puts $fp "mode=$mode"
puts $fp "part=$part"
puts $fp "target_period_ns=$period_ns"
puts $fp "post_route_wns_ns=$wns"
puts $fp "post_route_whs_ns=$whs"
puts $fp "estimated_fmax_mhz=[format %.2f $fmax]"
puts $fp "latch_count=[llength $latch_cells]"
close $fp

puts "=== DONE $tag: WNS=${wns}ns WHS=${whs}ns Fmax=[format %.2f $fmax]MHz latches=[llength $latch_cells] ==="
exit 0
