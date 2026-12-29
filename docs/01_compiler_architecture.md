# 01 — Compiler Architecture & Internals

This document explains how the original Snap2Motion toolchain compiles a project and how the Python reimplementation (`douloi_compiler` + `dsm_tools` + `snap2motion` + Layer-4 CLI wrappers) mirrors every stage in a strict, cycle-free 5-layer DAG.

---

## 1. End-to-End Compilation Pipeline

Snap2Motion divides compilation across two binaries: **`Snap2Motion.exe`** (IDE & project-to-Pascal generator) and **`For_<Target>\MotionLib32.dll`** (single-pass Douloi Pascal compiler & runtime loader). Both traditional `.DSM`/`.json`/workspace projects **and** pure-Python `snap2motion.Project` modules (`snap2motion/loader.py`) feed into this exact same pipeline:

```mermaid
flowchart TD
    PY["Python SDK (.py / mod:attr)<br/>snap2motion.Project (L2)"] --> DEC["dsm_tools/ast.py<br/>(DouloiProject AST, L0)"]
    DSM[".DSM / .json / Workspace"] --> DEC
    DEC --> GEN["douloi_compiler/project_codegen.py<br/>(Snap2Motion.exe Stage, L1)"]
    GEN --> STDAUT["standard.aut<br/>(ct_* defines + {$I standard.inc})"]
    GEN --> SRCAUT["source.aut<br/>(Axes, IOs, Plates, Blocks, AutostartAll)"]
    ENC[".enc Network Libraries"] --> DECENC["enc.py<br/>({$E+}/{$E-} Decryptor, L0)"]
    STDAUT --> LEX["lexer.py<br/>(Tokenizer + Live Preprocessor, L0)"]
    SRCAUT --> LEX
    DECENC --> LEX
    LEX <--> SYM["symbols.py<br/>(Scopes, Types, RAM Allocator, Firmware API, L0)"]
    LEX --> COMP["compiler.py<br/>(Single-Pass Recursive-Descent Compiler, L0)"]
    COMP <--> SYM
    COMP --> ASM["arm_thumb2.py<br/>(Thumb-2 Encoder + Multi-Pass Relaxer, L0)"]
    ASM --> OUT1["sram_code.bin / section_*.bin"]
    ASM --> OUT2["assembly.lst"]
    SYM --> OUT3["symbols.txt"]
```

### Original `MotionLib32.dll` Unit Correspondence
Reverse engineering `For_Cub/MotionLib32.dll` revealed 6 compact Delphi compiler units (~175 KB total machine code):

| `MotionLib32.dll` Unit | Address Range (`For_Cub`) | Responsibility | Python Equivalent |
| :--- | :--- | :--- | :--- |
| Unit 38 (`Drefs`) | `0x004F03B8–0x004F07F0` | Expression data references (`TDRef`, `TContextType`) | `symbols.py` (`DRef`) |
| Unit 45 (Assembler) | `0x004F0E38–0x004FB6B0` | ARM Thumb-2 instruction objects, TA caching, relaxation, listing | `arm_thumb2.py` |
| Unit 48 (SymTab) | `0x004FB6B0–0x00509E68` | Types, scopes, RAM allocator, symbol tree export | `symbols.py` |
| Unit 186 (Lexer) | `0x00608DE4–0x0060D59C` | Tokenizer, 55 keywords, `{$...}` directives, `.enc` cipher | `lexer.py`, `enc.py` |
| Unit 195 (Firmware API) | `0x0060D59C–0x00622744` | Pre-registered firmware objects (`T1Axis`, `TPlate`, soft-float, RTOS) | `symbols.py` (`_register_builtins`) |
| Unit 347 (Parser) | `0x00A55DB8–0x00A60DC8` | Recursive-descent parser & direct code generator | `compiler.py` |
| Unit 349 (Public API) | `0x00A60DC8–0x00A61794` | `InitializeCompiler`, `Compile`, `WriteOut*` exports | `dsm_compiler.py`, `DouloiCompiler` |

---

## 2. Project Modules & Data Types

### 2.1 `dsm_tools/ast.py` (Layer-0 Project Deserializer, re-exported by `dsm_tools` & `dsm_decompiler.py`)
Parses Snap2Motion's line-oriented Object Pascal `.DSM` project stream into structured dataclasses with zero non-stdlib dependencies (companion hooks for validation, workspace export/import, and trimming are injected by `dsm_tools/__init__.py` via `ClassVar` attributes on `DouloiProject`):
- **`DouloiProject`**: Root container holding `header` (`"Douloi Block Program"`), `version`, `axis_groups`, `named_ios`, `controls`, and `footer`.
- **`AxisGroup`**: Represents a logical motion axis group (`TAxisGroup`) — name, axis count & hardware axis indices (`int_params`), default speed/accel/decel, `counts_per_unit`, `micro_steps_per_step`, and `invert_coords`.
- **`NamedIO`**: Represents a named digital/analog I/O or persistent variable (`TNamedIO`) — `io_type` (`1`–`9`), `channel`, `inverted`, and `persistent_index`.
- **`BaseControl` & subclasses (`ControlPlate`, `ControlButton`, `ControlStatic`, `ControlEditor`, `ControlListBox`)**: Console UI widgets with bounds, colors/fonts, attached text `procedures`, and graphical `block_stream` trees. `ControlPlate` additionally owns child controls and `defined_data`.
- **`DefinedDataItem` subclasses (`UserVariable`, `UserConstant`, `UserCodeBlock`, `UserIncludeFile`)**: User-declared variables, constants, types, procedures/functions, and include files attached to a plate.
- **`BlockNode`, `BlockField`, `BlockGap`**: Typed graphical block AST nodes (`TBlock*`, `TNumericExpression`, `TBooleanExpression`, `TComment`), their parameter/expression fields (`T*Field`), and pre-order tree delimiters (`BlockGap`).
- **`ProjectFooter`**: Startup screen, servo `sample_rate`, project `define_constants` (`(description, pascal_code, enabled)`), and custom colors.
- **Validation & Auto-Fix (`validate_project`, `ValidationReport`, `DSMValidationError`)**: Automatically checks and repairs structural counts, `BlockGap` sentinels, `diagnostic_marker` lines, forward declarations, Douloi Pascal block balance, Snap2Motion quirks, and dangling plate-member references during `.DSM` ↔ JSON conversion. See [07 — `.DSM` Project Decompiler & Validator](07_dsm_decompiler.md) for the complete decompiler usage, format, and code reference.

### 2.2 `douloi_compiler/enc.py` (`.enc` Encryption Engine)
Douloi ships proprietary remote-network libraries (`OEM2T_Network.enc`, `MMC_Network.enc`, `IMC_Network.enc`, `Animatics SmartMotors.enc`, `*_Responder.enc`) as plain-text headers followed by `{$E+} ... {$E-}` hex-encoded encrypted source blocks.
- **`ENC_KEY_TABLE`**: 256-byte bijective lookup table extracted directly from `MotionLib32.dll @ 0x00609124`.
- **`decrypt_byte(enc_byte, index)`**:
  ```python
  tidx = (index + ((index >> 5) & 0x1F)) & 0xFF
  key  = ENC_KEY_TABLE[tidx]
  rot  = key & 7
  plain = rol8(enc_byte, rot) ^ key
  ```
- **`encrypt_byte(plain_byte, index)`**: Exact inverse (`ror8(plain ^ key, key & 7)`).
- **`decrypt_enc_source(text)`**: Stream processor that tracks `{$E+}` / `{$E-}`, ignores CR/LF/NUL inside hex blocks, resets `index = 0` on each `{$E+}`, and stops cleanly even when `{$E-}` itself is encoded inside the encrypted stream.

### 2.3 `douloi_compiler/lexer.py` (Tokenizer & Live Preprocessor)
- **`Token`**: Carries `kind` (keyword uppercase, `"IDENT"`, `"INT"`, `"FLOAT"`, `"STRING"`, operator/punctuation, or `"EOF"`), parsed `value`, raw `text`, and source location (`filename`, `line`, `col`).
- **`DouloiLexer`**:
  - Maintains an include file stack (`_SourceFrame`) so `{$I filename}` pushes and pops files transparently with accurate `filename:line:col` error reporting.
  - Maintains a conditional compilation stack (`_cond_stack`) and calls `symbol_lookup(name)` **live** against the compiler's `SymbolTable` as tokens are parsed — exactly matching `MotionLib32.dll`, where a `const` declared on line 10 can immediately control an `{$IFDEF}` or `{$IF ...}` on line 11.
  - Invokes `on_directive(cmd, arg)` for active code-generation directives (`{$C}`, `{$F}`, `{$T+/-}`, `{$Q}`, `{$A}`).

### 2.4 `douloi_compiler/symbols.py` (Types, Scopes & Firmware Registry)
Core data structures and their exact roles:

| Class | Purpose |
| :--- | :--- |
| **`DouloiType`** | Base type descriptor: `name`, `size` (bytes), `kind` (`integer`, `boolean`, `longint`, `single`, `double`, `quadint`, `pointer`, `string`, `array`, `record`, `object`), and `stack_size` (4-byte aligned stack slot width). |
| **`PointerType`** | Typed (`^T`) or untyped (`POINTER`) 4-byte address type holding `target: DouloiType \| None`. |
| **`StringType`** | Null-terminated C-style string `STRING[N]` with `max_len = N` and `size = N + 1` bytes (default `STRING` = `STRING[31]`, 32 bytes). |
| **`ArrayType`** | Bounded array `ARRAY[lower..upper] OF element_type` with `size = (upper - lower + 1) * element_type.size`. Multi-dimensional arrays nest `ArrayType` instances. |
| **`FieldInfo`** | Single struct/object field descriptor (`name`, `type`, byte `offset`). |
| **`RecordType`** | Struct type (`RECORD ... END`) with automatic field alignment (4-byte for >=4B fields, 2-byte for 2B fields, 1-byte for 1B) and case-insensitive `fields` lookup. |
| **`ObjectType`** | Subclass of `RecordType` adding single inheritance (`parent: ObjectType \| None`), an attached method/constant/type `scope: Scope`, and inherited `lookup_field` / `lookup_member`. |
| **`Symbol` subclasses** | `ConstSymbol` (compile-time constant), `TypeSymbol` (named type), `VarSymbol` (storage class `"global"`, `"local"`, `"param"`, `"field"`, or `"absolute"` + offset/address + `is_var_param`/`is_static`/`is_public`), and `ProcSymbol` (parameters `list[ParamSpec]`, `return_type`, `owner_object`, `label_id` or `firmware_addr`, `param_bytes`, `local_bytes`, `is_forward`/`is_interrupt`/`is_external`). |
| **`Scope`** | Case-insensitive lexical scope chain (`parent`, `symbols`, optional `owner_object` and `owner_proc`). Searches local symbols, then inherited object ancestors, then enclosing scopes. |
| **`DRef`** | Mirrors `MotionLib32.dll` Unit 38 (`TDRef`). Represents any evaluated or addressable expression: `type`, addressing `mode` (`"reg"`, `"const"`, `"global"`, `"local"`, `"param"`, `"field"`, `"indirect_reg"`), `value`, `offset`, `is_var_param`, and `symbol`. |
| **`TargetProfile`** | Hardware memory map & target configuration (`name`, `arch`, `controller_const`, `data_base`, `data_capacity`, `code_base`, `code_capacity`, `firmware_base`, `standard_inc_dir`). |
| **`SymbolTable`** | Owns `global_scope`, `scope_stack`, bump-allocating global RAM cursor (`alloc_global`), static string literal pool (`alloc_string_literal`), firmware vector table, and `format_symbol_tree()`. Also calls `_register_standard_inc_fallbacks()` to register standalone built-in definitions (`TDigitalInput`/`Output`, `TAnalogInput`/`Output`, `TDistributed*`, `TPersistent*` incl. `IncrementBy`/`DecrementBy`/`SetTo`, `BlockFile1..5`, color/line constants, `Initialize`, `SetMicrostepsPerStep`, `EditorReadln*`, `StaticReadln*`, `FileRead*`, `FileAdvanceToNextLine`) with `allow_redefine=True` so vendor `standard.inc` / `Network_*.enc` override them when installed while compilation succeeds standalone on Linux/macOS. |

### 2.5 `douloi_compiler/arm_thumb2.py` (ARMv7E-M Thumb-2 Backend)
- **`AsmItem`**: Represents one item in the emitted instruction stream (`"instr"`, `"label"`, `"branch"`, `"call"`, `"addr_load"`, `"comment"`, or `"section"` for `{$F ...}` flash switching).
- **`Thumb2Assembler`**:
  - Emits exact 16-bit Thumb and 32-bit Thumb-2 encodings (stored as little-endian 16-bit halfwords: `struct.pack("<HH", hw1, hw2)`).
  - Automatically chooses the smallest valid encoding for immediates (`MOVS Rd, #imm8` -> `MVN.W` -> `MOV.W #mod_imm` -> `MOVW` -> `MOVW + MOVT`).
  - Implements **TA (`R7`) address caching** (`ensure_ta(addr)`): caches the last base address loaded into `R7` and reuses `[R7, #offset]` for nearby globals within `0..4092` bytes, invalidating at labels, branches, and calls.
  - **`assemble()`**: Performs iterative multi-pass address assignment and branch relaxation (matching `0x004F4A0C`):
    - Starts all branches as 16-bit `B.N` (`±2 KB`) or `B<cc>.N` (`±256 B`) and all calls as 32-bit `BL` (`±16 MB`).
    - Widens out-of-range branches to 32-bit `B.W` (`±16 MB`) / `B<cc>.W` (`±1 MB`) and far calls (e.g., SRAM `0x20014000` -> Firmware Flash `0x00008000`) to 10-byte `MOVW TA, lo; MOVT TA, hi; BLX TA` with bit 0 (Thumb state) set.
    - Iterates until layout reaches a fixed point, then patches all offsets and returns `(sram_bytes, sections_dict)`.

### 2.6 `douloi_compiler/compiler.py` (Recursive-Descent Compiler)
- **`DouloiCompiler`**: Single-pass parser and code generator (`compile_source`, `compile_file`, `finalize`).
- **`CompileResult`**: Output bundle containing `target`, `sram_code`, `sections`, `data_used`, `sram_code_used`, `flash_code_used`, `assembly_listing`, `symbol_tree`, `symbols`, `label_addresses`, `string_literals`, and `warnings`.
- **`CompileError`**: Structured syntax/semantic error carrying `filename`, `line`, `col`, and `message`.

### 2.7 `douloi_compiler/project_codegen.py` (Project-to-Pascal Generator)
- **`generate_standard_aut(project, profile, compile_to_flash, standard_inc_name="standard.inc", include_extra_inc=True)`**: Reproduces `Snap2Motion.exe` `CompileStandard`. Passing `standard_inc_name=""` or `include_extra_inc=False` omits missing vendor `{$I ...}` directives automatically (used by `dsm_compiler.py`, `verify_project.py`, `dsm_tools/trimmer.py`, and `Project.compile_offline()` on machines without Windows `C:\Program Files (x86)\Snap2Motion`).
- **`generate_source_aut(project)`**: Reproduces `TControlPlate.GenerateObjectPascalFile`, including converting graphical `block_stream` trees (`TBlock_H`, `TBlock_Procedure`, `TBlock_C`, `TBlock_E`, `TBlock_R`, `TBlock_OnEvent`, `TBlock_Tasks`, `TBlock`, `TNumericExpression`, `TBooleanExpression`) into structured Douloi Pascal procedures.
- **Distributed network code generation**: Scans both `axis_groups` (`1 <= int_params[1] <= 15`) and `named_ios` (`1 <= param_1 <= 15`) to emit `var Responder<N>: TDistributedController;` once per unique Responder node and `var <name>: TDistributedT<dim>Axis;` for remote axes. In `AutostartAll`, remote axes emit `Responder<N>.Initialize(<N>);`, `<name>.Initialize(Responder<N>, <ax_idx>);`, and the method `<name>.SetMicrostepsPerStep(<ustep>);`, while local Master axes keep `<name>.Init(Axis[<ax_idx>]);` and free `SetMicrostepsPerStep(<name>, <ustep>);`. Distributed I/O emits `<name>.Initialize(Responder<N>.NodeNumber, ...)`.

---

## 3. ARM Cortex-M4 Register Map & Calling Convention

### Virtual-to-ARM Register Mapping
Douloi's original compiler targeted x86; when ported to ARM Cortex-M4 (`For_Cub`, `For_OEM-2T`, `For_IMC`, `For_MMC`), the middle-end retained virtual register roles mapped to ARM registers (`MotionLib32.dll @ 0x00A6EC6A`):

| ARM Reg | Douloi Name | Legacy Role | Purpose in Codegen |
| :---: | :---: | :---: | :--- |
| `R0` | `R0` | `EAX` / `AX` | Primary expression accumulator; 16/32-bit return value; low 32 bits of 64-bit values |
| `R1` | `R1` | `EBX` / `BX` | Secondary binary-op operand |
| `R2` | `R2` | `ECX` / `CX` | Shift / counter scratch |
| `R3` | `R3` | `EDX` / `DX` | High 32 bits of 64-bit `DOUBLE` / `QUADINT` pair (`R0:R3`) |
| `R4` | `R4` | `EDI` / `DI` | Computed indirect address (array element, pointer deref `^`, indirect field) |
| `R5` | `R5` | `ESI` / `SI` | Active object `Self` pointer inside methods |
| `R6` | `TD` | Temp Data | Scratch temporary for arithmetic/division (`MOD`) |
| `R7` | `TA` | Temp Addr | Global memory base address cache & far-call target (`BLX TA`) |
| `R8`–`R10` | `TD2`, `TD3`, `R10` | Scratch | Extended temporaries |
| `R11` | `FP` | `EBP` / `BP` | Stack frame pointer |
| `R12` | `R12` | IP | Intra-procedural scratch |
| `R13` | `SP` | `ESP` | Full-descending stack pointer |
| `R14` | `LR` | Return Addr | Link register |
| `R15` | `PC` | Program Counter | Program counter |

### Pascal Stack Frame & Calling Convention
Parameters are pushed **left-to-right**, followed by **`Self`** (for object methods) pushed **last**, and **cleaned up by the callee** (classic Pascal calling convention):

```text
Higher addresses
  [FP + 12 + ...]  param_0 (first argument)
  [FP + 12]        param_{n-1} (last argument; [FP + 8] if free procedure)
  [FP +  8]        Self pointer (only for object methods)
  [FP +  4]        Saved LR (return address)
  [FP +  0]  <---  FP (points to saved caller FP)
  [FP -  4]        Local variable 0 (and hidden function Result slot)
  [FP - ...]       Additional local variables
  [SP +  0]  <---  Saved caller R5 (if method) / active expression stack
Lower addresses
```

- **Value parameters**: `INTEGER`/`BOOLEAN`/`LONGINT`/`SINGLE`/`POINTER` occupy a 4-byte slot; `DOUBLE`/`QUADINT` occupy an 8-byte slot (high word `R3` pushed first, low word `R0` pushed second so `[addr+0]` = low word, `[addr+4]` = high word).
- **`var` parameters & strings**: Passed as a 4-byte pointer to the variable's address.
- **Function returns**: Returned in `R0` (for `<= 4` bytes) or `R0:R3` (for `DOUBLE`/`QUADINT`).
- **Epilogue**:
  - 0 cleanup bytes: `POP {PC}`
  - `N > 0` cleanup bytes: `POP {LR}; ADD SP, #N; BX LR`

---

## 4. Target Profiles

| `--target` | Controller Family | Predefined Constant | `standard.inc` Folder | Architecture |
| :--- | :--- | :--- | :--- | :--- |
| `cub` | Douloi Cub | `ct_Cub=1` | `For_Cub` | ARMv7E-M Thumb-2 |
| `oem-2t` | OEM-2T (256 KB) | `ct_OEM_2T=1` | `For_OEM-2T` | ARMv7E-M Thumb-2 |
| `oem-2t-512` | OEM-2T (512 VDC) | `ct_OEM_2T=2` | `For_OEM-2T` | ARMv7E-M Thumb-2 |
| `imc` | Integrated Motor Controller (ST486) | `ct_IMC=1` | `For_IMC` | ARMv7E-M Thumb-2 |
| `mmc` | Multi-Axis Motion Controller | `ct_MMC_T=1` | `For_MMC` | ARMv7E-M Thumb-2 |
| `mac` | Multi-Axis Controller (MAC) | `ct_MAC=1` | `For_MAC` | ARMv7E-M Thumb-2 |
| `offline` | Offline syntax/layout mode (matches `MotionLib32` offline defaults) | `ct_Cub=1` | `For_Cub` | ARMv7E-M Thumb-2 |

> **OEM-2T Rev F Flash Limit**: When compiling with `--target oem-2t-512 --flash` (`CompileToFlash` enabled), user code resides in Flash range `$26000..$3FFFF` — a hard capacity of **`106,496 B` (104 KB)**. Use the heuristic `.DSM` trimmer (`s2m trim` / `dsm_decompiler.py --trim --target oem-2t-512 --flash`) to measure and shrink Data RAM, SRAM Code, and Flash Code footprint without altering runtime behavior.
