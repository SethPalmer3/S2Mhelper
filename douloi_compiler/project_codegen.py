"""Snap2Motion .DSM Project -> Douloi Pascal Source Generator (standard.aut & source.aut).

Faithfully reproduces Snap2Motion.exe's project compilation pipeline:
  - CompileStandard @ 0x0079a990 (standard.aut)
  - TControlPlate.GenerateObjectPascalFile @ 0x0074b9b4 (source.aut)
  - TAxisGroup, TNamedIO, TControl*, TUser*, and TBlock* code generators.

Consumes `DouloiProject` objects produced by `dsm_tools.ast` (also re-exported by `dsm_decompiler.py`).
"""
from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
import re
from typing import Any

from .symbols import TARGET_PROFILES, TargetProfile


# Axis index -> hardware axis constant name (from UAxisGroups @ 0x0065458c)
HW_AXIS_NAMES = (
    "XAxis", "YAxis", "ZAxis", "UAxis", "VAxis", "WAxis",
    "RAxis", "SAxis", "TAxis", "OAxis", "PAxis", "QAxis",
    "LAxis", "MAxis", "NAxis", "IAxis",
)

# TNamedIO.io_type -> Douloi Pascal type name (from UNamedIO @ 0x0065d390)
NAMED_IO_TYPES = {
    1: "TDigitalInput",
    2: "TDigitalOutput",
    3: "TAnalogInput",
    4: "TAnalogOutput",
    5: "TPersistentBoolean",
    6: "TPersistentInteger",
    7: "TPersistentLongint",
    8: "TPersistentSingle",
    9: "TPersistentDouble",
}

DISTRIBUTED_IO_TYPES = {
    1: "TDistributedDigitalInput",
    2: "TDistributedDigitalOutput",
    3: "TDistributedAnalogInput",
    4: "TDistributedAnalogOutput",
}


@dataclass
class GeneratedProjectSource:
    standard_aut: str
    source_aut: str


def resolve_extra_include_path(
    extra_text: str | None,
    search_dirs: list[Path] | tuple[Path, ...] = (),
    std_dir: Path | None = None,
) -> Path | None:
    """Resolve a project's `footer.extra_text` include path across relocated/POSIX installs."""
    raw = (extra_text or "").strip()
    if not raw or not raw.lower().endswith((".enc", ".inc", ".pas", ".aut")):
        return None

    candidates: list[Path] = [Path(raw)]
    for d in search_dirs:
        candidates.append(d / raw)

    norm = raw.replace("\\", "/")
    if norm != raw:
        candidates.append(Path(norm))
        for d in search_dirs:
            candidates.append(d / norm)

    match = re.search(r"(?:^|/)For_[^/]+/(.+)$", norm, re.IGNORECASE)
    if match:
        rel_sub = match.group(1)
        if std_dir is not None:
            candidates.append(std_dir / rel_sub)
        for d in search_dirs:
            candidates.append(d / rel_sub)

    basename = norm.rsplit("/", 1)[-1]
    if std_dir is not None:
        candidates.append(std_dir / basename)
        candidates.append(std_dir / "Resources" / "Remote Networks" / basename)
        candidates.append(std_dir / "Resources" / "Utility Programs" / basename)
    for d in search_dirs:
        candidates.append(d / basename)

    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    return None


def generate_standard_aut(
    project: Any,
    profile: TargetProfile,
    compile_to_flash: bool = False,
    standard_inc_name: str = "standard.inc",
    include_extra_inc: bool = True,
    override_network_inc: str | None = None,
) -> str:
    """Generate standard.aut matching Snap2Motion.exe CompileStandard @ 0x0079a990."""
    lines: list[str] = ["{Generated standard.aut from Snap2Motion project}"]
    if compile_to_flash:
        lines.append("var CompileToFlash:boolean;")
    # Project footer conditional defines (only enabled entries)
    for desc, definition, enabled in getattr(project.footer, "define_constants", ()):
        if enabled and definition.strip():
            lines.append(f"{{ {desc} }}" if desc else "")
            lines.append(definition.strip())
    # Controller type constant
    lines.append(f"const {profile.controller_const}={profile.controller_const_val};")
    if standard_inc_name.strip():
        lines.append(f"{{$I {standard_inc_name.strip()}}}")
    if include_extra_inc:
        raw_extra = override_network_inc if override_network_inc is not None else getattr(project.footer, "extra_text", "")
        extra_inc = (raw_extra or "").strip()
        if extra_inc and extra_inc.lower().endswith((".enc", ".inc", ".pas", ".aut")):
            lines.append(f"{{$I {extra_inc}}}")
    return "\n".join(l for l in lines if l is not None) + "\n"


def _format_pascal_number(raw: str) -> str:
    """Convert Delphi scientific string like ' 5.00000000000000E+0001' to clean Pascal literal."""
    s = raw.strip()
    try:
        v = float(s)
        if v.is_integer() and abs(v) < 1e12:
            return str(int(v))
        return repr(v)
    except ValueError:
        return s


def _field_to_pascal(fld: Any) -> str:
    """Convert a single graphical BlockField to its Douloi Pascal code fragment."""
    if fld.expression is not None:
        return _expression_block_to_pascal(fld.expression)

    k = fld.class_name
    p = fld.properties
    if k == "TStaticField":
        return p.get("pascal_code", "")
    if k == "TConditionallyPresentAccessorField":
        if p.get("visible", "TRUE").upper() == "TRUE":
            return p.get("pascal_code", "")
        return ""
    if k == "TConditionallyPresentIndexField":
        if p.get("value_flag", "FALSE").upper() == "TRUE":
            return f"[{_format_pascal_number(p.get('value', '1'))}]"
        return ""
    if k == "TNumericField":
        return _format_pascal_number(p.get("value", "0"))
    if k == "TBooleanField":
        return p.get("value", "FALSE").lower()
    if k == "TStringField":
        val = p.get("value", "")
        return f'"{val}"'
    if k == "TPathNameField":
        return p.get("qualified_name") or p.get("member_name") or ""
    if k == "TParameterNameField":
        return p.get("code_name") or _format_pascal_number(p.get("default_value", "0"))
    if k in (
        "TLocalListField", "TNumberVariableListField", "TBooleanVariableListField",
        "TDigitalInputListField", "TDigitalOutputListField", "TAnalogInputListField",
        "TNAxisListField", "T1AxisListField", "TPlateListField",
    ):
        return p.get("code_name", "")
    return ""


def _expression_block_to_pascal(node: Any) -> str:
    """Convert TNumericExpression / TBooleanExpression to parenthesized Pascal expression."""
    parts = [_field_to_pascal(f) for f in node.fields]
    code = "".join(parts).strip()
    return f"({code})" if code else "0"


def _block_header_code(node: Any) -> str:
    return "".join(_field_to_pascal(f) for f in node.fields).strip()


def _reconstruct_block_stream_pascal(
    block_stream: list[Any], plate_name: str
) -> tuple[list[str], list[str], list[str], list[tuple[str, str]]]:
    """Reconstruct Douloi Pascal procedures from a control's pre-order graphical `block_stream`.

    Returns `(forward_decls, proc_bodies, setup_or_autostart_names, on_event_triggers)`.
    """
    if not block_stream:
        return [], [], [], []

    forwards: list[str] = []
    bodies: list[str] = []
    special_procs: list[str] = []
    on_event_triggers: list[tuple[str, str]] = []

    i = 0
    n = len(block_stream)

    def emit_statement_block(idx: int, indent: str) -> tuple[list[str], int]:
        """Emit one block (and its inner children if container) starting at idx."""
        item = block_stream[idx]
        if item.class_name == "BlockGap":
            return [], idx + 1
        if item.class_name == "TComment":
            cmts = [f"{indent}{{ {ln} }}" for ln in item.properties.get("caption_lines", []) if ln.strip()]
            return cmts, idx + 1

        kind = item.class_name
        hdr = _block_header_code(item)

        if kind == "TBlock_Tasks":
            # Task block wraps inner call: e.g. BeginTask(TaskAddr(Main.Blink));
            task_op = hdr or "BeginTask"
            idx += 1
            if idx < n and block_stream[idx].class_name == "BlockGap":
                idx += 1
            inner_name = ""
            if idx < n and block_stream[idx].class_name == "TBlock":
                inner_code = _block_header_code(block_stream[idx]).rstrip(";").strip()
                inner_name = inner_code
                idx += 1
            # Consume closing gap
            if idx < n and block_stream[idx].class_name == "BlockGap":
                idx += 1
            if inner_name:
                return [f"{indent}{task_op}(TaskAddr({inner_name}));"], idx
            return [f"{indent}{{ empty {task_op} block }}"], idx

        if kind == "TBlock_C":
            # Container block (e.g. `while true do`, `if ... then`, `for ... do`)
            lines = [f"{indent}{hdr}", f"{indent}  begin"]
            idx += 1
            if idx < n and block_stream[idx].class_name == "BlockGap":
                idx += 1
            while idx < n:
                cur = block_stream[idx]
                if cur.class_name == "BlockGap":
                    idx += 1
                    break
                if cur.class_name in ("TBlock_H", "TBlock_Procedure", "TBlock_OnEvent"):
                    break
                sub, idx = emit_statement_block(idx, indent + "  ")
                lines.extend(sub)
            lines.append(f"{indent}  end;")
            return lines, idx

        if kind == "TBlock_E":
            # If / Else container block
            lines = [f"{indent}{hdr}", f"{indent}  begin"]
            idx += 1
            if idx < n and block_stream[idx].class_name == "BlockGap":
                idx += 1
            while idx < n:
                cur = block_stream[idx]
                if cur.class_name == "BlockGap":
                    idx += 1
                    break
                if cur.class_name in ("TBlock_H", "TBlock_Procedure", "TBlock_OnEvent"):
                    break
                sub, idx = emit_statement_block(idx, indent + "  ")
                lines.extend(sub)
            lines.append(f"{indent}  end;")
            return lines, idx

        if kind == "TBlock_R":
            # Repeat / Until container block
            lines = [f"{indent}repeat"]
            idx += 1
            if idx < n and block_stream[idx].class_name == "BlockGap":
                idx += 1
            while idx < n:
                cur = block_stream[idx]
                if cur.class_name == "BlockGap":
                    idx += 1
                    break
                if cur.class_name in ("TBlock_H", "TBlock_Procedure", "TBlock_OnEvent"):
                    break
                sub, idx = emit_statement_block(idx, indent + "  ")
                lines.extend(sub)
            lines.append(f"{indent}{hdr or 'until true;'}")
            return lines, idx

        # Regular statement block (TBlock / TBlock_Show)
        stmt = hdr.strip()
        if stmt and not stmt.endswith(";"):
            stmt += ";"
        return ([f"{indent}{stmt}"] if stmt else []), idx + 1

    on_event_idx = 0
    while i < n:
        item = block_stream[i]
        if item.class_name == "BlockGap":
            i += 1
            continue
        if item.class_name == "TComment":
            i += 1
            continue

        if item.class_name in ("TBlock_H", "TBlock_Procedure", "TBlock_OnEvent"):
            if item.class_name == "TBlock_OnEvent":
                on_event_idx += 1
                proc_name = f"OnEventActions_{on_event_idx}"
                condition_expr = _block_header_code(item) or "false"
                on_event_triggers.append((condition_expr, f"{plate_name}.{proc_name}"))
            else:
                proc_name = _block_header_code(item) or f"BlockProc_{i}"
                # Sanitize to valid identifier
                proc_name = proc_name.split()[0].rstrip(";")
            forwards.append(f"  procedure {proc_name}; forward;")
            if proc_name.upper() in ("SETUP", "AUTOSTART", "AUTOSTARTLAST", "AUTOINITIALIZE"):
                special_procs.append(proc_name)
            proc_lines = [f"procedure {plate_name}.{proc_name};", "  begin"]
            i += 1
            while i < n:
                cur = block_stream[i]
                if cur.class_name in ("TBlock_H", "TBlock_Procedure", "TBlock_OnEvent"):
                    break
                if cur.class_name == "BlockGap":
                    i += 1
                    continue
                sub, i = emit_statement_block(i, "  ")
                proc_lines.extend(sub)
            proc_lines.append("  end;")
            bodies.extend(proc_lines)
            bodies.append("")
        else:
            i += 1

    return forwards, bodies, special_procs, on_event_triggers


reconstruct_block_stream_pascal = _reconstruct_block_stream_pascal


def generate_source_aut(
    project: Any,
    include_standard_stubs: bool = False,
    *,
    extra_init_statements: list[str] | None = None,
    extra_event_triggers: list[tuple[str, str]] | None = None,
    include_event_dispatcher: bool = True,
    include_idle_event_dispatcher: bool = True,
    use_builtin_event_recover: bool = False,
) -> str:
    """Generate source.aut from a `dsm_tools.DouloiProject` matching Snap2Motion.exe."""
    del include_standard_stubs  # retained for backwards-compatible signature
    lines: list[str] = [
        "{Source from Snap2Motion}",
        "",
    ]

    # Detect distributed OEM-2T network (footer.extra_text includes Network .enc or responders present)
    extra_inc = (getattr(getattr(project, "footer", None), "extra_text", "") or "").strip()
    responder_nodes = sorted(
        {
            ag.int_params[1] for ag in project.axis_groups
            if len(getattr(ag, "int_params", ())) > 1 and 1 <= ag.int_params[1] <= 15
        }
        | {
            io.param_1 for io in project.named_ios
            if 1 <= getattr(io, "param_1", 0) <= 15
        }
    )
    has_distributed = bool(responder_nodes) or ("network" in extra_inc.lower())

    if has_distributed:
        lines.append("var Master:TDistributedController;")

    # 1. Axis groups (from UAxisGroups @ 0x00654f00)
    emitted_responders: set[int] = set()
    for ag in project.axis_groups:
        n_axes = ag.int_params[0] if ag.int_params else 1
        node = ag.int_params[1] if len(ag.int_params) > 1 else 0
        if 1 <= node <= 15:
            if node not in emitted_responders:
                lines.append(f"var Responder{node}:TDistributedController;")
                emitted_responders.add(node)
            axis_type = f"TDistributedT{max(1, n_axes)}Axis"
        else:
            axis_type = f"T{max(1, n_axes)}Axis"
        lines.append(f"var {ag.name}:{axis_type};")

    # 2. Named IOs (from UNamedIO @ 0x0065cddc) + Responder controllers
    for io in project.named_ios:
        p1 = getattr(io, "param_1", 0)
        if 1 <= p1 <= 15 and p1 not in emitted_responders:
            lines.append(f"var Responder{p1}:TDistributedController;")
            emitted_responders.add(p1)
        if 1 <= p1 <= 15 and io.io_type in DISTRIBUTED_IO_TYPES:
            io_t = DISTRIBUTED_IO_TYPES[io.io_type]
        else:
            io_t = NAMED_IO_TYPES.get(io.io_type, "TDigitalInput")
        lines.append(f"var {io.name}:{io_t};")

    lines.extend([
        "",
        "procedure AutostartAll; forward;",
        "procedure WaitForOtherAutostartsToFinish; forward;",
        "",
    ])

    # 3. Control plates & nested controls (from TControlPlate @ 0x0074a278..0x0074bb58)
    all_method_bodies: list[str] = []
    setup_calls: list[str] = []
    autostart_calls: list[str] = []
    autostart_last_calls: list[str] = []
    autoinit_calls: list[str] = []
    plate_init_assigns: list[str] = []
    on_event_entries: list[tuple[str, str]] = []

    def emit_control_member(ctrl: Any, parent_path: str, indent: str) -> list[str]:
        clines: list[str] = []
        full_path = f"{parent_path}.{ctrl.name}" if parent_path else ctrl.name
        cname = ctrl.class_name

        if cname == "TControlPlate":
            clines.append(f"{indent}var {ctrl.name}:Object(TPlate)")
            # User defined data first (constants, types, variables, includes, forwards)
            # so child plates can reference parent constants/types (matches Snap2Motion.exe)
            for item in ctrl.defined_data:
                if item.class_name == "TUserConstant":
                    clines.append(f"{indent}  const {item.name}={item.value};")
                elif item.class_name == "TUserVariable":
                    # In Snap2Motion.exe TUserVariable.Load @ 0x00731ad0:
                    #   flag_2        = IsArray
                    #   initial_value = UpperBound (string, default '10' even when non-array)
                    #   param_1       = LowerBound (int/str, default 1)
                    #   param_2       = PersistentIndex (int, 0 if non-persistent)
                    vt = item.var_type.strip()
                    vtu = vt.upper()
                    persist_idx = getattr(item, "param_2", 0) or 0
                    if persist_idx > 0:
                        persist_map = {
                            "NUMBER": "TPersistentDouble",
                            "DOUBLE": "TPersistentDouble",
                            "SINGLE": "TPersistentSingle",
                            "LONGINT": "TPersistentLongint",
                            "INTEGER": "TPersistentInteger",
                            "BOOLEAN": "TPersistentBoolean",
                        }
                        vt = persist_map.get(vtu, vt)
                    elif vtu == "NUMBER":
                        vt = "double"
                    elif vtu == "STRING":
                        vt = "string[100]"
                    if getattr(item, "flag_2", False):
                        lo = str(getattr(item, "param_1", 0)).strip()
                        hi = str(getattr(item, "initial_value", "0")).strip() or "0"
                        clines.append(f"{indent}  var {item.name}:array[{lo}..{hi}] of {vt};")
                        if persist_idx > 0:
                            plate_init_assigns.append(f"  {full_path}.{item.name}[{lo}].Initialize({persist_idx});")
                    else:
                        clines.append(f"{indent}  var {item.name}:{vt};")
                        if persist_idx > 0:
                            plate_init_assigns.append(f"  {full_path}.{item.name}.Initialize({persist_idx});")
                elif item.class_name == "TUserType":
                    for sl in item.source_code.splitlines():
                        clines.append(f"{indent}  {sl}")
                elif item.class_name == "TUserIncludeFile":
                    clines.append(f"{indent}  {{$I {item.filename}}}")
                elif item.class_name in ("TUserProcedure", "TUserFunction"):
                    src = item.source_code.strip()
                    if src:
                        hdr = _format_forward_header(src.splitlines()[0])
                        clines.append(f"{indent}  {hdr}")
                        # Qualify procedure header for out-of-line definition
                        all_method_bodies.append(_qualify_proc_source(src, full_path))
                        all_method_bodies.append("")
            # Child controls & child plates
            for ch in ctrl.children:
                clines.extend(emit_control_member(ch, full_path, indent + "  "))

            # Control's own text procedures (only if non-empty body)
            seen_proc_names: set[str] = set()
            for proc in ctrl.procedures:
                src = proc.source_code.strip()
                if not src:
                    continue
                pname = proc.defined_name
                if pname.upper() in seen_proc_names:
                    continue
                seen_proc_names.add(pname.upper())
                hdr = _format_forward_header(src.splitlines()[0])
                clines.append(f"{indent}  {hdr}")
                all_method_bodies.append(_qualify_proc_source(src, full_path))
                all_method_bodies.append("")
                up = pname.upper()
                if up == "SETUP":
                    setup_calls.append(f"  {full_path}.Setup;")
                elif up == "AUTOSTART":
                    autostart_calls.append(f"{full_path}.{pname}")
                elif up == "AUTOSTARTLAST":
                    autostart_last_calls.append(f"{full_path}.{pname}")
                elif up == "AUTOINITIALIZE":
                    autoinit_calls.append(f"  {full_path}.AutoInitialize;")

            # Graphical blocks attached to this plate
            bfwds, bbodies, bspecial, bevents = _reconstruct_block_stream_pascal(ctrl.block_stream, full_path)
            on_event_entries.extend(bevents)
            for fw in bfwds:
                # Avoid duplicate forward if already declared in text procedures
                pnm = fw.strip().split()[1].rstrip(";").upper()
                if pnm not in seen_proc_names:
                    seen_proc_names.add(pnm)
                    clines.append(f"{indent}{fw}")
                else:
                    # Graphical block overrides empty text stub; replace earlier stub body
                    all_method_bodies[:] = [
                        b for b in all_method_bodies
                        if not b.upper().startswith(f"PROCEDURE {full_path.upper()}.{pnm}")
                    ]
            all_method_bodies.extend(bbodies)
            for sp in bspecial:
                up = sp.upper()
                if up == "SETUP" and f"  {full_path}.Setup;" not in setup_calls:
                    setup_calls.append(f"  {full_path}.Setup;")
                elif up == "AUTOSTART":
                    autostart_calls.append(f"{full_path}.{sp}")
                elif up == "AUTOSTARTLAST":
                    autostart_last_calls.append(f"{full_path}.{sp}")

            clines.append(f"{indent}  end;")
            clines.append("")
            return clines

        if cname == "TBitmapPart":
            # Visual bitmap part on a plate (not a Douloi Pascal runtime variable)
            return clines

        # Non-plate UI controls: TControlButton, TControlStatic, TControlEditor, TControlListBox
        base_map = {
            "TControlButton": "TButton",
            "TControlStatic": "TStatic",
            "TControlEditor": "TEditor",
            "TControlListBox": "TListBox",
        }
        base_t = base_map.get(cname, "TStatic")
        has_procs = bool(ctrl.procedures) or any(x.class_name != "BlockGap" for x in ctrl.block_stream)
        if not has_procs:
            clines.append(f"{indent}var {ctrl.name}:{base_t};")
        else:
            clines.append(f"{indent}var {ctrl.name}:Object({base_t})")
            for proc in ctrl.procedures:
                src = proc.source_code.strip()
                if not src:
                    continue
                hdr = _format_forward_header(src.splitlines()[0])
                clines.append(f"{indent}  {hdr}")
                all_method_bodies.append(_qualify_proc_source(src, full_path))
                all_method_bodies.append("")
            bfwds, bbodies, _, bevents = _reconstruct_block_stream_pascal(ctrl.block_stream, full_path)
            on_event_entries.extend(bevents)
            for fw in bfwds:
                clines.append(f"{indent}{fw}")
            all_method_bodies.extend(bbodies)
            clines.append(f"{indent}  end;")
        return clines

    for ctrl in project.controls:
        lines.extend(emit_control_member(ctrl, "", ""))

    if extra_event_triggers:
        on_event_entries.extend(extra_event_triggers)

    # 4. Out-of-line method bodies
    lines.extend(all_method_bodies)

    # 5. Runtime support procedures (from TControlPlate @ 0x0074cf9c..0x0074e040)
    lines.extend([
        "procedure WaitForOtherAutostartsToFinish;",
        "  begin",
        *[f"  while TaskPresent(TaskAddr({t})) do Yield;" for t in autostart_calls],
        "  end;",
        "",
    ])

    emit_active_dispatcher = include_event_dispatcher and bool(on_event_entries)
    emit_idle_dispatcher = include_event_dispatcher and not on_event_entries and include_idle_event_dispatcher
    if emit_active_dispatcher:
        state_decls = [f"  var _ev_prev_{idx}:boolean;" for idx in range(len(on_event_entries))]
        state_decls.extend(f"  var _ev_cur_{idx}:boolean;" for idx in range(len(on_event_entries)))
        loop_checks: list[str] = []
        for idx, (condition_expr, handler_path) in enumerate(on_event_entries):
            loop_checks.extend([
                f"      _ev_cur_{idx}:=({condition_expr});",
                f"      if _ev_cur_{idx} and (not _ev_prev_{idx}) then",
                f"        BeginTask(TaskAddr({handler_path}));",
                f"      _ev_prev_{idx}:=_ev_cur_{idx};",
            ])
        recover_lines = (
            ["      begin", "      Yield;", "      end;"]
            if use_builtin_event_recover
            else ["      HandleOnEventDispatcherFault(EscapeCode);"]
        )
        lines.extend([
            "procedure OnEventDispatcher;",
            *state_decls,
            "  begin",
            "  while true do",
            "    begin",
            "    try",
            "      begin",
            *loop_checks,
            "      Yield;",
            "      end",
            "    recover",
            *recover_lines,
            "    end;",
            "  end;",
            "",
        ])
    elif emit_idle_dispatcher:
        lines.extend([
            "procedure OnEventDispatcher;",
            "  begin",
            "  while true do",
            "    begin",
            "    try",
            "      begin",
            "      Yield;",
            "      end",
            "    recover",
            "      HandleOnEventDispatcherFault(EscapeCode);",
            "    end;",
            "  end;",
            "",
        ])

    lines.extend([
        "procedure AutostartAll;",
        "  begin",
        f"  SetSampleRate({project.footer.sample_rate});",
        "  Initialize; {inside standard.inc}",
    ])

    if has_distributed:
        max_resp = max(responder_nodes) if responder_nodes else 1
        lines.extend([
            "  Master.Initialize(0);",
            "  Delay(1000);",
            "  try",
            "    begin",
            f"    MasterComm.Initialize({max_resp});",
            "    end",
            "  recover",
            "    begin",
            "    TurnYellowLED(On);",
            "    Prompter.writeln('Unable to connect to Responder controllers - check power and wiring');",
            "    Escape(EscapeCode);",
            "    end;",
        ])

    # Axis group initialization calls
    inited_responders: set[int] = set()
    for ag in project.axis_groups:
        n_axes = ag.int_params[0] if ag.int_params else 1
        if n_axes == 1:
            node = ag.int_params[1] if len(ag.int_params) > 1 else 0
            ax_idx = ag.int_params[2] if len(ag.int_params) > 2 else 1
            if ax_idx < 1:
                ax_idx = 1
            if 1 <= node <= 15:
                if node not in inited_responders:
                    lines.append(f"  Responder{node}.Initialize({node});")
                    inited_responders.add(node)
                lines.append(f"  {ag.name}.Initialize(Responder{node},{ax_idx});")
                lines.append(f"  {ag.name}.SetCountsPerUserUnit({_format_pascal_number(str(ag.counts_per_unit))});")
                if ag.micro_steps_per_step:
                    lines.append(f"  {ag.name}.SetMicrostepsPerStep({ag.micro_steps_per_step});")
            else:
                lines.append(f"  {ag.name}.Init(Axis[{ax_idx}]);")
                lines.append(f"  {ag.name}.SetCountsPerUserUnit({_format_pascal_number(str(ag.counts_per_unit))});")
                if ag.micro_steps_per_step:
                    lines.append(f"  SetMicrostepsPerStep({ag.name},{ag.micro_steps_per_step});")
            lines.append(f"  {ag.name}.SetSpeed({_format_pascal_number(str(ag.default_speed))});")
            lines.append(f"  {ag.name}.SetAccel({_format_pascal_number(str(ag.default_accel))});")
            lines.append(f"  {ag.name}.SetDecel({_format_pascal_number(str(ag.default_decel))});")
            lines.append(f"  {ag.name}.SetCoordinateInversion({'TRUE' if ag.invert_coords else 'FALSE'});")
            lines.append("  yield;")
        else:
            axis_args = ", ".join(f"Axis[{max(1, ch)}]" for ch in ag.int_params[2 : 2 + n_axes])
            lines.append(f"  {ag.name}.Initialize({axis_args});")
            lines.append(f"  {ag.name}.SetCountsPerUserUnit({_format_pascal_number(str(ag.counts_per_unit))});")
            lines.append(f"  {ag.name}.SetSpeed({_format_pascal_number(str(ag.default_speed))});")
            lines.append(f"  {ag.name}.SetAccel({_format_pascal_number(str(ag.default_accel))});")
            lines.append(f"  {ag.name}.SetDecel({_format_pascal_number(str(ag.default_decel))});")
            lines.append(f"  {ag.name}.SetCoordinateInversion({'TRUE' if ag.invert_coords else 'FALSE'});")
            lines.append("  yield;")

    # Named IO initialization calls (including distributed responders)
    for io in project.named_ios:
        p1 = getattr(io, "param_1", 0)
        inv = "TRUE" if io.inverted else "FALSE"
        if 1 <= p1 <= 15:
            if p1 not in inited_responders:
                lines.append(f"  Responder{p1}.Initialize({p1});")
                inited_responders.add(p1)
            if io.io_type in (1, 2):
                lines.append(f"  {io.name}.Initialize(Responder{p1}.NodeNumber,{io.channel},{inv});")
            elif io.io_type in (3, 4):
                lines.append(f"  {io.name}.Initialize(Responder{p1}.NodeNumber,{io.channel});")
        elif io.io_type in (1, 2):
            lines.append(f"  {io.name}.Initialize({p1},{io.channel},{inv});")
        elif io.io_type in (3, 4):
            lines.append(f"  {io.name}.Initialize({p1},{io.channel});")
        elif io.io_type in (5, 6, 7, 8, 9):
            lines.append(f"  {io.name}.Initialize({io.persistent_index});")
        lines.append("  yield;")

    lines.extend(plate_init_assigns)
    if extra_init_statements:
        lines.extend(extra_init_statements)
    lines.extend(autoinit_calls)
    lines.extend(setup_calls)
    for t in autostart_calls:
        lines.append(f"  BeginTask(TaskAddr({t}));")
    if emit_active_dispatcher:
        lines.append("  BeginTask(TaskAddr(OnEventDispatcher));")
    if autostart_last_calls:
        lines.append("  WaitForOtherAutostartsToFinish;")
        for t in autostart_last_calls:
            lines.append(f"  BeginTask(TaskAddr({t}));")

    root_setup_target = f"{project.controls[0].name}.Setup;" if project.controls else "Main.Setup;"
    lines.extend([
        "  end;",
        "",
        "procedure SoftwareStop;",
        "  begin",
        *[f"  {ag.name}.Abort;\n  {ag.name}.SetMotor(off);\n  yield;" for ag in project.axis_groups],
        "  end;",
        "",
        "procedure FlashAutostartAll;",
        "  begin",
        "  AutostartAll;",
        f"  {root_setup_target}",
        "  end;",
        "",
    ])
    return "\n".join(lines)


def _format_forward_header(first_line: str) -> str:
    """Turn a procedure/function header line into a clean `...; forward;` declaration."""
    # Strip trailing { ... } or // ... comments before checking semicolon
    s = first_line.strip()
    while s.endswith("}") and "{" in s:
        s = s[:s.rfind("{")].rstrip()
    if "//" in s:
        s = s.split("//", 1)[0].rstrip()
    if not s.endswith(";"):
        s += ";"
    return f"{s} forward;"


def _qualify_proc_source(src: str, owner_path: str) -> str:
    """Rewrite `procedure Foo(...);` -> `procedure OwnerPath.Foo(...);`."""
    src_lines = src.splitlines()
    if not src_lines:
        return src
    first = src_lines[0]
    stripped = first.lstrip()
    lower = stripped.lower()
    for kw in ("procedure ", "function "):
        if lower.startswith(kw):
            rest = stripped[len(kw):].lstrip()
            # Don't double-qualify if already qualified
            head_tok = rest.split("(")[0].split(":")[0].split(";")[0].strip()
            if "." not in head_tok:
                src_lines[0] = f"{stripped[:len(kw)]}{owner_path}.{rest}"
            break
    return "\n".join(src_lines)


def generate_project_pascal(
    project: Any,
    target: str | TargetProfile = "cub",
    compile_to_flash: bool = False,
    standard_inc_name: str = "standard.inc",
    include_extra_inc: bool = True,
    override_network_inc: str | None = None,
) -> GeneratedProjectSource:
    """Generate both `standard.aut` and `source.aut` for a parsed `DouloiProject`."""
    profile = TARGET_PROFILES[target.lower()] if isinstance(target, str) else target
    return GeneratedProjectSource(
        standard_aut=generate_standard_aut(
            project,
            profile,
            compile_to_flash,
            standard_inc_name,
            include_extra_inc=include_extra_inc,
            override_network_inc=override_network_inc,
        ),
        source_aut=generate_source_aut(project),
    )
