# 07 — `.DSM` Project Decompiler & Validator (`dsm_tools/`, `dsm_decompiler.py`)

This document explains how to use `dsm_decompiler.py` (and the underlying `dsm_tools` package) from the CLI or Python, how Snap2Motion's native `.DSM` format is parsed and serialized, how the Layer-0/Layer-1 modules and dataclasses are structured, and how the built-in validator and auto-fixer protect `.DSM` and `.json` projects against corruption and Douloi Pascal errors.

> **Layered Architecture**: The pure-stdlib AST, parser, serializer, and JSON codec live in **`dsm_tools/ast.py`** (Layer 0). Validation (`dsm_tools/validator.py`), split/merge workspaces (`dsm_tools/workspace.py`), and trimming (`dsm_tools/trimmer.py`) live in Layer 1 and import strictly downward from `dsm_tools.ast`. `dsm_tools/__init__.py` wires the `DouloiProject` convenience hooks via `ClassVar`s, and `dsm_decompiler.py` (Layer 4) is a thin CLI wrapper re-exporting the same canonical classes (`dsm_decompiler.DouloiProject is dsm_tools.DouloiProject`).

---

## 1. Overview

Snap2Motion stores every project in a line-oriented, `latin-1` CRLF text file (`.DSM`) produced by Delphi/Object Pascal streaming (`NextStorableInFile`). Editing `.DSM` files by hand is error-prone because every list (`TAxisGroup`, `TNamedIO`, child controls, procedures, source lines, `defined_data`, graphical fields, and footer defines) is prefixed by an exact integer count, and every control terminates its graphical block stream with a `'nil'` sentinel followed by a `'  diagnostic marker'` line. A single off-by-one count causes `Snap2Motion.exe` to fail with errors such as `"NextStorableInFile does not know how to construct a 75"` or `"Missing ClassNameString Case"`.

`dsm_decompiler.py` solves this by providing:

1. **Bidirectional `.DSM` ↔ JSON ↔ Split `.pas` Workspace conversion**: Decompiles any supported `.DSM` file into either a single UTF-8 JSON file or a Git-friendly split workspace (`project.json` + one `.pas` file per plate under `code/`) and recompiles edits back into exact Snap2Motion-compatible `.DSM` format.
2. **Programmatic Python AST**: Exposes the full project tree (`dsm_tools.DouloiProject`, re-exported by `dsm_decompiler`) used directly by `snap2motion.dsm_codec`, `snap2motion.blocks`, `snap2motion.verifier`, `douloi_compiler/project_codegen.py`, `ui_host/dsm_ui_app.py`, and `ui_host/offline_sim.py`.
3. **Automatic validation & safe auto-fixing**: On every conversion, validates structural counts, block-stream sentinels, `TBitmapPart` pixel arrays, Douloi Pascal block balance, forward declarations, dangling control references, and Snap2Motion compiler quirks — auto-repairing safe count/marker mismatches and throwing a verbose `DSMValidationError` (with `How to fix:` hints) when a problem cannot be guessed safely.
4. **Strict round-trip self-check**: Re-parses generated `.DSM` output in `strict=True` mode before writing to disk to guarantee `Snap2Motion.exe` can load it cleanly.

---

## 2. CLI Usage

Run from the repository root (either via the unified `s2m.py` CLI or directly via `dsm_decompiler.py`):

```powershell
# Decompile .DSM -> .json (validates and auto-fixes safe metadata mismatches):
python s2m.py convert project.dsm project.json

# Recompile edited .json -> .dsm (auto-fixes counts/markers + runs strict round-trip check):
python s2m.py convert project.json project_out.dsm

# Validate a .DSM, .json, or split workspace without writing any output:
python s2m.py check project.dsm --strict

# Repair a .DSM or .json file in place (e.g., fix stale child counts or BlockGap markers):
python s2m.py convert project.dsm --in-place

# Split a .DSM into a Git-friendly workspace (project.json + code/<Plate>.pas):
python s2m.py split project.dsm project_ws

# Merge edited code/*.pas + project.json back into a validated .DSM:
python s2m.py merge project_ws project_rebuilt.dsm

# Heuristically trim dead code, unused vars, empty button stubs & repeated call pairs (with compiled size report):
python s2m.py trim project.dsm project_slim.dsm --target oem-2t-512 --flash --verbose

# One-command pre-flight verification (optional SDK check + decompiler + Python compiler/quirks + MotionLib32.dll):
python s2m.py verify project.dsm --target oem-2t --strict --save-cache

# The same verbs also accept pure-Python snap2motion.Project files (or path.py:factory specs):
python s2m.py info my_app.py
python s2m.py check my_app.py --strict
python s2m.py convert my_app.py my_app.dsm
python s2m.py split my_app.py my_app_ws
python s2m.py export-pascal my_app.py ./pascal_out --target oem-2t
python s2m.py verify my_app.py --target oem-2t --skip-dll
```

*(Direct equivalents `python dsm_decompiler.py ...` and `python verify_project.py ...` also work identically.)*

### CLI Options

| Flag | Behavior |
| :--- | :--- |
| `input` | Input `.dsm` file, `.json` file, or `--split` workspace directory containing `project.json`. |
| `output` | Optional output path. Defaults to swapping the extension (`.dsm` ↔ `.json`), `<input_stem>/` for `--split`, or `input` when `--in-place` is used. |
| `--split` | Export `input` into a split workspace directory: `project.json` (layout, I/O, axes, variables, blocks) plus one `code/<PlatePath>.pas` file per plate with `@DSM_BLOCK` / `@DSM_END` markers for clean Git diffs and syntax-highlighted editing. |
| `--merge` | Recombine a split workspace directory (`project.json` + `code/*.pas`) back into a validated `.dsm` (or `.json`) file. Also auto-detected whenever `input` is a directory. |
| `--format {dsm,json}` | Explicitly choose output format if `output` does not end in `.dsm` or `.json`. |
| `--check` | Validate `input` and print the `ValidationReport` without writing any file. Exits `0` if valid, `1` if errors remain. |
| `--no-fix` | Disable auto-fixing: any issue that would normally be auto-repaired (`[FIXED]`) is instead reported as a hard `[ERROR]`. |
| `--strict` | Promote dangling plate-member reference warnings (`DANGLING_MEMBER_REF`, such as referencing a deleted control) to hard `[ERROR]`s. |
| `--no-validate` | Bypass validation and strict round-trip checking (escape hatch for raw debugging). |
| `--in-place` | Allow overwriting `input` directly (useful for repairing or trimming a file in place). |
| `--trim` | Run the heuristic project trimmer (`dsm_tools/trimmer.py`): removes empty button `MouseDown`/`MouseUp` stubs, unreachable user procedures/functions (reachability BFS rooted at events, lifecycle hooks & graphical blocks), unreferenced user variables, factors repeated reader/advance call pairs into compact helpers, and simplifies `Delay(round(N))` → `Delay(N)`. |
| `--aggressive` | With `--trim`: also removes unused `TUserConstant`s, strips non-directive comments & blank lines (preserving `{$...}` directives), lowers call-pair threshold to 4, and removes unreferenced empty `Click`/`EnterKeyPressed`/`DoubleClick` stubs. |
| `--strip-comments` | With `--trim`: strip non-directive Pascal comments and blank lines while preserving `{$...}` directives. |
| `--keep <name>` | With `--trim`: symbol name (or qualified `Main.Plate.Proc`) to always preserve (repeatable). |
| `--target <profile>` / `--flash` | With `--trim`: compile before & after in memory to report exact Data RAM / SRAM Code / Flash Code bytes saved. |
| `--dry-run` / `--verbose` | With `--trim`: preview savings without writing (`--dry-run`) or list every removed symbol and factored helper (`--verbose`). |

### Split / Merge Workspace Format (`--split` / `--merge`)

When you run `python s2m.py split project.dsm project_ws`:

- `project_ws/project.json` stores all non-code project metadata (axes, named I/O, UI geometry/colors/fonts, variables, constants, graphical blocks, footer) and replaces each `UserCodeBlock.source_code` with a compact `source_ref: {"file": "code/Main.MotorPanel.pas", "id": "..."}` pointer.
- `project_ws/code/<PlatePath>.pas` contains every `TUserProcedure`, `TUserFunction`, and `TUserType` belonging to that plate and its non-plate child controls, delimited by:
  ```pascal
  { === @DSM_BLOCK id=Main.MotorPanel::defined::0::StepOnce kind=TUserProcedure === }
  procedure StepOnce;
    ...
  end;
  { === @DSM_END === }
  ```
- Merging an unmodified workspace back with `--merge` is **byte-for-byte identical** to the original `.DSM`. If you rename a procedure inside a `.pas` file, `--merge` automatically synchronizes `defined_name` and `type_code_block` before validating and running the strict round-trip check.

### Pre-Flight Verifier (`snap2motion/verifier.py`, `verify_project.py`)

`snap2motion/verifier.py` (Layer 2; wrapped by the Layer-4 CLI `verify_project.py` and `s2m verify`) chains up to four verification layers into a single command (accepting `.py` / `module:factory`, `.dsm`, `.json`, or a `--split` workspace directory):

0. **Stage 0 (`snap2motion.Project.validate()`, `.py` inputs only)**: Validates Python SDK declarations, identifiers, and Python-to-Douloi-Pascal transpilation before converting to `DouloiProject`.
1. **Stage 1 (`dsm_decompiler.py`)**: Structural validation, Pascal syntax/forward checks, and strict round-trip parse.
2. **Stage 2 (`dsm_compiler.py`)**: Full Python Douloi Pascal compilation + `[Snap2Motion quirk]` analysis (fails by default on any quirk warning; pass `--allow-quirks` to override). On Linux/macOS without vendor `standard.inc`, automatically compiles against `douloi_compiler`'s standalone built-in definitions.
3. **Stage 3 (`MotionLib32.dll` via `MotionBridge32.exe`)**: Real vendor 32-bit DLL compilation in simulation mode, plus optional `--save-cache` to write `<project>.<target>.symcache.json` for Fast-Attach UI startup (pass `--skip-dll` to skip Stage 3).

---

## 3. Python API Usage

```python
from pathlib import Path
import dsm_decompiler as dd

# 1. Load from .DSM or JSON
project = dd.DouloiProject.load("project.dsm")          # lenient parse
project_strict = dd.DouloiProject.load("project.dsm", strict=True)  # fails on count mismatch
project_from_json = dd.DouloiProject.load_json("project.json")

# 2. Inspect or modify the project tree
main_plate = project.controls[0]
print(main_plate.name, len(main_plate.children), len(main_plate.defined_data))

# Remove an unused control safely
main_plate.children = [c for c in main_plate.children if c.name != "UnusedEditor"]

# 3. Validate explicitly (auto_fix=True repairs counts/markers and logs [FIXED])
report = project.validate(auto_fix=True, strict_refs=False)
print(report.format())
if not report.ok:
    raise dd.DSMValidationError(report)

# 4. Save back to .DSM (validates, auto-fixes, and verifies strict round-trip parse)
project.dump("project_updated.dsm")

# Or save to JSON
project.dump_json("project_updated.json")

# 5. Trim unused stubs, dead procedures/variables & repeated call pairs
trim_report = project.trim(measure_target="oem-2t-512", compile_to_flash=True)
print(trim_report.format(verbose=True))

# 6. Convert bidirectionally with the pure-Python `snap2motion.Project` SDK
import snap2motion as s2m
sdk_proj = s2m.Project.from_douloi_project(project, target="oem-2t")
douloi_proj = sdk_proj.to_douloi_project()
```

### Key `DouloiProject` Methods

| Method | Description |
| :--- | :--- |
| `DouloiProject.load(path, strict=False)` / `loads(text, strict=False)` | Parse a native `.DSM` file/string (`latin-1`). With `strict=True`, refuses child-count discrepancies instead of breaking early. |
| `DouloiProject.load_json(path)` / `from_json(text)` / `from_dict(data)` | Reconstruct a `DouloiProject` from JSON with strict schema validation (`_restore`). |
| `DouloiProject.load_workspace(dir)` / `project.dump_workspace(dir, ...)` | Export to / import from a Git-friendly split workspace (`project.json` + `code/*.pas`). |
| `project.validate(auto_fix=True, strict_refs=False)` | Run all format, count, block-stream, forward-declaration, Pascal syntax, quirk, and reference checks; returns a `ValidationReport`. |
| `project.dumps(line_ending="\r\n", validate=True, auto_fix=True, strict_refs=False, verify_roundtrip=False)` | Serialize to native `.DSM` text. Raises `DSMValidationError` if validation fails. |
| `project.dump(path, ..., verify_roundtrip=True)` | Validate, serialize, strict-roundtrip-verify, and write raw `latin-1` bytes (preserving exact `\r\n` without Windows newline doubling). |
| `project.to_json(indent=2, validate=False, ...)` / `dump_json(path, validate=True, ...)` | Serialize to UTF-8 JSON. |
| `project.iter_graphical_blocks()` | Recursively yield every `BlockNode` (including nested `TNumericExpression` / `TBooleanExpression` trees) across all plates and controls. |

---

## 4. How the `.DSM` Format & Parser Work

### Native `.DSM` Wire Structure

*(For the exhaustive, line-by-line field specification of every `.DSM` element and how each field affects rendering, codegen, and controller runtime, see [08 — `.DSM` Project File Format Specification](08_dsm_file_format.md).)*

A `.DSM` file is a sequential stream of lines encoded in `latin-1` with `\r\n` line endings:

```text
Douloi Block Program              # Fixed header
Version 1.41                      # Snap2Motion version string
<axis_count>                      # Number of TAxisGroup records
  TAxisGroup ...                  # (repeated axis_count times)
<io_count>                        # Number of TNamedIO records
  TNamedIO ...                    # (repeated io_count times)
<control_count>                   # Number of root controls (typically 1: Main TControlPlate)
  TControlPlate                   # Recursive control tree:
    <ref> {reference}
    <name>, <top_left>, <bottom_right>, <bg_color>, <font...>, <extra_int>
    <proc_count>                  # Attached control event procedures (MouseDown, Click, Setup, ...)
      TUserProcedure ...
    <block_stream>                # 0+ BlockNode records interleaved with BlockGap ('nil', flags)
    <x> <y>  diagnostic marker    # Required two-space sentinel ending block_stream
    <title>                       # (TControlPlate-specific fields)
    <child_count>                 # Exact number of child TControl* records
      TControl* ...               # Recursive children
    <data_count>                  # Number of DefinedDataItem records
      TUserVariable / TUserConstant / TUserProcedure / TUserFunction / TUserType / TUserIncludeFile
    <window_style>, <flag_1>, <flag_2>, <tail_int>
<ProjectFooter>                   # startup_screen, sample_rate, flag_1, num_defines,
                                  # define_constants, param_4, extra_text, custom_colors, trailing_lines
```

### How Parsing Works Internally

1. **Stream Cursor (`LineReader`)**:
   - Splits input via `text.splitlines()` and exposes `next()`, `peek()`, `eof()`, `remaining()`, and `unknown_element_error(kind, registry_name)`.
   - When an unknown class name is encountered, `unknown_element_error` prints the exact 1-based line number, surrounding raw context lines, and which registry dict needs a parser entry.
2. **Length-Delimited Parsing & Registries**:
   - Controls dispatch through `CONTROL_REGISTRY` (`TControlPlate`, `TControlButton`, `TControlStatic`, `TControlEditor`, `TControlListBox`, `TBitmapPart`).
   - Plate declarations dispatch through `DEFINED_DATA_REGISTRY` (`TUserVariable`, `TUserConstant`, `TUserType`, `TUserProcedure`, `TUserFunction`, `TUserIncludeFile`).
   - Graphical blocks dispatch through `BLOCK_CLASSES` (including `TBlock_OnEvent`) and `FIELD_CLASSES`, delimited strictly by declared field counts rather than looking ahead for `T`-prefixed tokens (so user text starting with `T` is never misread as a class name).
3. **Graphical `block_stream` & `BlockGap`**:
   - Between the control's `procedures` and its `'  diagnostic marker'` line, `Snap2Motion.exe` stores graphical blocks (`BlockNode`) interleaved with subgraph/link delimiters (`nil`, `TRUE`, `FALSE`, etc.).
   - `BaseControl._parse_base_fields` preserves non-block delimiter runs as `BlockGap(values=[...])` while refusing to silently flatten unrecognized `T*` records followed by `{reference}` headers.
   - For text-only controls (no graphical blocks), `Snap2Motion.exe` requires `BlockGap(values=["nil"])`.
4. **Lenient vs. Strict `ControlPlate` Parsing**:
   - In lenient mode (`strict=False`, default for `load()`), `ControlPlate.parse` checks whether the next two lines look like `<data_count>` + a `DEFINED_DATA_REGISTRY` class name so it can still load a damaged `.DSM` file whose `declared_child_count` is too high (enabling `--in-place` repair!).
   - In strict mode (`strict=True`, used by `dump()`'s round-trip self-check), that early-break workaround is disabled so any off-by-one child count fails immediately — matching `Snap2Motion.exe`'s exact `NextStorableInFile` behavior.

---

## 5. Code Structure of `dsm_tools/` & `dsm_decompiler.py`

```mermaid
flowchart LR
    subgraph L0["Layer 0: dsm_tools/ast.py (stdlib only)"]
        LR["LineReader<br/>parse_bool / format_pascal_float / parse_ref_line"]
        HW["AxisGroup & NamedIO"]
        DD["DefinedDataItem<br/>UserVariable / UserConstant /<br/>UserCodeBlock / UserIncludeFile"]
        BLK["BlockNode / BlockField / BlockGap"]
        CTL["BaseControl<br/>ControlPlate / Button / Static /<br/>Editor / ListBox / BitmapPart"]
        ROOT["DouloiProject & ProjectFooter"]
        JSON["_restore / _restore_control /<br/>_restore_defined / _restore_block"]
        LR --> HW & DD & BLK & CTL --> ROOT
        JSON --> ROOT
    end
    subgraph L1["Layer 1: dsm_tools/{validator,workspace,trimmer}.py"]
        TOK["_tokenize_pascal<br/>_parse_code_block_signature<br/>_check_pascal_syntax"]
        VAL["validate_project<br/>ValidationReport / DSMValidationError"]
        WS["export_workspace / import_workspace"]
        TRM["trim_project / TrimReport"]
        TOK --> VAL
    end
    subgraph L4["Layer 4: dsm_decompiler.py"]
        CLI["main() CLI + re-exports<br/>--check / --no-fix / --strict / --in-place"]
    end

    L1 --> L0
    L4 --> L1
    L4 --> L0
```

### Section-by-Section Code Map

| Section | Key Symbols | Responsibility |
| :--- | :--- | :--- |
| **Formatting Helpers** | `parse_bool`, `format_bool`, `format_pascal_float`, `parse_int_pair`, `parse_ref_line` | Exact Object Pascal `TRUE`/`FALSE`, scientific float (` 1.00000000000000E+0000`), coordinate pair, and `{reference}` suffix formatting. |
| **Stream Cursor** | `LineReader` | Line-indexed reader with contextual error diagnostics (`unknown_element_error`). |
| **Hardware Records** | `AxisGroup`, `NamedIO` | `TAxisGroup` (8 `int_params`, speed/accel/decel, `counts_per_unit`, `micro_steps_per_step`) and `TNamedIO` (`io_type` 1–9, `channel`, `inverted`, `persistent_index`). |
| **User Data & Code** | `strip_syntax_sugar`, `_extract_code_header`, `DefinedDataItem`, `UserCodeBlock`, `UserVariable`, `UserConstant`, `UserIncludeFile`, `DEFINED_DATA_REGISTRY` | Parses/serializes plate variables, constants, include files, and Douloi Pascal procedures/functions/types (preserving underscores in `defined_name`). |
| **Graphical Blocks** | `BLOCK_CLASSES`, `FIELD_CLASSES`, `SIMPLE_LIST_FIELDS`, `BlockGap`, `BlockField`, `BlockNode` | Length-delimited graphical block AST and expression trees. |
| **UI Controls** | `BaseControl`, `ControlPlate`, `ControlStatic`, `ControlEditor`, `ControlListBox`, `ControlButton`, `ControlBitmapPart`, `CONTROL_REGISTRY`, `parse_control` | Recursive UI control hierarchy with bounds, Delphi `TColor`, fonts, event `procedures`, `block_stream`, `diagnostic_marker`, and standalone `TBitmapPart` pixel grids. |
| **Split / Merge Workspace (`dsm_tools/workspace.py`)** | `export_workspace`, `import_workspace`, `_parse_workspace_pas_file` | Exports/imports `project.json` + per-plate `code/*.pas` files with `@DSM_BLOCK` / `@DSM_END` markers (re-exported by `dsm_decompiler.py`). |
| **Project Root & Footer** | `ProjectFooter`, `DouloiProject` | Top-level `.DSM` / JSON container, serialization (`dumps`/`dump`/`to_json`/`dump_json`), and validation entry point (`validate`). |
| **Validation & Auto-Fix (`dsm_tools/validator.py`)** | `ValidationIssue`, `ValidationReport`, `DSMValidationError`, `_tokenize_pascal`, `_count_header_params`, `_parse_code_block_signature`, `_check_pascal_syntax`, `validate_project` | Structural, count, sentinel, Douloi Pascal block/forward/syntax, quirk, and dangling-reference verification + safe auto-repair (re-exported by `dsm_decompiler.py`). |
| **Heuristic Trimmer (`dsm_tools/trimmer.py`)** | `TrimOptions`, `TrimReport`, `trim_project` | Empty stub removal, BFS dead-code/variable/constant elimination, repeated call-pair helper factoring, `Delay(round(N))` simplification, and optional compiled RAM/Flash byte diff (re-exported by `dsm_decompiler.py`). |
| **JSON Reconstruction** | `_restore`, `_restore_control`, `_restore_defined`, `_restore_block`, `_restore_field` | Schema-checked dataclass reconstruction from `json.loads()` dicts (rejects missing required fields or unknown extra keys). |
| **CLI Frontend** | `main()` | Command-line interface supporting `.dsm ↔ .json`, `--check`, `--no-fix`, `--strict`, `--no-validate`, and `--in-place`. |

---

## 6. Validation & Auto-Fix Rules Reference

### Auto-Fixable Rules (`[FIXED]` when `auto_fix=True`, `[ERROR]` when `--no-fix`)

| Code | What Is Checked | Auto-Fix Applied |
| :--- | :--- | :--- |
| `CHILD_COUNT_MISMATCH` | `ControlPlate.declared_child_count != len(children)` | Sets `declared_child_count = len(children)` (prevents `NextStorableInFile` crashes). |
| `EMPTY_BLOCK_STREAM` | Control has `block_stream == []` | Sets `block_stream = [BlockGap(["nil"])]`. |
| `INVALID_BLOCK_GAP` | Text-only control has non-`["nil"]` `BlockGap` (e.g., `["0"]`) | Sets `BlockGap.values = ["nil"]`. |
| `INVALID_DIAGNOSTIC_MARKER` | Missing two-space `'  diagnostic marker'` sentinel | Sets `'0 0  diagnostic marker'`. |
| `BAD_REFERENCE_SUFFIX` | Missing `'{reference}'` on an axis, IO, control, block, var, or code block | Sets `' {reference}'`. |
| `BAD_PERSISTENT_SUFFIX` | Missing `'{persistent index}'` on a `NamedIO` | Sets `'   {persistent index}'`. |
| `FOOTER_DEFINE_COUNT_MISMATCH` | `footer.num_defines != len(footer.define_constants)` | Sets `footer.num_defines = len(footer.define_constants)`. |
| `CR_IN_SOURCE_CODE` | Embedded `\r` inside `UserCodeBlock.source_code` | Normalizes line endings inside `source_code` to `\n`. |
| `CODE_CLASS_MISMATCH` | `UserCodeBlock.class_name` conflicts with Pascal header (e.g., `TUserType` containing `procedure`, or `TUserFunction` containing `procedure`; note `TUserProcedure` is allowed for both `procedure` and `function` as in `Snap2Motion.exe`) | Updates `class_name` to match header. |
| `DEFINED_NAME_MISMATCH` | `UserCodeBlock.defined_name` does not match header identifier | Syncs `defined_name` from `source_code`. |
| `TYPE_CODE_BLOCK_MISMATCH` | `UserCodeBlock.type_code_block` does not match header keyword | Syncs `type_code_block` from `source_code`. |

### Hard Validation Errors (`[ERROR]` — Always Includes a `How to fix:` Hint)

| Category | Codes |
| :--- | :--- |
| **Project Root & Footer** | `INVALID_HEADER`, `INVALID_VERSION`, `MISSING_ROOT_PLATE`, `INVALID_ROOT_CONTROL`, `INVALID_SAMPLE_RATE` |
| **Axes & Named I/O** | `INVALID_AXIS_NAME`, `DUPLICATE_AXIS_NAME`, `INVALID_AXIS_PARAMS` (`len(int_params) != 8`), `INVALID_IO_NAME`, `DUPLICATE_IO_NAME`, `INVALID_IO_TYPE` (not `1..9`) |
| **Controls & Blocks** | `INVALID_CONTROL_NAME`, `DUPLICATE_CHILD_CONTROL`, `INVALID_GEOMETRY`, `INVALID_BITMAP_SIZE`, `BITMAP_PIXEL_COUNT_MISMATCH`, `INVALID_TEXT_ALIGNMENT` (not `0..2`), `INVALID_LIST_STYLE` (not `0..2`), `DUPLICATE_EVENT_PROC`, `UNKNOWN_BLOCK_CLASS`, `UNKNOWN_FIELD_CLASS`, `CORRUPT_BLOCK_GAP` |
| **Defined Data** | `INVALID_VAR_NAME`, `DUPLICATE_VARIABLE`, `EMPTY_VAR_TYPE`, `INVALID_ARRAY_BOUNDS`, `INVALID_CONST_NAME`, `DUPLICATE_CONSTANT`, `EMPTY_CONST_VALUE`, `EMPTY_INCLUDE_PATH` |
| **Procedures, Functions & Forwards** | `EMPTY_CODE_BLOCK`, `INVALID_CODE_HEADER`, `FORWARD_IN_CONTROL_EVENT`, `DUPLICATE_PROCEDURE`, `ORPHAN_FORWARD_DECL` (a `forward;` with no matching body — including `object` methods inside `TUserType`), `FORWARD_KIND_MISMATCH` (`procedure` vs `function`), `FORWARD_PARAM_MISMATCH` (parameter count differs) |
| **Douloi Pascal Syntax** | `UNCLOSED_COMMENT`, `UNCLOSED_STRING`, `UNCLOSED_BLOCK` (`begin`/`case`/`record`/`object`/`repeat`/`try`), `EXTRA_END`, `UNMATCHED_RECOVER`, `UNMATCHED_UNTIL` |
| **Serialization Integrity** | `ROUNDTRIP_PARSE_FAILED` (emitted `.DSM` failed strict re-parse) |

### Proactive Warnings (`[WARNING]`)

| Code | Meaning |
| :--- | :--- |
| `DANGLING_MEMBER_REF` | Code references `Main.<Plate>.<Member>` (or `Main.<Member>`) that does not exist on that plate (for example, after deleting a control in JSON). Promoted to `[ERROR]` with `--strict` / `strict_refs=True`. |
| `SNAP_STRING_PARAM_QUIRK` | A procedure/function uses an inline `string[N]` or by-value `string` parameter, which `MotionLib32.dll` rejects (hint: use `var param: string`). |
| `SNAP_STRING_RETURN_QUIRK` | A function returns a `string` type (hint: return via a `var` parameter). |
| `INVERTED_GEOMETRY` | Control bounding box has `x2 < x1` or `y2 < y1`. |
| `AXIS_GROUP_COLLISION` | Two single-axis `TAxisGroup`s map to the same `(node, axis_index)` hardware slot (`int_params[1], int_params[2]`), causing the later axis in `AutostartAll` to overwrite `CountsPerUserUnit`/speed/accel and potentially trigger hardware Escape Code `31`. |
| `UNMAPPED_NAMED_IO` | A physical digital/analog `TNamedIO` (`io_type` `1..4`) has `channel == 0` (virtual/unmapped — will not read hardware sensors or drive physical outputs). |

---

## 7. Extending `dsm_decompiler.py`

If you open an uncommon `.DSM` file and `LineReader.unknown_element_error` raises `NotImplementedError`:

1. **New UI control class** (e.g., `TBitmapPart`):
   - Inspect the raw context lines printed in the exception.
   - Subclass `BaseControl`, implement `parse()` and `to_lines()`, register it in `CONTROL_REGISTRY`, and add its class name to `_restore_control()`.
2. **New graphical block class** (e.g., `TBlock_OnEvent`):
   - Add the class name to `BLOCK_CLASSES` (if it follows the standard `reference` / `reference_link` / `layout` / `field_count` / `fields` layout handled by `BlockNode.parse`).
3. **New graphical field class**:
   - Add the class name to `FIELD_CLASSES` (and `SIMPLE_LIST_FIELDS` if it follows the 3-line `(display_text, identifier, index)` layout, or add a branch in `BlockField.parse` / `BlockField.to_lines`).
