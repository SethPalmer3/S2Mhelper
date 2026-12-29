# 01 — Getting Started

## Requirements

- **Python 3.10+** (standard library only — zero third-party packages required)
- **Tkinter** (bundled with standard Python installers on Windows/macOS; `python3-tk` on Debian/Ubuntu) for the native GUI host
- **Optional (hardware compilation/flashing)**:
  - **Windows (32-bit Python)**: Uses `For_<Target>\MotionLib32.dll` directly in-process via `ctypes.WinDLL`.
  - **Windows (64-bit Python)**: Uses the prebuilt `ui_host/MotionBridge32.exe` (or auto-builds `snap2motion/hardware/bridge/MotionBridge32.exe` via Windows' built-in `.NET Framework 4.x` `csc.exe /platform:x86`).
  - **Linux/macOS**:
    - Pure-Python `douloi_compiler` compiles `.py`, `.dsm`, `.json`, and split workspaces to ARMv7E-M Thumb-2 standalone with built-in `standard.inc` fallback definitions (no Windows install required).
    - `PosixSharedLibMotionDll` can also load a locally built `src/build/libMotionLib32.so` if present.

## Installation

Install in editable mode from the `S2Mhelper/` repository root:

```bash
pip install -e .
```

This installs both `s2m` and `snap2motion` console scripts (both pointing to `s2m:main`).

Or run directly from `S2Mhelper/` without installing:

```bash
# Run all 3 automated test suites (compiler/decompiler, UI host, and 8-group Python SDK suite)
python3 s2m.py test

# Or invoke via module entrypoint (delegates to s2m.py with legacy aliases)
python3 -m snap2motion test
```

## Library Architecture Inside `S2Mhelper`

`snap2motion/` is the single canonical home for the Python SDK as well as the shared hardware, mailbox, symbol-cache, and Tkinter adapter core (re-exported by `ui_host/` for legacy imports):

```text
S2Mhelper/
├── s2m.py                  # Unified CLI (ui, attach, flash, verify, compile, convert, split, merge, check, trim, ...)
├── verify_project.py       # Multi-stage verifier (Stage 0 SDK + Stage 1 DSM + Stage 2 compiler + Stage 3 MotionLib32)
├── dsm_compiler.py         # Standalone ARM Thumb-2 compiler CLI (.py, .dsm, .json, workspace, .pas, .inc, .enc)
├── dsm_decompiler.py       # .DSM v1.41 parser/serializer & JSON codec
├── douloi_compiler/        # Pure-Python Douloi Pascal -> ARMv7E-M Thumb-2 compiler (with standalone builtins)
├── dsm_tools/              # validator.py, workspace.py (--split/--merge), trimmer.py
├── ui_host/                # Classic .DSM UI host, offline_sim.py, sim_inspector.py, MotionBridge32.exe, thin shims
└── snap2motion/
    ├── models.py           # TargetProfile (7 targets), Axis/AxisGroup, I/O, PersistentVar, PlateVariable, Ref, Static, loop
    ├── blocks.py           # .DSM v1.41 graphical BlockNode/BlockField models & GraphicalBlockBuilder
    ├── controls.py         # Plate, Button, StaticText, Editor, ListBox, Dropdown, BitmapPart, Prompter, HostFileProxy
    ├── transpiler.py       # Python AST -> Douloi Object-Based Pascal transpiler
    ├── dsm_codec.py        # Bidirectional .DSM v1.41 serializer & parser
    ├── codegen.py          # standard.aut & source.aut generator (incl. OnEventDispatcher & AutostartAll)
    ├── project.py          # Top-level Project builder & interop facade (compile_offline, verify, launch_tk, ...)
    ├── loader.py           # Universal loader (.py / module:attr / .dsm / .json / split workspace)
    ├── runtime/
    │   ├── virtual_hw.py   # Virtual axes, I/O, persistent vars, physics hooks & JSON snapshots
    │   ├── scheduler.py    # 64-slot cooperative RTOS TaskScheduler (turn-baton threads, generators, coroutines)
    │   ├── pascal_interp.py# Douloi Pascal interpreter for inline/imported Pascal procedures
    │   └── engine.py       # ProjectRuntime tying Project + virtual hardware + scheduler + UI adapters
    ├── hardware/
    │   ├── dll_client.py   # DirectCtypesMotionDll, Bridge32MotionDll, PosixSharedLibMotionDll, MockMotionDll
    │   ├── mailbox.py      # Shared-memory mailbox dispatcher (0x00..0xE9), TFile host I/O, confirm_prompts
    │   ├── symcache.py     # Unified SymbolCache (.symcache.json), SymbolTree.lst parser & compile helper
    │   ├── session.py      # compile_and_write_project, attach_project_without_compile, HardwareSession
    │   └── bridge/         # MotionBridge32.cs & build_bridge.ps1
    └── ui/
        ├── base.py         # HeadlessControlAdapter & HeadlessUIHost
        ├── integrations.py # CallbackControlAdapter, CustomWidgetBinder, QtWidgetBinder
        ├── tk_widgets.py   # Tkinter adapters (incl. lazy 2D TkPlateAdapter & coordinate HUD helpers)
        ├── tk_thread_bridge.py # TkMainThreadBridge & ThreadSafeTkAdapterProxy
        ├── tk_inspector.py # Non-destructive Treeview TkRuntimeInspector & sync_treeview_rows
        └── tk_host.py      # TkProjectFrame & TkSnap2MotionApp (incl. --show-coords & --attach-only)
```

## Universal Project Loader & CLI Workflows

Every `s2m` project verb accepts **any** of:
- A Python file (`my_app.py`)
- An explicit Python attribute or factory (`path/to/app.py:build_app` or `my_pkg.app:PROJECT`)
- A `.dsm` file (`project.dsm`)
- A decompiled `.json` file (`project.json`)
- A split workspace directory (`project_ws/` containing `project.json` + `code/*.pas`)

```bash
python3 s2m.py info snap2motion/examples/dual_axis_multitask_demo.py
python3 s2m.py check snap2motion/examples/dual_axis_multitask_demo.py --strict
python3 s2m.py compile snap2motion/examples/dual_axis_multitask_demo.py --target oem-2t --out-dir ./build_out
python3 s2m.py verify snap2motion/examples/dual_axis_multitask_demo.py --target oem-2t --skip-dll
python3 s2m.py convert snap2motion/examples/dual_axis_multitask_demo.py demo.dsm
python3 s2m.py split snap2motion/examples/dual_axis_multitask_demo.py ./demo_ws
python3 s2m.py ui snap2motion/examples/dual_axis_multitask_demo.py --show-coords
```

## Choosing a Workflow

1. **Author in Python, test offline**: Build a `Project`, attach Python procedures, and test via `project.create_runtime()` (headless) or `project.launch_tk()` / `s2m ui my_app.py` (GUI).
2. **Compile & verify cross-platform without hardware**: Call `project.compile_offline()` or `project.verify(skip_dll=True)` (or `s2m compile` / `s2m verify`) on Linux, macOS, or Windows.
3. **Export to `Snap2Motion.exe` or Git workspaces**: Call `project.save_dsm("my_app.dsm")`, `project.save_json("my_app.json")`, or `project.export_workspace("./my_app_ws")`.
4. **Import existing `.DSM` projects**: Call `project = s2m.Project.from_dsm("project.dsm")` (or `s2m.load_sdk_project("project.dsm")`) to inspect, validate, simulate, bind to a custom UI, or fast-attach.
5. **Deploy to hardware**: Run `s2m flash my_app.py --target oem-2t --port 0` (or `project.compile_and_write(...)`) once, then reconnect in ~1–2 seconds using `s2m attach my_app.py --port 0` (add `--attach-only` for a minimal operator view).
