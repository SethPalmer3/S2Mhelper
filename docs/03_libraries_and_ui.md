# 03 — Motor Controller Libraries & Snap2Motion UI Reference

This document details the motion-control firmware objects built into `MotionLib32.dll`, the controller-specific libraries shipped in `For_*/standard.inc`, the Modbus & distributed network libraries (`ModbusSlave.inc` and `*.enc`), and the Snap2Motion Console UI & Graphical Block programming system.

---

## 1. Firmware Built-In Motion Control Library (`MotionLib32.dll`)

When `InitializeCompiler` runs, `MotionLib32.dll` pre-populates the global `SYSTEM` scope with built-in hardware objects whose entry points bind directly into the controller firmware.

### 1.1 Single-Axis Motion (`T1Axis`)
Hardware axes are pre-instantiated as `XAxis`, `YAxis`, `ZAxis`, `UAxis`, `VAxis`, `WAxis`, `RAxis`, `SAxis`, `TAxis`, `OAxis`, `PAxis`, `QAxis`, `LAxis`, `MAxis`, `NAxis`, `IAxis`, `PsuedoAxis`, and the indexed array `Axis[1..16]`. User-defined 1-axis groups in Snap2Motion are declared as `var MyMotor: T1Axis;` and bound via `MyMotor.Initialize(XAxis);`.

#### Motor & Drive Configuration
| Method | Description |
| :--- | :--- |
| `Initialize(var anAxis: T1Axis)` | Binds this logical axis object to a physical axis (`XAxis`, `Axis[1]`, etc.). |
| `SetMotorType(aType: longint)` | Selects `StepperMotor` (`$0`), `ServoMotor` (`$0008`), or `ServoMotorNoDac` (`$0108`). |
| `SetMotor(aState: boolean)` / `SetServo(aState: boolean)` | Turns motor power / servo loop `on` (`true`) or `off` (`false`). |
| `SetEnable(aState: boolean)` | Controls the hardware amplifier enable output. |
| `SetCountsPerUserUnit(aCount: double)` | Scaling factor converting user units (mm, inches, revs) to encoder/step counts. |
| `SetMicrostepsPerStep(aCount: longint)` | Configures microstepping resolution (e.g., `256`). |
| `SetStepWidth(aWidth: longint)` | Configures step pulse width. |
| `SetMinimumStepSpeed(aSpeed: double)` | Minimum step rate floor. |
| `SetCoordinateInversion(aState: boolean)` | Reverses positive motion direction in user coordinates. |
| `SetLoopInversion(aState: boolean)` / `SetEnableInversion(aState: boolean)` | Reverses feedback polarity / enable signal polarity. |

#### PID Servo Loop & Feedforward Tuning
| Method | Description |
| :--- | :--- |
| `SetGain(aGain: longint)` / `Gain: longint` | Proportional gain (`Kp`). |
| `SetZero(aZero: longint)` / `Zero: longint` | Derivative/zero term (`Kd`). |
| `SetIntegrator(aKi: longint)` / `Integrator: longint` | Integral gain (`Ki`). |
| `SetCommandedTorque(aTorque: longint)` / `CommandedTorque: longint` | Direct torque command (`MinTorque = -2040` .. `MaxTorque = 2039`). |
| `SetTorqueLimit(aTorque: longint)` / `SetTorqueOffset(aTorque: longint)` / `SetDAC(aTorque: longint)` | Torque clamping, bias offset, and raw DAC output. |
| `SetFrictionFeedForward(v)` / `SetVelocityFeedForward(v)` / `SetAccelFeedForward(v)` | Friction, velocity, and acceleration feedforward terms (`double`). |
| `SetErrorLimit(anErrorLimit: double)` / `ErrorLimit: double` | Following-error fault threshold. |
| `SetPositiveLimit(aLimit: double)` / `SetNegativeLimit(aLimit: double)` | Software travel limits. |

#### Trajectory Generation & Motion Commands
| Method | Description |
| :--- | :--- |
| `SetSpeed(aSpeed: double)` / `Speed: double` | Cruise velocity in user units/sec. |
| `SetAccel(anAccel: double)` / `Accel: double` | Acceleration in user units/sec². |
| `SetDecel(aDecel: double)` / `Decel: double` | Deceleration in user units/sec². |
| `MoveTo(aDistance: double)` / `MoveBy(aDelta: double)` | **Blocking** absolute / relative trapezoidal move (yields until finished). |
| `BeginMoveTo(aDistance: double)` / `BeginMoveBy(aDelta: double)` | **Non-blocking** absolute / relative move. |
| `Jog(aSpeed: double)` | Continuous velocity move (signed speed; `0` stops). |
| `Stop` / `BeginStop` / `Abort` | Controlled deceleration stop (blocking / non-blocking) or immediate halt. |
| `WaitUntilMoveIsFinished` / `MoveIsFinished: boolean` | Blocks until / polls whether trajectory has completed. |
| `BeginMoveAlongCurve(aDecel: double)` | Starts buffered multi-segment contour motion using `MoveBuffer`. |

#### Position, Encoder, Capture & Status Queries
| Method | Description |
| :--- | :--- |
| `ActualPosition: double` / `SetActualPosition(p)` | Current actual (encoder/step) position in user units. |
| `CommandedPosition: double` / `SetCommandedPosition(p)` | Current trajectory generator target position. |
| `EncoderPosition: double` / `SetEncoderPosition(p)` | Raw encoder feedback position. |
| `ErrorPosition: double` | Following error (`CommandedPosition - ActualPosition`). |
| `DestinationPosition: double` / `ProfilePosition: double` / `ProfileVelocity: double` / `ProfilePhase: longint` | Active profile telemetry. |
| `SetCaptureSource(src)` / `SetCaptureTrip(state)` / `ArmCapture` / `CaptureHasTripped: boolean` / `CapturePosition: double` | Hardware high-speed position latch for homing and registration. |
| `SetComparePosition(p)` / `ArmCompare` / `CompareHasTripped: boolean` | Hardware position-compare trigger output. |
| `ServoIsOn`, `MotorIsOn`, `EnableIsOn`, `IsPhysical`, `LoopInversionIsOn`, `CoordinateInversionIsOn`, `ABit`, `BBit`, `IBit`, `CaptureBit` | Boolean hardware/encoder status flags. |

---

### 1.2 Multi-Axis Coordinated Motion (`T2Axis`–`T6Axis` & `T2Vector`–`T6Vector`)
Pre-instantiated coordinated axis groups: `XYAxis` (`T2Axis`), `XYZAxis` (`T3Axis`), `XYZUAxis` (`T4Axis`), `XYZUVAxis` (`T5Axis`), `XYZUVWAxis` (`T6Axis`).

- **Vector Types**: `T2Vector` (`X, Y: double`), `T3Vector` (`X, Y, Z`), `T4Vector` (`X..U`), `T5Vector` (`X..V`), `T6Vector` (`X..W`), plus `T2SingleVector` (`X, Y: single`). Each exposes `.Init(...)` and `.Length: double`.
- **Coordinated Axis Methods** (inherits `T1Axis` speed/accel/decel/stop/status plus):
  - `MoveTo(X, Y, ...)` / `BeginMoveTo(X, Y, ...)` / `MoveBy(dx, dy, ...)` / `BeginMoveBy(dx, dy, ...)`
  - `MoveToVector(var v: T2Vector)` / `BeginMoveToVector(var v)` / `MoveByVector(var v)` / `BeginMoveByVector(var v)`
  - `GetActualPositionVector(var v)` / `GetCommandedPositionVector(var v)` / `GetErrorPositionVector(var v)` / `SetCommandedPositionVector(var v)`
  - `AppendMoveTo(...)` / `AppendMoveBy(...)` / `AppendArc(cx, cy, theta)` — Appends linear/circular segments into `MoveBuffer` (`TMoveBufferInternal`) for continuous contoured path motion.

---

### 1.3 Low-Level Hardware, Memory & File Objects
- **`Server` (`TSERVERINTERNAL`)**: Direct memory-mapped & port I/O access (`MemReadByte`, `MemReadWord`, `MemReadLongint`, `MemWriteByte`, `MemWriteWord`, `MemWriteLongint`, `PortReadByte`, `PortReadWord`, `PortWriteByte`, `PortWriteWord`, `PortWriteLongint`, `Fstat`, `SetFStat`).
- **`IsoIo` (`TISOIOINTERNAL`)** and global wrappers: Isolated digital I/O (`InputBit(bit): boolean`, `OutputBitIsOn(bit): boolean`, `SetOutputBit(bit, state)`, `SetFailSafe(state)`, `ConfigureIOBitAsOutput(bit, state)`, `IOBitConfiguredAsOutput(bit)`).
- **`TFile`**: Host/controller file I/O (`Assign(Filename)`, `Reset`, `Rewrite`, `Close`, `EndOfFile: boolean`, `Read`, `ReadLn`, `Write`, `WriteLn`, `ReadLongint`, `ReadlnLongint`, `AdvanceToNumber`).
- **System Globals**: `CodeOrigin`, `CodeCapacity`, `DataOrigin`, `DataCapacity`, `SampleCounter`, `SampleRate`, `SetSampleRate(hz)`, `FirmwareVersion`, `TimeRemaining`, `WatchdogHasTripped`, `ResetWatchdog`, `UserHasDisabled`, `ShutdownAllAxes`.

---

## 2. Target Controller Libraries (`For_*/standard.inc`)

Every controller folder ships a `standard.inc` automatically included before user code via `standard.aut`.

### 2.1 Common Objects Across Cub / OEM-2T / IMC / MMC
| Object / Type | Purpose & Key Methods |
| :--- | :--- |
| **`FlashManager`** | Manages non-volatile Flash program storage (`SaveProgram`, `EraseProgram`, `ProgramIsErased`, `EraseSectorWrtBase`, `ProgramPhraseString`) and **wear-leveled persistent variables** (`LoadPersistentData`, `MaintainPersistentData`, `RewritePersistentData`, `SavePersistentWordAtIndex`, `SavePersistentLongintAtIndex`, `SavePersistentDoubleAtIndex`). Uses 8-byte tagged phrases (`$55 $AA <type:4|idx_hi:4> <idx_lo> <val:4>`) in flash sector `$7E000`/`$FE000`. |
| **`TDigitalInput`** | Named digital input wrapper (`Initialize(Module, Index, Inverted)`, `IsOn`, `IsOff`, `DirectValue`, `Turn` for simulated `Index=0`). Supports local (`Module=$10`) and remote neighbor/distributed inputs. |
| **`TDigitalOutput`** | Named digital output wrapper (`Initialize(Module, Index, Inverted)`, `Turn(State)`, `IsOn`, `IsOff`). Tracks `ReadbackState` and handles polarity inversion. |
| **`TAnalogInput`** | Named ADC input (`Initialize(Module, Index)`, `Voltage: single` via `AnalogInput(Index)`). |
| **`TAnalogOutput`** | Named DAC output (`Initialize(Module, Index)`, `SetVoltage(Voltage: single)` via `SetAnalogOutput`). |
| **`TPersistentBoolean`**, **`TPersistentInteger`**, **`TPersistentDouble`** | Flash-backed variables (`Initialize(Index)`, `SetValue(v)`, `Value`, `IncrementBy(delta)`) that automatically timestamp changes for background wear-leveled saving by `FlashManager.MaintainPersistentData`. |
| **Helper Procedures** | `Initialize` (hardware init called by `AutostartAll`), `TurnYellowLED(State)`, `SetCurrent(var anAxis: T1Axis; Amps: single)`, `SetMicrostepsPerStep(anAxis, Microsteps)`, `AnalogInput(Index): single`, `SetAnalogOutput(Index, Voltage)`, `WaitUntilTaskIsFinished(Addr)`, `EditorReadlnDouble`, `ListBoxReadlnDouble`, `FileReadDouble`, `FileReadlnDouble`, `SaveImage(Plate)`, `UserTask1..16`, `UserSoftwareStop`. |

### 2.2 Hardware-Specific Controller Extensions
- **`For_Cub` & `For_OEM-2T`** (`For_Cub/standard.inc`, `For_OEM-2T/standard.inc`):
  - `Registers`: NXP Kinetis Cortex-M4 peripheral register constants (`ADC0Base=$4003B000`, `ADC1Base=$400BB000`, `PortA..PortE` input/set/clear/direction registers at `$400FF004..$400FF108`).
  - `Trinamic`: Bit-banged SPI driver for Trinamic stepper driver ICs (`Setup(CS)`, `WritePacketReadResult(CS, Value)`, `LoadIndicator(CS)` for StallGuard load feedback, plus `SetCurrent` and `SetMicrostepsPerStep`).
  - `{$IF ct_OEM_2T = 2}`: 512VDC high-capacity variant with `EraseSectorWrtBase512VDC`, `ProgramLongword`, `RamCodeCapacity = 12500`, and flash code redirection `{$F $26000 $3FFFF}`.
- **`For_IMC`** (`For_IMC/standard.inc`):
  - `ST486` object hierarchy (`ST486.SPI`, `ST486.Trinamic`, `ST486.FPGA`): Integrated motor controller with SPI scaling resistor (`SetMaxCurrentToAmps`, `TurnPWMMode`, `MaintainDriveMode`) and onboard FPGA closed-loop stepper interface (`SetCurrentToPercentage`, `RotorLeadLagSteps`, `SetEncoderLineCount`, `SetClosedLoopInversion`, `RefreshClosedLoopsettings`, `PowerSupplyVoltage`).
- **`For_MMC`** (`For_MMC/standard.inc`):
  - `NeighborCommunication`: High-speed inter-module bus for multi-module MMC stacks (`ProcedureAxisSingle`, `ProcedureAxisWord`, `ProcedureAxisLongint`, `LongintFunctionNibbleParam`, etc.).
  - 3-channel `Trinamic` SPI (`CS1`–`CS3`, `LoadIndicator1`–`3`, `SetRS485Mode`).
  - Built-in Ethernet socket firmware primitives (`EthernetPoll`, `EthernetSocketInitialize`, `EthernetDataPresent`, `EthernetGetData`, `EthernetWriteBuffer`, `EthernetSetLongintIPAddress`) serviced by `MaintainEthernetPolling`.
- **`For_MAC`** (`For_MAC/standard.inc`):
  - Legacy x86 MAC controller library with `KDrive` stepper driver and legacy byte-oriented `FlashManager(TPlate)`.

---

## 3. Additional Communication & Network Libraries

### 3.1 Modbus RTU Slave (`ModbusSlave.inc` & `MMI_Const.inc`)
Available in `For_OEM-2T`, `For_MMC`, and `For_MAC`:
- **`Modbus` object**: Implements Modbus RTU register/coil mapping, CRC/response framing (`PatchMessageLength`, `ResponseAppendByte`, `ResponseAppendWord`), typed multi-register accessors (`SetLongintRegister`/`LongintRegister`, `SetSingleRegister`/`SingleRegister`, `SetDoubleRegister`/`DoubleRegister`), and persistent coil/register save hooks (`SavePersistentModbusCoilValueAt`, `SavePersistentModbusRegisterValueAt`).
- **Typed Modbus I/O Wrappers**: `TModbusCoil` (`Turn`, `IsOn`, `IsOff`), `TModbusWord`, `TModbusLongint`, `TModbusSingle` (`SetValue`, `Value`).
- **`MMI_Const.inc`** (`Resources/Methods Of Use/Modbus Motion Interface/`): Register address constants for the standard Modbus Motion Interface (control word, status word, position/velocity/accel/decel/command registers).

### 3.2 Distributed Multi-Controller Networks (`*.enc`)
Located in `Resources/Remote Networks/` and `Resources/Utility Programs/` (encrypted with the `{$E+}` hex cipher and transparently decrypted by our Python compiler):
- **RS-232 Ring Networks (`OEM2T_Network.enc`, `MMC_Network.enc`, `IMC_Network.enc`)** and their slave firmware responders (`OEM2T_Responder.enc`, `MMC_Responder.enc`, `IMC_Responder.enc`):
  - **`MasterComm`**: RS-232 ring master protocol engine (`Initialize(NumberOfSlaveControllers)`, `SetBaudRate`, `Mount`/`Dismount`, `DetectRemoteControllers`, `RecoverCommunication`, binary command framing & checksums).
  - **`TDistributedController`**, **`TDistributedT1Axis`**, **`TDistributedDigitalInput`**, **`TDistributedDigitalOutput`**, **`TDistributedAnalogInput`**, **`TDistributedAnalogOutput`**, **`TDistributedUserLongint`**, **`TDistributedUserSingle`**, **`TDistributedUserBoolean`**, and **`ModuleTable`**: Mirror the exact local `T1Axis` / `TDigital*` / `TAnalog*` APIs transparently over the serial ring so the master controller can command remote axes and I/Os with identical Douloi Pascal syntax.
    - **Verified `TDistributedT1Axis` API differences** (from `For_OEM-2T\Resources\Remote Networks\OEM2T_Network.enc`):
      - Uses `.Initialize(Responder<N>, AxisIdx)` instead of local `.Init(Axis[AxisIdx])`.
      - `SetMicrostepsPerStep(Microsteps)` is a **method** on `TDistributedT1Axis` (whereas local `T1Axis` uses the free procedure `SetMicrostepsPerStep(anAxis, Microsteps)` from `standard.inc`).
      - Exposes `SetCountsPerUserUnit(...)` but has **no** `CountsPerUserUnit` getter method.
      - Distributed I/O (`TDistributedDigitalInput`/`Output`, `TDistributedAnalogInput`/`Output`) passes `Responder<N>.NodeNumber` as the first argument to `.Initialize(...)`.
  - **`*_Responder.enc`**: Slave-side binary command dispatcher (`BinaryCommand[]`, `Fifo`, `Comm`, `Comm2`, `Mapper`, and `bb_*` command handlers for remote motion, I/O, and user tasks).
- **Animatics SmartMotors (`Animatics SmartMotors.enc`)**:
  - Serial network driver exposing SmartMotor actuators through the same `MasterComm` + `TDistributedT1Axis` / `TDistributedDigital*` abstraction (`SendCommand`, `SendCommandLongintParam`, `ForceCommandNoEcho`).

---

## 4. Snap2Motion UI System & Graphical Block Programming

Snap2Motion combines an embedded motion controller with a **host-rendered Console UI** controlled directly from Douloi Pascal code running on the controller (via `MotionLib32.dll` host-object RPC).

### 4.1 Console Window & Control Hierarchy (`.DSM` -> Douloi Pascal)
Every Snap2Motion project contains one or more top-level **Control Plates** (`TControlPlate`, default `"Main"`). In `source.aut`, each plate compiles to an object inheriting from `TPlate`, and each child widget compiles to a member variable or sub-object inside its parent plate:

| `.DSM` Control Class | Douloi Pascal Base Type | Role & Properties |
| :--- | :--- | :--- |
| `TControlPlate` | `TPlate` | Top-level or popup console window (`title`, `window_style`, `children`, `defined_data`, `procedures`, `block_stream`). |
| `TControlButton` | `TButton` | Push button (`caption`, `checked_flag`); supports `Click`, `MouseDown`, `MouseUp` event procedures and `SetCaption(str)`. |
| `TControlStatic` | `TStatic` | Read-only text/numeric display (`text`, `Write`, `WriteLn`, `Clear`, `SetDecimalPlace`, `CenterJustify`). |
| `TControlEditor` | `TEditor` (inherits `TStatic`) | Editable text/numeric input box (`default_value`, `text_alignment`, `Reset`, `Read`, `ReadLn`, `ReadLongint`, `ReadlnLongint`, `AdvanceToNumber`). |
| `TControlListBox` | `TListBox` (inherits `TStatic`) | Full-size (`list_style=1`) or drop-down (`list_style=2`) list (`SetSelectionIndex`, `GetSelectionIndex`, `SetTabStops`, `Click`, `DoubleClick`). |
| `TPrompter` | `TPrompter` (global `Prompter`) | Built-in diagnostic/console log window (`Prompter.WriteLn(...)`). |
| `TBitmapPart` / `TBumpPart` | Image / indicator widget | Static bitmap or visual indicator controls on a plate. |

### 4.2 `TPlate` Windowing, Graphics & Dialog API
Every `TControlPlate` inherits the full `TPlate` API from `MotionLib32.dll`:

#### Window Lifecycle
- `PopUp` — Opens a non-modal popup plate window.
- `PopUpModal` — Opens a modal popup plate.
- `PopUpUnder(PlatePointer)` — Positions a popup plate below another plate.
- `Close` — Closes the plate window.
- `Update` / `UpdateLast` / `Clear` / `ClearLast` / `Inspect` — Refreshes or clears drawn graphics.

#### 2D Vector Drawing & Styling
- `SetCoordinateFrame(X1, Y1, X2, Y2: double)` — Maps world coordinates onto the plate canvas.
- `SetLineStyle(style: integer)` — `Solid` (`0`), `Dash` (`1`), `Dot` (`2`), `DashDot` (`3`), `DashDotDot` (`4`).
- `SetLineColor(color: integer)` / `SetBodyColor(color: integer)` — Standard colors: `Black` (`0`), `Red` (`1`), `Green` (`2`), `Blue` (`3`), `Yellow` (`4`), `Magenta` (`5`), `Cyan` (`6`), `White` (`7`), `Invisible` (`8`).
- `SetLineColorRGB(R, G, B)` / `SetBodyColorRGB(R, G, B)` / `SetLineColorObject(var c: TColor)` / `SetBodyColorObject(var c: TColor)` — Custom 24-bit RGB colors (`TColor.Init(R, G, B)`).
- `DrawLine(X1, Y1, X2, Y2)` — Draws a line segment.
- `DrawRectangle(X1, Y1, X2, Y2)` / `DrawRoundedRectangle(X1, Y1, X2, Y2)` — Draws axis-aligned rectangles.
- `DrawEllipse(X1, Y1, X2, Y2)` / `DrawDiamond(X1, Y1, X2, Y2)` — Draws ellipses and diamonds.
- `DrawText(X1, Y1, var Text: string)` / `SetTextHeight(h: double)` — Draws scaled vector text.
- `DrawBitMap(var Filename)` / `PaintBitMap(var Filename)` / `SaveImageToFilename(var Filename)` — Loads or exports `.bmp` images.
- `GetOpenFileName(var Filename): boolean` / `GetSaveFileName(var Filename): boolean` — Shows standard Windows open/save file dialogs.

### 4.3 Project Startup & UI Event Lifecycle
When a compiled project starts on the controller, `Snap2Motion.exe` launches **`AutostartAll`** (or **`FlashAutostartAll`** on boot from flash), which executes in a deterministic sequence:

```mermaid
flowchart LR
    A["AutostartAll"] --> B["SetSampleRate(Hz)<br/>Initialize (standard.inc)"]
    B --> C["Initialize Axes & Named IOs<br/>+ Variable Initial Values"]
    C --> D["Plate.AutoInitialize<br/>Plate.Setup"]
    D --> E["BeginTask(Autostart procs)<br/>BeginTask(OnEventDispatcher)"]
    E --> F["WaitForOtherAutostartsToFinish<br/>BeginTask(AutostartLast)"]
```

- **Plate Event Hooks**: `Setup` (runs synchronously during startup), `AutoInitialize` / `AutoSetup` (auto-generated display/control init), `Autostart` (spawned as concurrent task), `AutostartLast` (waits for all `Autostart` tasks via `WaitForOtherAutostartsToFinish` before running), `MouseDown`, `MouseDrag`, `MouseUp`, `DoubleClickLeft`, `CanClose: boolean`.
- **Control Event Hooks**: `Click` (buttons/listboxes), `DoubleClick` (listboxes), `MouseDown` / `MouseUp`, plus `AutoUpdateDisplay` (background task polling live values into console display fields).
- **`OnEventDispatcher`**: Background polling loop wrapped in `try ... recover HandleOnEventDispatcherFault(EscapeCode)` that monitors rising-edge conditions (`StateN and (not StateNM1)`) defined by `TBlock_OnEvent` blocks and launches their `OnEventActions_<N>` tasks.
- **`SoftwareStop`**: Invoked by the console Stop button to call `ShutdownAllAxes` and user-defined `UserSoftwareStop`.

### 4.4 Graphical Block System (`block_stream` -> Douloi Pascal)
In Snap2Motion's Blocks editor, visual programs are stored inside each control's `block_stream` as a **pre-order depth-first tree** of typed `BlockNode` records separated by `BlockGap` markers:

| Block Class | Role | Generated Douloi Pascal |
| :--- | :--- | :--- |
| `TBlock_H` | Event/entry header (`Setup`, `Autostart`, `AutostartLast`, `MouseDown`, etc.) | `procedure <Plate>.<Name>; begin ... end;` |
| `TBlock_Procedure` | User-named graphical procedure | `procedure <Plate>.<Name>; begin ... end;` |
| `TBlock_OnEvent` | Edge-triggered event handler with boolean condition | `OnEventActions_<N>` procedure + edge detector in `OnEventDispatcher` |
| `TBlock` | Standard statement block (moves, delays, assignments, calls) | Concatenates each `BlockField`'s emitted Pascal code + `;` |
| `TBlock_Tasks` | Task wrapper (`BeginTask`, `AbortTask`, `SuspendTask`, etc.) | `<TaskOp>(TaskAddr(<InnerBlock>));` |
| `TBlock_C` | Control container (`while ... do`, `if ... then`, `for ... do`) | `<header> begin <inner blocks> end;` |
| `TBlock_E` | Two-branch `if ... then ... else ...` container | `if <cond> then begin ... end else begin ... end;` |
| `TBlock_R` | Post-test loop container | `repeat <inner blocks> until <cond>;` |
| `TBlock_Show` | Display/popup block | Show/update statement |
| `TNumericExpression` / `TBooleanExpression` | Nested expression pill inside any `BlockField` | Parenthesized expression built recursively from its child fields |
| `TComment` | Visual comment box | `{ ... }` Pascal comment |

Each `BlockField` directly embeds its Pascal code fragment (`pascal_code` on `TStaticField`, `code_name` on `T*ListField`/`TLocalListField`/`TParameterNameField`, `qualified_name` on `TPathNameField`, formatted literal on `TNumericField`/`TBooleanField`/`TStringField`, or conditional `[index]` on `TConditionallyPresentIndexField` when `value_flag='TRUE'`), allowing `project_codegen.py` to reconstruct authentic, compilable Douloi Pascal straight from the parsed `.DSM` AST.
