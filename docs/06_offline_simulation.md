# 06 — Offline Simulation Mode Guide

This guide explains how to run, test, debug, and extend Snap2Motion `.DSM` projects completely offline — without a physical OEM-2T, Cub, MMC, or IMC controller attached — using the **Offline Douloi Pascal Simulator** built into `ui_host`.

---

## 1. Overview

When `ui_host` is not connected to real hardware, **Offline Simulation Mode** is enabled by default. Instead of merely showing a static layout of plates and buttons, the UI host runs an in-process Douloi Pascal interpreter (`ui_host/sim_parser.py`) and cooperative RTOS scheduler (`ui_host/offline_sim.py`) directly against the live Tkinter interface:

- **Live UI execution**: Clicking buttons (`Click`, `MouseDown`, `MouseUp`), pressing `Enter` in `TEditor` fields (`EnterKeyPressed`), or clicking/double-clicking `TListBox` controls runs the exact Douloi Pascal procedures assigned to those controls.
- **Automatic startup tasks**: When a project loads (with **Run Setup** checked), the simulator automatically launches `AutostartAll`, every plate's `AutoSetup`, and background `AutoUpdateDisplay` loops — matching `Snap2Motion.exe`'s host startup sequence.
- **Virtual hardware**: All declared axes (`TAxisGroup`), digital inputs/outputs, analog inputs/outputs (`TNamedIO`), and persistent variables are instantiated as interactive virtual devices that you can inspect and toggle live in the **Sim I/O & Axes** window.
- **Real host file I/O**: `TFile` (`BlockFile1..5`) reads and writes real files relative to the `.DSM` project directory (and opens native file dialogs for `FileAssignFromDialog*`).
- **Project-agnostic & extensible**: Works on any `.DSM`, `.json`, or `--split` workspace project — including both text Douloi Pascal procedures and graphical block programs (such as `LED Chase.dsm`) — and supports custom Python hardware-physics hooks via `OfflineSimulator.register_physics_hook()`.

> **Note (`OfflineSimulator` vs `ProjectRuntime`)**: `ui_host/offline_sim.py` (`OfflineSimulator`) executes Douloi Pascal projects loaded by `Snap2MotionUIApp` (`.dsm`, `.json`, split workspace). Pure-Python `snap2motion.Project` modules launched via `s2m ui my_app.py` or `project.launch_tk()` run on `snap2motion.runtime.ProjectRuntime` with thread-safe Tkinter marshalling and the non-destructive `TkRuntimeInspector` — see [SDK 03 — Procedures & Multitasking](python_sdk/03_procedures_and_multitasking.md) and [SDK 04 — UI Integrations & Native Tkinter Host](python_sdk/04_ui_integrations_and_tkinter.md).

---

## 2. Launching Offline Simulation Mode

Run from the repository root:

```powershell
# Launch the UI Host directly (opens with "Open .DSM..." button):
python s2m.py

# Open any .DSM, .json, or --split workspace directory in Offline Simulation Mode:
python s2m.py ui path\to\project.dsm --target oem-2t

# Open a Snap2Motion graphical-block example:
python s2m.py ui "C:\Program Files (x86)\Snap2Motion\For_Cub\Resources\Examples\Blocks\LED Chase.dsm" --target cub

# Launch in static Offline Preview Mode (no Douloi Pascal code executed):
python s2m.py ui path\to\project.dsm --target oem-2t --no-sim
```

### Offline Controls in the Main Window

| Control | Location | What It Does |
| :--- | :--- | :--- |
| **Open .DSM...** | Top toolbar | Opens any `.DSM`, `.json`, or `--split` workspace directory and starts the offline simulator (if **Offline Sim** is checked). |
| **Run Setup** | Top toolbar | When checked (default), runs `AutostartAll`, `AutoSetup`, and `AutoUpdateDisplay` automatically on project load / simulator reset. Uncheck if you only want button handlers to run on demand without startup tasks. |
| **STOP TASKS** | Top toolbar (red) | Immediately stops all running simulated tasks and halts all moving/jogging virtual axes. |
| **Offline Sim** | Status strip (checkbox) | Toggles Offline Simulation Mode on or off while disconnected. Unchecking switches to static preview mode; re-checking starts a fresh simulation session. |
| **Reset Sim** | Status strip | Resets all virtual variables, axes, I/O states, and tasks back to initial startup values and re-runs startup tasks. |
| **Sim I/O & Axes...** | Status strip | Opens the non-modal **Offline Simulator Inspector** window (`ui_host/sim_inspector.py`) to toggle sensors, watch axes, inspect/edit variables, manage active tasks, and save/load snapshots. |
| **Prompter & Controller Log** | Bottom panel | Shows timestamped `[Offline Sim]` events (tasks started, unhandled `Escape` codes, errors) alongside all `Prompter.writeln(...)` output — automatically mirrored to `logs/ui_host_YYYY-MM-DD.log` (disable with `--no-log-file`). |

---

## 3. Using the Live Sim Inspector (`Sim I/O & Axes...`)

Click **Sim I/O & Axes...** in the status bar to open the live inspector alongside the main UI. It refreshes automatically every `120 ms` while open.

### Header & Snapshot Controls

- **Summary counter**: Displays live counts of active tasks, virtual axes, digital inputs, and digital outputs.
- **Auto-Sim Limit Switches** (checked by default): Controls whether homing/limit and mapper spin-wait loops trip automatically (see Section 4). Uncheck this if you want to test limit switches manually one by one.
- **Save Snapshot...** / **Load Snapshot...**: Export or restore the complete virtual hardware & variable state (digital/analog I/O, axis positions/targets/speeds, limit-switch setting, and all inspectable user variables) as a JSON file (`s2m-sim-snapshot-v1`) so you can reproduce fault or mid-cycle scenarios instantly.
- **Stop All Tasks** / **Reset Sim**: Quick shortcuts to halt all simulated tasks or reset the simulator state.

### Tab 1 — Digital & Analog I/O

- **Digital Inputs** (left pane): Lists every `TDigitalInput` / `TDistributedDigitalInput` declared in the project as an interactive checkbox. Click any checkbox to toggle that virtual sensor `ON` or `OFF` in real time.
- **Digital Outputs** (top-right pane): Displays live color-coded indicator badges (`ON` in green, `OFF` in gray) for every `TDigitalOutput` / `TDistributedDigitalOutput`.
- **Analog I/O** (bottom-right pane): Provides `0.0 V`–`10.0 V` sliders for every `TAnalogInput` / `TAnalogOutput` so you can feed simulated sensor voltages into `AnalogIn.Voltage`.

### Tab 2 — Motion Axes

Displays a live table of every `TAxisGroup` in the project:

| Column | Description |
| :--- | :--- |
| **Axis** | Axis group name (e.g., `StageAxis`, `Motor`). |
| **Position** | Current simulated position in user units (updates smoothly during moves and jogs). |
| **Target** | Target position for `MoveTo` / `MoveBy` (or live position during `Jog`). |
| **Speed** | Configured default/active speed (`SetSpeed`). |
| **Motor** | `ON` or `OFF` (`SetMotor`). |
| **Status** | `Idle`, `MOVING`, or `JOG (+/-vel)`. |

### Tab 3 — Variables

Lets you watch and modify user variables (scalars and arrays up to 32 elements) inside `Main` and its child plates without editing the `.DSM` file:

- **Filter**: Type any substring (case-insensitive) to narrow the list immediately.
- **Toggle Booleans**: Double-click any `Boolean` variable — or select multiple boolean rows (`Shift+Click` / `Ctrl+Click`) and click **Toggle / Edit Selected** — to flip them between `True` and `False`.
- **Edit Numbers / Strings**: Double-click any `Longint`, `Double`, or `String` variable (or click **Toggle / Edit Selected**) to enter a new value.

### Tab 4 — Active Tasks

Lists every currently active cooperative RTOS task with its current state (`[running]`, `[sleeping]`, or `[waiting]` on another task):

- Select any task and click **Abort Selected Task** to terminate just that task (equivalent to `AbortTask`).

---

## 4. Auto-Simulated Limit Switches & Custom Physics Hooks

### Auto-Simulated Limit Switches

Real homing routines in Snap2Motion commonly use `Jog` + tight polling loops such as:

```pascal
StageAxis.Jog(1);
while not HomeLimit.IsOn do yield;
StageAxis.BeginStop;
...
StageAxis.Jog(-1);
while not HomeLimit.IsOff do yield;
```

When **Auto-Sim Limit Switches** is checked (the default):

1. **Limit / Home sensors**: If a digital input's name contains `limit`, `upperl`, `lowerl`, or `home` and at least one axis is currently **jogging** (`Axis.Jog(...)`), polling that sensor in a tight loop automatically toggles its state after ~12 consecutive polls so homing sequences finish naturally.
2. **Tight mapper spin-waits**: If a digital input's name contains `mapper` and an axis is **moving**, a tight spin-wait (`>= 10` polls in a single tick) automatically clears the edge wait without disturbing periodic slot checks.
3. **Manual control**: All other digital and analog sensors remain under your manual control in the **Digital & Analog I/O** tab (or driven by a custom physics hook below).

### Extending the Simulator with Custom Physics Hooks (`register_physics_hook`)

If you want machine-specific sensor/actuator coupling (for example, coupling a pressure sensor to a solenoid output or coupling an analog optical sensor to an axis position), register a Python hook on `OfflineSimulator`:

```python
def my_machine_physics(sim, event: str, target) -> None:
    if event in ("step", "read_digital", "write_digital"):
        sol = sim.digital_outputs.get("VacuumValve")
        sens = sim.digital_inputs.get("VacuumSensor")
        if sol is not None and sens is not None:
            sens.state = sol.state and bool(sim.get_var("Main.PartLoaded", False))
    elif event == "read_analog" and target is sim.analog_ios.get("EdgeSensor"):
        pos = sim.axes["Spindle"].position
        target.voltage = 2.0 if abs(pos) < 5.0 else 5.0

sim.register_physics_hook(my_machine_physics)
```

Supported events passed to `hook(sim, event, target)`:
- `"step"` (`target=None`) — once per scheduler tick after updating all `VirtualAxis` positions.
- `"read_digital"` (`target=VirtualDigitalIO`) — right before evaluating `.IsOn` / `.IsOff`.
- `"write_digital"` (`target=VirtualDigitalIO`) — right after `.Turn(...)` / `.TurnOn` / `.TurnOff` / `.Toggle`.
- `"read_analog"` (`target=VirtualAnalogIO`) — right before evaluating `.Voltage`.
- `"proc_exit"` (`target=(proc_key, arg_cells_or_vals)`) — right after a user procedure/function returns.

Helper methods on `OfflineSimulator`:
- `sim.get_var("Main.SubPlate.Counter", default=0)` / `sim.set_var("Main.SubPlate.Counter", 42)`
- `sim.export_snapshot()` / `sim.load_snapshot(data)`

---

## 5. Switching Between Offline Simulation and Real Hardware

- **Connecting to hardware**: Clicking **Fast Attach (No Compile)**, **Re-Attach (Keep Running)**, or **Compile Once & Cache** automatically stops the offline simulator cleanly before opening `MotionBridge32.exe` and connecting to the controller.
- **Disconnecting back to offline**: Clicking **Disconnect** closes the controller link and (if **Offline Sim** is checked) restarts Offline Simulation Mode so you can continue testing offline.

---

## 6. Supported Features & Current Limitations

### Supported Across Any `.DSM` Project
- **Douloi Pascal language**: Procedures, functions, `Object(...)` inheritance & methods, graphical blocks (`TBlock_*`), `if/then/else`, `for to/downto`, `while`, `repeat..until`, `loop N do`, `case`, `exit`, `try..recover` / `escape` / `EscapeCode`, `var` parameters, `static` locals, arrays, strings, bitwise/boolean/math operators (`round`, `trunc`, `abs`, `sqrt`, `sqr`, `sin`, `cos`, `arctan`, `ln`, `exp`, `int`, `frac`, `AddToNumber`, `HighInteger`, `LowInteger`).
- **Cooperative RTOS**: Up to 32 concurrent tasks (`BeginTask`, `AbortTask`, `TaskPresent`, `WaitUntilTaskIsFinished`, `Yield`, scaled `Delay(ms)`).
- **UI & File I/O**: `TPlate` (including 2D drawing `DrawLine`, `DrawRectangle`, `DrawEllipse`, `DrawCircle`, `DrawText`, `DrawBitMap`, `SetCoordinateFrame`, `SetLineColor`/`SetBodyColor` + RGB, `SetLineStyle`, `Clear`, `ClearLast`, `PopUp`, `Close`), `TButton` (`SetCaption`), `TStatic` (`Write`/`Writeln`/`Clear`/`Reset`/`SetDecimalPlace`), `TEditor` (`Read`/`Readln`/`Write`/`Writeln`/`Clear`), `TListBox` (full & dropdown, `SetSelectionIndex`/`GetSelectionIndex`), `Prompter`, and `TFile` (`BlockFile1..5`: `Assign`, `Reset`, `Rewrite`, `Close`, `EOF`, `Write`/`Writeln`, `Read`/`Readln`, `FileReadDouble`/`Longint`/`String`, `FileAdvanceToNextLine`, `FileAssignFromDialog*`).
- **Virtual hardware**: `TDistributedController` (`Responder<N>.Initialize(node)`, `NodeNumber`), `T1Axis`–`T6Axis` & `TDistributedT1Axis`–`TDistributedT6Axis` (`Init(Axis[idx])`, 1-arg `Initialize(idx)` & 2-arg distributed `Initialize(Responder<N>, axis_idx)`, `SetMotor`, `MotorIsOn`, `SetEnable`, `EnableIsOn`, `SetSpeed`/`Accel`/`Decel`, `SetCountsPerUserUnit`, `SetMicrostepsPerStep`, `SetCoordinateInversion`, `SetActualPosition`/`Position`/`ActualPosition`, `MoveTo`, `BeginMoveTo`, `MoveBy`, `BeginMoveBy`, `Jog`, `Stop`, `BeginStop`, `Abort`, `MoveIsFinished`, `WaitForMove`), digital I/O (`TDigitalInput`/`Output` & `TDistributedDigitalInput`/`Output`, including 3-arg `Initialize(module_or_node, channel, inverted)`, `IsOn`, `IsOff`, `Turn`, `TurnOn`, `TurnOff`, `Toggle`, `Value`), analog I/O (`TAnalogInput`/`Output` & `TDistributedAnalogInput`/`Output`, including 2-arg `Initialize(module_or_node, channel)`, `Voltage`, `SetVoltage`), and persistent variables (`Initialize`, `Value`, `SetValue`, `Turn`, `IsOn`, `IsOff`).

### Current Limitations
- **Multi-axis coordinated groups (`T2Axis`–`T6Axis`)**: Currently represented as a single `VirtualAxis` rather than 2–6 independent coordinated axes.
- **Encrypted `.enc` / external `$INCLUDE` helpers**: User code inside `.DSM` plates and common `standard.inc` built-ins are executed, but specialized routines residing only inside encrypted `.enc` libraries are stubbed as no-ops unless explicitly implemented in `ui_host/offline_sim.py`.
- **Low-level hardware & serial comms**: Real PID servo loops, encoder following errors, hardware interrupts, and live RS-232 serial/responder network packets (`TSerialPort`, `MasterComm`) are stubbed.
- **Accelerated timing**: `Delay(ms)` is scaled (`delay_scale = 0.25`) and `MoveTo` durations are clamped (`0.03 s`–`0.55 s`) so interactive offline UI testing feels brisk rather than real-time.

---

## 7. Troubleshooting

| Symptom | Likely Cause & Fix |
| :--- | :--- |
| Prompter logs `[Offline Sim] Run ...Click` but nothing visibly changes | The button's Douloi Pascal code has a guard condition (for example, checking a homing flag or digital input). Open **Sim I/O & Axes... → Variables** or **Digital & Analog I/O** to inspect the gating state. |
| Prompter logs `[Offline Sim] Unhandled Escape 2 ... File not found: ...` | The project tried to read an external config file via `TFile.Reset` that is not in the `.DSM` directory. Copy the config file next to the `.DSM` file, or wrap the file read in `Try..Recover`. |
| A task stays `[running]` forever in **Active Tasks** | It is likely waiting on a non-limit digital input or a pause flag. Check the Prompter for messages, toggle the sensor in **Digital & Analog I/O**, or click **Abort Selected Task** / **STOP TASKS**. |
| `TControlButton` clicks log `[Offline Preview] UI event: ...` instead of running | **Offline Sim** is unchecked (or `--no-sim` was passed). Check **Offline Sim** in the status bar to enable simulation. |
