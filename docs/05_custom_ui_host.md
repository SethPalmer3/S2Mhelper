# 05 — Fast-Attach Custom PC UI Host (`ui_host`)

This document describes the standalone custom PC UI host (`ui_host/` + `snap2motion/ui/`), which renders any Snap2Motion `.DSM`, `.json`, split workspace, **or pure-Python `snap2motion.Project`** and communicates directly with `MotionLib32.dll` **without recompiling on every restart**.

---

## 1. Motivation: Eliminating Multi-Minute Restarts

When `Snap2Motion.exe` launches a project connected to hardware (such as an OEM-2T master with three RS-232 ring responders), it always recompiles `standard.inc`, `OEM2T_Network.enc` (*"Compiling Master...."*), and `source.aut` from scratch and re-downloads the image to the controller. It does this primarily to rebuild `MotionLib32.dll`'s in-memory symbol table so the PC knows the controller RAM/Flash addresses of every UI control and button event task.

The Custom UI Host decouples **compilation** from **UI attachment**:

| Workflow | `Snap2Motion.exe` | Custom UI Host (`ui_host`) |
| :--- | :--- | :--- |
| **First flash / after `.DSM` edits** | Compiles & downloads full image (minutes) | **Compile Once & Cache**: compiles once via `MotionLib32.dll` (`CompileToFlash`) and saves exact addresses to `<project>.<target>.symcache.json` |
| **Every subsequent restart** | Recompiles & re-downloads again (minutes) | **Fast Attach (No Compile)** (~1–2 seconds): loads `.symcache.json`, connects to the controller, batch-pokes UI handles, sets `HostPresent = 1`, and starts the mailbox loop |
| **Reconnect to running Flash app** | Forces full recompile & reset | Click **Re-Attach (Keep Running)** (or uncheck **Run Setup** + **Fast Attach**) to reconnect/re-poke UI handles and set `HostPresent = 1` without restarting `AutostartAll` / `Main.Setup` |
| **No controller attached** | Simulation compile still runs | **Offline Simulation Mode**: renders all `.DSM` plates/controls immediately AND executes Douloi Pascal button/event procedures, background tasks (`AutoSetup` / `AutoUpdateDisplay`), `TPlate` 2D drawing, `TFile` I/O, and virtual axes/I/O live in Python |

---

## 2. Architecture

### Why `MotionBridge32.exe` Exists

`MotionLib32.dll` (in `For_OEM-2T/`, `For_Cub/`, `For_MMC/`, `For_IMC/`) is a **32-bit x86** native DLL (`stdcall` exports), whereas modern Python installations on Windows are typically **64-bit x64** and cannot load 32-bit DLLs in-process.

To keep the UI host zero-dependency and compatible with standard 64-bit Python + `tkinter`, `ui_host/` splits cleanly into two layers:

```text
┌─────────────────────────────────────────────────────────────────────────┐
│  64-bit Python Process (ui_host/dsm_ui_app.py)                          │
│  ┌─────────────────────┐  ┌─────────────────────┐  ┌─────────────────┐  │
│  │ Tkinter UI Renderer │  │ MailboxDispatcher   │  │ SymbolCache     │  │
│  │ Plates, Canvas,     │◄─┤ 0x01..0xE9 opcodes  │◄─┤ .symcache.json  │  │
│  │ Controls, Prompter  │  │ TFile host file I/O │  │ SymbolTree.lst  │  │
│  └──────────┬──────────┘  └──────────┬──────────┘  └─────────────────┘  │
│             └────────────┬───────────┘                                  │
│                          ▼  MotionBridgeClient (stdin/stdout JSON-RPC)  │
└──────────────────────────┼──────────────────────────────────────────────┘
                           ▼
┌─────────────────────────────────────────────────────────────────────────┐
│  32-bit x86 Process (ui_host/MotionBridge32.exe, .NET 4.x / csc.exe)   │
│  • Dynamically loads For_<Target>\MotionLib32.dll via LoadLibrary       │
│  • Batches poll_mailboxes (64 task bits + payload reads in 1 IPC call)  │
│  • Batches batch_poke_longint & batch_query_symbols                     │
└──────────────────────────┼──────────────────────────────────────────────┘
                           ▼  USB / RS-232 (wsc32.dll)
┌─────────────────────────────────────────────────────────────────────────┐
│  OEM-2T / Cub / MMC / IMC Motion Controller (+ Ring Responders)         │
└─────────────────────────────────────────────────────────────────────────┘
```

### Module Inventory

| File | Responsibility |
| :--- | :--- |
| `ui_host/MotionBridge32.cs` | 32-bit x86 C# bridge wrapping 36 verified `MotionLib32.dll` `stdcall` exports over newline-delimited JSON-RPC (synced with `snap2motion/hardware/bridge/MotionBridge32.cs`; supports `batch_peek_words` and full `--selftest` layout fields). |
| `ui_host/MotionBridge32.exe` | Pre-built 32-bit x86 executable (auto-discovered by `snap2motion.hardware.dll_client` on 64-bit Windows). |
| `ui_host/build_bridge.ps1` | Recompiles `MotionBridge32.exe` using `C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe /platform:x86`. |
| `ui_host/bridge_client.py` | Thin compatibility re-export shim → `snap2motion/hardware/dll_client.py` (`MotionBridgeClient` / `Bridge32MotionDll`, `MockMotionBridge` / `MockMotionDll`, `DirectCtypesMotionDll`, `PosixSharedLibMotionDll`). |
| `ui_host/symbol_cache.py` | Thin compatibility re-export shim → `snap2motion/hardware/symcache.py` (`SymbolCache`, `parse_symbol_tree_text`, `collect_project_symbol_paths`, `compile_project_and_cache_symbols`). |
| `ui_host/mailbox_service.py` | Thin compatibility re-export shim → `snap2motion/hardware/mailbox.py` (complete Snap2Motion shared-memory mailbox dispatcher, 2D plate drawing, `Prompter`, `confirm_prompts`, and `TFile` host I/O). |
| `ui_host/sim_parser.py` | Douloi Pascal AST nodes & recursive-descent parser used by `OfflineSimulator`. |
| `ui_host/offline_sim.py` | In-process Douloi Pascal cooperative RTOS scheduler (`OfflineSimulator`), virtual axes/I/O, JSON snapshots, and `register_physics_hook()` extension API. |
| `ui_host/tk_adapters.py` | Thin compatibility re-export shim → `snap2motion/ui/tk_widgets.py` & `snap2motion/models.py` (Delphi `TColor`/font mapping, Tkinter control adapters, lazy `on_materialize` plate creation, and coordinate HUD helpers). |
| `ui_host/sim_inspector.py` | Non-modal live **Sim I/O & Axes** inspector (`SimInspectorWindow`) for `OfflineSimulator`. |
| `ui_host/dsm_ui_app.py` | Standalone Tkinter `.DSM` UI host (`Snap2MotionUIApp`) with `--attach-only`, heartbeat polling, session logging, and Fast-Attach / Re-Attach lifecycles. |
| `snap2motion/ui/tk_host.py` | Native Tkinter SDK host (`TkSnap2MotionApp` & `TkProjectFrame`) adding `.py` project support, `TkMainThreadBridge` thread-safe worker marshalling, non-destructive `TkRuntimeInspector`, `--show-coords`, non-blocking **Confirm Prompts**, and `--attach-only`. |
| `tests/test_ui_host.py` | Automated project-agnostic test suite (color conversion, 32-bit DLL selftest, real `MotionLib32.dll` compile, mailbox protocol, plate drawing, dropdown listboxes, `LED Chase.dsm` sim, physics hooks, snapshots, session logs, `TBitmapPart`, and **Re-Attach**; gracefully skips live Tk tests on headless Linux without `$DISPLAY`). |

---

## 3. Operating Modes & Usage

### Command-Line Launch

Run from `S2Mhelper/`:

```bash
# Launch the UI Host directly (opens empty window with "Open .DSM..."):
python3 s2m.py

# Open a .DSM, .json, or --split workspace project in Offline Simulation Mode:
python3 s2m.py ui path/to/project.dsm --target oem-2t

# Open a Python SDK project with live placement coordinate HUD (--show-coords):
python3 s2m.py ui snap2motion/examples/dual_axis_multitask_demo.py --show-coords

# Minimal operator attach-only UI (Attach, Port, Disconnect, Plates & Prompter only):
python3 s2m.py ui path/to/project.dsm --attach-only --port 1

# Fast-Attach directly (GUI or headless):
python3 s2m.py attach path/to/project.dsm --target oem-2t --port 0
python3 s2m.py attach path/to/project.py --target oem-2t --port 0 --headless

# Compile once via MotionLib32 & flash controller (saves .symcache.json):
python3 s2m.py flash path/to/project.dsm --target oem-2t --port 0

# Static preview (no simulated code), or disable session log files:
python3 s2m.py ui path/to/project.dsm --target oem-2t --no-sim --no-log-file

# Specify a custom Snap2Motion installation directory or explicit COM port:
python3 s2m.py ui path/to/project.dsm --target cub --port 3 --snap-dir "C:\Program Files (x86)\Snap2Motion"
```

### Toolbar Controls

- **Open .DSM...**: Load any `.DSM`, decompiled `.json`, or `--split` workspace directory via `dsm_decompiler.py`.
- **Target**: Selects the controller target profile (`oem-2t`, `oem-2t-512`, `cub`, `mmc`, `imc`), which selects `For_<Target>\MotionLib32.dll` and the target mailbox offset (`0x934` for 32-bit ARM, `0x930` for 16-bit IMC).
- **Port**: Serial/USB port passed to `InitializeServoSystem` (`0` = auto-detect, `1..16` = COM1..COM16).
- **Flash**: Enables `var CompileToFlash:boolean;` in `standard.aut` during **Compile Once & Cache**.
- **Run Setup**:
  - **Checked (default)**: Calls `BeginTask` on `AutostartAll` and `Main.Setup` after linking UI controls.
  - **Unchecked**: Links UI controls and sets `HostPresent = 1` without restarting controller tasks.
- **Fast Attach (No Compile)**: Connects using the cached `.symcache.json` (~1–2 s).
- **Re-Attach (Keep Running)** (blue button): One-click reconnect (or in-place handle re-poke if already connected) that links all UI handles and sets `HostPresent = 1` while **explicitly skipping** `AutostartAll` / `Main.Setup` regardless of the **Run Setup** checkbox — ideal for recovering a dropped UI or restarting the PC host while the controller stays running.
- **Compile Once & Cache**: Runs `MotionLib32.dll` compilation in a background thread, flashes the controller, exports `SymbolTree.lst`, queries every control/task address, saves `<project>.<target>.symcache.json`, links all controls, and enters the live mailbox loop.
- **Import SymbolTree...**: Converts a `SymbolTree.lst` exported from `Snap2Motion.exe` directly into `<project>.<target>.symcache.json` so you can Fast-Attach even if you compiled inside `Snap2Motion.exe`.
- **STOP TASKS**: Immediately calls `ShutdownTasks()` on the controller (or stops all simulated tasks when in Offline Simulation Mode).
- **Disconnect**: Stops mailbox polling and calls `PortRelease()` (re-enabling Offline Simulation Mode if checked).
- **Offline Sim** (checkbox) / **Reset Sim** / **Sim I/O & Axes...**: Controls the in-process Douloi Pascal offline simulator when disconnected from hardware.

### Live Hardware Heartbeat & Automatic Session Log Files

- **Hardware Heartbeat**: While connected to a controller, the status strip refreshes once per second with the live mailbox polling frequency and cumulative dispatched message count:
  `Connected [CONNECTED (id=...)] — 235 controls | 95 Hz | 142 msgs`
  This lets operators confirm at a glance that the PC–controller link is healthy and actively servicing mailboxes.
- **Automatic Session Log File**: Every line appended to **Prompter & Controller Log** (both host status messages and controller `Prompter.writeln(...)` output) is automatically mirrored to `<project_dir>/logs/ui_host_YYYY-MM-DD.log` with timestamps for post-incident troubleshooting. Pass `--no-log-file` on the command line (or `enable_log_file=False` in Python) to disable disk logging.

### Offline Simulation Mode (`ui_host/offline_sim.py`)

Because the controller's built-in firmware routines (`T1Axis`, `TStatic`, `TFile`, `Delay`, `BeginTask`, etc.) live in proprietary controller ROM, `OfflineSimulator` reuses `generate_project_pascal()` and `DouloiLexer` to parse the project's generated `source.aut` directly into a Douloi Pascal AST and execute it cooperatively in Python:

- **Startup parity**: Runs `AutostartAll` (initializing virtual axes and named I/O) and launches every plate's `AutoSetup` and `AutoUpdateDisplay` tasks automatically.
- **Live UI binding**: Every `TStatic`, `TButton`, `TEditor`, `TListBox`, `TPlate`, and `Prompter` object binds directly to the live Tkinter adapters, so button clicks (`Click`, `MouseDown`, `MouseUp`), editor `EnterKeyPressed`, listbox `Click`/`DoubleClick`, `SetCaption`, `PopUp`/`Close`, and `TPlate` 2D drawing (`DrawRectangle`, `DrawCircle`, `SetBodyColor`, etc.) update the live window immediately.
- **Cooperative multitasking**: Supports up to 32 concurrent tasks (`BeginTask(TaskAddr(...))`, `AbortTask`, `TaskPresent`, `WaitForTaskToFinish`, `Yield`, scaled `Delay(ms)`), `Try..Recover` / `Escape` / `EscapeCode`, `var` parameters, `static` locals, `For`/`While`/`Repeat`/`Loop`/`Case`/`Exit`, and host `TFile` (`BlockFile1..5`) reads/writes.
- **Automatic hardware handoff**: Clicking **Fast Attach** or **Compile Once & Cache** stops the offline simulator cleanly before connecting to real hardware.

See [06 — Offline Simulation Mode Guide](06_offline_simulation.md) for the complete offline simulation user guide, live **Sim I/O & Axes** + **Variables** inspector instructions, auto-simulated limit switch behavior, and step-by-step walkthrough.

---

## 4. Supported `.DSM` Controls & Rendering

Every UI control parsed by `dsm_decompiler.py` is assigned a unique 32-bit host handle (`1001, 1002, ...`) poked into the control's controller RAM address (`OWLPointer` / `PlatePointer` / `ButtonPointer`) on attach.

| `.DSM` Class | Widget / Adapter | Supported Operations & Events |
| :--- | :--- | :--- |
| `TControlPlate` | Scrollable tab with `tk.Canvas` surface (`TkPlateAdapter`) | Exact pixel dimensions & Delphi `TColor` background; `PopUp` (`0x05`), `Close` (`0x07`), `Clear` (`0x0A`), `Update` (`0x81`), `ClearLast` (`0x85`), and full 2D vector/text/bitmap drawing. Plates with 0 child controls (e.g., helper code plates like `ConfigP`) stay hidden until `PopUp` or any `Draw*` command lazily materializes their tab and canvas. |
| `TControlButton` | `tk.Button` (`TkButtonAdapter`) | Caption, font, colors; `Click`, `MouseDown`, `MouseUp` events launch the corresponding controller procedure via `BeginTask`; `SetCaption` (`0xE9`). |
| `TControlStatic` | `tk.Label` (`TkStaticAdapter`) | Initial text, `Write`/`Writeln` (`0x0D`), `Read`/`Readln` (`0x0E`), `Clear` (`0x0A`), `Reset` (`0x0C`), `SetDecimalPlace(width, decimals)` (`0x02`). |
| `TControlEditor` | `tk.Entry` (`TkEditorAdapter`) | `default_value`, text alignment (`0`=left, `1`=center, `2`=right), `EnterKeyPressed` -> `BeginTask`, `Read`/`Readln` (`0x0E`), `Write`/`Writeln` (`0x0D`), `Clear` (`0x0A`). |
| `TControlListBox` (`list_style == 1`) | `tk.Listbox` (`TkListBoxAdapter`) | Full-size scrollable list; `Write`/`Writeln` appends rows, `Read`/`Readln` reads selected or sequential row, `Clear` (`0x0A`), `SetSelectionIndex` (`0xB4`), `GetSelectionIndex` (`0xB5`). |
| `TControlListBox` (`list_style == 2`) | `ttk.Combobox` (`TkComboBoxAdapter`) | Read-only dropdown list; `Write`/`Writeln` populates dropdown choices (auto-selecting the first item), `Read`/`Readln` returns the selected value, `Clear` (`0x0A`), `SetSelectionIndex` (`0xB4`), `GetSelectionIndex` (`0xB5`). |
| `TBitmapPart` | Canvas dashed placeholder (`create_rectangle`) | Visual-only bitmap part on a plate (rendered without allocating a controller variable or mailbox handle). |
| `TPrompter` (`Prompter`) | Bottom dark-theme console `tk.Text` (`TkPrompterAdapter`) | Timestamped log for `Prompter.writeln(...)`, `Clear`, automatic mirroring to `logs/ui_host_YYYY-MM-DD.log`, and modal prompt input dialog if the controller calls `Prompter.readln(...)`. |
| `TFile` (`BlockFile1..5`) | `HostFileHandle` | Relative paths resolve against the `.DSM` project directory (e.g., `settings.cfg`, `recipe1.rcp`); supports `Assign`, `Reset`, `Rewrite`, `Close`, `EOF`, `Write`/`Writeln`, and Pascal-style tokenized `Read`/`Readln`. |

### Plate 2D Drawing & Coordinate System

Each `TControlPlate` surface is a `tk.Canvas` behind its placed child widgets, matching Win32 `TControlPlate` painting:

- **Coordinate Frame (`SetCoordinateFrame(x1, y1, x2, y2)`, opcode `0x80`)**: Defaults to `(0, 0) -> (plate_width, plate_height)`. Coordinates map linearly with **Cartesian bottom-up Y** (verified from `Snap2Motion.exe @ 0x00748b3c` and `0x00748b5c`):
  - `pixel_x = (x - x1) * (plate_width / (x2 - x1))`
  - `pixel_y = plate_height - (y - y1) * (plate_height / (y2 - y1))`
- **Douloi Drawing Color Palette** (verified from `Snap2Motion.exe @ 0x00748b94`, used by `SetLineColor` `0x7E` and `SetBodyColor` `0x82`):
  - `0`: Black (`#000000`) · `1`: Red (`#FF0000`) · `2`: Green (`#008000`) · `3`: Blue (`#0000FF`) · `4`: Yellow (`#FFFF00`) · `5`: Magenta (`#FF00FF`) · `6`: Cyan (`#00FFFF`) · `7`: White (`#FFFFFF`) · `8`: Transparent (`bsClear` / no fill)
- **Line Styles** (`SetLineStyle`, opcode `0x7D`): `0` solid, `1` dash, `2` dot, `3` dash-dot, `4` dash-dot-dot.
- **Bitmaps** (`DrawBitMap` `0x24`, `PaintBitMap` `0x25`): Uses Pillow (`PIL.Image` / `ImageTk`) if installed (supporting `.bmp` and bounding-box scaling), falls back to native `tk.PhotoImage` (`.png`/`.gif`/`.ppm`), and renders a clean dashed placeholder frame with the filename if the image file is missing.

---

## 5. Shared-Memory Mailbox Protocol Reference

On each poll cycle (default `10 ms` via Tkinter `.after()`), `MotionBridge32.exe` reads the two 32-bit task mailbox bitmasks `PeekLongint(MailboxStatus1())` and `PeekLongint(MailboxStatus2())`. For each set bit `b` (`0..63`):

- `task_base = Task1() + b * (Task2() - Task1())`
- `mb_base = task_base + 0x934` (32-bit ARM) or `task_base + 0x930` (16-bit IMC)
- After handling the request and writing any return values, the host acknowledges the task by poking `1 << b` into `MailboxReset1()` (for `b < 32`) or `MailboxReset2()` (for `b >= 32`).

### Mailbox Field Layout (Relative to `mb_base`)

| Offset | Type | Purpose |
| :--- | :--- | :--- |
| `+0x00` | `word` | Opcode (`0x00` / `0xC8` = idle/noop) |
| `+0x04` | `longint` | Target handle (UI control ID or `TFile` handle) |
| `+0x08` | `smallint` | Return error / escape code (`0` = OK) |
| `+0x0A` | `word` / `smallint` / `longint` | Arg 1 (smallint/bool value, string pointer, return bool/index, or RGB `R`) |
| `+0x0C` | `word` / `longint` | Arg 2 (`SetDecimalPlace` width, `DrawText` string pointer, or RGB `G`) |
| `+0x0E` | `word` | Arg 3 (RGB `B`) |
| `+0x1C` | `longint` / `single` / `double` | 32/64-bit value, `x1` coordinate, `SetTextHeight`, or returned handle/address |
| `+0x20` | `single` | `y1` coordinate |
| `+0x24` | `single` | `x2` coordinate |
| `+0x28` | `single` | `y2` coordinate |
| `+0x2C` | `longint` | `DrawBitMap` / `PaintBitMap` filename string pointer |
| `+0x30` | `word` | I/O flags for `0x0D`/`0x0E` |

### `0x0D` / `0x0E` I/O Flags (`+0x30`)

- Bit `0x0002`: `1` = `Writeln` / `Readln` (newline / advance line), `0` = `Write` / `Read`
- Bit `0x0004`: `1` = `TFile` handle, `0` = UI control (`TStatic` / `TEditor` / `TListBox` / `TPrompter`)
- High byte (`flags & 0xFF00`):
  - `0x0100`: `Longint` (`+0x1C`)
  - `0x0200`: `SmallInt` / `Integer` (`+0x0A`)
  - `0x0300`: `Boolean` (`+0x0A`, `0` = False, nonzero = True)
  - `0x0400`: `String` (controller string pointer at `+0x0A`, read/written via `GetString`/`SetString`)
  - `0x0500`: `Single` (IEEE-754 float32 at `+0x1C`)
  - `0x0600`: `Double` (IEEE-754 float64 at `+0x1C`)

### Complete Handled Opcode Table

| Opcode | Operation | Parameters & Return Values |
| :--- | :--- | :--- |
| `0x01` | Controller status / escape message | `+0x0A` escape code -> logged to Prompter |
| `0x02` | `SetDecimalPlace(width, decimals)` | `+0x0C` width, `+0x0A` decimals |
| `0x05` | `TPlate.PopUp` | Switches to (or lazily creates) plate tab |
| `0x07` | `TPlate.Close` | Closes plate tab (returns to `Main`) |
| `0x09` | Unhandled task escape | `task_base + 0x10` proc addr, `+0x0A` escape code |
| `0x0A` | `Control.Clear` | Clears `TStatic` / `TEditor` / `TListBox` / `TPrompter` / `TPlate` drawings |
| `0x0C` | `Control.Reset` | Resets read cursor to start |
| `0x0D` | `Write` / `Writeln` | UI control or `TFile`; writes err to `+0x08` |
| `0x0E` | `Read` / `Readln` | UI control or `TFile`; pokes parsed value to `dst_ptr` (`+0x0A`) and err to `+0x08` |
| `0x1E` | `TPlate.DrawLine` | `x1, y1, x2, y2` (`+0x1C..+0x28`), err -> `+0x08` |
| `0x1F` | `TPlate.DrawDiamond` | `x1, y1, x2, y2` (`+0x1C..+0x28`), err -> `+0x08` |
| `0x20` | `TPlate.DrawRectangle` | `x1, y1, x2, y2` (`+0x1C..+0x28`), err -> `+0x08` |
| `0x21` | `TPlate.DrawEllipse` | `x1, y1, x2, y2` (`+0x1C..+0x28`), err -> `+0x08` |
| `0x22` | `TPlate.DrawRoundedRectangle` | `x1, y1, x2, y2` (`+0x1C..+0x28`), err -> `+0x08` |
| `0x24` | `TPlate.DrawBitMap` | `x1..y2` (`+0x1C..+0x28`), filename ptr `+0x2C`, err -> `+0x08` |
| `0x25` | `TPlate.PaintBitMap` | `x1..y2` (`+0x1C..+0x28`), filename ptr `+0x2C`, err -> `+0x08` |
| `0x26` | `TPlate.DrawText` | `x` (`+0x1C`), `y` (`+0x20`), string ptr `+0x0C`, err -> `+0x08` |
| `0x27` | `TPlate.SetTextHeight` | `height` (`+0x1C`), err -> `+0x08` |
| `0x75` | `GetSaveFileName` | Initial string ptr `+0x0A`; writes chosen path via `SetString` and `1`/`0` to `+0x0A` |
| `0x76` | `GetOpenFileName` | Initial string ptr `+0x0A`; writes chosen path via `SetString` and `1`/`0` to `+0x0A` |
| `0x77` | `TFile.Assign` | Filename ptr `+0x0A`; returns new file handle at `+0x1C`, err at `+0x08` |
| `0x78` | `TFile.Close` | Flushes and closes file handle |
| `0x79` | `TFile.Reset` | Opens file for reading; err -> `+0x08` |
| `0x7A` | `TFile.Rewrite` | Opens/truncates file for writing; err -> `+0x08` |
| `0x7B` | `TFile.EOF` | Err -> `+0x08`, `1`/`0` -> `+0x0A` |
| `0x7D` | `TPlate.SetLineStyle` | Style index at `+0x0A` |
| `0x7E` | `TPlate.SetLineColor` | Palette index at `+0x0A` |
| `0x80` | `TPlate.SetCoordinateFrame` | `x1, y1, x2, y2` (`+0x1C..+0x28`) |
| `0x81` | `TPlate.Update` | Flushes pending canvas redraws |
| `0x82` | `TPlate.SetBodyColor` | Palette index at `+0x0A` |
| `0x83` | `TPlate.SetBodyColorRGB` | `R` (`+0x0A`), `G` (`+0x0C`), `B` (`+0x0E`), err -> `+0x08` |
| `0x84` | `TPlate.SetLineColorRGB` | `R` (`+0x0A`), `G` (`+0x0C`), `B` (`+0x0E`), err -> `+0x08` |
| `0x85` | `TPlate.ClearLast` | Deletes the most recently drawn canvas item |
| `0xB4` | `TListBox.SetSelectionIndex` | Index at `+0x0A`, err -> `+0x08` |
| `0xB5` | `TListBox.GetSelectionIndex` | Returns selected index at `+0x0A` |
| `0xCB` | Stack overflow warning | Logs task stack overflow warning to Prompter |
| `0xE6` | `VariableAddrAtName` | Name ptr `+0x0A`; returns address at `+0x1C` |
| `0xE7` | `TaskAddrAtName` | Name ptr `+0x0A`; returns address at `+0x1C` |
| `0xE9` | `TButton.SetCaption` | String ptr `+0x0A`, err -> `+0x08` |

---

## 6. `MotionBridge32.exe` & `MotionLib32.dll` Integration

### Connection Handshake
`MotionBridge32.exe` reproduces `Snap2Motion.exe`'s exact two-step connection sequence (`@ 0x00799e97` & `0x0079a34e`):
1. `InitializeServoSystem(port, 0x55AA, out err)` — opens the serial/USB port (returns `-200` if no controller is attached, triggering offline simulation fallback).
2. `ReportControllerIdentity()` — queries controller hardware identity.
3. `InitializeServoSystem(port, 0x55AB, out err)` — reads the controller's live firmware vector table (`Task1`, `Task2`, `MailboxStatus1/2`, `MailboxReset1/2`).
4. For explicit offline compilation without touching serial ports, `connect` supports `simulation: true`, which invokes `InitializeServoSystem(0, 0x55AC, out err)`.

### Rebuilding & Self-Testing `MotionBridge32.exe`

```powershell
# Rebuild 32-bit MotionBridge32.exe using built-in Windows .NET 4.x csc.exe:
powershell -ExecutionPolicy Bypass -File ui_host\build_bridge.ps1

# Verify 32-bit DLL load and all 36 export bindings against real For_OEM-2T\MotionLib32.dll:
ui_host\MotionBridge32.exe --selftest "C:\Program Files (x86)\Snap2Motion\For_OEM-2T\MotionLib32.dll"
```

---

## 7. Symbol Cache Format & Verification

### `.symcache.json` Format

Saved automatically alongside the `.DSM` file as `<project>.<target>.symcache.json`:

```json
{
  "format": "snap2motion_symcache_v1",
  "project_name": "project.dsm",
  "source_sha256": "...",
  "dsm_path": "project.dsm",
  "dsm_sha256": "...",
  "target": "oem-2t",
  "compile_to_flash": true,
  "created_utc": "2026-12-20T04:20:00+00:00",
  "variables": {
    "PROMPTER": 536887296,
    "MAIN.STATUSBOX": 536913498,
    "MAIN.DIAGPLATE": 536912938
  },
  "tasks": {
    "AUTOSTARTALL": 536952832,
    "MAIN.SETUP": 536955120,
    "MAIN.RUNBTN.CLICK": 536960240
  }
}
```

On Fast-Attach, `SymbolCache.matches_dsm()` checks the `.DSM` file's SHA-256 hash against `dsm_sha256` (and `SymbolCache.matches_hash()` checks generated Pascal source hashes for Python SDK projects) to alert you if the project was modified since the cache was built.

### Automated Verification Suite

Run all 3 test suites (`tests/test_compiler.py`, `tests/test_ui_host.py`, and `snap2motion/tests/test_snap2motion_sdk.py`) from the repository root:

```bash
python3 s2m.py test
```

`tests/test_ui_host.py` verifies:
1. Delphi `TColor` BGR and Win32 system color conversion.
2. `MotionBridge32.exe --selftest` (32-bit x86 load & 36 export bindings against real `For_OEM-2T\MotionLib32.dll`).
3. Real `MotionLib32.dll` compilation of a multi-plate `.DSM` fixture + `WriteOutSymbolTreeToCStringFilename` + `.symcache.json` SHA-256 roundtrip.
4. Full `MailboxDispatcher` protocol (UI controls, `SetDecimalPlace`, `Prompter`, `TListBox`, symbol queries, and `TFile` write/read/EOF roundtrip).
5. Full `TPlate` 2D drawing suite (all shapes, Cartesian coordinate transform, RGB/palette colors, line styles, text, bitmap fallback, `ClearLast`, `Clear`, and lazy empty-plate materialization) plus `list_style == 2` dropdown `ttk.Combobox`.
6. Live Offline Simulator test on graphical-block `LED Chase.dsm` (running `Main.Blink` and verifying live `TPlate` canvas drawing updates).
7. Full Offline Simulator virtual hardware & host feature test (`VirtualAxis` `MoveTo`/`ActualPosition`/`SetMotor`, `VirtualDigitalIO`, `TEditor.Readln`, `Try..Recover` + `Escape(42)` + `EscapeCode`, `var` parameters, `TFile` `BlockFile1`, `register_physics_hook`, JSON snapshot roundtrip, automatic session log files, `SimInspectorWindow`, `TBitmapPart` loading, and **Re-Attach (Keep Running)**).
