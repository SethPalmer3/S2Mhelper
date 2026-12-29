# Snap2Motion Fast-Attach Custom UI Host

A standalone desktop UI host that renders any Snap2Motion `.DSM`, `.json`, `--split` workspace, **or pure-Python `snap2motion.Project`** — plates, buttons, static text displays, editors, listboxes, `Prompter`, and `TFile` host file I/O — and communicates directly with `MotionLib32.dll` **without recompiling on every restart**.

## Why It Exists

In `Snap2Motion.exe`, restarting the PC UI recompiles `standard.inc` + network libraries + `source.aut` and re-downloads the image to the controller, which can take minutes on a multi-controller ring.

This UI host separates **compilation** from **UI attachment**:

1. **Compile Once & Cache (`s2m flash`)**: Runs `MotionLib32.dll`'s compiler once (with `CompileToFlash` enabled), flashes the controller, queries all UI control variable addresses and button/event task entry points (`VariableAddr` / `TaskAddr` + `WriteOutSymbolTreeToCStringFilename`), and saves them to `<project>.<target>.symcache.json`.
2. **Fast Attach (No Compile) (~1–2 seconds)** & **Re-Attach (Keep Running)**: Loads `<project>.<target>.symcache.json`, connects via `MotionLib32.dll`, batch-pokes all UI control handles + `Prompter`, sets `HostPresent = 1`, displays a live poll-rate/message heartbeat in the status bar, and mirrors every Prompter/log line into `logs/ui_host_YYYY-MM-DD.log`. **Re-Attach (Keep Running)** reconnects without restarting `AutostartAll` / `Main.Setup`.
3. **Offline Simulation Mode (default when disconnected)**: Runs an in-process Douloi Pascal interpreter & cooperative RTOS scheduler (`offline_sim.py` + `sim_parser.py` for `.DSM` projects, or `snap2motion.runtime.ProjectRuntime` for Python SDK projects) directly against the live Tkinter UI and virtual hardware. Pass `--no-sim` for static layout preview only.

## Two Tkinter UI Hosts (`Snap2MotionUIApp` vs `TkSnap2MotionApp`)

The unified `s2m ui` command automatically picks the right host based on your inputs:

| Host | Module | Used When | Key Extras |
| :--- | :--- | :--- | :--- |
| **`Snap2MotionUIApp`** | `ui_host/dsm_ui_app.py` | No project arg (empty window), or `.dsm`/`.json`/workspace without SDK-only flags | `OfflineSimulator`, `SimInspectorWindow` (snapshots, physics hooks), **Re-Attach (Keep Running)**, and `--attach-only`. |
| **`TkSnap2MotionApp`** | `snap2motion/ui/tk_host.py` | `.py` / `module:factory` projects, or whenever `--show-coords`, `--run-setup`, or `--cache` is passed | `ProjectRuntime`, thread-safe `TkMainThreadBridge`, non-destructive `TkRuntimeInspector` (live filter, scroll/selection preservation), `--show-coords` coordinate HUD & drag-box ruler, non-blocking **Confirm Prompts**, and `--attach-only`. |

Both hosts support `--attach-only` minimal operator mode, which hides debug/compile/inspector controls and displays only **Attach**, **Port**, **Disconnect**, the **Plates** notebook, and the **Prompter** log.

## Module Architecture

Shared hardware, mailbox, symbol cache, and Tkinter adapter implementations live once in **`snap2motion/`**; the corresponding `ui_host/` modules are thin backwards-compatible re-export shims:

| File | Purpose |
| :--- | :--- |
| `MotionBridge32.cs` / `MotionBridge32.exe` | 32-bit x86 .NET 4.x bridge process (compiled via built-in `csc.exe /platform:x86`) exposing 36 verified `MotionLib32.dll` exports over JSON-RPC (synced with `snap2motion/hardware/bridge/MotionBridge32.cs`). Includes `batch_peek_words` and full `--selftest` layout fields. |
| `build_bridge.ps1` | Rebuilds `MotionBridge32.exe` using `C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe`. |
| `bridge_client.py` | Thin re-export shim → `snap2motion.hardware.dll_client` (`MotionBridgeClient`, `MockMotionBridge`, `find_motion_dll`, `ensure_bridge_exe`). |
| `symbol_cache.py` | Thin re-export shim → `snap2motion.hardware.symcache` (`SymbolCache`, `parse_symbol_tree_text`, `collect_project_symbol_paths`, `compile_project_and_cache_symbols`). |
| `mailbox_service.py` | Thin re-export shim → `snap2motion.hardware.mailbox` (`MailboxDispatcher`, `HostFileHandle`, `PendingPromptAck`, `UIControlAdapter`). |
| `tk_adapters.py` | Thin re-export shim → `snap2motion.ui.tk_widgets` & `snap2motion.models` (`TkPlateAdapter` with lazy `on_materialize`, `TkButtonAdapter`, `TkStaticAdapter`, `TkEditorAdapter`, `TkListBoxAdapter`, `TkComboBoxAdapter`, `TkPrompterAdapter`, `delphi_color_to_hex`, coordinate helpers). |
| `sim_parser.py` | Douloi Pascal AST dataclasses and recursive-descent parser for `OfflineSimulator`. |
| `offline_sim.py` | Cooperative RTOS scheduler, virtual axes/I/O, JSON snapshot export/import, and `register_physics_hook()` extension API. |
| `sim_inspector.py` | Non-modal **Sim I/O & Axes** live hardware, axis, variable, task, and snapshot inspector window. |
| `dsm_ui_app.py` | Main Tkinter `.DSM` GUI shell managing project loading, toolbar actions, `--attach-only`, heartbeat polling, session logging, and Fast-Attach / Re-Attach lifecycles. |

See [docs/05_custom_ui_host.md](../docs/05_custom_ui_host.md) for the complete architecture and mailbox protocol reference, [docs/06_offline_simulation.md](../docs/06_offline_simulation.md) for Offline Simulation Mode, and [docs/python_sdk/04_ui_integrations_and_tkinter.md](../docs/python_sdk/04_ui_integrations_and_tkinter.md) for `TkSnap2MotionApp`, `--show-coords`, and thread-safe Tkinter integration.

## Quick Start

From the repository root:

```bash
# Launch the GUI directly (then click "Open .DSM..."):
python3 s2m.py

# Open a .DSM / .json / workspace project in Offline Simulation Mode:
python3 s2m.py ui path/to/project.dsm --target oem-2t

# Open a Python SDK project with live placement coordinate HUD:
python3 s2m.py ui snap2motion/examples/dual_axis_multitask_demo.py --show-coords

# Minimal operator attach-only UI (Attach / Disconnect / Port / Plates / Prompter):
python3 s2m.py ui path/to/project.dsm --attach-only --port 1

# Fast-Attach directly (GUI or headless):
python3 s2m.py attach path/to/project.dsm --target oem-2t --port 0
python3 s2m.py attach path/to/project.py --target oem-2t --port 0 --headless

# Compile once via MotionLib32 & flash controller (saves .symcache.json):
python3 s2m.py flash path/to/project.py --target oem-2t --port 0

# Static Offline Preview Mode (no simulated procedures) / disable session logs:
python3 s2m.py ui path/to/project.dsm --target oem-2t --no-sim --no-log-file
```

### First-Time Setup on the Controller PC

1. Run `python3 s2m.py flash path/to/project.dsm --target oem-2t --port 0` (or launch `s2m ui`, ensure **Flash** is checked, and click **Compile Once & Cache** / **Compile & Write**).
   - Alternatively, if you already compiled in `Snap2Motion.exe` and exported `SymbolTree.lst`, run `python3 s2m.py import-symtree SymbolTree.lst --project project.dsm --out project.oem-2t.symcache.json` (or click **Import SymbolTree...**).
2. On every future restart, run `python3 s2m.py attach path/to/project.dsm --port 0` (add `--attach-only` for a minimal operator view), or click **Fast Attach (No Compile)** / **Re-Attach (Keep Running)**.
