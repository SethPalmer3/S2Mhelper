# 08 — Snap2Motion `.DSM` Project File Format Specification

This document is the complete, line-by-line reference for Snap2Motion's native `.DSM` project file layout — documenting **every record type, every field, its exact wire encoding, and how it affects UI rendering, code generation (`standard.aut` / `source.aut`), and controller runtime behavior**.

All details are verified against `Snap2Motion.exe`, `dsm_decompiler.py`, `douloi_compiler/project_codegen.py`, and real `.DSM` example projects.

---

## 1. File Encoding & Primitive Value Conventions

| Property | Exact Format | Notes |
| :--- | :--- | :--- |
| **Character encoding** | `latin-1` (Windows-1252 single-byte) | Never save with a UTF-8 BOM — `Snap2Motion.exe` expects line 1 to be literally `Douloi Block Program`. |
| **Line endings** | CRLF (`\r\n`) | Every field occupies exactly one line (except multi-line source blocks prefixed by an explicit line count). |
| **Booleans** | `TRUE` or `FALSE` | Always uppercase in native files. |
| **Floating-point numbers** | Delphi `WriteLn` scientific notation | Example: ` 1.00000000000000E+0001` (leading space for non-negative, `-` for negative, 14 fractional digits, 4-digit signed exponent). Parsed as standard IEEE-754 `float`. |
| **2D points / rectangles** | Space-separated integers | Controls use two lines: `x1 y1` (`top_left`) and `x2 y2` (`bottom_right`). Graphical fields use one 4-int line `left top right bottom`; graphical blocks use one 5-int line `x y color width height`. |
| **Reference lines** | `<id> {reference}` | Integer object ID followed by a Pascal comment suffix. `0` means unreferenced; non-zero IDs link cross-references (such as UI elements, persistent items, or graphical blocks). |
| **Persistent index lines** | `<idx>   {persistent index}` | Used at the end of `TNamedIO` for persistent variables (`io_type` 5–9). |
| **Delphi `TColor` integers** | 24-bit BGR (`0x00BBGGRR`) or negative Win32 system color | Positive: `R = c & 0xFF`, `G = (c >> 8) & 0xFF`, `B = (c >> 16) & 0xFF` (e.g., `255` = red, `16777215` = white). Special: `536870911` (`0x1FFFFFFF`) = `clNone` (default button face), `536870912` (`0x20000000`) = `clDefault`. Negative: `c & 0xFF` indexes Win32 system colors (e.g., `-16777211` = `clWindow` white, `-16777208` = `clWindowText` black, `-16777201` = `clBtnFace` gray). |
| **Font style bitmask (`font_flag`)** | Integer bitmask | Bit `0` (`1`) = regular/default, bit `1` (`2`) = **Bold** (`3` = regular + bold), bit `2` (`4`) = *Italic*. |

---

## 2. Top-Level File Layout

A `.DSM` file is strictly sequential from line 1 to EOF. Every repeating section is preceded by its exact integer element count:

| Order | Line(s) | Field / Section | Effect on Project |
| :---: | :--- | :--- | :--- |
| 1 | `Douloi Block Program` | `header` | Fixed magic header checked by `Snap2Motion.exe` and `dsm_decompiler.py`. |
| 2 | `Version 1.41` | `version` | Snap2Motion project format version string (preserved on round-trip). |
| 3 | `<N>` | `axis_count` | Exact count of `TAxisGroup` records immediately following. |
| 4 | *(N records)* | `axis_groups[]` | Hardware motor / axis group declarations (see Section 3). |
| 5 | `<M>` | `io_count` | Exact count of `TNamedIO` records immediately following. |
| 6 | *(M records)* | `named_ios[]` | Named digital/analog I/O and persistent variable declarations (see Section 4). |
| 7 | `<K>` | `control_count` | Exact count of top-level controls (always `1`, the root `Main` `TControlPlate`). |
| 8 | *(K recursive trees)* | `controls[]` | Root `TControlPlate` (`Main`) recursively containing all nested plates, UI widgets, code, and graphical blocks (see Sections 5–7). |
| 9 | *(Footer block)* | `ProjectFooter` | Startup view, servo sample rate, preprocessor defines, network `.enc` include, custom colors, and trailing lines (see Section 8). |

---

## 3. Axis Groups (`TAxisGroup`)

Each `TAxisGroup` occupies **18 lines** and defines a logical motion axis (or multi-axis coordinated group) declared as a global variable in `source.aut` (`var <name>: T<n>Axis;` for local Master axes, or `var <name>: TDistributedT<n>Axis;` for distributed Responder axes) and initialized inside `AutostartAll` and shut down inside `SoftwareStop`.

Binary verification against `Snap2Motion.exe` (`TAxisGroup.Store @ 0x2534e8`, `Autostart @ 0x253b60`, `VarDecl @ 0x2543d0`, RTTI `@ 0x252f80`) established that `int_params[1]` (Delphi field `+0x10` = `GroupType`) selects the local Master vs. distributed Responder controller node:

| Offset | Example Line | Field Name | Type | Meaning & Effect on Project |
| :---: | :--- | :--- | :--- | :--- |
| +0 | `TAxisGroup` | *(class tag)* | literal | Record class identifier. |
| +1 | `0 {reference}` | `reference`, `reference_suffix` | `int` + suffix | Internal object reference ID. |
| +2 | `Elevator` | `name` | `str` | Global Douloi Pascal variable name (`T<n>Axis` when `int_params[1] = 0`, `TDistributedT<n>Axis` when `1 <= int_params[1] <= 15`). Must be a valid unique Pascal identifier. |
| +3 | `1` | `int_params[0]` | `int` | **Number of axes** in this group (`1`–`6`). Selects `T<n>Axis` (local) or `TDistributedT<n>Axis` (remote). |
| +4 | `0` | `int_params[1]` | `int` | **Controller / Responder Node Number (`GroupType`, `+0x10`)**: `0` = local Master controller; `1..15` = distributed Responder node `N` (automatically declares `var Responder<N>: TDistributedController;` once per unique node across `axis_groups` and `named_ios`). |
| +5..+10 | `1`, `0`, `0`, `0`, `0`, `0` | `int_params[2..7]` | 6 × `int` | **Hardware axis channel indices** on that controller node (1-based: `1`=`Axis[1]`/`XAxis`, `2`=`Axis[2]`/`YAxis` on OEM-2T, up to 6 axes for `T6Axis`; unused slots are `0`). Local axes emit `Name.Init(Axis[idx]);`; distributed axes emit `Responder<N>.Initialize(<N>);` and `Name.Initialize(Responder<N>, idx);`. |
| +11 | ` 1.00000000000000E+0001` | `default_speed` | `float` | Default slew velocity in user units/sec. Emits `Name.SetSpeed(...);` in `AutostartAll`. |
| +12 | ` 7.50000000000000E+0001` | `default_accel` | `float` | Default acceleration in user units/sec². Emits `Name.SetAccel(...);` in `AutostartAll`. |
| +13 | ` 7.50000000000000E+0001` | `default_decel` | `float` | Default deceleration in user units/sec². Emits `Name.SetDecel(...);` in `AutostartAll`. |
| +14 | `FALSE` | `invert_coords` | `bool` | Reverses positive/negative direction sign. Emits `Name.SetCoordinateInversion(TRUE/FALSE);`. |
| +15 | ` 5.12000000000000E+0004` | `counts_per_unit` | `float` | Encoder/step counts per user unit (mm, rev, deg). Emits `Name.SetCountsPerUserUnit(...);`. |
| +16 | `256` | `micro_steps_per_step` | `int` | Stepper driver microstepping resolution (e.g., `256`). When nonzero, local axes emit the free procedure `SetMicrostepsPerStep(Name, 256);`, while distributed axes (`1 <= int_params[1] <= 15`) emit the method `Name.SetMicrostepsPerStep(256);`. |
| +17 | `FALSE` | `flag_2` | `bool` | Auxiliary axis flag (preserved verbatim on round-trip). |

### Local vs. Distributed `TAxisGroup` Codegen & Collision Pitfall

```pascal
{ Local Master axis: int_params = [1, 0, 1, 0, 0, 0, 0, 0] }
var Elevator:T1Axis;
{ In AutostartAll: }
  Elevator.Init(Axis[1]);
  Elevator.SetCountsPerUserUnit(51200);
  SetMicrostepsPerStep(Elevator,256);
  Elevator.SetSpeed(10);
  Elevator.SetAccel(75);
  Elevator.SetDecel(75);
  Elevator.SetCoordinateInversion(FALSE);

{ Distributed Responder axis: int_params = [1, 1, 1, 0, 0, 0, 0, 0] }
var Responder1:TDistributedController;
var RemoteAxis:TDistributedT1Axis;
{ In AutostartAll: }
  Responder1.Initialize(1);
  RemoteAxis.Initialize(Responder1,1);
  RemoteAxis.SetCountsPerUserUnit(4000);
  RemoteAxis.SetMicrostepsPerStep(256);
  RemoteAxis.SetSpeed(100);
  RemoteAxis.SetAccel(1000);
  RemoteAxis.SetDecel(1000);
  RemoteAxis.SetCoordinateInversion(FALSE);
```

**Hardware Collision Pitfall**: If multiple single-axis `TAxisGroup`s share the same `(int_params[1], int_params[2])` slot — for example, if remote Responder axes are accidentally left at `int_params[1] = 0` — every axis collides on local Master `Axis[1..2]`. Later entries in `AutostartAll` silently overwrite earlier entries' `CountsPerUserUnit`, `Speed`, `Accel`, and `Decel` on the same physical axis, which can trigger OEM-2T runtime **Escape Code `31` (`ParameterOutOfRange`)** whenever `speed * counts_per_unit` exceeds the 2.0 MHz maximum step rate. The validator flags duplicate `(node, axis_index)` assignments with the `AXIS_GROUP_COLLISION` warning.

---

## 4. Named I/O & Persistent Variables (`TNamedIO`)

Each `TNamedIO` occupies **8 lines** and declares a global digital/analog I/O channel or battery/flash persistent variable in `source.aut`, plus its `Initialize(...)` call in `AutostartAll`.

| Offset | Example Line | Field Name | Type | Meaning & Effect on Project |
| :---: | :--- | :--- | :--- | :--- |
| +0 | `TNamedIO` | *(class tag)* | literal | Record class identifier. |
| +1 | `0 {reference}` | `reference`, `reference_suffix` | `int` + suffix | Internal reference ID. |
| +2 | `SourceVacuumSensor` | `name` | `str` | Global Douloi Pascal variable name. |
| +3 | `3` | `param_1` | `int` | **Network node / module**: `16` (`$10`) = local Master controller physical I/O (`TDigital*` / `TAnalog*`); `1..15` = distributed Responder node `N` (automatically declares `var Responder<N>: TDistributedController;`, uses `TDistributed*` classes, and passes `Responder<N>.NodeNumber` as the first argument to `.Initialize(...)`); `0` with `channel = 0` = unmapped/virtual software I/O (never reads real pins or drives physical outputs — flagged by the validator as `UNMAPPED_NAMED_IO` for `io_type` `1..4`). |
| +4 | `1` | `io_type` | `int` (`1..9`) | Selects the Douloi Pascal type (see table below). |
| +5 | `1` | `channel` | `int` | Hardware I/O bit/channel number passed to `Name.Initialize(...)`. Channel `0` on physical `io_type` `1..4` triggers an `UNMAPPED_NAMED_IO` validator warning. |
| +6 | `TRUE` | `inverted` | `bool` | Active-low polarity inversion passed as the final boolean to `TDigitalInput`/`TDigitalOutput.Initialize(..., TRUE/FALSE)`. |
| +7 | `0   {persistent index}` | `persistent_index`, `persistent_suffix` | `int` + suffix | Non-volatile storage slot index passed to `Name.Initialize(idx)` when `io_type` is `5..9`. |

### `TNamedIO.io_type` Mapping

| `io_type` | Local (`param_1 == 0` or `>= 16`) | Distributed (`1 <= param_1 <= 15`) | `AutostartAll` Initialization |
| :---: | :--- | :--- | :--- |
| `1` | `TDigitalInput` | `TDistributedDigitalInput` | Local: `Name.Initialize(param_1, channel, inverted);`<br>Distributed: `Name.Initialize(Responder<N>.NodeNumber, channel, inverted);` |
| `2` | `TDigitalOutput` | `TDistributedDigitalOutput` | Local: `Name.Initialize(param_1, channel, inverted);`<br>Distributed: `Name.Initialize(Responder<N>.NodeNumber, channel, inverted);` |
| `3` | `TAnalogInput` | `TDistributedAnalogInput` | Local: `Name.Initialize(param_1, channel);`<br>Distributed: `Name.Initialize(Responder<N>.NodeNumber, channel);` |
| `4` | `TAnalogOutput` | `TDistributedAnalogOutput` | Local: `Name.Initialize(param_1, channel);`<br>Distributed: `Name.Initialize(Responder<N>.NodeNumber, channel);` |
| `5` | `TPersistentBoolean` | *(local only)* | `Name.Initialize(persistent_index);` |
| `6` | `TPersistentInteger` | *(local only)* | `Name.Initialize(persistent_index);` |
| `7` | `TPersistentLongint` | *(local only)* | `Name.Initialize(persistent_index);` |
| `8` | `TPersistentSingle` | *(local only)* | `Name.Initialize(persistent_index);` |
| `9` | `TPersistentDouble` | *(local only)* | `Name.Initialize(persistent_index);` |

---

## 5. UI Controls (`TControl*`)

Every UI widget and code plate in a `.DSM` file starts with the **shared `BaseControl` header**, followed by its class-specific tail fields.

### 5.1 Shared `BaseControl` Header (All 5 Control Classes)

| Order | Example Line | Field Name | Type | Meaning & Effect on Project |
| :---: | :--- | :--- | :--- | :--- |
| 1 | `TControlButton` | `class_name` | literal | One of `TControlPlate`, `TControlButton`, `TControlStatic`, `TControlEditor`, `TControlListBox`. |
| 2 | `1024 {reference}` | `reference`, `reference_suffix` | `int` + suffix | Internal ID (non-zero when referenced by graphical blocks or display bindings). |
| 3 | `PauseButton` | `name` | `str` | Control identifier. Becomes a field of its parent plate object (e.g., `Main.PauseButton`) and the prefix for its event tasks (`Main.PauseButton.Click`). |
| 4 | `635 380` | `top_left` | `x1 y1` | Top-left corner in screen/root coordinates (child position on parent plate is `(x1 - plate.x1, y1 - plate.y1)`). |
| 5 | `835 420` | `bottom_right` | `x2 y2` | Bottom-right corner (`width = x2 - x1`, `height = y2 - y1`). |
| 6 | `-16777211` | `bg_color` | Delphi `TColor` | Control background color (see Section 1). |
| 7 | `Tahoma` | `font_name` | `str` | Font family name rendered in the Console UI. |
| 8 | `1` | `font_flag` | `int` | Font style bitmask (`1`=regular, `3`=bold, `5`=italic, `7`=bold+italic). |
| 9 | `-16777208` | `font_color` | Delphi `TColor` | Text foreground color. |
| 10 | `9` | `font_size` | `int` | Font point size. |
| 11 | `0` | `extra_int` | `int` | Reserved/auxiliary control integer (typically `0`). |
| 12 | `3` | `proc_count` | `int` | Exact count of attached event `TUserProcedure` records (`Click`, `MouseDown`, `MouseUp`, `EnterKeyPressed`, `Setup`, `CanClose`, etc.). |
| 13 | *(proc_count records)* | `procedures[]` | `UserCodeBlock[]` | Attached Douloi Pascal event handlers (see Section 6.3). When a control has ≥1 procedure or graphical block, `project_codegen.py` emits `var <Name>: Object(<BaseType>) ... end;`; otherwise a plain `var <Name>: <BaseType>;`. |
| 14 | `nil` *(or blocks + gaps)* | `block_stream[]` | `(BlockNode \| BlockGap)[]` | Graphical block program stream (see Section 7). **Must** be at least `nil` for text-only controls or `Snap2Motion.exe` fails to construct the next record. |
| 15 | `0 0  diagnostic marker` | `diagnostic_marker` | `str` | Terminates `block_stream`. Must contain **two spaces** before `diagnostic marker` (`"  diagnostic marker"`). Stores optional scroll/editor offset integers (`x y`). |

### 5.2 `TControlPlate` (Tail Fields)

Plates represent both visual screens/tabs (`Object(TPlate)`) and logical code modules (empty plates with 0 visible children used to organize helper procedures and variables).

| Offset | Example Line | Field Name | Type | Meaning & Effect on Project |
| :---: | :--- | :--- | :--- | :--- |
| +0 | `Admin` | `title` | `str` | Window/tab caption displayed when the plate is shown (`PopUp`). |
| +1 | `55` | `child_count` (`declared_child_count`) | `int` | **Exact count** of child `TControl*` records immediately following. Must equal `len(children)` — any mismatch crashes `Snap2Motion.exe` (`NextStorableInFile`). |
| +2 | *(child_count trees)* | `children[]` | `BaseControl[]` | Direct child controls and nested sub-plates. Each becomes a member variable inside `var <PlateName>: Object(TPlate)`. |
| +3 | `41` | `data_count` | `int` | Exact count of `DefinedDataItem` records immediately following. |
| +4 | *(data_count items)* | `defined_data[]` | `DefinedDataItem[]` | Constants, variables, types, procedures, functions, and include files scoped to this plate (see Section 6). |
| +5 | `0` | `window_style` | `int` | Win32 window style bitmask for popup plates. |
| +6 | `TRUE` | `flag_1` | `bool` | Plate visibility / auto-open flag. |
| +7 | `FALSE` | `flag_2` | `bool` | Auxiliary plate flag. |
| +8 | `1` | `tail_int` | `int` | Trailing plate state integer (typically `1`). |

### 5.3 `TControlButton` (Tail Fields)

Generates `TButton` (or `Object(TButton)` if it has event handlers). Standard attached events: `Click`, `MouseDown`, `MouseUp`.

| Offset | Example Line | Field Name | Type | Meaning & Effect on Project |
| :---: | :--- | :--- | :--- | :--- |
| +0 | `Run Cycle Test` | `caption` | `str` | Initial text label displayed on the button (modifiable at runtime via `Btn.SetCaption(...)`). |
| +1 | `FALSE` | `checked_flag` | `bool` | Toggle/check state flag (typically `FALSE` for standard push buttons). |

### 5.4 `TControlStatic` (Tail Fields)

Generates `TStatic`. Read-only text/numeric display label updated via `Write`, `Writeln`, `Clear`, and `SetDecimalPlace(width, decimals)`.

| Offset | Example Line | Field Name | Type | Meaning & Effect on Project |
| :---: | :--- | :--- | :--- | :--- |
| +0 | `Cycles` | `text` | `str` | Initial static label text (empty string `""` for dynamic value display boxes). |
| +1 | `1` | `tail_int` | `int` | Display border/alignment hint (`1` typically for static captions, `0` for dynamic value boxes). |

### 5.5 `TControlEditor` (Tail Fields)

Generates `TEditor` (or `Object(TEditor)` if it has `EnterKeyPressed`). Editable text/numeric input box read via `Read`/`Readln` or `EditorReadlnDouble`/`Longint`/`String`.

| Offset | Example Line | Field Name | Type | Meaning & Effect on Project |
| :---: | :--- | :--- | :--- | :--- |
| +0 | `1` | `default_value` | `str` | Initial text populated in the input field on startup. |
| +1 | `1` | `text_alignment` | `int` (`0..2`) | Text justification: `0` = Left, `1` = Center, `2` = Right. |

### 5.6 `TControlListBox` (Tail Fields)

Generates `TListBox` (or `Object(TListBox)` with `Click`/`DoubleClick`). Binary-verified against `Snap2Motion.exe` (`TControlListBox.Save @ 0x0073c67c`, `TControlListBox.Load @ 0x0073c6cc`, `TControlListBox.Create @ 0x0073bd3c`): **no list items are serialized in `.DSM`** (Snap2Motion's `TListPropertyEditor` has no design-time item list); entries are populated strictly at runtime via `Write`/`Writeln` and queried via `GetSelectionIndex`/`SetSelectionIndex`/`Readln`.

| Offset | Example Line | Field Name | Type | Meaning & Effect on Project |
| :---: | :--- | :--- | :--- | :--- |
| +0 | `1` | `list_style` | `int` (`1..2`) | Widget style (`+0x40`, default `1`): `1` = Always Present Full Size (`tk.Listbox`), `2` = Drop Down Style List (`ttk.Combobox`). |
| +1 | `FALSE` | `flag_1` | `bool` | Legacy/reserved boolean (`+0x44`, initialized `FALSE` by `TControlListBox.Create`). |
| +2 | `TRUE` | `flag_2` | `bool` | Legacy/reserved boolean (`+0x45`, initialized `TRUE` by `TControlListBox.Create`). |

### 5.7 `TBitmapPart` (`ControlBitmapPart`, Standalone Graphic Child)

Unlike the `BaseControl` subclasses above, `TBitmapPart` (used for embedded plate bitmap graphics such as in `Horizontal On-Screen Joystick.DSM`) has **no** font fields, `procedures`, `block_stream`, or `diagnostic_marker`. It is purely visual and does not emit a Douloi Pascal runtime variable.

| Offset | Example Line | Field Name | Type | Meaning & Effect on Project |
| :---: | :--- | :--- | :--- | :--- |
| +0 | `TBitmapPart` | `class_name` | literal | Record class identifier. |
| +1 | `0 {reference}` | `reference`, `reference_suffix` | `int` + suffix | Internal reference ID. |
| +2 | `Bitmap2` | `name` | `str` | Graphic part identifier inside the parent plate. |
| +3 | `360 260` | `top_left` | `x1 y1` | Top-left placement coordinate on the parent plate. |
| +4 | `435 340` | `bottom_right` | `x2 y2` | Bottom-right placement coordinate on the parent plate. |
| +5 | `536870911` | `bg_color` | `int` | Transparent/background Delphi `TColor` (`536870911` = `clNone`). |
| +6 | `0 0` | `offset` | `ox oy` | Pixel draw offset inside the bounding box. |
| +7 | `80` | `width` | `int` | Bitmap width in pixels. |
| +8 | `80` | `height` | `int` | Bitmap height in pixels. |
| +9.. | `00FFFFFF` *(× `width * height`)* | `pixels[]` | `str[]` | Exactly `width * height` lines of 8-hex-digit `00BBGGRR` pixel values. |

---

## 6. Plate `defined_data` Records (`DefinedDataItem`)

Items in `TControlPlate.defined_data` are emitted inside the plate's `Object(TPlate)` declaration in `source.aut` **before** child plates so child plates can reference parent constants and types.

### 6.1 `TUserVariable` (9 Lines)

| Offset | Example Line | Field Name | Type | Meaning & Effect on Project |
| :---: | :--- | :--- | :--- | :--- |
| +0 | `TUserVariable` | *(class tag)* | literal | Record class identifier. |
| +1 | `1249 {reference}` | `reference`, `reference_suffix` | `int` + suffix | Internal reference ID. |
| +2 | `TRUE` | `flag_1` | `bool` | Enabled / active declaration flag. |
| +3 | `CycleCountVar` | `name` | `str` | Field name inside the owning plate object. |
| +4 | `Number` | `var_type` | `str` | Douloi Pascal type (`Number` maps to `double`, or explicit `Boolean`, `longint`, `double`, `String[63]`, `TStatic`, or user `TUserType` name). |
| +5 | `FALSE` | `flag_2` | `bool` | **`IsArray` flag**: `FALSE` = scalar variable (`var Name: Type;`); `TRUE` = 1D array (`var Name: array[param_1..initial_value] of Type;`). |
| +6 | `10` | `initial_value` | `str` | **Array upper bound** when `flag_2 == TRUE` (can be an integer like `"24"` or a constant name). Even when `flag_2 == FALSE`, `Snap2Motion.exe` stores `"10"` by default — it is **not** a scalar runtime initializer! |
| +7 | `1` | `param_1` | `int` | **Array lower bound** when `flag_2 == TRUE` (typically `0` or `1`). |
| +8 | `0` | `param_2` | `int` | **`PersistentIndex`** (verified via `TUserVariable.Load @ 0x00731ad0`): `0` = RAM variable; `> 0` maps primitive types (`Number`/`double`/`single`/`longint`/`integer`/`boolean`) to `TPersistent*` and emits `Name.Initialize(param_2);` in `AutostartAll`. |

### 6.2 `TUserConstant` (6 Lines)

| Offset | Example Line | Field Name | Type | Meaning & Effect on Project |
| :---: | :--- | :--- | :--- | :--- |
| +0 | `TUserConstant` | *(class tag)* | literal | Record class identifier. |
| +1 | `0 {reference}` | `reference`, `reference_suffix` | `int` + suffix | Internal reference ID. |
| +2 | `TRUE` | `flag_1` | `bool` | Active flag. |
| +3 | `MaxSlots` | `name` | `str` | Constant identifier (`const MaxSlots = 25;`). |
| +4 | `25` | `value` | `str` | Compile-time constant expression string. |

### 6.3 `TUserProcedure`, `TUserFunction`, `TUserType` (`UserCodeBlock`)

Used both inside `BaseControl.procedures` (event handlers) and inside `ControlPlate.defined_data` (plate methods & custom types).

| Offset | Example Line | Field Name | Type | Meaning & Effect on Project |
| :---: | :--- | :--- | :--- | :--- |
| +0 | `TUserProcedure` | `class_name` | literal | `TUserProcedure`, `TUserFunction`, or `TUserType`. *(Note: `Snap2Motion.exe` frequently stores `function` blocks such as `CanClose` under `TUserProcedure`.)* |
| +1 | `0 {reference}` | `reference`, `reference_suffix` | `int` + suffix | Internal reference ID. |
| +2 | `TRUE` / `FALSE` | `pre_flag` | `bool` | Visibility/editor state flag (`FALSE` on control event stubs like `Click`/`MouseDown`, typically `TRUE` on `defined_data` procedures). |
| +3 | `14` | `line_count` | `int` | **Exact number of source lines** that follow (`len(source_code.split("\n"))`). |
| +4.. | `Procedure HomeAll;` … `end;` | `source_code` | `line_count` lines | Raw Douloi Pascal source. For `TUserProcedure`/`TUserFunction`, `project_codegen.py` emits a `...; forward;` header inside the owning object and qualifies the out-of-line body (`Procedure Main.HomingP.HomeAll;`). |
| last | `TRUE` | `post_flag` | `bool` | Trailing completion/enabled flag (typically `TRUE`). |

**Special Procedure Names Recognized by Snap2Motion & the Offline Simulator:**
- `Setup`: Called synchronously during `AutostartAll` (and `FlashAutostartAll` calls `Main.Setup`).
- `AutoInitialize`: Called during `AutostartAll` before `Setup`.
- `AutoSetup`: Launched automatically by the PC UI host (and Offline Simulator) to initialize display boxes and spawn `AutoUpdateDisplay`.
- `AutoUpdateDisplay`: Background display-refresh task (`while true do begin ... yield; end;`).
- `AutoStart` / `AutoStartLast`: Launched via `BeginTask(TaskAddr(...))` at the end of `AutostartAll`.
- Control events: `Click`, `MouseDown`, `MouseUp`, `MouseDrag`, `DoubleClickLeft`, `DoubleClick`, `EnterKeyPressed`, `CanClose`.

### 6.4 `TUserIncludeFile` (7 Lines)

| Offset | Example Line | Field Name | Type | Meaning & Effect on Project |
| :---: | :--- | :--- | :--- | :--- |
| +0 | `TUserIncludeFile` | *(class tag)* | literal | Record class identifier. |
| +1 | `0 {reference}` | `reference`, `reference_suffix` | `int` + suffix | Internal reference ID. |
| +2 | `TRUE` | `flag_1` | `bool` | Active flag. |
| +3 | `helpers.inc` | `filename` | `str` | Short filename emitted as `{$I filename}`. |
| +4 | `C:\...\helpers.inc` | `path` | `str` | Full or relative path to the included file. |
| +5 | `helpers` | `display_name` | `str` | Label shown in Snap2Motion's IDE tree. |

---

## 7. Graphical Block Stream (`block_stream`)

Between a control's `procedures` and its `'  diagnostic marker'` line lies its graphical block workspace (`block_stream`), consisting of interleaved `BlockNode` and `BlockGap` entries.

### 7.1 `BlockGap` (Link & Subgraph Delimiters)

- **Text-only controls** (no `BlockNode`s): **must** contain a single line `nil` (`BlockGap(values=["nil"])`). Writing `0` or omitting it causes `Snap2Motion.exe` to fail with `"NextStorableInFile does not know how to construct a 0"`.
- **Graphical block controls** (one or more `BlockNode`s): `BlockGap.values` preserves the native tree-traversal delimiters (`nil`, `TRUE`, `FALSE`, etc.) that separate sibling statements, `if`/`else` branches, loop bodies, and disconnected block stacks.

### 7.2 `BlockNode` (Graphical Statements, Expressions & Comments)

Supported `BLOCK_CLASSES`:

| Class Name | Role in Graphical Program | Code Generation (`project_codegen.py`) |
| :--- | :--- | :--- |
| `TBlock_H` / `TBlock_Procedure` | Procedure header block (starts a new procedure stack) | Emits `procedure <Plate>.<Name>; begin ... end;` |
| `TBlock_OnEvent` | Event-trigger header block (e.g., `On Event Forward_Signal Is On`) | Emits `procedure <Plate>.OnEventActions_<N>; begin ... end;` |
| `TBlock` / `TBlock_Show` | Standard statement / action block (motion, I/O, delay, assignment, call) | Emits one Douloi Pascal statement from its fields |
| `TBlock_C` | Conditional / loop header (`if ... then`, `while ... do`, `loop ... do`) | Opens indented `begin ... end;` block |
| `TBlock_E` | Else branch block (`else`) | Emits `else begin ... end;` paired with preceding `TBlock_C` |
| `TBlock_R` | Repeat-until block (`repeat` / `until <cond>;`) | Wraps nested body in `repeat ... until <cond>;` |
| `TBlock_Tasks` | Task launch block | Emits `BeginTask(TaskAddr(...));` |
| `TNumericExpression` | Nested numeric operator/function block (e.g., `a + b`, `round(x)`) | Embedded inside a `BlockField.expression` |
| `TBooleanExpression` | Nested boolean operator/comparison block (e.g., `a and b`, `not x`) | Embedded inside a `BlockField.expression` |
| `TComment` | Sticky-note comment block on canvas | Ignored during Pascal code generation |

#### `BlockNode` Wire Layout

| Order | Example Line | Field Name | Meaning |
| :---: | :--- | :--- | :--- |
| 1 | `TBlock` | `class_name` | One of `BLOCK_CLASSES`. |
| 2 | `12 {reference}` | `reference`, `reference_suffix` | Block reference ID. |
| 3 | `0 {ReferenceLink}` | `reference_link`, `reference_link_suffix` | Link ID connecting block back to an associated control/procedure/variable. |
| 4 | `120 80 16777215 210 32` | `geometry` | 5 ints: `x y color width height` on the visual block canvas. |
| 5 | `3` | `field_count` | Exact number of `BlockField` records immediately following. |
| 6 | *(field_count records)* | `fields[]` | Ordered parameter/caption/expression slots inside the block (see Section 7.3). |
| 7 | *(class-specific tail)* | `properties` | • Standard blocks (`TBlock*`): 3 lines (`flag_1`, `flag_2`, `flag_3`).<br>• `TNumericExpression` (when next 2 lines are `Number`, `Number`): 5 lines (`value_type`, `result_type`, `enabled`, `default_value`, `value_flag`).<br>• `TBooleanExpression` (when next 2 lines are `Boolean`, `Boolean`): 6 lines (`value_type`, `result_type`, `enabled`, `default_value`, `true_label`, `false_label`).<br>• `TComment`: `visible`, `caption_count`, `caption_lines[]`, `code_count`, `code_lines[]`. |

### 7.3 `BlockField` (Block Slots & Nested Expressions)

Every `BlockField` starts with **4 common header lines**:
1. `class_name` (one of the 19 `FIELD_CLASSES`)
2. `<ref> {reference}`
3. `left top right bottom` (`bounds`, 4 ints relative to parent block)
4. `expression`: either `nil` (literal/dropdown value follows) **or** a full nested `TNumericExpression` / `TBooleanExpression` `BlockNode`

Followed by class-specific `properties` lines:

| `FIELD_CLASSES` | Lines Following `expression` | Role |
| :--- | :--- | :--- |
| `TStaticField`, `TConditionallyPresentAccessorField` | `type_hint`, `visible`, `caption`, `pascal_code` | Fixed label & literal Pascal fragment (e.g., `MoveTo(`, `.Turn(`, `)`). |
| `TNumericField`, `TConditionallyPresentIndexField` | *(omitted if `expression != nil`)*; else `value_type`, `enabled`, `value`, `value_flag` | Numeric constant or optional `[index]` accessor (`value_flag == TRUE`). |
| `TBooleanField` | *(omitted if `expression != nil`)*; else `value_type`, `enabled`, `value`, `true_label`, `false_label` | Boolean constant (`TRUE`/`FALSE`, e.g., `On`/`Off`). |
| `TStringField` | *(omitted if `expression != nil`)*; else `value_type`, `enabled`, `value` | String literal slot. |
| `TPathNameField` | `type_hint`, `visible`, `display_name`, `qualified_name`, `scope`, `member_name`, `flag_1`, `flag_2`, `flag_3` | Qualified symbol path (e.g., `Main.LED1.Turn`). |
| `TParameterNameField` | `type_hint`, `visible`, `display_name`, `code_name`, `value_type`, `result_type`, `enabled`, `default_value`, `value_flag` | Formal procedure parameter reference. |
| `TNumberVariableListField`, `TBooleanVariableListField`, `TDigitalInputListField`, `TDigitalOutputListField`, `TAnalogInputListField`, `TNAxisListField`, `TModbusWordOrNumberListField`, `TModbusCoilListField` | `type_hint`, `visible`, `display_name`, `code_name`, `selected_index` | Project-wide dropdown selector for variables, I/O, multi-axis groups, or Modbus words/coils. |
| `T1AxisListField` | Same 5 lines + `extra_flag` | Single-axis dropdown selector (`T1Axis`). |
| `TPlateListField` | Same 5 lines (`selected_index` = choice count `N`) + `N × (display_name, code_name)` | Plate dropdown selector with serialized choices. |
| `TLocalListField` | `type_hint`, `visible`, `display_name`, `code_name`, `choice_count` + `N × (display_name, code_name)` | Local/fixed enum dropdown (e.g., `red`/`green`/`blue`, `On`/`Off`). |

---

## 8. Project Footer (`ProjectFooter`)

Appears immediately after the root `Main` `TControlPlate` and controls global project build and IDE settings:

| Order | Example Line | Field Name | Type | Meaning & Effect on Project |
| :---: | :--- | :--- | :--- | :--- |
| 1 | `2` | `startup_screen` | `int` (`0..2`) | Which IDE view opens first: `0` = Graphical Blocks, `1` = Setup, `2` = Console UI. |
| 2 | `1000` | `sample_rate` | `int` | Controller servo sample rate in Hz. Emits `SetSampleRate(1000);` at the start of `AutostartAll`. |
| 3 | `FALSE` | `flag_1` | `bool` | Auxiliary project flag (e.g., flash/startup option). |
| 4 | `0` | `num_defines` | `int` | Exact count of `(description, definition, enabled)` triples immediately following. |
| 5 | *(3 lines × `num_defines`)* | `define_constants[]` | `(str, str, bool)[]` | Project-level conditional defines emitted into `standard.aut` before `{$I standard.inc}` whenever `enabled == TRUE` (e.g., `const UseEncoder = 1;`). |
| 6 | `1` | `param_4` | `int` | Controller/network mode integer. |
| 7 | `OEM2T_Network.enc` *(or `""`)* | `extra_text` | `str` | Optional extra library filename (`.enc`/`.inc`/`.pas`/`.aut`) emitted as `{$I <extra_text>}` at the end of `standard.aut`. Presence of `"network"` also triggers distributed `Master: TDistributedController;` initialization in `AutostartAll`. |
| 8 | `0` | `color_count` | `int` | Exact count of custom palette color lines following. *(Omitted at EOF in some older `.DSM` files; preserved via `ProjectFooter.has_custom_colors = False`.)* |
| 9 | *(color_count lines)* | `custom_colors[]` | `str[]` | User-defined custom color strings for the IDE color picker. |
| 10 | *(0+ lines to EOF)* | `trailing_lines[]` | `str[]` | Any trailing metadata lines preserved verbatim through round-trips. |

---

## 9. Minimal Complete `.DSM` Example

The following valid `.DSM` file declares 1 axis (`Stage`), 1 digital input (`LimitIn`), a `Main` plate containing 1 button (`GoBtn`) with a `Click` handler, 1 variable (`Counter`), and a standard 1000 Hz footer:

```text
Douloi Block Program
Version 1.41
1
TAxisGroup
0 {reference}
Stage
1
0
1
0
0
0
0
0
 1.00000000000000E+0001
 5.00000000000000E+0001
 5.00000000000000E+0001
FALSE
 1.00000000000000E+0003
0
FALSE
1
TNamedIO
0 {reference}
LimitIn
0
1
1
FALSE
0   {persistent index}
1
TControlPlate
1 {reference}
Main
15 15
415 315
-16777211
Tahoma
1
-16777208
8
0
0
nil
0 0  diagnostic marker
Main
1
TControlButton
0 {reference}
GoBtn
35 35
155 75
536870911
Tahoma
1
0
9
0
1
TUserProcedure
0 {reference}
FALSE
5
procedure Click;
  begin
  Counter:=Counter+1;
  Stage.MoveTo(10);
  end;
TRUE
nil
0 0  diagnostic marker
Move Stage
FALSE
1
TUserVariable
0 {reference}
TRUE
Counter
longint
FALSE
10
1
0
0
TRUE
FALSE
1
2
1000
FALSE
0
1

0
```

See [07 — `.DSM` Project Decompiler & Validator](07_dsm_decompiler.md) for CLI and Python API instructions to convert, validate, and auto-repair `.DSM` and `.json` files.
