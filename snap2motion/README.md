# `snap2motion` — Pure-Python SDK for Snap2Motion Projects

Part of the unified [S2Mhelper toolkit](../README.md) (see also the [full documentation index](../docs/)), `snap2motion` is a **zero-dependency Python library** for authoring, simulating, UI-binding, compiling, verifying, flashing, and fast-attaching Snap2Motion controller projects **entirely in Python**.

## Key Capabilities

| Capability | Description |
| :--- | :--- |
| **Pure-Python Project Authoring** | Declare local & distributed Responder axes (`T1Axis`–`T6Axis`, `TDistributedT1Axis`), digital/analog I/O, flash-persistent variables, nested plates, UI controls (`Button`, `StaticText`, `Editor`, `ListBox`, `Dropdown`, `BitmapPart`), plate variables/arrays/constants/types/includes, and visual `GraphicalBlockBuilder` block streams. |
| **Attach Procedures to UI Elements** | Use Python decorators (`@btn.on_click`, `@editor.on_enter_key`, `@listbox.on_double_click`, `@plate.on_setup`, `@plate.on_autostart`, `@plate.on_auto_update_display`, `@plate.procedure`, `@plate.function`, `@project.on_event`) — transpiled automatically to Douloi Object-Based Pascal for hardware compilation and `.DSM` export! Also supports raw Douloi Pascal procedures. |
| **Concurrent Multi-Tasking RTOS** | Run up to 64 concurrent tasks identically to Douloi Pascal (`begin_task`, `abort_task`, `task_present`, `wait_for_task`, `wait_until`, `shutdown_tasks`, `delay`, `yield_task`, `escape`, `escape_code`, `try ... except EscapeError`). |
| **UI Framework Integrations** | Bind any custom UI library (`CustomWidgetBinder` / `CallbackControlAdapter`), PySide6/PyQt6/PyQt5 (`QtWidgetBinder`), or existing Tkinter widgets (`TkWidgetBinder`), or embed `TkProjectFrame`. |
| **Native Tkinter Desktop Host** | Launch `project.launch_tk()` (`TkSnap2MotionApp`) with Cartesian 2D plate canvas drawing, lazy empty-plate materialization, popup tabs, `Prompter`, non-blocking `Confirm Prompts`, thread-safe worker marshalling (`TkMainThreadBridge` / `ThreadSafeTkAdapterProxy`), non-destructive `Treeview` inspector (`TkRuntimeInspector` / `sync_treeview_rows`), live placement coordinate HUD (`show_coords=True` / `--show-coords`), minimal operator mode (`attach_only=True` / `--attach-only`), offline simulator, compile/write, and fast attach. |
| **Compiler, Verifier & Workspace Interop** | Convert in-memory between `snap2motion.Project` and `dsm_tools.DouloiProject` (`to_douloi_project`, `from_douloi_project`, `save_json`, `from_json`, `export_workspace`, `from_workspace`), compile offline to ARMv7E-M Thumb-2 (`compile_offline()`), run multi-stage verification (`verify()` via `snap2motion.verifier`), and load `.py` / `module:factory` / `.dsm` / `.json` / split workspace projects via `load_sdk_project()` / `load_douloi_project()`. |
| **Native Compile & Fast Attach** | Single shared hardware core (`snap2motion.hardware.*`, re-exported by `ui_host/`). Compile & write to Flash/RAM via `MotionLib32.dll` (32-bit Windows `ctypes`, 64-bit Windows `MotionBridge32.exe`, or Linux `libMotionLib32.so`), and **Attach Without Compile** (`keep_running=True` or `False`) using `.symcache.json` / `SymbolTree.lst`, alias handle poking, live RAM hydration, and dirty-flag invalidation. |
| **Bidirectional `.DSM` v1.41 Codec** | Single canonical AST/parser (`dsm_tools.ast`) & codegen (`douloi_compiler.project_codegen`) shared across the entire toolkit. `snap2motion.blocks` re-exports `BlockNode`/`BlockField`/`BlockGap` alongside `GraphicalBlockBuilder`, `snap2motion.dsm_codec` translates in memory with `DouloiProject`, and `snap2motion.codegen` delegates directly to `douloi_compiler.project_codegen`. |

## Quick Start

```python
import snap2motion as s2m

project = s2m.Project("DemoApp", target="oem-2t", sample_rate_hz=1000)
stage = project.add_axis("Stage", channel=1, speed=25.0, accel=100.0, decel=100.0, counts_per_unit=4000.0)
led = project.add_digital_output("ReadyLED", channel=1)

main = project.main_plate
cycles = main.add_variable("Cycles", "longint", initial_value=0)
status = main.add_static("StatusLabel", "Idle", bounds=(20, 20, 220, 26))
move_btn = main.add_button("MoveBtn", "Move to 10 mm", bounds=(20, 60, 140, 36))

@main.procedure
def heartbeat_task() -> None:
    while True:
        led.turn(True)
        s2m.delay(250)
        led.turn(False)
        s2m.delay(250)

@main.on_autostart
def on_autostart() -> None:
    s2m.begin_task(heartbeat_task)

@move_btn.on_click
def move_clicked() -> None:
    status.text = "Moving..."
    stage.move_to(10.0)
    cycles.value += 1
    status.text = f"Done ({cycles.value})"

# Export .DSM, JSON, split workspace, or Douloi Pascal
project.save_dsm("demo_app.dsm")
project.export_workspace("./demo_ws")
standard_aut, source_aut = project.generate_pascal(compile_to_flash=True)

# Cross-platform pure-Python ARM Thumb-2 compile & pre-flight verify
result = project.compile_offline(target="oem-2t", compile_to_flash=True)
ok, stages = project.verify(strict=True, skip_dll=True)

# Run offline in native Tkinter UI (or attach_only=True for minimal operator mode)
project.launch_tk(show_coords=True)

# Or compile once & write to hardware, then fast-attach without compiling:
# session, cache = project.compile_and_write(port=0, cache_path="demo.oem-2t.symcache.json")
# session, summary = project.attach_without_compile("demo.oem-2t.symcache.json", keep_running=True)
```

## Documentation

1. [01 — Getting Started](../docs/python_sdk/01_getting_started.md)
2. [02 — Building Projects in Python](../docs/python_sdk/02_building_projects_in_python.md)
3. [03 — Procedures & Multitasking](../docs/python_sdk/03_procedures_and_multitasking.md)
4. [04 — UI Integrations & Native Tkinter Host](../docs/python_sdk/04_ui_integrations_and_tkinter.md)
5. [05 — Hardware Compilation, Flashing & Attach Without Compile](../docs/python_sdk/05_hardware_compile_and_fast_attach.md)

Also see the core toolkit docs in [../docs/](../docs/) for compiler internals, Douloi Pascal reference, `MotionLib32.dll` quirks, `.DSM` format specification, and the classic `.DSM` UI host.

## Examples & Unified CLI (`s2m` / `python3 -m snap2motion`)

`python3 -m snap2motion` runs `snap2motion.cli` directly (with legacy aliases `validate` → `check` and `export-dsm` → `convert --format dsm`), while `s2m.py` is a thin Layer-4 wrapper that injects the classic `ui_host.dsm_ui_app` runner. The whole repository enforces a strict 5-layer cycle-free DAG tested by `test_9_strict_layered_dag_no_circular_dependencies`:

```bash
# Run all 3 automated test suites (compiler/decompiler, UI host, and 9-group Python SDK suite)
python3 s2m.py test
python3 -m snap2motion test

# Run the dual-axis multi-tasking demo (headless or GUI)
python3 snap2motion/examples/dual_axis_multitask_demo.py --headless-demo
python3 snap2motion/examples/dual_axis_multitask_demo.py

# Run the custom / Qt-compatible UI binder demo
python3 snap2motion/examples/custom_ui_binding_demo.py --headless

# Unified CLI verbs working across .py, module:factory, .dsm, .json, and split workspaces
python3 s2m.py info snap2motion/examples/dual_axis_multitask_demo.py
python3 s2m.py check project.dsm --strict
python3 s2m.py compile snap2motion/examples/dual_axis_multitask_demo.py --target oem-2t --out-dir ./build_out
python3 s2m.py verify snap2motion/examples/dual_axis_multitask_demo.py --target oem-2t --skip-dll
python3 s2m.py export-pascal project.dsm ./out_pascal
python3 s2m.py convert snap2motion/examples/dual_axis_multitask_demo.py demo.dsm
python3 s2m.py split snap2motion/examples/dual_axis_multitask_demo.py ./demo_ws
python3 s2m.py ui snap2motion/examples/dual_axis_multitask_demo.py --show-coords
python3 s2m.py ui project.dsm --attach-only --port 1
python3 s2m.py attach my_app.py --target oem-2t --port 1 --headless
python3 s2m.py flash my_app.py --target oem-2t --port 1
```
