# 03 — Procedures & Multitasking

## Attaching Python Procedures to UI Elements & Plates

Every control and plate exposes decorators that bind normal Python functions directly to Snap2Motion events and methods:

| Target | Decorators |
| :--- | :--- |
| **`Button`** | `@btn.on_click`, `@btn.on_mouse_down`, `@btn.on_mouse_up` |
| **`Editor`** | `@editor.on_enter_key` |
| **`ListBox` / `Dropdown`** | `@lb.on_click`, `@lb.on_double_click` |
| **`Plate`** | `@plate.procedure`, `@plate.function(returns="...")`, `@plate.on_setup`, `@plate.on_auto_initialize`, `@plate.on_auto_setup`, `@plate.on_autostart`, `@plate.on_autostart_last`, `@plate.on_auto_update_display`, `@plate.on_can_close`, `@plate.on_mouse_down`, `@plate.on_mouse_drag`, `@plate.on_mouse_up`, `@plate.on_double_click_left` |
| **`Project`** | `@project.on_event(condition_fn, condition_pascal="...")` (rising-edge `OnEventDispatcher`) |

You can also attach raw Douloi Pascal procedures directly:

```python
main.add_pascal_procedure("""
procedure LegacyHome;
  begin
  Elevator.MoveTo(0);
  end;
""")
btn.attach_pascal_procedure("procedure Click;\nbegin\n  LegacyHome;\nend;", event_name="Click")
```

Raw Pascal procedures are executed cooperatively by `PascalInterpreter` during offline simulation and emitted verbatim into `source.aut` / `.DSM`.

## Supported Python-to-Douloi-Pascal Transpilation Features

When exporting `.DSM` or generating Pascal for `DouloiCompiler` / `MotionLib32.dll`, `PythonToPascalTranspiler` automatically translates:

- **Type annotations**: `int` → `longint`, `"integer"`/`"smallint"` → `integer`, `float` → `double`, `"single"` → `single`, `bool` → `boolean`, `str` → `string[100]`
- **Pass-by-reference (`var`) parameters**: `x: s2m.Ref[float]` → `var x: double`
- **Static local variables**: `count: s2m.Static[int] = 0` → `static var count: longint;`
- **Control flow**: `if / elif / else` (automatically omits `;` before `else`), `while`, `for i in range(...)` (`to` / `downto`), `for _ in s2m.loop(N):` (`loop N do`), `return` (`Exit`)
- **Exception recovery**: `try: ... except s2m.EscapeError as err: ...` → `try begin ... end recover begin ... end;` (with `err` / `err.code` mapped to `EscapeCode`)
- **Formatted strings**: `f"Pos: {stage.actual_position}"` inside `write`/`writeln`/`status.text = ...` expands into multi-argument `Writeln('Pos: ', Stage.ActualPosition)`
- **Hardware, UI, 2D drawing & file I/O**: `Axis.*`, `DigitalInput.*`, `DigitalOutput.*`, `AnalogInput.*`, `AnalogOutput.*`, `PersistentVar.*`, `Plate.draw_*` / `popup` / `close`, `Prompter.writeln`, `BlockFile1..5` (`project.file(1)`)
- **Note on `PlateVariable`**: Always access scalar plate variables via `.value` (`counter.value += 1`) and array plate variables via indexing (`samples[i] = 1.5`).

## Cooperative Multi-Tasking RTOS API

Douloi controllers run up to 64 concurrent cooperative tasks. `snap2motion` provides identical primitives that work both in `ProjectRuntime` (offline simulation) and when transpiled to Douloi Pascal on hardware:

| Python SDK Function | Douloi Pascal Equivalent | Behavior |
| :--- | :--- | :--- |
| `s2m.begin_task(proc_handle)` | `BeginTask(TaskAddr(proc));` | Launch a task concurrently |
| `s2m.abort_task(proc_handle)` | `AbortTask(TaskAddr(proc));` | Stop all running instances of `proc` |
| `s2m.task_present(proc_handle)` | `TaskPresent(TaskAddr(proc))` | Returns `True` while `proc` is running |
| `s2m.wait_for_task(proc_handle)` | `while TaskPresent(TaskAddr(proc)) do Yield;` | Block current task until `proc` finishes |
| `s2m.wait_until(lambda: cond)` | `while not (cond) do Yield;` | Yield until condition becomes `True` |
| `s2m.delay(ms)` | `Delay(ms);` | Sleep current task without blocking other tasks |
| `s2m.yield_task()` | `Yield;` | Hand control to the next scheduled task |
| `s2m.shutdown_tasks()` | `ShutdownTasks;` | Stop all active tasks |
| `s2m.escape(code)` | `Escape(code);` | Raise `EscapeError(code)` |
| `s2m.escape_code()` | `EscapeCode` | Read active task's last escape code |

## Thread-Safe UI Updates from Cooperative Worker Tasks

In `ProjectRuntime`, cooperative tasks execute on `s2m-task-*` worker threads. On Python 3.12+, calling directly into `_tkinter` widgets from a worker thread raises `RuntimeError: main thread is not in main loop` and causes severe Tcl lock contention.

`TkSnap2MotionApp` automatically avoids this using `snap2motion/ui/tk_thread_bridge.py`:

- **`TkMainThreadBridge`**: Lock-free `queue.SimpleQueue` drained strictly on the Tkinter main thread (every 16 ms inside `_drain_tk_bridge_loop`), plus deferred simulation startup (`root.after(10, _start_sim)`) so background tasks never race widget creation.
- **`ThreadSafeTkAdapterProxy`**: Wraps every `Tk*Adapter` in pure-Python shadow state so worker threads read/write `StaticText`, `Editor`, and `ListBox`/`ComboBox` values without touching Tcl. Static label updates are coalesced so rapid display loops only repaint once per UI frame when the rendered text actually changes.
- **Worker logging**: `TkSnap2MotionApp.log()` routes off-thread messages through a thread-safe log queue before inserting into the `Prompter` `tk.Text` widget.

If you embed `TkProjectFrame` inside your own Tkinter application with `ProjectRuntime`, wrap its dispatcher before calling `runtime.start()`:

```python
from snap2motion import TkMainThreadBridge, wrap_dispatcher_for_tk_threads

bridge = TkMainThreadBridge()
wrap_dispatcher_for_tk_threads(frame.dispatcher, bridge)

def drain_ui():
    bridge.drain()
    root.after(16, drain_ui)

drain_ui()
```

### Example: Concurrent Blink Task + Display Loop + Motion Button

```python
@main.procedure
def blink_task() -> None:
    while True:
        led.turn(True)
        s2m.delay(200)
        led.turn(False)
        s2m.delay(200)

@main.on_auto_update_display
def display_loop() -> None:
    while True:
        status.text = f"Pos: {stage.actual_position:.2f}"
        s2m.delay(100)

@main.on_autostart
def startup() -> None:
    s2m.begin_task(blink_task)

@go_btn.on_click
def on_go() -> None:
    if not s2m.task_present(blink_task):
        s2m.begin_task(blink_task)
    stage.move_to(25.0)
```
