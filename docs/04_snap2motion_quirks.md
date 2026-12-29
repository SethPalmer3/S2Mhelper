# 04 — Snap2Motion & `MotionLib32.dll` Quirks and Limitations

This document catalogs every real-world quirk, undocumented behavior, and ARM-port bug uncovered by reverse engineering `Snap2Motion.exe` and `For_*/MotionLib32.dll` and compiling production `.DSM` projects (including multi-thousand-line OEM-2T projects).

Where a construct compiles cleanly in our Python compiler ([douloi_compiler/compiler.py](../douloi_compiler/compiler.py)) but fails or misbehaves inside Snap2Motion's `MotionLib32.dll`, our compiler emits a **`[Snap2Motion quirk]`** warning so you catch compatibility issues before loading the project in Snap2Motion.

---

## Quick Reference Summary

| # | Quirk / Limitation | Binary Location | Snap2Motion Behavior | Python Compiler Behavior |
| :- | :--- | :--- | :--- | :--- |
| 1 | Runtime-indexed array field inside a reusable `Type ... = object` method | `MotionLib32.dll @ 0x004fa590` | **Fatal Error `31034`** (`0x793A`) | Compiles + emits `[Snap2Motion quirk]` warning |
| 2 | Method call on element of user `array[...] of <Object>` | `MotionLib32.dll @ 0x00500308` | `"Unexpected Area 1/2"` popup; skips `Self` push for runtime index on global arrays | Compiles + emits `[Snap2Motion quirk]` warning |
| 3 | `var` parameter strict type-object pointer identity | `MotionLib32.dll @ 0x00a5b906` | Error `0x70` (type mismatch) on anonymous arrays or mismatched types | Compiles + emits `[Snap2Motion quirk]` warning |
| 4 | Constant array index outside `[lo..hi]` | `MotionLib32.dll @ 0x004ff031` | `"Array Index is out of bounds"` | Compiles + emits `[Snap2Motion quirk]` warning |
| 5 | Functions returning `string` | `MotionLib32.dll @ 0x00a5df24`, `0x00a5e6c0` | `"Strings not permitted as function return types"` | Compiles + emits `[Snap2Motion quirk]` warning |
| 6 | Interrupt handlers with return type or parameters | `MotionLib32.dll @ 0x00a5dea4` | `"Interrupt handlers cannot be functions or have parameters"` | Compiles + emits `[Snap2Motion quirk]` warning |
| 7 | `for ... do` strictly parses a single statement | `MotionLib32.dll @ 0x00a5c2f5` | Trailing `end;` prematurely closes enclosing routine | Compile error (matches Snap2Motion) |
| 8 | Semicolon before `else` | `MotionLib32.dll @ 0x00a5d044` | `"Not expecting semicolon before ELSE"` | Compile error (matches Snap2Motion) |
| 9 | Single declaration per `const`/`type`/`var` keyword | `MotionLib32.dll` Unit 347 | Next line parsed as object field or statement | Supported (matches Snap2Motion) |
| 10 | `Obj.Member` falls back to outer/global scope | `MotionLib32.dll @ 0x00508058` | Resolves global `const` when `{$IFNDEF}` skips local member | Supported (matches Snap2Motion) |
| 11 | Preprocessor typos (`{$IFNFDEF`, unclosed `{$ELSE`) | `MotionLib32.dll @ 0x0060c3ec` | Accepted by permissive directive scanner | Supported (matches Snap2Motion) |
| 12 | Manual `AutoUpdateDisplay` / `AutoSetup` `TUserProcedure` | `Snap2Motion.exe @ 0x0074a02c`, `0x00749576` | Missing `*LastValue` vars fail compile; `HasAutoSetupProcedure = 0` skips auto-running `AutoSetup` | Compile error for missing vars; manual `AutoSetup` must be called from `Setup` |
| 13 | Verbatim `TUserProcedure` emission | `Snap2Motion.exe @ 0x00734470` | Stray code pasted after `end;` is emitted verbatim | Emitted verbatim (matches Snap2Motion) |
| 14 | Distributed `TAxisGroup` `int_params[1]` left at `0` (axis slot collision) | `Snap2Motion.exe @ 0x253b60` / OEM-2T firmware | Later axis overwrites Master `Axis[1..2]` scaling → runtime Escape Code `31` (`ParameterOutOfRange`) | `dsm_decompiler` validator emits `AXIS_GROUP_COLLISION` warning; `project_codegen.py` emits proper `TDistributedT*Axis` |
| 15 | OEM-2T Rev F Flash capacity overflow (`> 106,496 B` at `$26000..$3FFFF`) | `For_OEM-2T\MotionLib32.dll` | Bare `"Compile error at row X column 1"` with no out-of-flash message | Python compiler reports exact Flash bytes; `--trim` compacts dead code/stubs |
| 16 | Modal blocking `Prompter.writeln` | `Snap2Motion.exe @ 0x3a2210` | Displays an `"Ok"` dialog that stalls the calling task until dismissed | Non-blocking in Offline Sim; use `TStatic.writeln` for live progress |

---

## 1. ARM `MotionLib32.dll` Unported x86 Emitter Bugs

> **What is an emitter routine?**
> Inside a single-pass compiler like `MotionLib32.dll`, the parser calls small helper functions called **emitter routines** whose job is to write concrete CPU instructions (e.g., `ADD`, `LDR`, `STR`, `PUSH`, `BL`) into the output machine-code buffer. Because Douloi originally wrote `MotionLib32.dll` for 32-bit x86 (IMC) and later ported its emitter routines to ARMv7E-M Thumb-2 (Cub / OEM-2T), a few rarely-used emitter routines were left unported and stubbed out with fatal error codes or debug message boxes.

### 1.1 Fatal Error `31034` (`0x793A`): Runtime-Indexed Array Fields in `Type ... = object`

- **Location**: `For_OEM-2T\MotionLib32.dll @ 0x004fa590` (called from `ComputeArrayElementAddress @ 0x00506fa7`).
- **What happens**:
  Inside a method of a **reusable object type** (`Type TMyObj = object ... end;`), fields live at offsets relative to the runtime `Self` pointer (`DRef.Kind = 3`, `ObjectBased`). When you index an array field with a runtime variable (e.g., `Slots[Index]`), `MotionLib32.dll` computes `Index * elem_size` in an index register and then calls `0x004fa590` to add `Self` to that register.
  On x86, that emitter routine emitted `ADD EDI, ESI` (those dead x86 mnemonic strings `'ADD'` and `'EDI,ESI'` still exist at `0x004fa5ac..0x004fa604`). In the ARM DLL, the first instructions of `0x004fa590` are unconditionally:
  ```asm
  0x004fa594: push 0x793a      ; 31034
  0x004fa599: call 0x00600440  ; FatalError
  ```
- **Why plate arrays work**:
  **Singleton** objects declared with `var Foo: object ... end;` (such as `var Main: Object(TPlate)`, `var Comm: Object(TPlate)`, and `var FlashManager: object` in `standard.inc`) have a fixed global RAM address (`[Owner + 0xc] != 0`). Their fields use `DRef.Kind = 2` (`Global`) instead of `ObjectBased`, bypassing `0x004fa590`.
- **Workaround**:
  - Move the array to a plate (`TControlPlate`) or singleton `var ... : object` declaration, **or**
  - Pass the array via a `var` parameter (which uses the pointer-based ARM path at `0x00506f61 -> 0x004fa57c`), **or**
  - Replace small fixed object arrays with explicit fields (`Slot0..Slot24`) and a dispatcher procedure.

### 1.2 `"Unexpected Area 1"` / `"Unexpected Area 2"`: Methods on Array-of-Objects Elements

- **Location**: `For_OEM-2T\MotionLib32.dll @ 0x00500308` (`PushSelfAddress`, specifically `0x0050035e` and `0x00500458`).
- **What happens**:
  When you call a method on an indexed element of a user-defined array of objects (`Arr[i].Method(...)`):
  - **Global/plate array (`[Owner + 0xc] != 0`)**: Pops up a Windows message box `"Status: Unexpected Area 1"` (`0x0050035e`). Worse, if the index `i` is a runtime variable, the branch at `0x005003f3` copies `IndexDRef` and returns **without emitting the `Self` push**, generating broken code.
  - **Reusable object field (`[Owner + 0xc] == 0`) with constant index**: Pops up `"Status: Unexpected Area 2"` (`0x00500458`).
  - **Reusable object field with runtime index**: Triggers Error `31034` (§1.1).
- **Exception**: The built-in firmware `Axis[1..16]` array of `T1Axis` (used in `standard.inc` and `OEM2T_Network.enc`) uses a dedicated firmware path and works normally.
- **Workaround**: Avoid `array[...] of <ObjectType>` whenever you need to call methods on the elements. Use explicit fields (`Slot0..Slot24`) plus a small `if / else if` dispatcher, or store parallel arrays of primitive fields.

---

## 2. Type System & Calling Convention Quirks

### 2.1 Strict `var` Parameter Type-Object Identity (`0x00a5b906`)

- **Location**: `MotionLib32.dll @ 0x00a5b8f5..0x00a5b90f` (`CheckParam`).
- **What happens**:
  For a non-literal argument passed to a `var` parameter (other than `string` parameters, which accept any `StringType` at `0x00a5b853`, and `object` subclasses, which check inheritance at `0x00a5b8c7`), `MotionLib32.dll` compares the internal `TType*` pointers directly (`cmp edi, eax`) rather than comparing array bounds and element types structurally.
  As a result, declaring:
  ```pascal
  Type TBooleanSlotArray = array[0..24] of Boolean;
  var SelectedWaferArray : array[0..24] of Boolean;   { anonymous array type! }
  procedure Foo(var Arr: TBooleanSlotArray);
  ```
  and calling `Foo(SelectedWaferArray)` fails in Snap2Motion with a type mismatch (`0x70`), because the anonymous `array[0..24] of Boolean` created a separate `TArrayType` instance.
- **Workaround**: Declare both the variable and the `var` parameter using the **exact same named `Type`**, or pass individual scalar elements by value instead of passing an anonymous array by `var`.

### 2.2 Functions Cannot Return `string` (`0x00a5df24`, `0x00a5e6c0`)

- `MotionLib32.dll` explicitly forbids `function Foo(...): string;` with `"Strings not permitted as function return types. Use VAR parameter instead"`.
- **Workaround**: Use `procedure Foo(...; var OutStr: string);` instead.

### 2.3 Compile-Time Constant Array Bounds Check (`0x004ff031`)

- When an array index is a compile-time constant literal (`Arr[25]` on `array[0..24]`), `MotionLib32.dll` checks `[lower..upper]` at compile time and aborts with `"Array Index is out of bounds"`.
- Runtime variable indices (`Arr[i]`) are **not** bounds-checked at runtime — out-of-range indexing silently corrupts adjacent RAM.

### 2.4 Interrupt Handlers & Nested Procedures

- **`interrupt` routines (`0x00a5dea4`)**: Must be parameterless `procedure`s (`"Interrupt handlers cannot be functions or have parameters"`).
- **Nested routines (`0x00a5fec8`)**: Declaring a `procedure` or `function` inside another procedure body is rejected (`"Nested procedures not allowed"`).

---

## 3. Syntax, Lexer & Preprocessor Quirks

### 3.1 Single Declaration per `const` / `type` / `var` Keyword

Unlike Turbo Pascal / Delphi, Douloi Pascal parses **one** declaration per `const`, `type`, or `var` keyword:
```pascal
{ VALID in Douloi Pascal }
var A: longint;
var B: double;

{ INVALID inside a procedure header or after an object const }
const SectorSize = 4096;
Progress: longint;   { Parsed as an object field, NOT a second constant! }
```
This is why `standard.inc` places `var` before every local variable and why object fields immediately following `const ...;` inside an `object` do not accidentally become constants.

### 3.2 `for ... do` Strictly Takes One Statement (`0x00a5c2f5`)

`MotionLib32.dll`'s `for` parser calls `ParseStatement` once immediately after `do`. Writing:
```pascal
For Index := 0 to 24 do
  DataIndex := 24 - Index;
  DoSomething(DataIndex);
end;
```
wraps only `DataIndex := 24 - Index;` in the loop, treats `DoSomething(DataIndex);` as a statement after the loop, and uses `end;` to **close the enclosing procedure/method prematurely** — producing a confusing `Expecting : but got .` error on the next line if the method is inside a `Type ... = object`. Always wrap multi-statement loop bodies in `begin ... end;`.

### 3.3 Semicolons & Assignment Operators

- **No semicolon before `else` (`0x00a5d044`)**: `if Cond then begin ... end; else ...` is rejected (`"Not expecting semicolon before ELSE"`). Omit the `;` before `else`.
- **Optional statement separators**: Inside `begin ... end` and `repeat ... until`, semicolons between statements are optional (used widely in `standard.inc` and user projects).
- **`=` accepted as assignment**: `MotionLib32.dll` accepts both `:=` and `=` as assignment operators (e.g., `For_Cub\standard.inc:1764`).
- **`; absolute $addr;`**: The `absolute` memory-address modifier may appear either before or after the semicolon (`var Foo: longint; absolute $20000000;`, used in `For_MMC\standard.inc:1438`).

### 3.4 Preprocessor & Scope-Stack Fallback Quirks

- **`Obj.Member` falls back to outer/global scope (`0x00508058`)**:
  When resolving `FlashManager.MaxPersistentWords`, `MotionLib32.dll` pushes `FlashManager`'s scope onto the scope stack and performs a normal lexical lookup up the stack. If a project defines `const MaxPersistentWords=0;` globally in `standard.aut`, `standard.inc`'s `{$IFNDEF MaxPersistentWords}` skips the local constant inside `FlashManager`, and `FlashManager.MaxPersistentWords` seamlessly resolves to the global `MaxPersistentWords`.
- **Permissive `{$IF...}` matching (`0x0060c3ec`)**:
  The directive scanner checks `IF`, optional `N`, then skips to the first space. Consequently, the typo `{$IFNFDEF ...}` in `For_IMC\standard.inc:1653` is treated as `{$IFNDEF ...}`.
- **Unclosed `{$ELSE`**:
  `For_Cub\standard.inc:21` contains `{$ELSE` without a closing `}` before the newline; both `MotionLib32.dll` and our lexer tolerate newline termination for `{$ELSE` / `{$ENDIF`.
- **Comments**: Both `{ ... }` block comments and `// ...` single-line comments (`0x0060d142`) are supported.

---

## 4. `Snap2Motion.exe` Project Codegen Quirks

### 4.1 `TUserVariable` Fields in `.DSM` Files (`TUserVariable.Load @ 0x00731ad0`)

In the `.DSM` text format (`dsm_decompiler.UserVariable`), the trailing fields after `var_type` are **not** an initial value:
- `flag_2` → `IsArray` (`TRUE` emits `array[param_1..initial_value] of <type>`)
- `initial_value` → `UpperBound` (string, defaults to `'10'` even for scalar variables!)
- `param_1` → `LowerBound` (defaults to `1` for scalars, `0` for arrays)
- `param_2` → `PersistentIndex` (`> 0` maps primitive types to `TPersistent*` and emits `.Initialize(idx)` in `AutostartAll`)
- Bare `string` without a length is emitted as `string[100]`.

### 4.2 Verbatim `TUserProcedure` / `TUserFunction` Emission (`0x00734470`)

`Snap2Motion.exe` qualifies line 0 of a `TUserProcedure`/`TUserFunction` with its owning plate path (`Procedure Main.Plate.Foo;`), and then writes lines `1 .. Count - 1` **verbatim** into `source.aut`.
- If code is accidentally pasted below `end;` inside a `TUserProcedure` block (or a function is missing its closing `end;`), it is emitted verbatim and breaks compilation at the next procedure.
- Trailing header comments such as `{Default}` or `{Block Accessible}` must be stripped before appending `; forward;` when generating forward declarations.

### 4.3 `AutoUpdateDisplay`, `AutoSetup` (`HasAutoSetupProcedure`) and `<ControlName>LastValue` Variables (`0x0074a02c`, `0x00749576`)

When Snap2Motion auto-generates a plate's `AutoUpdateDisplay` / `AutoSetup` from linked display controls, `Snap2Motion.exe` automatically emits `var <ControlName>LastValue:<Type>;` fields on the plate and sets `TControlPlate.HasAutoSetupProcedure` (`+0x64`, written at `0x0074a198..0x0074a211`) to `1`. However, if `AutoUpdateDisplay` / `AutoSetup` has been converted into a manual `TUserProcedure`:
- `Snap2Motion.exe` does **not** emit those `*LastValue` fields — they must be explicitly declared as `TUserVariable`s on the owning plate.
- `Snap2Motion.exe` (`RunProcedureSetup @ 0x00749576`) checks `HasAutoSetupProcedure` (`+0x64`) and **skips calling `AutoSetup` completely** when it is `0`. Call `AutoSetup;` explicitly from the plate's `Setup` event procedure (and guard `BeginTask(TaskAddr(AutoUpdateDisplay))` with `if not TaskPresent(TaskAddr(AutoUpdateDisplay)) then ...` so re-opening the plate via `PopUp` does not spawn duplicate background tasks).

### 4.4 Project Footer Remote Network Includes (`footer.extra_text`)

If a `.DSM` project configures a remote network library in its footer (e.g., `For_OEM-2T\Resources\Remote Networks\OEM2T_Network.enc`), `Snap2Motion.exe` includes it via `{$I ...}` in `standard.aut` after `{$I standard.inc}`, providing `MasterComm`, `TDistributed*` types, `RemoteNetworkMount`, and `RemoteNetworkDismount`.

### 4.5 Distributed `TAxisGroup` Node Mapping, `TDistributedT1Axis` API Differences & Escape Code `31`

Binary inspection of `Snap2Motion.exe` (`TAxisGroup.Store @ 0x2534e8`, `Autostart @ 0x253b60`, `VarDecl @ 0x2543d0`, RTTI `@ 0x252f80`) and `For_OEM-2T\Resources\Remote Networks\OEM2T_Network.enc` revealed three critical pitfalls on multi-controller OEM-2T systems:
- **Axis slot collisions (`int_params[1] = 0`)**: `TAxisGroup.int_params[1]` (`+0x10` = `GroupType`) is the **Responder node number** (`0` = Master, `1..15` = Responder `N`). If remote axes are left at `0`, all axes collide onto local Master `Axis[1..2]`, and later entries in `AutostartAll` silently overwrite earlier axes' `CountsPerUserUnit`, `Speed`, `Accel`, and `Decel`. When a Master axis subsequently requests a speed whose product `speed * counts_per_unit` exceeds OEM-2T's 2.0 MHz max step rate, the controller throws **Escape Code `31` (`ParameterOutOfRange`)** with no hint that an axis collision occurred.
- **`TDistributedT1Axis` API asymmetry**: Unlike local `T1Axis` (which uses `.Init(Axis[k])` and free `SetMicrostepsPerStep(ax, ustep)`), `TDistributedT1Axis` uses `.Initialize(Responder<N>, k)` and method `.SetMicrostepsPerStep(ustep)`, and exposes `SetCountsPerUserUnit(...)` with **no** `CountsPerUserUnit` getter.
- **Unmapped `TNamedIO` channels**: Local Master I/O uses `param_1 = 16` (`$10`), Responder I/O uses `param_1 = 1..15` (with `Responder<N>.NodeNumber`), and `channel = 0` on physical `io_type` `1..4` leaves the channel virtual/unmapped. Both `AXIS_GROUP_COLLISION` and `UNMAPPED_NAMED_IO` are caught automatically by `dsm_decompiler`'s validator.

### 4.6 OEM-2T Rev F 104 KB Flash Limit & Cryptic Overflow Errors

When compiling to Flash on OEM-2T Rev F (`--target oem-2t-512 --flash`, Flash range `$26000..$3FFFF` = **`106,496 B` / 104 KB**), exceeding Flash capacity in `For_OEM-2T\MotionLib32.dll` can surface as a bare `"Compile error at row X column 1"` pointing to an unrelated control event editor with **no** explicit out-of-flash diagnostic message. Running the Python compiler or `dsm_decompiler.py --trim --target oem-2t-512 --flash` reports exact Flash byte usage and compacts dead code, empty stubs, unused variables, and repeated call pairs to restore headroom.

### 4.7 Blocking Modal `Prompter.writeln` vs. Non-Blocking `TStatic.writeln`

In `Snap2Motion.exe` (`0x3a2210`), `Prompter.writeln(...)` displays a modal `"Ok"` dialog box that **pauses the calling controller task until the operator clicks Ok**. Calling `Prompter.writeln(...)` between startup checks, homing steps, or inside Admin/status helpers will interrupt automated sequences. For live non-blocking progress updates during homing or motion, write to a `TStatic` status control (`StatusBox.Clear; StatusBox.writeln(...);`), reserving `Prompter.writeln(...)` strictly for intentional operator confirmations and fault alerts.

---

## 5. Quirk Checking with the Python SDK & Unified `s2m` CLI

When authoring projects in Python via `snap2motion` (see [SDK 03 — Procedures & Multitasking](python_sdk/03_procedures_and_multitasking.md)), `PythonToPascalTranspiler` automatically prevents several syntax quirks (such as omitting semicolons before `else`, using explicit `var` parameters for references, and generating clean `try ... recover` blocks).

Run the unified verifier on **either** a `.py` project or a `.DSM` / `.json` / workspace project to catch `[Snap2Motion quirk]` warnings before flashing:

```bash
python3 s2m.py verify my_app.py --target oem-2t --strict
python3 s2m.py verify project.dsm --target oem-2t-512 --flash --strict
```

Add `--skip-dll` on Linux/macOS to run Stages 0–2 standalone using `douloi_compiler`'s built-in firmware definitions.
