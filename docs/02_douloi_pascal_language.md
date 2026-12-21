# 02 — Douloi Pascal Language Reference

Douloi Pascal is a deterministic, real-time, Object-Pascal-derived programming language designed for embedded servo/stepper motion controllers. Unlike standard ISO/Turbo Pascal, Douloi Pascal has no `program` header, uses single-declaration `const`/`type`/`var` statements, supports cooperative multitasking natively, and compiles directly to native controller machine code.

---

## 1. Lexical Structure

### Identifiers & Case Sensitivity
- All keywords, types, variables, constants, fields, procedures, and functions are **case-insensitive** (`MoveTo`, `moveto`, and `MOVETO` are identical).
- Identifiers start with a letter or `_` followed by letters, digits, or `_`.

### Comments
```pascal
{ Curly-brace block comment (cannot be nested) }
(* Parenthesis-star block comment *)
// Single-line comment
```
> Note: A curly brace immediately followed by `$` (`{$...}`) is a **compiler directive**, not a comment.

### Literals
| Kind | Examples | Notes |
| :--- | :--- | :--- |
| Decimal integer | `0`, `42`, `100000` | `INTEGER` if in `-32768..32767`, else `LONGINT` |
| Hexadecimal integer | `$FF`, `$400FF010`, `$FFFF` | Prefix `$` followed by hex digits |
| Floating-point | `3.14159`, `1.0E+5`, `5.0e-2` | Treated as `DOUBLE` (64-bit IEEE 754) |
| String | `'Hello'`, `"Hello"` | Both single (`'...'`) and double (`"..."`) quotes are valid; double the quote to escape (`'it''s'`) |
| Booleans | `true`, `false`, `on`, `off` | `true = -1`, `on = $FFFF` (`-1`), `false = 0`, `off = 0` |
| Null pointer | `nil` | `0` |

### Douloi Pascal Dialect Quirks
1. **No `program` or `unit` header**: Files are flat streams of `const`, `type`, `var`, `procedure`, and `function` declarations.
2. **One declaration per `const`/`type`/`var` keyword**: Each declaration normally repeats its keyword:
   ```pascal
   const Pi = 3.14159265;
   const MaxSteps = 1000;
   var Count: longint;
   var Speed: double;
   ```
   (Comma-separated variables of the same type are valid: `var X, Y: double;`.)
3. **Optional semicolons**: Semicolons between statements inside `begin ... end` and `repeat ... until` are optional in Douloi Pascal (though recommended for readability).
4. **Assignment with `:=` or `=`**: Standard assignment uses `:=`, and the compiler also accepts bare `=` in assignment statements (present in parts of `standard.inc`).

### Reserved Keywords (55)
```text
ABS       ADDR      AND       ARRAY     BEGIN     CONST     DIV       DO
DOWNTO    ELSE      END       ENDIF     EXIT      EXTERNAL  FOR       FORWARD
FUNCTION  HIGHINTEGER HIGHLONGINT HIGHSMALLINT IF INTERRUPT LINKTO    LOOP
LOWINTEGER LOWLONGINT LOWSMALLINT MOD   NOT       NULL      OBJECT    OF
OR        PROCEDURE PUBLIC    READ      READLN    RECOVER   RECORD    REPEAT
ROUND     SIZEOF    SQRT      STATIC    STRING    TASKADDR  THEN      TO
TRUNC     TRY       TYPE      UNTIL     VAR       WHILE     WRITE     WRITELN
XOR
```
(`ABSOLUTE` is a contextual modifier keyword on variable declarations.)

---

## 2. Preprocessor & Compiler Directives

Directives are evaluated **live during parsing** against symbols already defined in the compiler's symbol table.

| Directive | Description |
| :--- | :--- |
| `{$IFDEF Symbol}` | Include block if `Symbol` is currently defined (as a `const`, `var`, `type`, or `procedure`). |
| `{$IFNDEF Symbol}` | Include block if `Symbol` is not defined. |
| `{$IF Expr}` | Evaluate a constant expression using `=`, `<>`, `<`, `<=`, `>`, `>=`, `AND`, `OR` (e.g., `{$IF ct_OEM_2T = 2}`). |
| `{$ELSE}` | Alternate branch of `{$IF*}`. |
| `{$ENDIF}` | Closes `{$IF*}`. |
| `{$I filename}` / `{$INCLUDE filename}` | Includes another `.inc`, `.pas`, or `.enc` file inline at the current lexical position. |
| `{$E+}` / `{$E-}` | Turns encrypted `.enc` hex decoding on/off (resets the cipher byte offset on `{$E+}`). |
| `{$C size}` | Sets the SRAM code capacity in bytes (e.g., `{$C 12500}` or `{$C $2000}`). |
| `{$F addr cap}` | Redirects subsequent compiled machine code to Flash memory starting at `addr` with capacity `cap` (e.g., `{$F $26000 $3FFFF}`). |
| `{$F RETURN}` | Restores code emission back to SRAM. |
| `{$T+}` / `{$T-}` | Enables/disables single-step trace hooks (`CheckSingleStepInternal`) on every statement. |
| `{$Q id}` | Source-block diagnostic tag emitted by Snap2Motion for graphical block debugging. |
| `{$P name}` / `{$A text}` | Procedure context / assembly listing annotation. |

```pascal
{$IFDEF CompileToFlash}
  {$IF ct_OEM_2T = 2}
    {$C 12500}
    const RamCodeCapacity = 12500;
  {$ELSE}
    {$C 8000}
    const RamCodeCapacity = 8000;
  {$ENDIF}
{$ENDIF}
```

---

## 3. Data Types

### Primitive Data Types

| Type Name | Aliases | Size (Bytes) | Stack Slot | Representation / Range |
| :--- | :--- | :---: | :---: | :--- |
| `INTEGER` | `SMALLINT`, `WORD`, `BYTE` | 2 | 4 | Signed 16-bit integer (`-32768 .. 32767`) |
| `BOOLEAN` | — | 2 | 4 | 16-bit flag: `false` = `0`, `true` = `-1` (`$FFFF`) |
| `LONGINT` | — | 4 | 4 | Signed 32-bit integer (`-2147483648 .. 2147483647`) |
| `SINGLE` | — | 4 | 4 | IEEE 754 32-bit single-precision float |
| `DOUBLE` | `NUMBER` | 8 | 8 | IEEE 754 64-bit double-precision float |
| `QUADINT` | — | 8 | 8 | Signed 64-bit integer |
| `POINTER` | `^T` | 4 | 4 | 32-bit memory address |
| `STRING` | `STRING[31]` | 32 | 4 (by ptr) | Null-terminated C-style string (31 chars + NUL) |
| `STRING[N]` | — | `N + 1` | 4 (by ptr) | Null-terminated string of capacity `N` bytes (e.g., `string[127]`, `string[SectorSize]`) |

> **Important**: `INTEGER` in Douloi Pascal is **16 bits** (matching Turbo Pascal), **not** 32 bits. Always use `LONGINT` for 32-bit counters, memory addresses, and loop indices exceeding 32,767.

### Composite Data Types

#### Arrays (`array[lo..hi] of T`)
Bounds are compile-time constant integer expressions (commonly 1-based or 0-based):
```pascal
const MaxSamples = 100;
var Readings: array[1..MaxSamples] of double;
var Matrix: array[0..3, 0..3] of single;
```
Element access is `Readings[i]` and `Matrix[r, c]` (or `Matrix[r][c]`).

#### Records (`record ... end`)
Plain data structures with automatic natural alignment (4-byte for `>=4B` fields, 2-byte for 2B fields):
```pascal
type TLongintToWord = record
  LowWord: integer;
  HighWord: integer;
  end;

type TPoint2D = record
  X, Y: double;
  end;
```

#### Pointers (`^Type` and `POINTER`)
```pascal
type PLongint = ^longint;
var Ptr: PLongint;
var RawAddr: longint;
...
RawAddr := Addr(MyVar);
Ptr := LongintToPointer(RawAddr);
Ptr^ := 1234;
```

---

## 4. Declaring Constants, Types, Variables & Objects

### Constants
Constants are folded at compile time and can reference earlier constants and `SizeOf(...)`:
```pascal
const SectorSize = 4096;
const HalfSector = SectorSize div 2;
const PortAIn = $400FF010;
```

### Variables & Storage Modifiers
```pascal
var GlobalCount: longint;                  { Global SRAM }
var SharedFlag: boolean; public;           { Exported / visible to host IDE }
var StatusReg: integer; absolute $6000001A; { Memory-mapped hardware register }

procedure Counter;
  var LocalTemp: longint;                  { Stack-allocated, fresh per call }
  var PersistentCalls: longint; static;    { Allocated in global SRAM, retains value across calls }
  begin
  PersistentCalls := PersistentCalls + 1;
  end;
```

### Objects & Inheritance (`object` / `object(Parent)`)
Douloi Pascal supports classic Turbo-Pascal-style **value objects** with fields, nested constants/types, methods, and single inheritance. Objects have **no vtable** — methods are resolved statically and receive an implicit `Self` pointer (loaded into `R5`/`SI`).

#### 1. Named Object Type (`type ... = object`)
```pascal
type TController = object
  const MaxSpeed = 50.0;
  TargetPos: double;
  Enabled: boolean;

  procedure Initialize(StartPos: double); forward;
  function IsReady: boolean; forward;
  end;

procedure TController.Initialize(StartPos: double);
  begin
  TargetPos := StartPos;
  Enabled := true;
  end;

function TController.IsReady: boolean;
  begin
  IsReady := Enabled;
  end;
```

#### 2. Singleton / Anonymous Inline Object (`var ... : object`)
Very common in `standard.inc` and Snap2Motion plates (`Registers`, `FlashManager`, `Main`):
```pascal
var Hardware: object
  const LedMask = $00000008;
  State: boolean;

  procedure SetLed(OnOff: boolean);
    begin
    State := OnOff;
    end;
  end;
```
Methods can be defined **inline** inside the `object ... end;` block or **forward-declared** and implemented out-of-line with dot-qualified names (`procedure Hardware.SetLed(OnOff: boolean);` or nested `procedure Main.LED1.Turn(State: boolean);`).

#### 3. Single Inheritance (`object(Parent)`)
Child objects inherit all parent fields (at the exact same memory offsets), constants, and methods, and can override methods or add new ones:
```pascal
type TPlate = object ... end;

var Main: object(TPlate)
  var CycleCount: longint;
  procedure Setup; forward;
  end;
```
Type casting between compatible object types reinterprets the object reference in place:
```pascal
DistributedAxis := TDistributedT1Axis(anAxis);
```

---

## 5. Procedures & Functions

### Syntax & Parameters
```pascal
procedure MoveSafe(var Axis: T1Axis; Target: double; Speed: single);
  var Clamped: double;
  begin
  if Target > 100.0 then
    Clamped := 100.0
  else
    Clamped := Target;
  Axis.SetSpeed(Speed);
  Axis.MoveTo(Clamped);
  end;

function ClampLong(Value: longint; Lo, Hi: longint): longint;
  begin
  if Value < Lo then
    ClampLong := Lo
  else if Value > Hi then
    ClampLong := Hi
  else
    ClampLong := Value;
  end;
```
- **Pass-by-value** (default): Copies the argument onto the stack.
- **Pass-by-reference (`var`)**: Passes a 4-byte pointer to the caller's variable. **Strings** should be passed as `var s: string` (and functions cannot return strings directly; use a `var` output parameter instead).
- **Return value**: Assign to the function's own name (`ClampLong := ...;`) or to `Result`.
- **Zero-argument calls**: Parentheses are omitted on zero-argument declarations and calls (`Yield;`, `if Ready then ...`).
- **Modifiers**:
  - `forward;` — Forward declaration (body defined later in the file).
  - `external;` — Firmware or external routine stub.
  - `interrupt;` — Interrupt service routine (cannot be a function or take parameters; saves/restores all scratch registers).
  - Nested procedures inside another procedure are **not** permitted.

---

## 6. Statements & Control Flow

| Construct | Syntax | Notes |
| :--- | :--- | :--- |
| Compound | `begin stmt1; stmt2; end` | Semicolon before `end` is optional |
| Assignment | `x := expr;` (or `x = expr;`) | Automatic numeric conversion; string assignment invokes `StringCopy` |
| Compound assign | `x += e;`, `x -= e;`, `x *= e;`, `x /= e;`, `x++;` | Shorthand read-modify-write |
| Conditional | `if cond then stmt` / `if cond then stmt1 else stmt2` | No semicolon immediately before `else` |
| While loop | `while cond do stmt` | Tests `cond <> 0` at loop top |
| Repeat loop | `repeat stmts until cond` | Loops while `cond = 0` |
| For loop | `for i := lo to hi do stmt` / `for i := hi downto lo do stmt` | Bound is evaluated once before the loop starts |
| Counted loop | `loop N do stmt` | Executes `stmt` `N` times (if `N > 0`) |
| Exception recovery | `try stmt1 recover stmt2` | Catches runtime `Escape(code)` inside `stmt1`; read code via `EscapeCode`; automatically calls `ClearTaskEscapeCode` after `stmt2` |
| Early return | `exit;` | Jumps straight to the enclosing procedure/function epilogue |
| Console/File I/O | `write(...)`, `writeln(...)`, `read(...)`, `readln(...)` | Global or method on `Prompter`, `TFile`, `TEditor`, `TListBox`, `TStatic` |

### `try ... recover` Example
```pascal
try
  begin
  Axis_1.MoveTo(TargetPosition);
  end
recover
  begin
  Prompter.writeln('Motion fault: ', EscapeCode);
  end;
```

---

## 7. Expressions, Operators & Built-In Intrinsics

### Operator Precedence (Highest to Lowest)
1. Primary: literals, `(expr)`, `a.b`, `a[i]`, `p^`, function calls, type casts `Type(x)`
2. Unary: `-`, `+`, `not`
3. Multiplicative: `*`, `/` (float division), `div` (integer division), `mod` (integer remainder), `and` (bitwise/boolean)
4. Additive: `+` (numeric add or string concat), `-`, `or`, `xor`
5. Relational: `=`, `<>`, `<`, `<=`, `>`, `>=` (evaluate to `BOOLEAN`: `-1` or `0`)

Numeric promotions follow: `BOOLEAN -> INTEGER -> LONGINT -> QUADINT -> SINGLE -> DOUBLE`. Floating-point operations compile to firmware soft-float calls (`Single*Internal` / `Double*Internal`).

### Built-In Language Intrinsics

| Intrinsic | Return Type | Description |
| :--- | :--- | :--- |
| `Addr(variable)` | `LONGINT` | Memory address of a variable, field, or array element |
| `TaskAddr(proc)` | `LONGINT` | Thumb code entry address (bit 0 set) of a procedure for task APIs |
| `SizeOf(TypeOrVar)` | `LONGINT` | Compile-time size in bytes |
| `Abs(x)` | Same as `x` | Absolute value (integer, `SINGLE`, or `DOUBLE`) |
| `Sqrt(x)` | `SINGLE`/`DOUBLE` | Square root |
| `Round(x)` | `LONGINT` | Round float to nearest 32-bit integer |
| `Trunc(x)` | `LONGINT` | Truncate float toward zero to 32-bit integer |
| `LowInteger(x)` / `LowSmallInt(x)` | `INTEGER` | Low 16 bits of a 32-bit value |
| `HighInteger(x)` / `HighSmallInt(x)` | `INTEGER` | High 16 bits of a 32-bit value |
| `LowLongint(q)` / `HighLongint(q)` | `LONGINT` | Low / high 32 bits of a 64-bit `QUADINT` |
| `Length(s)` | `LONGINT` | Length of null-terminated string `s` |
| `StringAt(s, idx)` | `INTEGER` | Byte value at 0-based index `idx` in `s` |
| `StringAtPut(s, idx, ch)` | — | Writes byte `ch` at 0-based index `idx` in `s` |
| `StringCopy(dst, src)` | — | Copies null-terminated string |
| `StringConcat(dst, s1, s2)` | — | Concatenates `s1 + s2` into `dst` |
| `StringsAreEqual(s1, s2)` | `BOOLEAN` | String equality test |

---

## 8. Multitasking RTOS & Escape Codes

Douloi controllers run a cooperative/servo-tick real-time task scheduler supporting up to 16 concurrent user tasks (`Task1`–`Task16`):

```pascal
procedure BlinkTask;
  begin
  while true do
    begin
    TurnYellowLED(true);
    Delay(250);      { Wait 250 servo samples (250 ms at 1000 Hz) }
    TurnYellowLED(false);
    Delay(250);
    end;
  end;

procedure StartApp;
  begin
  BeginTask(TaskAddr(BlinkTask));
  while TaskPresent(TaskAddr(BlinkTask)) do
    Yield;
  end;
```

### Task Control Primitives
- `BeginTask(TaskAddr(p))` — Spawns `p` asynchronously as a new concurrent task.
- `ExecuteTask(TaskAddr(p))` — Runs `p` to completion synchronously on a task context.
- `ScheduleTask(TaskAddr(p), Samples)` — Schedules `p` to start after `Samples` servo ticks.
- `ScheduleLastTask(TaskAddr(p))` — Schedules `p` at lowest priority.
- `AbortTask(TaskAddr(p))` — Terminates a running task.
- `SuspendTask(TaskAddr(p))` / `ResumeTask(TaskAddr(p))` — Pauses / resumes a task.
- `TaskPresent(TaskAddr(p)): boolean` — Returns `true` if task `p` is currently active.
- `Yield` — Voluntarily yields execution to the next ready task (critical inside polling loops).
- `Delay(SampleCount)` — Sleeps for `SampleCount` servo ticks.
- `ExitTask` — Terminates the currently running task.
- `Escape(Code)` / `EscapeCode: longint` / `ClearTaskEscapeCode` — Raises and inspects structured runtime faults.

### Standard System Escape Codes (`standard.inc`)
| Code | Constant | Code | Constant |
| :---: | :--- | :---: | :--- |
| `10` | `DivideBy0EscapeCode` | `31` | `ParameterOutOfRangeEscapeCode` |
| `11` | `SampleOverrunEscapecode` | `32` | `WatchdogFailedToResetEscapeCode` |
| `12` | `AxisNotValidEscapecode` | `38` | `NeighborCommunicationEscapeCode` |
| `13` | `SpeedNegativeEscapeCode` | `39` | `StringErrorEscapeCode` |
| `16` | `UserAccelIs0OrNegativeEscapeCode` | `40` | `FloatingPointErrorEscapeCode` |
| `17` | `UserDecelIs0OrNegativeEscapeCode` | `41` | `TaskStackOverflowEscapeCode` |
| `19` | `UnableToResumeTaskEscapeCode` | `42` | `AddressIsNilEscapeCode` |
| `20` | `UnableToBeginTaskEscapeCode` | `45` | `PositionLimitEscapeCode` |
| `23` | `MotionOverRunEscapeCode` | `55` | `EthernetSocketInitializationFailed` |
| `24` | `AxisIsBusyEscapeCode` | `59` | `ModbusCommunicationPackageRequiredEscapeCode` |
| `29` | `ObjectNotInitializedEscapeCode` | `60` | `UnresponsiveRemoteControllerEscapeCode` |
