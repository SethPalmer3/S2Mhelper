# 05 — Hardware Compilation, Flashing & Attach Without Compile

## Dual-Platform `MotionLib32` Backend Selection

`create_motion_dll_client()` (in `snap2motion/hardware/dll_client.py`, also re-exported by `ui_host/bridge_client.py`) automatically selects the right driver for your environment. All 4 backends implement the context-manager protocol (`with client:`) and legacy alias methods (`variable_addr`, `task_addr`, `make_symtab_mark`, `release_symtab_mark`, `write_assembly`):

| Platform | Driver | Notes |
| :--- | :--- | :--- |
| Windows, 32-bit Python | `DirectCtypesMotionDll` | Loads `For_<Target>\MotionLib32.dll` directly in-process via `ctypes.WinDLL`. |
| Windows, 64-bit Python | `Bridge32MotionDll` (`MotionBridgeClient`) | Talks newline-delimited JSON-RPC over stdio to 32-bit `MotionBridge32.exe`. Automatically discovers the prebuilt `ui_host/MotionBridge32.exe` first, then falls back to `snap2motion/hardware/bridge/MotionBridge32.exe` (auto-compiled with `.NET Framework 4.x` `csc.exe /platform:x86` if absent). |
| Linux / macOS | `PosixSharedLibMotionDll` | Loads a reconstructed C++17 `src/build/libMotionLib32.so` if present for offline compilation, assembly/object output, and `SymbolTree.lst` export. |
| Automated Tests | `MockMotionDll` (`MockMotionBridge`) | Byte-accurate in-memory RAM (`_memory`, `memory_longint`, `memory_values`), task table, and mailbox mock tracking `compile_call_count` and `init_compiler_call_count`. |

> **Rebuilding `MotionBridge32.exe` on Windows**: Both `ui_host/MotionBridge32.cs` and `snap2motion/hardware/bridge/MotionBridge32.cs` are synced with `batch_peek_words` support and full `--selftest` layout fields (`sim_init_err`, `task1`, `task_stride`, `mb_status1`, `mb_status2`, `mb_reset1`, `mb_reset2`, `mb_offset`). Rebuild via `powershell -ExecutionPolicy Bypass -File ui_host\build_bridge.ps1`.

## Step 1: Compile & Write to Device (One Time)

**Unified CLI (`s2m flash`)** — works on `.py`, `path.py:factory`, `.dsm`, `.json`, or split workspaces:

```bash
# Write to Flash and save <project>.<target>.symcache.json
python3 s2m.py flash my_app.py --target oem-2t --port 0

# Optional: download to SRAM (--ram), custom cache path, or export listings
python3 s2m.py flash my_app.py --target oem-2t --port 1 --ram --cache ./my_app.symcache.json --out-dir ./build_artifacts
```

**Python API**:

```python
session, cache = project.compile_and_write(
    target="oem-2t",
    port=0,                                    # 0 = USB auto-detect, 1..25 = COM port
    compile_to_flash=True,                     # Persist program to Flash
    cache_path="my_app.oem-2t.symcache.json",  # Saves all variable/task addresses + SHA-256
    output_dir="./build_artifacts",            # Optional: writes standard.aut, source.aut, assembly.lst, object.bin, SymbolTree.lst
    on_status=print,
)
```

If you already compiled your project in `Snap2Motion.exe` and exported `SymbolTree.lst`, you can skip compilation entirely:

```bash
python3 s2m.py import-symtree SymbolTree.lst --project my_app.py --target oem-2t --out my_app.oem-2t.symcache.json
```

## Step 2: Attach Without Compile (~1–2 Seconds)

Every subsequent UI startup attaches directly to the running controller with **zero calls** to `InitializeCompiler()` or `Compile()`:

**Unified CLI (`s2m attach`)**:

```bash
# Launch GUI and attach immediately (keeps controller running)
python3 s2m.py attach my_app.py --target oem-2t --port 0

# Minimal operator UI (Attach, Port, Disconnect, Plates, Prompter only)
python3 s2m.py attach my_app.py --target oem-2t --port 1 --attach-only

# Headless attach (no Tkinter window; prints AttachSummary and exits)
python3 s2m.py attach my_app.py --target oem-2t --port 0 --headless --cache my_app.oem-2t.symcache.json

# Restart AutostartAll / Main.Setup instead of keeping current state running
python3 s2m.py attach my_app.py --target oem-2t --port 0 --run-setup
```

**Python API**:

```python
session, summary = project.attach_without_compile(
    "my_app.oem-2t.symcache.json",
    port=0,
    keep_running=True,   # Do NOT restart AutostartAll or Main.Setup!
    on_log=print,
)
print(summary)
# Poll mailboxes inside your UI loop or dedicated timer:
session.poll()
```

### Unified `.symcache.json` Schema (`snap2motion_symcache_v1`)

`snap2motion.hardware.symcache.SymbolCache` supports both Python SDK projects and `.DSM` files in one JSON format:

- `project_name` / `source_sha256` (checked with `cache.matches_hash(sha256)`)
- `dsm_path` / `dsm_sha256` (checked with `cache.matches_dsm(dsm_path)`)
- `target`, `compile_to_flash`, `created_utc`
- `variables` (`dict[str, int]`, upper-cased symbol paths → controller RAM addresses; lookup via `get_variable_address()` or alias `get_var()`)
- `tasks` (`dict[str, int]`, upper-cased task paths → controller code addresses; lookup via `get_task_address()` or alias `get_task()`)

### Custom Alias Slots, Live RAM Hydration & Dirty Flags

Complex `.DSM` applications often copy `TStatic` handles into alias arrays or suppress display updates until a dirty flag changes. Register these hooks directly on `Project` before attaching:

```python
# 1. Alias handle poking (scalar or array of 4-byte OWLPointer handles)
project.register_control_array_alias("Main.UI.SlotBoxes", "Main.UI.SlotLabel", count=25)
project.register_control_alias("Main.UI.ModeToggle.TextObj", "Main.UI.ModeLabel")

# 2. Live RAM hydration immediately after attaching (keep_running=True)
project.register_ram_hydration(
    "Main.Cycles",
    "Main.CyclesLabel",
    var_type="longint",
    formatter=lambda value: f"{value:4d}",
    width=4,
    decimals=0,
)

# 3. Dirty-flag invalidation so AutoUpdateDisplay loops repaint immediately
project.register_dirty_flag_reset("Main.StatusInited", var_type="boolean", reset_value=0)
project.register_dirty_flag_reset("Main.LastStationID", var_type="longint", reset_value=-99)
```

### Reading/Writing Controller Variables & Remote Tasks

```python
current_cycles = session.read_variable("Main.Cycles", var_type="longint")
session.write_variable("Main.Cycles", current_cycles + 1, var_type="longint")
session.begin_task(heartbeat_task)
assert session.is_task_running(heartbeat_task)
session.abort_task(heartbeat_task)
session.shutdown_tasks()
session.close()
```

### Non-Blocking `confirm_prompts`

Set `confirm_prompts=True` on `MailboxDispatcher` (or check **Confirm Prompts** in `TkSnap2MotionApp`) to hold **only** the task bit waiting on a `Prompter.writeln(...)` message until the operator acknowledges it via `session.confirm_pending_prompts()`, keeping all other 63 controller tasks running smoothly.
