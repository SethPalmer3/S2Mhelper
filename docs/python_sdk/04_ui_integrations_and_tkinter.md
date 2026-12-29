# 04 — UI Integrations & Native Tkinter Host

`snap2motion` separates project logic and mailbox RPC from any specific GUI toolkit via the `UIControlAdapter` protocol.

## 1. Native Tkinter Host (`TkSnap2MotionApp`)

The fastest way to run any project with a full operator UI, live simulation, 2D Cartesian plate canvas, lazy empty-plate tabs, popup tabs, `Prompter`, non-blocking `Confirm Prompts`, **Compile & Write**, and **Attach Without Compile**:

```python
project.launch_tk(
    port=0,
    offline_sim=True,
    keep_running=True,
    enable_log_file=True,
    show_coords=True,   # live coordinate HUD, crosshairs & drag-box ruler
    attach_only=False,  # True -> minimal operator view (Attach, Port, Disconnect, Plates, Prompter)
)
```

Or launch directly from the unified `s2m` CLI (works on `.py`, `path.py:factory`, `.dsm`, `.json`, or split workspaces):

```bash
python3 s2m.py ui snap2motion/examples/dual_axis_multitask_demo.py --show-coords
python3 s2m.py ui project.dsm --attach-only --port 1
```

### Minimal Operator Mode (`attach_only` / `--attach-only`)
When deploying to a production station where operators should only connect to an already-flashed controller without debug clutter:
- Hides **Attach & Run Setup**, **Compile & Write**, **Import SymbolTree...**, **Export .DSM...**, **STOP TASKS**, **Target**, and the entire status/inspector strip.
- Displays only **`Attach`**, **`Port:`**, **`Disconnect`**, the **Plates** notebook, and the **Prompter** log.
- Disables offline simulation automatically (`offline_sim=False`).
- Also supported in the classic `.DSM` UI host (`Snap2MotionUIApp` via `ui_host/dsm_ui_app.py --attach-only`).

### Live Mouse & Placement Coordinate Overlay (`show_coords` / `--show-coords`)
Enable `show_coords=True` (or check **Show Coords** in the status bar, or pass `--show-coords` to `s2m ui ...` / `python3 -m snap2motion ui ...`) to display live coordinates as you move the mouse over any plate render window:
- **`rel=(x, y)`** — Plate-relative origin for `bounds=(x, y, width, height)`.
- **`abs=(x1, y1)`** — Absolute `.DSM` coordinates for `top_left=(x1, y1), bottom_right=(x2, y2)`.
- **Hovered Control Readout** — Shows the exact `name`, `bounds`, `top_left`, and `bottom_right` of any existing button, label, editor, list box, dropdown, or bitmap under the cursor.
- **Right-Drag Box Measurement & Copy Coords** — Hold the right mouse button and drag to measure a rectangular region in both `bounds=(...)` and `top_left`/`bottom_right` formats, then click **Copy Coords** to copy a ready-to-paste Python `bounds=(...)` snippet. Right-clicking without dragging clears the box.

### Lazy Plate Materialization & Auto Tab Selection
`TkProjectFrame` passes `on_materialize` to `TkPlateAdapter` so initially-empty plates (such as plotting or popup helper plates) lazily construct their tab and drawing canvas the first time `PopUp` or any `Draw*` command runs. When a child plate contains the main operator interface (`> 15` controls), `TkProjectFrame` automatically selects that tab on load.

### Embedding `TkProjectFrame` in Your Own Tkinter App

```python
import tkinter as tk
from snap2motion import TkMainThreadBridge, wrap_dispatcher_for_tk_threads
from snap2motion.ui.tk_host import TkProjectFrame

root = tk.Tk()
frame = TkProjectFrame(
    root,
    project,
    on_event=lambda path, ev: runtime.trigger_ui_event(path, ev),
    show_coords=True,
)
frame.pack(fill="both", expand=True)

# Keep background s2m-task-* worker threads off _tkinter directly:
bridge = TkMainThreadBridge()
wrap_dispatcher_for_tk_threads(frame.dispatcher, bridge)

def drain_ui() -> None:
    bridge.drain()
    root.after(16, drain_ui)

drain_ui()
runtime = project.create_runtime(dispatcher=frame.dispatcher)
runtime.start()
```

### Non-Destructive Live Tasks, Axes, I/O & Variables Inspector (`TkRuntimeInspector`)
Click **Tasks & I/O Inspector...** inside `TkSnap2MotionApp` to open the live inspector (`snap2motion/ui/tk_inspector.py`). It uses `ttk.Treeview` tables with stable item IDs (`iid`) and in-place row diffing (`sync_treeview_rows`) so **vertical/horizontal scroll positions and highlighted selections never snap back to the top** across 250 ms live refreshes:
- **Axes**: Node, live position, target, speed, motor state, and moving flag.
- **Named I/O**: Double-click any digital input/output row to toggle or override, plus **Clear DI Override** and **Clear All Overrides**.
- **Tasks**: Slot index, state, task path, and wait time — preserves selection even if a task respawns on a new slot (`match_task_suffix=True`), with **Abort Selected** and **Shutdown All**.
- **Variables**: Real-time substring **Filter** bar with instant update and **Pause Refresh** checkbox.

## 2. Binding Existing Tkinter Widgets (`TkWidgetBinder`)

```python
import tkinter as tk
from snap2motion import TkWidgetBinder

root = tk.Tk()
status_var = tk.StringVar(value="Ready")
status_lbl = tk.Label(root, textvariable=status_var)
go_btn = tk.Button(root, text="Go")

binder = TkWidgetBinder(project)
binder.bind_label(status_ctrl, status_lbl)
binder.bind_button(go_ctrl, go_btn)
dispatcher = binder.finalize_missing_with_headless()

runtime = project.create_runtime(dispatcher=dispatcher)
binder.attach_backend(runtime)  # Or a live HardwareSession!
runtime.start()
```

## 3. PySide6 / PyQt6 / PyQt5 Integration (`QtWidgetBinder`)

`QtWidgetBinder` uses duck-typing so it has **zero hard Qt dependency**:

```python
from PySide6.QtCore import QTimer
from snap2motion import QtWidgetBinder

binder = QtWidgetBinder(project)
binder.bind_button(go_ctrl, qt_go_button)
binder.bind_label(status_ctrl, qt_status_label)
binder.bind_line_edit(target_ctrl, qt_target_edit)
binder.bind_combo_box(recipe_ctrl, qt_recipe_combo)
binder.bind_list_widget(log_ctrl, qt_event_list)
binder.bind_prompter_widget(qt_prompter_text)

dispatcher = binder.finalize_missing_with_headless()
session, summary = project.attach_without_compile("app.oem-2t.symcache.json", dispatcher=dispatcher)
binder.attach_backend(session)

timer = QTimer()
binder.bind_qtimer(timer, interval_ms=10)
```

## 4. Any Custom UI Library (`CustomWidgetBinder`)

Use `CustomWidgetBinder` with web sockets, REST/FastAPI dashboards, terminal TUIs, or custom widget toolkits:

```python
from snap2motion import CustomWidgetBinder

binder = CustomWidgetBinder(project)
binder.bind(status_ctrl, "static", on_write=lambda text, nl: my_ui.set_status(text))
binder.bind(go_ctrl, "button", on_caption=lambda text: my_ui.set_btn_text(text))
binder.bind_prompter(on_write=lambda line, nl: print(f"[PROMPTER] {line}") if nl else None)

dispatcher = binder.finalize_missing_with_headless()
runtime = project.create_runtime(dispatcher=dispatcher)
binder.attach_backend(runtime)
runtime.start()

# Trigger UI events from your custom UI framework
binder.fire_event(go_ctrl, "Click")
```
