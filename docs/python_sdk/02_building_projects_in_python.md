# 02 — Building Projects in Python

## Creating a Project & Target Profile

All 7 controller targets are harmonized across `snap2motion`, `douloi_compiler`, `verify_project`, and the `s2m` CLI:

`"oem-2t"`, `"oem-2t-512"`, `"cub"`, `"mmc"`, `"imc"`, `"mac"`, `"offline"`

```python
import snap2motion as s2m

project = s2m.Project(
    "WaferStation",
    target="oem-2t",
    sample_rate_hz=1000,
    title="Wafer Station Control",
    bounds=(15, 15, 720, 480),
    network_library="OEM2T_Network.enc",  # Optional distributed RS-232 network include
)
```

## Declaring Axes, Distributed Responders & Named I/O

```python
# Local Master single axis (T1Axis)
elevator = project.add_axis(
    "Elevator",
    channel=1,
    speed=10.0, accel=75.0, decel=75.0,
    counts_per_unit=51200.0,
    microsteps=256,
)

# Multi-axis coordinated group (T2Axis)
xy_stage = project.add_axis_group(
    "XYStage",
    channels=(1, 2),
    speed=50.0, accel=200.0, decel=200.0,
    counts_per_unit=4000.0,
)

# Distributed Responder axis (node 1..15 -> TDistributedT1Axis + auto Responder1 declaration)
remote_z = project.add_axis(
    "RemoteZ",
    channel=1,
    node=1,
    speed=25.0, accel=150.0, decel=150.0,
    counts_per_unit=4000.0,
    microsteps=256,
)

# Local (node=16) and distributed (node=1..15) named I/O
home_lim = project.add_digital_input("HomeLimit", channel=1, node=16, inverted=True)
vacuum_sol = project.add_digital_output("VacuumSolenoid", channel=1, node=16)
vac_sensor = project.add_digital_input("VacuumSensor", channel=2, node=1, inverted=True)
edge_ai = project.add_analog_input("EdgeSensor", channel=1, node=16)
lamp_ao = project.add_analog_output("LampControl", channel=1, node=16)

# Flash-backed persistent variable (TPersistentDouble / TPersistentLongint / TPersistentBoolean)
total_cycles = project.add_persistent_var("TotalCycles", persistent_index=1, var_type="double", initial_value=0.0)
```

## Building Plates & UI Controls

Controls accept either relative `bounds=(x, y, width, height)` (relative to parent plate) or explicit `.DSM` coordinates `top_left=(x1, y1), bottom_right=(x2, y2)`. Colors accept `"#RRGGBB"`, basic names (`"white"`, `"red"`, `"navy"`, `"none"`), or raw Delphi `TColor` integers.

```python
main = project.main_plate
diag = project.add_plate("Diagnostics", "Diagnostics", bounds=(15, 15, 480, 320), bg_color="#F8FAFC")

# Plate-scoped declarations (`defined_data`)
max_travel = main.add_constant("MAX_TRAVEL", 120.0)
cycle_count = main.add_variable("CycleCount", "longint", initial_value=0)
samples = main.add_variable("Samples", "double", is_array=True, lower_bound=0, upper_bound=9)
main.add_type("TStatusRec", "type TStatusRec = record\n  Code: longint;\n  end;")

# Controls
title = main.add_static("Title", "Dual-Axis Controller", bounds=(20, 16, 260, 28), font_size=12, bold=True)
status = main.add_static("StatusBox", "Standby", bounds=(20, 52, 240, 24), bg_color="#FFFFFF")
target_edit = main.add_editor("TargetEditor", "25.0", bounds=(20, 88, 120, 26), text_alignment=2)
recipe_dd = main.add_dropdown("RecipeDropdown", bounds=(155, 88, 140, 26))
log_list = main.add_listbox("EventList", bounds=(20, 128, 280, 120))
go_btn = main.add_button("GoButton", "Move Stage", bounds=(20, 264, 130, 38), bg_color="#16A34A", font_color="#FFFFFF", bold=True)
```

> **Tip**: Use `project.launch_tk(show_coords=True)` (or `s2m ui my_app.py --show-coords`) to inspect live plate-relative `bounds=(x, y, w, h)` and absolute `.DSM` coordinates, measure regions by right-dragging, and click **Copy Coords** while laying out widgets.

## Programmatic Graphical Blocks (`GraphicalBlockBuilder`)

To populate Snap2Motion's visual Blocks editor stream directly from Python:

```python
diag.blocks() \
    .comment("Auto-generated block routine") \
    .add_procedure_stack("ResetCounters") \
    .statement("Main.CycleCount := 0") \
    .if_then("HomeLimit.IsOn", ["VacuumSolenoid.Turn(false)"]) \
    .begin_task_block("Main.Heartbeat")
```

## Validation, Offline Compilation & Format Interoperability

`snap2motion.Project` integrates directly with `dsm_decompiler`, `dsm_tools`, `douloi_compiler`, and `verify_project`:

```python
# Validate Python project declarations & transpiled Pascal
issues = project.validate()
for issue in issues:
    print(issue)

# Cross-platform pure-Python ARMv7E-M Thumb-2 compile (works without Windows standard.inc)
compile_res = project.compile_offline(target="oem-2t", compile_to_flash=True, out_dir="./build_out")
print(f"Data={compile_res.data_used} B, SRAM={compile_res.sram_code_used} B, Flash={compile_res.flash_code_used} B")

# Full multi-stage pre-flight check (Stage 0 SDK + Stage 1 DSM + Stage 2 compiler + optional Stage 3 DLL)
ok, stages = project.verify(target="oem-2t", strict=True, allow_quirks=False, skip_dll=True)

# Export / import across .DSM, JSON, Git-friendly split workspaces, and DouloiProject
project.save_dsm("wafer_station.dsm")
project.save_json("wafer_station.json")
project.export_workspace("./wafer_station_ws")
dp = project.to_douloi_project()

reloaded_dsm = s2m.Project.from_dsm("wafer_station.dsm")
reloaded_json = s2m.Project.from_json("wafer_station.json")
reloaded_ws = s2m.Project.from_workspace("./wafer_station_ws")
reloaded_dp = s2m.Project.from_douloi_project(dp)

# Raw Douloi Pascal output
standard_aut, source_aut = project.generate_pascal(compile_to_flash=True)
```

> **Encoding Note**: `.DSM` files use strict `latin-1` encoding. Keep string literals inside UI captions and `Prompter` messages within Latin-1 / ASCII characters (e.g., use `-` rather than `—`) so `save_dsm()` and `s2m convert` succeed cleanly and match `Snap2Motion.exe`.

## Structuring Python Project Files for `s2m`

The universal loader (`snap2motion/loader.py`) lets you pass any Python project file directly to `s2m ui`, `s2m attach`, `s2m flash`, `s2m compile`, `s2m verify`, `s2m check`, `s2m export-pascal`, `s2m convert`, `s2m split`, `s2m trim`, or `s2m info`.

Auto-discovery checks in order:
1. **Explicit attribute or factory** via `path/to/file.py:attr_name` or `pkg.module:attr_name` (if callable with no required arguments, it is called; if it has a `.project` attribute holding a `Project`, that project is extracted).
2. **Well-known module-level names**: `project`, `PROJECT`, `app_project`, or `bundle` (instance or bundle with `.project`).
3. **Well-known zero-arg factories**: `build_project()`, `create_project()`, `make_project()`, or `get_project()`.
4. **Fallback scan**: Any exported `Project` instance, bundle object with `.project`, or zero-arg callable matching `(build_|create_|make_|get_)*project()` (such as `build_dual_axis_project()` in `snap2motion/examples/dual_axis_multitask_demo.py`).
