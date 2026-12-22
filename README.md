# Snap2Motion Toolkit (Python Compiler, Decompiler, Offline Simulator & Fast-Attach UI Host)

A clean-room, zero-dependency Python toolkit for working with Douloi Snap2Motion `.DSM` projects and Douloi Pascal:

- **Unified CLI (`s2m.py`)**: One simple interface to launch the UI, simulate offline, verify projects, compile to ARMv7E-M Thumb-2, convert `.DSM` ↔ JSON, split/merge Git-friendly `.pas` workspaces, decrypt `.enc` libraries, and run tests.
- **Douloi Pascal Compiler (`douloi_compiler/`)**: Reimplementation of `Snap2Motion.exe` codegen and `MotionLib32.dll`'s ARMv7E-M Thumb-2 compiler with proactive `[Snap2Motion quirk]` diagnostics.
- **`.DSM` Decompiler, Validator & Split Workspace (`dsm_decompiler.py`, `dsm_tools/`)**: Bidirectional `.DSM` ↔ JSON ↔ `code/*.pas` workspace conversion with automatic format validation, auto-repair, and strict round-trip verification.
- **Fast-Attach Custom UI Host & Offline Simulator (`ui_host/`)**: Standalone Tkinter GUI that runs `.DSM` projects offline (with virtual axes, digital/analog I/O, live inspector, snapshots, and custom physics hooks) and attaches to real controllers in ~1–2 seconds without recompiling.

---

## Quick Start (`s2m.py`)

Requires Python 3.10+ (standard library + built-in `tkinter`; no pip packages required).

```powershell
# Launch the UI Host & Offline Simulator (no arguments opens the GUI directly):
python s2m.py

# Open a .DSM project, .json file, or --split workspace folder in Offline Simulation Mode:
python s2m.py ui path\to\project.dsm --target oem-2t

# Pre-flight verify a project (DSM format + Python compiler/quirks + real MotionLib32.dll) & refresh symcache:
python s2m.py verify path\to\project.dsm --target oem-2t --strict --save-cache

# Compile a .DSM, .json, .pas, .inc, or .enc file to ARM Thumb-2:
python s2m.py compile "C:\Program Files (x86)\Snap2Motion\For_Cub\Resources\Examples\Blocks\LED Chase.dsm" `
    --target cub --out-dir .\build_led_chase

# Split a .DSM into a Git-friendly folder (project.json + per-plate code/*.pas):
python s2m.py split path\to\project.dsm .\project_ws

# Merge edited code/*.pas files back into a validated .DSM:
python s2m.py merge .\project_ws path\to\project.dsm

# Convert .DSM <-> .json, validate without writing, trim bloat, or decrypt a .enc library:
python s2m.py convert path\to\project.dsm path\to\project.json
python s2m.py check path\to\project.dsm --strict
python s2m.py trim path\to\project.dsm path\to\project_slim.dsm --target oem-2t-512 --flash
python s2m.py decrypt path\to\library.enc .\library.pas

# Run the complete automated test suite:
python s2m.py test
```

*(Optional: run `pip install -e .` to invoke `s2m` directly instead of `python s2m.py`.)*

---

## Documentation Index

| Document | Contents |
| :--- | :--- |
| [01 — Compiler Architecture & Internals](docs/01_compiler_architecture.md) | End-to-end compilation pipeline, Python package architecture, internal data types (`DouloiType`, `DRef`, `Symbol`, `Scope`, `AsmItem`, `TargetProfile`), ARMv7E-M Thumb-2 register map & calling convention, multi-pass branch relaxation, memory layout, and `.enc` decryption cipher. |
| [02 — Douloi Pascal Language Reference](docs/02_douloi_pascal_language.md) | Complete Douloi Pascal reference: lexical rules, preprocessor directives (`{$IFDEF}`, `{$IF}`, `{$I}`, `{$F}`, `{$C}`, `{$E+/-}`), primitive & composite data types, `const`/`type`/`var`/`record`/`object`/`procedure`/`function` syntax, statements, expressions, RTOS multitasking, and escape codes. |
| [03 — Motor Controller Libraries & Snap2Motion UI](docs/03_libraries_and_ui.md) | Motion control firmware objects (`T1Axis`–`T6Axis`, `T2Vector`–`T6Vector`, `Server`, `IsoIo`), target support libraries (`standard.inc` for Cub/OEM-2T/IMC/MMC/MAC), Modbus & distributed RS232/SmartMotor `.enc` network libraries, and the Snap2Motion Console UI & Graphical Block programming model. |
| [04 — Snap2Motion & `MotionLib32.dll` Quirks](docs/04_snap2motion_quirks.md) | Catalog of real-world `MotionLib32.dll` ARM bugs (Error `31034`, `"Unexpected Area 1/2"`, strict `var` parameter type identity), Douloi Pascal syntax/preprocessor quirks, `Snap2Motion.exe` codegen quirks, distributed axis collisions (Escape Code `31`), the OEM-2T Rev F 104 KB Flash limit, and `[Snap2Motion quirk]` compiler warnings. |
| [05 — Fast-Attach Custom PC UI Host](docs/05_custom_ui_host.md) | Standalone Tkinter + 32-bit `MotionBridge32.exe` UI host for rendering any `.DSM` project (2D plate drawing, dropdown listboxes, `Prompter`, `TFile` I/O, automatic session log files, live hardware heartbeat, and one-click **Re-Attach (Keep Running)**) and attaching to already-flashed controllers in ~1–2 seconds. |
| [06 — Offline Simulation Mode Guide](docs/06_offline_simulation.md) | How to run, interact with, and debug `.DSM` projects completely offline using the in-process Douloi Pascal simulator, cooperative RTOS scheduler, auto-simulated limit switches, save/load snapshots, extensible custom physics hooks (`register_physics_hook`), and live **Sim I/O & Axes / Variables** inspector. |
| [07 — `.DSM` Project Decompiler & Validator](docs/07_dsm_decompiler.md) | CLI & Python API guide, Git-friendly `--split`/`--merge` `.pas` workspace workflow, one-command `verify_project.py` pre-flight verifier, modular `dsm_tools/` architecture, and full reference for the structural & Douloi Pascal validator and auto-fixer. |
| [08 — `.DSM` Project File Format Specification](docs/08_dsm_file_format.md) | Exhaustive line-by-line reference for every `.DSM` element (including binary-verified distributed Responder `TAxisGroup` / `TNamedIO` wire encoding, `TControl*`, `TBitmapPart`, `TUser*`, graphical `BlockNode`/`TBlock_OnEvent`/`BlockField`/`BlockGap`, and `ProjectFooter`) and how each field affects rendering, codegen, and runtime behavior. |

---

## Repository Layout

```text
snap2motion_compiler/
├── s2m.py                           # Unified end-user CLI entrypoint (ui/verify/compile/convert/split/merge/check/trim/decrypt/test)
├── pyproject.toml                   # Package metadata & `s2m` console script entry point
├── dsm_compiler.py                  # Standalone ARM Thumb-2 compiler CLI
├── dsm_decompiler.py                # Core .DSM/.JSON AST, parser & serializer (re-exports dsm_tools)
├── verify_project.py                # 3-stage pre-flight verifier & Fast-Attach symbol-cache builder
├── dsm_tools/
│   ├── validator.py                 # Structural & Douloi Pascal validator + auto-fixer
│   ├── workspace.py                 # Git-friendly --split / --merge (.json + code/*.pas)
│   └── trimmer.py                   # Heuristic .DSM code-size & dead-code trimmer
├── douloi_compiler/
│   ├── enc.py                       # .enc hex stream cipher ({$E+}/{$E-})
│   ├── lexer.py                     # Douloi Pascal lexer & live preprocessor
│   ├── symbols.py                   # Type system, scopes, RAM allocator & firmware registry
│   ├── arm_thumb2.py                # ARMv7E-M Thumb-2 assembler & branch relaxer
│   ├── compiler.py                  # Single-pass recursive-descent Pascal compiler
│   └── project_codegen.py           # .DSM DouloiProject -> standard.aut & source.aut
├── ui_host/
│   ├── MotionBridge32.cs / .exe     # 32-bit x86 bridge to MotionLib32.dll
│   ├── build_bridge.ps1             # Rebuilds MotionBridge32.exe with built-in .NET csc.exe
│   ├── bridge_client.py             # JSON-RPC client & MockMotionBridge
│   ├── symbol_cache.py              # .symcache.json & SymbolTree.lst parser
│   ├── mailbox_service.py           # Shared-memory mailbox & TFile dispatcher
│   ├── sim_parser.py                # Douloi Pascal AST & parser for OfflineSimulator
│   ├── offline_sim.py               # Cooperative RTOS, virtual hardware, snapshots & physics hooks
│   ├── tk_adapters.py               # Delphi colors/fonts & Tkinter control adapters
│   ├── sim_inspector.py             # Live Sim I/O, Axes, Variables, Tasks & Snapshot window
│   ├── dsm_ui_app.py                # Tkinter .DSM UI host & Fast-Attach / Re-Attach lifecycle
│   └── README.md                    # UI host quick reference
├── tests/
│   ├── test_compiler.py             # Compiler, decompiler, validator, split/merge & CLI tests
│   └── test_ui_host.py              # Bridge, mailbox, drawing, OfflineSimulator & Re-Attach tests
└── docs/
    ├── 01_compiler_architecture.md
    ├── 02_douloi_pascal_language.md
    ├── 03_libraries_and_ui.md
    ├── 04_snap2motion_quirks.md
    ├── 05_custom_ui_host.md
    ├── 06_offline_simulation.md
    ├── 07_dsm_decompiler.md
    └── 08_dsm_file_format.md
```

---

## Python API Example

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
