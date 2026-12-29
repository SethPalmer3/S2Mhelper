# Snap2Motion Toolkit (Python SDK, Compiler, Decompiler, Simulator & Fast-Attach UI Host)

A clean-room, zero-dependency Python toolkit for authoring, simulating, compiling, decompiling, verifying, and fast-attaching Douloi Snap2Motion projects — supporting **both** traditional `.DSM` files **and** pure-Python `snap2motion.Project` modules!

- **Pure-Python Project Authoring SDK (`snap2motion/`)**: Build full Snap2Motion projects completely in Python (axes, distributed I/O, plates, buttons/statics/editors/listboxes, Python-to-Douloi-Pascal transpiler, cooperative multi-tasking runtime, Qt/Custom/Tk widget binders, live placement coordinate overlay `--show-coords`, thread-safe Tkinter marshalling, non-destructive `Treeview` inspector, and declarative Fast-Attach hooks).
- **Unified CLI (`s2m.py` / `s2m` / `python3 -m snap2motion`)**: One consistent interface with sub-verbs working across `.py` (`my_app.py` or `path/to/app.py:build_project`), `.DSM`, `.json`, and Git-friendly split workspaces.
- **Douloi Pascal Compiler (`douloi_compiler/`)**: Reimplementation of `Snap2Motion.exe` codegen and `MotionLib32.dll`'s ARMv7E-M Thumb-2 compiler with proactive `[Snap2Motion quirk]` diagnostics and standalone built-in definitions (compiles on Linux/macOS even without Windows `standard.inc`).
- **`.DSM` Decompiler, Validator & Split Workspace (`dsm_tools/`, `dsm_decompiler.py`)**: Bidirectional `.DSM` ↔ JSON ↔ `code/*.pas` workspace conversion backed by the Layer-0 `dsm_tools/ast.py` core, with automatic format validation, auto-repair, and strict round-trip verification.
- **Fast-Attach Custom UI Host & Offline Simulator (`ui_host/`, `snap2motion/ui/`)**: Standalone Tkinter GUI with offline simulation, minimal `--attach-only` operator mode, live `--show-coords` placement HUD, and ~1–2 second Fast-Attach to already-flashed controllers.

---

## Quick Start (`s2m.py`)

Requires Python 3.10+ (standard library + built-in `tkinter`; no pip packages required).

```bash
# Launch the UI Host (no arguments opens the empty GUI directly):
python3 s2m.py

# Open a Python SDK project with live coordinate placement HUD:
python3 s2m.py ui snap2motion/examples/dual_axis_multitask_demo.py --show-coords

# Open a .DSM or .py project in minimal operator attach-only mode:
python3 s2m.py ui project.dsm --attach-only --port 1

# Fast-Attach without compiling (GUI or --headless):
python3 s2m.py attach project.py --target oem-2t --port 1
python3 s2m.py attach project.dsm --cache project.oem-2t.symcache.json --headless

# Compile via MotionLib32 & flash to controller (saves .symcache.json):
python3 s2m.py flash project.py --target oem-2t --port 1

# Pure-Python ARM Thumb-2 compilation (works on .py, .dsm, .json, workspace, .pas, .inc, .enc):
python3 s2m.py compile project.py --target oem-2t --flash --out-dir ./build_out

# Pre-flight verify (SDK + DSM format + compiler/quirks + optional MotionLib32.dll):
python3 s2m.py verify project.py --target oem-2t --strict --skip-dll

# Inspect, validate, export Pascal, convert, split/merge, trim, import symbols, or decrypt:
python3 s2m.py info project.py
python3 s2m.py check project.py --strict
python3 s2m.py export-pascal project.py ./pascal_out --target oem-2t
python3 s2m.py convert project.py project.dsm
python3 s2m.py split project.py ./project_ws
python3 s2m.py merge ./project_ws project.dsm
python3 s2m.py trim project.dsm project_slim.dsm --target oem-2t-512 --flash
python3 s2m.py import-symtree SymbolTree.lst --project project.py --out project.oem-2t.symcache.json
python3 s2m.py decrypt library.enc library.pas

# Run all 3 automated test suites (compiler/decompiler, UI host, and Python SDK):
python3 s2m.py test
```

*(Optional: run `pip install -e .` to invoke `s2m` or `snap2motion` directly.)*

### Unified `s2m` CLI Sub-Verbs

| Sub-verb | Accepts | Purpose |
| :--- | :--- | :--- |
| `ui [project]` | `.py` / `mod:attr`, `.dsm`, `.json`, workspace | Launch Tkinter UI host (`--show-coords`, `--attach-only`, `--attach`, `--run-setup`, `--no-sim`). |
| `attach <project>` | `.py`, `.dsm`, `.json`, workspace | Zero-compile Fast-Attach using `.symcache.json` (`--headless`, `--attach-only`, `--run-setup`). |
| `flash <project>` | `.py`, `.dsm`, `.json`, workspace | Compile via `MotionLib32`, write to device (`--ram` for SRAM), and save `.symcache.json`. |
| `compile <input>` | `.py`, `.dsm`, `.json`, workspace, `.pas`, `.inc`, `.enc` | Pure-Python ARMv7E-M Thumb-2 compilation with standalone firmware builtins. |
| `verify <project>` | `.py`, `.dsm`, `.json`, workspace | Multi-stage verification (SDK + DSM round-trip + compiler/quirks + optional `MotionLib32`). |
| `check <project>` | `.py`, `.dsm`, `.json`, workspace | Validate project structure, Pascal syntax, and round-trip without writing files. |
| `export-pascal <project> <out_dir>` | `.py`, `.dsm`, `.json`, workspace | Generate `standard.aut` and `source.aut`. |
| `convert <input> [output]` | `.py`, `.dsm`, `.json` | Convert `.py` → `.dsm`/`.json` or `.dsm` ↔ `.json` with validation. |
| `split <input> [out_dir]` | `.py`, `.dsm`, `.json` | Export Git-friendly `project.json` + `code/*.pas` workspace. |
| `merge <workspace> [output]` | split workspace | Merge edited `code/*.pas` back into a validated `.DSM`. |
| `trim <input> [output]` | `.py`, `.dsm`, `.json`, workspace | Heuristically remove dead code, unused variables, and empty stubs. |
| `import-symtree <SymbolTree.lst>` | `.lst` | Convert a `MotionLib32` symbol dump into `.symcache.json`. |
| `decrypt <input.enc> [output.pas]` | `.enc` | Decrypt an encrypted Douloi `.enc` library. |
| `info <project>` | `.py`, `.dsm`, `.json`, workspace | Print topology summary (axes, I/O, plates, controls, procedures, Fast-Attach hooks). |
| `test` | — | Run `test_compiler.py`, `test_ui_host.py`, and `test_snap2motion_sdk.py`. |

---

## Documentation Index

### Compiler, Decompiler, `.DSM` Format & UI Host
| Document | Contents |
| :--- | :--- |
| [01 — Compiler Architecture & Internals](docs/01_compiler_architecture.md) | End-to-end compilation pipeline, ARMv7E-M Thumb-2 register map, branch relaxation, and `.enc` cipher. |
| [02 — Douloi Pascal Language Reference](docs/02_douloi_pascal_language.md) | Lexical rules, preprocessor directives, types, statements, RTOS multitasking, and escape codes. |
| [03 — Motor Controller Libraries & Snap2Motion UI](docs/03_libraries_and_ui.md) | Firmware objects (`T1Axis`–`T6Axis`, `Server`, `IsoIo`), `standard.inc`, and network libraries. |
| [04 — Snap2Motion & `MotionLib32.dll` Quirks](docs/04_snap2motion_quirks.md) | Real-world `MotionLib32.dll` ARM bugs, syntax quirks, Flash limits, and compiler warnings. |
| [05 — Fast-Attach Custom PC UI Host](docs/05_custom_ui_host.md) | Tkinter + `MotionBridge32.exe` UI host, 2D plate drawing, `TFile` I/O, and Re-Attach. |
| [06 — Offline Simulation Mode Guide](docs/06_offline_simulation.md) | Offline Douloi Pascal simulator, snapshots, custom physics hooks, and live inspector. |
| [07 — `.DSM` Project Decompiler & Validator](docs/07_dsm_decompiler.md) | CLI & Python API guide, `--split`/`--merge` workspace workflow, and validator reference. |
| [08 — `.DSM` Project File Format Specification](docs/08_dsm_file_format.md) | Exhaustive line-by-line specification for every `.DSM` v1.41 record. |

### Pure-Python Project Authoring SDK (`snap2motion`)
| Document | Contents |
| :--- | :--- |
| [SDK 01 — Getting Started](docs/python_sdk/01_getting_started.md) | Installing, authoring your first Python project, and running offline or on hardware. |
| [SDK 02 — Building Projects in Python](docs/python_sdk/02_building_projects_in_python.md) | Axes, distributed I/O, plates, widgets, constants, and `.DSM`/JSON/workspace export. |
| [SDK 03 — Procedures & Multi-Tasking](docs/python_sdk/03_procedures_and_multitasking.md) | Python-to-Douloi-Pascal transpilation, cooperative scheduler, and `@plate.procedure` / `@on_event`. |
| [SDK 04 — UI Integrations & Tkinter](docs/python_sdk/04_ui_integrations_and_tkinter.md) | Custom/Qt/Tk widget binders, coordinate HUD (`--show-coords`), thread-safe bridge, and inspector. |
| [SDK 05 — Hardware Compile & Fast-Attach](docs/python_sdk/05_hardware_compile_and_fast_attach.md) | Multi-backend `MotionLib32` driver, declarative aliases/hydration, and zero-compile attach. |

---

## Repository Layout

```text
S2Mhelper/
├── s2m.py                           # Layer 4: Thin CLI entrypoint delegating to snap2motion.cli (+ ui_host launcher)
├── dsm_compiler.py                  # Layer 4: Standalone ARM Thumb-2 compiler CLI (delegates to snap2motion.cli)
├── dsm_decompiler.py                # Layer 4: CLI wrapper & re-exports from dsm_tools / dsm_tools.ast
├── verify_project.py                # Layer 4: CLI wrapper & re-exports from snap2motion.verifier
├── pyproject.toml                   # Package metadata (`snap2motion-toolkit` v1.1.0)
├── ui_host/                         # Layer 3: .DSM UI host & offline simulator (re-exports snap2motion core)
│   ├── MotionBridge32.cs / .exe     # 32-bit x86 bridge to MotionLib32.dll
│   ├── dsm_ui_app.py                # Classic .DSM UI host (supports --attach-only)
│   ├── offline_sim.py, sim_parser.py, sim_inspector.py
│   └── bridge_client.py, mailbox_service.py, symbol_cache.py, tk_adapters.py  # thin shims -> snap2motion
├── snap2motion/                     # Layer 2: Canonical Python SDK + shared hardware/UI/CLI/verifier core
│   ├── models.py, controls.py, transpiler.py
│   ├── blocks.py                    # Re-exports dsm_tools.ast block AST + GraphicalBlockBuilder
│   ├── dsm_codec.py                 # In-memory Project <-> dsm_tools.DouloiProject translator
│   ├── codegen.py                   # Delegates Pascal generation to douloi_compiler.project_codegen
│   ├── project.py                   # Project builder (.to_douloi_project, .compile_offline, .verify, .launch_tk)
│   ├── loader.py                    # Universal loader (.py / mod:attr / .dsm / .json / workspace)
│   ├── verifier.py                  # Multi-stage pre-flight verifier & symcache builder (no ui_host deps)
│   ├── cli.py                       # Unified CLI implementation (invoked by s2m.py & `python3 -m snap2motion`)
│   ├── hardware/                    # Single source of truth: dll_client, mailbox, symcache, session, bridge/
│   ├── runtime/                     # Virtual hardware, cooperative task scheduler, Pascal interpreter
│   ├── ui/                          # Headless/Qt/Custom/Tk binders, tk_thread_bridge, tk_inspector, tk_host
│   ├── examples/                    # Runnable SDK example projects
│   └── tests/test_snap2motion_sdk.py
├── douloi_compiler/                 # Layer 0–1: Pure-Python Douloi Pascal -> ARM Thumb-2 compiler & project_codegen
├── dsm_tools/                       # Layer 0–1: ast.py (Layer 0, stdlib-only), validator.py, workspace.py, trimmer.py
├── tests/
│   ├── test_compiler.py
│   └── test_ui_host.py
└── docs/
    ├── 01..08_*.md
    └── python_sdk/01..05_*.md
```

> **Strict 5-Layer Architecture (Cycle-Free DAG)**: `L0 (dsm_tools.ast, douloi_compiler core)` ← `L1 (douloi_compiler.project_codegen, dsm_tools.{validator,workspace,trimmer})` ← `L2 (snap2motion/*)` ← `L3 (ui_host/*)` ← `L4 (s2m.py, dsm_decompiler.py, dsm_compiler.py, verify_project.py)`. Enforced automatically by `test_9_strict_layered_dag_no_circular_dependencies` in [test_snap2motion_sdk.py](snap2motion/tests/test_snap2motion_sdk.py).

---

## Python API Examples

### 1. Author, Verify & Compile a Project in Pure Python

```python
import snap2motion as s2m

project = s2m.Project("MotionApp", target="oem-2t", sample_rate_hz=1000)
stage = project.add_axis("Stage", channel=1, speed=25.0, accel=100.0, decel=100.0, counts_per_unit=4000.0)
main = project.main_plate
status = main.add_static("StatusBox", "Ready", bounds=(20, 20, 200, 24))
go_btn = main.add_button("GoBtn", "Move 10 mm", bounds=(20, 56, 120, 32))

@go_btn.on_click
def move_clicked() -> None:
    status.text = "Moving..."
    stage.move_to(10.0)
    status.text = "Done"

# Cross-platform pure-Python ARM Thumb-2 compile (no vendor DLL required)
res = project.compile_offline(target="oem-2t", compile_to_flash=True)
print(f"SRAM: {res.sram_code_used} B, Data: {res.data_used} B")

# Multi-stage verification & export
ok, stages = project.verify(strict=True, skip_dll=True)
project.save_dsm("motion_app.dsm")

# Launch native Tkinter UI with live coordinate placement HUD
project.launch_tk(show_coords=True)
```

### 2. Load Any Supported Project Format (`snap2motion.loader`)

```python
import snap2motion as s2m

# Works on .py files, path.py:factory specs, .dsm, .json, or split workspace folders
sdk_proj, base_dir, kind = s2m.load_sdk_project("snap2motion/examples/dual_axis_multitask_demo.py")
douloi_proj, _, _, _ = s2m.load_douloi_project("project.dsm")
```

### 3. Direct ARMv7E-M Thumb-2 Compilation (`douloi_compiler`)

```python
from pathlib import Path
from douloi_compiler import DouloiCompiler

comp = DouloiCompiler(
    target="cub",
    search_dirs=[Path(r"C:\Program Files (x86)\Snap2Motion\For_Cub")],
)
comp.compile_source("const ct_Cub=1;\n{$I standard.inc}\n", "standard.aut")
comp.compile_source("""
var Counter: longint;
procedure MainTask;
  begin
  Counter := Counter + 1;
  Delay(100);
  end;
""", "app.pas")
res = comp.finalize()
print(f"SRAM code: {res.sram_code_used} B, Data: {res.data_used} B")
```

> **Windows Note (`MotionBridge32.exe`)**: If you modify `ui_host/MotionBridge32.cs` (synced with `snap2motion/hardware/bridge/MotionBridge32.cs`), rebuild the 32-bit bridge binary with:
> ```powershell
> powershell -ExecutionPolicy Bypass -File ui_host\build_bridge.ps1
> ```
