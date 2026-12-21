# Snap2Motion Fast-Attach Custom UI Host

A standalone Windows UI application that renders any Snap2Motion `.DSM` (or `.json` / `--split` workspace) project — plates, buttons, static text displays, editors, listboxes, `Prompter`, and `TFile` host file I/O — and communicates directly with `MotionLib32.dll` **without recompiling on every restart**.

## Why It Exists

In `Snap2Motion.exe`, restarting the PC UI recompiles `standard.inc` + network libraries + `source.aut` and re-downloads the image to the controller, which can take minutes on a multi-controller ring.

This custom UI host separates **compilation** from **UI attachment**:

1. **Compile Once & Cache**: Runs `MotionLib32.dll`'s compiler once (with `CompileToFlash` enabled), flashes the controller, queries all UI control variable addresses and button/event task entry points (`VariableAddr` / `TaskAddr` + `WriteOutSymbolTreeToCStringFilename`), and saves them to `<project>.<target>.symcache.json`.
2. **Fast Attach (No Compile) (~1–2 seconds)** & **Re-Attach (Keep Running)**: Loads `<project>.<target>.symcache.json`, connects via `MotionLib32.dll`, batch-pokes all UI control handles + `Prompter`, sets `HostPresent = 1`, displays a live poll-rate/message heartbeat in the status bar, and mirrors every Prompter/log line into `logs/ui_host_YYYY-MM-DD.log`. **Re-Attach (Keep Running)** reconnects without restarting `AutostartAll` / `Main.Setup`.
3. **Offline Simulation Mode (default when disconnected)**: Runs an in-process Douloi Pascal interpreter & cooperative RTOS scheduler (`offline_sim.py` + `sim_parser.py`) directly against the live Tkinter UI and virtual hardware — with interactive digital/analog I/O, virtual axes, live variable editing, auto-simulated limit switches, JSON state snapshots, and an extensible `register_physics_hook()` API. Pass `--no-sim` (or uncheck **Offline Sim**) for static layout preview only.

## Module Architecture

| File | Purpose |
| :--- | :--- |
| `MotionBridge32.cs` / `MotionBridge32.exe` | Tiny 32-bit x86 .NET 4.x bridge process (compiled via built-in `csc.exe /platform:x86`) that loads 32-bit `MotionLib32.dll` and exposes newline-delimited JSON-RPC over stdin/stdout (including single-call batch `poll_mailboxes`). |
| `build_bridge.ps1` | Rebuilds `MotionBridge32.exe` using `C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe`. |
| `bridge_client.py` | Thread-safe Python client for `MotionBridge32.exe`, plus `MockMotionBridge` for offline testing. |
| `symbol_cache.py` | `.symcache.json` persistence, SHA-256 `.DSM` change detection, `SymbolTree.lst` parser, and `compile_project_and_cache_symbols()`. |
| `mailbox_service.py` | Full Snap2Motion shared-memory mailbox dispatcher (UI controls, 2D `TPlate` drawing, `TListBox`, file dialogs, `TFile` host I/O, symbol lookup, and `SetCaption`). |
| `sim_parser.py` | Douloi Pascal AST dataclasses and recursive-descent parser for `OfflineSimulator`. |
| `offline_sim.py` | Cooperative RTOS scheduler, virtual axes/I/O, JSON snapshot export/import, and `register_physics_hook()` extension API. |
| `tk_adapters.py` | Delphi `TColor`/font mapping and Tkinter adapters for `TPlate` (with `tk.Canvas` 2D drawing), `TButton`, `TStatic`, `TEditor`, `TListBox` (full & dropdown), and `Prompter`. |
| `sim_inspector.py` | Non-modal **Sim I/O & Axes** live hardware, axis, variable, task, and snapshot inspector window. |
| `dsm_ui_app.py` | Main Tkinter GUI shell managing project loading, toolbar actions, heartbeat polling, session logging, and Fast-Attach / Re-Attach lifecycles. |

See [docs/05_custom_ui_host.md](../docs/05_custom_ui_host.md) for the complete architecture and mailbox protocol reference, and [docs/06_offline_simulation.md](../docs/06_offline_simulation.md) for the Offline Simulation Mode user guide.

## Quick Start

From the repository root:

```powershell
# Launch the GUI directly (then click "Open .DSM..."):
python s2m.py

# Open a project in Offline Simulation Mode:
python s2m.py ui path\to\project.dsm --target oem-2t

# Open in static Offline Preview Mode (no simulated procedures):
python s2m.py ui path\to\project.dsm --target oem-2t --no-sim

# Open and immediately Fast-Attach (once symcache exists):
python s2m.py ui path\to\project.dsm --target oem-2t --port 0 --auto-attach

# Disable automatic dated session log file (logs/ui_host_YYYY-MM-DD.log):
python s2m.py ui path\to\project.dsm --target oem-2t --no-log-file
```

### First-Time Setup on the Controller PC

1. Launch `python s2m.py ui path\to\project.dsm --target oem-2t`.
2. Ensure **Flash** is checked, select your COM port (or `0` for auto-detect), and click **Compile Once & Cache**.
   - Alternatively, if you already compiled in `Snap2Motion.exe` and exported `SymbolTree.lst`, click **Import SymbolTree...**.
3. On every future restart, click **Fast Attach (No Compile)** (or launch with `--auto-attach`)!
   - Click **Re-Attach (Keep Running)** if the controller is already running from Flash and you only want to reconnect the UI display without restarting `AutostartAll` / `Main.Setup`.
