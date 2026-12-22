"""Structural and Douloi Pascal validation & auto-fix engine for Snap2Motion .DSM projects."""
from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:
    from dsm_decompiler import DouloiProject, UserCodeBlock

# ---------------------------------------------------------------------------
# DSM / JSON Validation & Auto-Fix Engine
# ---------------------------------------------------------------------------

_PASCAL_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

_BUILTIN_PLATE_MEMBERS: frozenset[str] = frozenset({
    "POPUP", "CLOSE", "CLEAR", "CLEARLAST", "UPDATE", "SETUP", "CANCLOSE",
    "MOUSEDOWN", "MOUSEDRAG", "MOUSEUP", "DOUBLECLICKLEFT",
    "SETCOORDINATEFRAME", "SETLINESTYLE", "SETLINECOLOR", "SETLINECOLORRGB",
    "SETBODYCOLOR", "SETBODYCOLORRGB", "SETTEXTHEIGHT",
    "DRAWLINE", "DRAWRECTANGLE", "DRAWELLIPSE", "DRAWCIRCLE",
    "DRAWDIAMOND", "DRAWROUNDEDRECTANGLE", "DRAWTEXT", "DRAWBITMAP", "PAINTBITMAP",
    "WRITE", "WRITELN", "READ", "READLN", "RESET", "SETDECIMALPLACE",
    "AUTOSETUP", "AUTOUPDATEDISPLAY",
})


@dataclass
class ValidationIssue:
    severity: str   # "error" | "warning" | "fixed"
    code: str
    location: str
    message: str
    hint: str = ""

    def format(self) -> str:
        tag = self.severity.upper()
        base = f"[{tag}] ({self.code}) {self.location}: {self.message}"
        if self.hint:
            return f"{base}\n    How to fix: {self.hint}"
        return base


@dataclass
class ValidationReport:
    issues: list[ValidationIssue] = field(default_factory=list)

    @property
    def errors(self) -> list[ValidationIssue]:
        return [i for i in self.issues if i.severity == "error"]

    @property
    def warnings(self) -> list[ValidationIssue]:
        return [i for i in self.issues if i.severity == "warning"]

    @property
    def fixed(self) -> list[ValidationIssue]:
        return [i for i in self.issues if i.severity == "fixed"]

    @property
    def ok(self) -> bool:
        return not self.errors

    def add(self, severity: str, code: str, location: str, message: str, hint: str = "") -> None:
        self.issues.append(ValidationIssue(severity, code, location, message, hint))

    def format(self) -> str:
        lines: list[str] = []
        for group in (self.errors, self.fixed, self.warnings):
            for iss in group:
                lines.append(iss.format())
        summary = (
            f"Validation summary: {len(self.errors)} error(s), "
            f"{len(self.fixed)} auto-fixed, {len(self.warnings)} warning(s)."
        )
        lines.append(summary)
        return "\n".join(lines)


class DSMValidationError(ValueError):
    """Raised when a DSM/JSON project fails format or Pascal validation."""

    def __init__(self, report: ValidationReport) -> None:
        self.report = report
        super().__init__("DSM project validation failed:\n" + report.format())


def _tokenize_pascal(source: str) -> list[tuple[str, str, int]]:
    """Lightweight Douloi Pascal tokenizer -> list of (kind, text, line_no).
    Skips whitespace, // comments, { ... } comments, and (* ... *) comments.
    """
    tokens: list[tuple[str, str, int]] = []
    n = len(source)
    i = 0
    line = 1
    while i < n:
        ch = source[i]
        if ch == "\n":
            line += 1
            i += 1
            continue
        if ch in " \t\r":
            i += 1
            continue
        # // single-line comment
        if ch == "/" and i + 1 < n and source[i + 1] == "/":
            nl = source.find("\n", i + 2)
            if nl == -1:
                break
            i = nl
            continue
        # { ... } block comment
        if ch == "{":
            end = source.find("}", i + 1)
            if end == -1:
                tokens.append(("UNCLOSED_COMMENT", "{", line))
                break
            line += source.count("\n", i, end)
            i = end + 1
            continue
        # (* ... *) block comment
        if ch == "(" and i + 1 < n and source[i + 1] == "*":
            end = source.find("*)", i + 2)
            if end == -1:
                tokens.append(("UNCLOSED_COMMENT", "(*", line))
                break
            line += source.count("\n", i, end)
            i = end + 2
            continue
        # 'string' literal
        if ch == "'":
            j = i + 1
            closed = False
            while j < n:
                if source[j] == "\n":
                    break
                if source[j] == "'":
                    if j + 1 < n and source[j + 1] == "'":
                        j += 2
                        continue
                    closed = True
                    j += 1
                    break
                j += 1
            if not closed:
                tokens.append(("UNCLOSED_STRING", source[i:j], line))
            else:
                tokens.append(("STR", source[i:j], line))
            i = j
            continue
        # Identifier / keyword
        if ch.isalpha() or ch == "_":
            j = i + 1
            while j < n and (source[j].isalnum() or source[j] == "_"):
                j += 1
            tokens.append(("IDENT", source[i:j], line))
            i = j
            continue
        # Number
        if ch.isdigit():
            j = i + 1
            while j < n and (source[j].isdigit() or source[j] in ".eE"):
                j += 1
            tokens.append(("NUM", source[i:j], line))
            i = j
            continue
        # Two-char operators
        if i + 1 < n and source[i : i + 2] in (":=", "<>", "<=", ">=", ".."):
            tokens.append(("SYM", source[i : i + 2], line))
            i += 2
            continue
        tokens.append(("SYM", ch, line))
        i += 1
    return tokens


def _count_header_params(tokens: list[tuple[str, str, int]], start_idx: int) -> tuple[int, int, list[tuple[str, str, bool, int]]]:
    """Parse optional `(p1, p2: type; var p3: type)` starting at `start_idx`.
    Returns (param_count, next_idx_after_params, [(param_name, type_text, is_var, line_no)]).
    """
    n = len(tokens)
    if start_idx >= n or tokens[start_idx][1] != "(":
        return 0, start_idx, []
    i = start_idx + 1
    params: list[tuple[str, str, bool, int]] = []
    while i < n and tokens[i][1] != ")":
        is_var = False
        if tokens[i][0] == "IDENT" and tokens[i][1].upper() == "VAR":
            is_var = True
            i += 1
        names: list[tuple[str, int]] = []
        while i < n and tokens[i][0] == "IDENT":
            names.append((tokens[i][1], tokens[i][2]))
            i += 1
            if i < n and tokens[i][1] == ",":
                i += 1
            else:
                break
        type_parts: list[str] = []
        if i < n and tokens[i][1] == ":":
            i += 1
            depth = 0
            while i < n:
                t = tokens[i][1]
                if t in ("[", "("):
                    depth += 1
                elif t in ("]", ")"):
                    if depth == 0:
                        break
                    depth -= 1
                elif t == ";" and depth == 0:
                    break
                type_parts.append(t)
                i += 1
        type_text = "".join(type_parts)
        for nm, ln in names:
            params.append((nm, type_text, is_var, ln))
        if i < n and tokens[i][1] == ";":
            i += 1
        elif i < n and tokens[i][1] != ")":
            i += 1
    if i < n and tokens[i][1] == ")":
        i += 1
    return len(params), i, params


def _parse_code_block_signature(
    tokens: list[tuple[str, str, int]],
) -> tuple[str, str, int, bool, list[tuple[str, str, bool, int]], str, int]:
    """Parse the leading declaration in a UserCodeBlock.
    Returns (kind_upper, full_name, param_count, is_forward, params_detail, return_type_text, line_no).
    """
    if not tokens:
        return "", "", 0, False, [], "", 1
    kind = tokens[0][1].upper() if tokens[0][0] == "IDENT" else ""
    line_no = tokens[0][2]
    if kind not in ("PROCEDURE", "FUNCTION", "TYPE"):
        return kind, "", 0, False, [], "", line_no
    if len(tokens) < 2 or tokens[1][0] != "IDENT":
        return kind, "", 0, False, [], "", line_no
    # Support dotted names like `TMyObj.Init`
    i = 1
    name_parts = [tokens[i][1]]
    i += 1
    while i + 1 < len(tokens) and tokens[i][1] == "." and tokens[i + 1][0] == "IDENT":
        name_parts.append(tokens[i + 1][1])
        i += 2
    full_name = ".".join(name_parts)
    if kind == "TYPE":
        return kind, full_name, 0, False, [], "", line_no

    pcount, i, params_detail = _count_header_params(tokens, i)
    ret_parts: list[str] = []
    if kind == "FUNCTION" and i < len(tokens) and tokens[i][1] == ":":
        i += 1
        while i < len(tokens) and tokens[i][1] != ";":
            ret_parts.append(tokens[i][1])
            i += 1
    if i < len(tokens) and tokens[i][1] == ";":
        i += 1
    is_forward = i < len(tokens) and tokens[i][0] == "IDENT" and tokens[i][1].upper() == "FORWARD"
    return kind, full_name, pcount, is_forward, params_detail, "".join(ret_parts), line_no


def _check_pascal_syntax(
    blk: UserCodeBlock,
    location: str,
    report: ValidationReport,
) -> tuple[list[tuple[str, str, int]], list[tuple[str, str, int, int]]]:
    """Validate Douloi Pascal block balance, unclosed comments/strings, Snap2Motion quirks,
    and extract any nested/object `forward;` declarations.
    Returns (tokens, inner_forwards=[(kind_upper, qual_name, param_count, line_no)]).
    """
    tokens = _tokenize_pascal(blk.source_code)
    inner_forwards: list[tuple[str, str, int, int]] = []

    for kind, text, ln in tokens:
        if kind == "UNCLOSED_COMMENT":
            report.add(
                "error", "UNCLOSED_COMMENT", f"{location} (line {ln})",
                f"Unclosed Pascal comment starting with {text!r}.",
                "Close the comment with '}' or '*)'.",
            )
        elif kind == "UNCLOSED_STRING":
            report.add(
                "error", "UNCLOSED_STRING", f"{location} (line {ln})",
                f"Unclosed string literal {text!r}.",
                "Add the closing single quote (') on the same line.",
            )

    # Check Snap2Motion parameter / return-type quirks on top-level header
    hdr_kind, hdr_name, _pcount, _is_fwd, params_detail, ret_type, hdr_ln = _parse_code_block_signature(tokens)
    if hdr_kind in ("PROCEDURE", "FUNCTION"):
        for pnm, ptype, is_var, pln in params_detail:
            up_t = ptype.upper()
            if up_t.startswith("STRING["):
                report.add(
                    "warning", "SNAP_STRING_PARAM_QUIRK", f"{location} (line {pln})",
                    f"Parameter '{pnm}: {ptype}' uses an inline sized string type, which MotionLib32.dll rejects.",
                    f"Change the parameter to 'var {pnm}: string' (or declare a named type).",
                )
            elif up_t == "STRING" and not is_var:
                report.add(
                    "warning", "SNAP_STRING_PARAM_QUIRK", f"{location} (line {pln})",
                    f"By-value string parameter '{pnm}: string' is rejected by MotionLib32.dll.",
                    f"Pass it by reference as 'var {pnm}: string'.",
                )
        if hdr_kind == "FUNCTION" and ret_type.upper().startswith("STRING"):
            report.add(
                "warning", "SNAP_STRING_RETURN_QUIRK", f"{location} (line {hdr_ln})",
                f"Function '{hdr_name}' returns '{ret_type}', which Snap2Motion's compiler does not reliably support.",
                "Convert it to a procedure with a 'var outVal: string' parameter.",
            )

    # Check block balance: begin/case/record/object <-> end, repeat <-> until, try <-> recover
    stack: list[tuple[str, int]] = []
    current_object_type = hdr_name if hdr_kind == "TYPE" else ""
    i = 0
    n = len(tokens)
    while i < n:
        tkind, ttext, ln = tokens[i]
        if tkind == "IDENT":
            u = ttext.upper()
            # Track `forward;` method declarations inside a `TUserType` `object(...) ... end;`
            if hdr_kind == "TYPE" and u in ("PROCEDURE", "FUNCTION") and stack and stack[-1][0] == "OBJECT":
                sub_k, sub_nm, sub_pc, sub_fwd, _, _, sub_ln = _parse_code_block_signature(tokens[i:])
                if sub_fwd and sub_nm:
                    qual = f"{current_object_type}.{sub_nm}" if current_object_type and "." not in sub_nm else sub_nm
                    inner_forwards.append((sub_k, qual, sub_pc, sub_ln))
            elif u in ("BEGIN", "CASE", "RECORD", "OBJECT"):
                stack.append((u, ln))
            elif u == "REPEAT":
                stack.append(("REPEAT", ln))
            elif u == "TRY":
                stack.append(("TRY", ln))
            elif u == "RECOVER":
                if stack and stack[-1][0] == "TRY":
                    stack.pop()
                else:
                    top = f"'{stack[-1][0].lower()}' (line {stack[-1][1]})" if stack else "nothing"
                    report.add(
                        "error", "UNMATCHED_RECOVER", f"{location} (line {ln})",
                        f"Found 'recover' without a matching 'try' (currently inside {top}).",
                        "Ensure every 'recover' is preceded by a matching 'try' block.",
                    )
            elif u == "UNTIL":
                if stack and stack[-1][0] == "REPEAT":
                    stack.pop()
                else:
                    top = f"'{stack[-1][0].lower()}' (line {stack[-1][1]})" if stack else "nothing"
                    report.add(
                        "error", "UNMATCHED_UNTIL", f"{location} (line {ln})",
                        f"Found 'until' without a matching 'repeat' (currently inside {top}).",
                        "Add a matching 'repeat' before 'until' or check for an unclosed 'begin..end' inside the loop.",
                    )
            elif u == "END":
                if stack and stack[-1][0] in ("BEGIN", "CASE", "RECORD", "OBJECT"):
                    stack.pop()
                else:
                    top = f"'{stack[-1][0].lower()}' (line {stack[-1][1]})" if stack else "no open block"
                    report.add(
                        "error", "EXTRA_END", f"{location} (line {ln})",
                        f"Unexpected 'end' with {top}.",
                        "Remove the extra 'end;' or add the missing 'begin'/'case'/'record'/'object'.",
                    )
        i += 1

    for open_kw, open_ln in reversed(stack):
        closer = "until <cond>;" if open_kw == "REPEAT" else ("recover <stmt>;" if open_kw == "TRY" else "end;")
        report.add(
            "error", "UNCLOSED_BLOCK", f"{location} (line {open_ln})",
            f"Unclosed '{open_kw.lower()}' block starting on line {open_ln}.",
            f"Add a matching '{closer}' before the end of {location}.",
        )

    return tokens, inner_forwards


def validate_project(
    project: DouloiProject,
    *,
    auto_fix: bool = True,
    strict_refs: bool = False,
) -> ValidationReport:
    """Comprehensively validate (and optionally auto-fix) a DouloiProject before or after conversion."""
    from dsm_decompiler import (
        BLOCK_CLASSES,
        BaseControl,
        BlockGap,
        BlockNode,
        ControlBitmapPart,
        ControlEditor,
        ControlListBox,
        ControlPlate,
        FIELD_CLASSES,
        UserCodeBlock,
        UserConstant,
        UserIncludeFile,
        UserVariable,
        _extract_code_header,
        strip_syntax_sugar,
    )
    report = ValidationReport()

    def _fix_or_err(code: str, location: str, message: str, hint: str, fix_fn: Callable[[], None]) -> None:
        if auto_fix:
            fix_fn()
            report.add("fixed", code, location, message, hint)
        else:
            report.add("error", code, location, message, hint)

    # 1. Project root
    if project.header != "Douloi Block Program":
        report.add(
            "error", "INVALID_HEADER", "<root>",
            f"Project header is {project.header!r}, expected 'Douloi Block Program'.",
            "Set 'header' to 'Douloi Block Program'.",
        )
    if not isinstance(project.version, str) or not project.version.strip():
        report.add(
            "error", "INVALID_VERSION", "<root>",
            f"Project version is empty or invalid ({project.version!r}).",
            "Set 'version' to a valid Snap2Motion version string such as 'Version 1.41'.",
        )
    if not project.controls:
        report.add(
            "error", "MISSING_ROOT_PLATE", "<root>",
            "Project has 0 root controls (Snap2Motion requires at least a root 'Main' TControlPlate).",
            "Add a root TControlPlate named 'Main' to 'controls'.",
        )
    elif not isinstance(project.controls[0], ControlPlate):
        report.add(
            "error", "INVALID_ROOT_CONTROL", "<root>",
            f"Root control is {project.controls[0].class_name!r}, expected 'TControlPlate'.",
            "Ensure controls[0] is a TControlPlate (typically named 'Main').",
        )

    # 2. AxisGroups
    seen_axes: set[str] = set()
    seen_axis_slots: dict[tuple[int, int], str] = {}
    for idx, ag in enumerate(project.axis_groups):
        loc = f"axis_groups[{idx}] ({ag.name or '<unnamed>'})"
        if not ag.name or not _PASCAL_IDENT_RE.match(ag.name):
            report.add(
                "error", "INVALID_AXIS_NAME", loc,
                f"AxisGroup name {ag.name!r} is not a valid Douloi Pascal identifier.",
                "Use letters, digits, and underscores starting with a letter or underscore.",
            )
        else:
            uk = ag.name.upper()
            if uk in seen_axes:
                report.add(
                    "error", "DUPLICATE_AXIS_NAME", loc,
                    f"Duplicate AxisGroup name {ag.name!r}.",
                    "Rename or remove the duplicate AxisGroup entry.",
                )
            seen_axes.add(uk)
        if len(ag.int_params) != 8:
            report.add(
                "error", "INVALID_AXIS_PARAMS", loc,
                f"AxisGroup.int_params has {len(ag.int_params)} item(s); Snap2Motion requires exactly 8 integers.",
                "Pad or trim int_params to exactly 8 integers (e.g. [1, 0, 1, 0, 0, 0, 0, 0]).",
            )
        elif ag.int_params[0] == 1:
            slot = (ag.int_params[1], ag.int_params[2])
            if slot in seen_axis_slots:
                report.add(
                    "warning", "AXIS_GROUP_COLLISION", loc,
                    f"AxisGroup {ag.name!r} and {seen_axis_slots[slot]!r} both map to controller node "
                    f"{slot[0]}, axis {slot[1]} (the later axis overwrites CountsPerUserUnit/Speed/Accel in AutostartAll).",
                    "Set int_params[1] (GroupType) to the proper Responder node number (1..15) or assign a distinct axis index.",
                )
            else:
                seen_axis_slots[slot] = ag.name or loc
        if "{reference}" not in (ag.reference_suffix or ""):
            _fix_or_err(
                "BAD_REFERENCE_SUFFIX", loc,
                f"Missing '{{reference}}' marker in reference_suffix ({ag.reference_suffix!r}).",
                "Set reference_suffix to ' {reference}'.",
                lambda a=ag: setattr(a, "reference_suffix", " {reference}"),
            )

    # 3. NamedIOs
    seen_ios: set[str] = set()
    for idx, io in enumerate(project.named_ios):
        loc = f"named_ios[{idx}] ({io.name or '<unnamed>'})"
        if not io.name or not _PASCAL_IDENT_RE.match(io.name):
            report.add(
                "error", "INVALID_IO_NAME", loc,
                f"NamedIO name {io.name!r} is not a valid Douloi Pascal identifier.",
                "Use letters, digits, and underscores starting with a letter or underscore.",
            )
        else:
            uk = io.name.upper()
            if uk in seen_ios:
                report.add(
                    "error", "DUPLICATE_IO_NAME", loc,
                    f"Duplicate NamedIO name {io.name!r}.",
                    "Rename or remove the duplicate NamedIO entry.",
                )
            seen_ios.add(uk)
        if io.io_type not in range(1, 10):
            report.add(
                "error", "INVALID_IO_TYPE", loc,
                f"NamedIO.io_type is {io.io_type!r}, expected 1..9.",
                "Use 1=DigitalInput, 2=DigitalOutput, 3=AnalogInput, 4=AnalogOutput, 5..9=Persistent.",
            )
        elif io.io_type in (1, 2, 3, 4) and io.channel == 0:
            report.add(
                "warning", "UNMAPPED_NAMED_IO", loc,
                f"Physical I/O {io.name!r} has channel=0 (unmapped/virtual — will not read sensors or drive outputs on hardware).",
                "Assign the controller (param_1: 16=Master, 1..15=Responder) and a non-zero channel.",
            )
        if "{reference}" not in (io.reference_suffix or ""):
            _fix_or_err(
                "BAD_REFERENCE_SUFFIX", loc,
                f"Missing '{{reference}}' marker in reference_suffix ({io.reference_suffix!r}).",
                "Set reference_suffix to ' {reference}'.",
                lambda x=io: setattr(x, "reference_suffix", " {reference}"),
            )
        if "{persistent index}" not in (io.persistent_suffix or ""):
            _fix_or_err(
                "BAD_PERSISTENT_SUFFIX", loc,
                f"Missing '{{persistent index}}' marker in persistent_suffix ({io.persistent_suffix!r}).",
                "Set persistent_suffix to '   {persistent index}'.",
                lambda x=io: setattr(x, "persistent_suffix", "   {persistent index}"),
            )

    # 4. Footer
    ft = project.footer
    if ft.num_defines != len(ft.define_constants):
        _fix_or_err(
            "FOOTER_DEFINE_COUNT_MISMATCH", "<footer.num_defines>",
            f"Footer num_defines={ft.num_defines} does not match len(define_constants)={len(ft.define_constants)}.",
            f"Set footer.num_defines to {len(ft.define_constants)}.",
            lambda f=ft: setattr(f, "num_defines", len(f.define_constants)),
        )
    if ft.sample_rate <= 0:
        report.add(
            "error", "INVALID_SAMPLE_RATE", "<footer.sample_rate>",
            f"Sample rate must be positive, got {ft.sample_rate}.",
            "Set footer.sample_rate to a positive integer (typically 1000).",
        )

    # 5. Walk all Controls & Plates
    # Track known plates -> valid member set (UPPER) for dangling-reference checks
    plate_members: dict[str, set[str]] = {}
    plate_by_short_name: dict[str, list[str]] = {}
    all_code_tokens: list[tuple[str, list[tuple[str, str, int]]]] = []

    def _validate_block_node(node: BlockNode, loc: str) -> None:
        if node.class_name not in BLOCK_CLASSES:
            report.add(
                "error", "UNKNOWN_BLOCK_CLASS", loc,
                f"Unknown graphical block class {node.class_name!r}.",
                f"Use one of the registered BLOCK_CLASSES: {sorted(BLOCK_CLASSES)}.",
            )
        if "{reference}" not in (node.reference_suffix or ""):
            _fix_or_err(
                "BAD_REFERENCE_SUFFIX", loc,
                f"Block {node.class_name} missing '{{reference}}' suffix.",
                "Set reference_suffix to ' {reference}'.",
                lambda nd=node: setattr(nd, "reference_suffix", " {reference}"),
            )
        for fi, fld in enumerate(node.fields):
            if fld.class_name not in FIELD_CLASSES:
                report.add(
                    "error", "UNKNOWN_FIELD_CLASS", f"{loc}.fields[{fi}]",
                    f"Unknown graphical field class {fld.class_name!r}.",
                    f"Use a valid class from FIELD_CLASSES.",
                )
            if fld.expression is not None:
                _validate_block_node(fld.expression, f"{loc}.fields[{fi}].expression")

    def _validate_code_block(
        blk: UserCodeBlock,
        loc: str,
        *,
        is_control_event: bool = False,
    ) -> tuple[str, str, int, bool, list[tuple[str, str, int]], list[tuple[str, str, int, int]]]:
        if "{reference}" not in (blk.reference_suffix or ""):
            _fix_or_err(
                "BAD_REFERENCE_SUFFIX", loc,
                f"Code block missing '{{reference}}' suffix.",
                "Set reference_suffix to ' {reference}'.",
                lambda b=blk: setattr(b, "reference_suffix", " {reference}"),
            )
        if "\r" in blk.source_code:
            _fix_or_err(
                "CR_IN_SOURCE_CODE", loc,
                "Embedded CR ('\\r') characters in source_code can corrupt .DSM line counts.",
                "Normalize line endings inside source_code to '\\n' only.",
                lambda b=blk: setattr(b, "source_code", b.source_code.replace("\r\n", "\n").replace("\r", "\n")),
            )
        if not blk.source_code or not blk.source_code.strip():
            report.add(
                "error", "EMPTY_CODE_BLOCK", loc,
                f"{blk.class_name} has empty source_code.",
                "Add a valid Douloi Pascal procedure/function/type body, or remove this code block.",
            )
            return "", "", 0, False, [], []

        tokens, inner_fwds = _check_pascal_syntax(blk, loc, report)
        hdr_kind, hdr_name, pcount, is_fwd, _, _, _ = _parse_code_block_signature(tokens)
        if hdr_kind not in ("PROCEDURE", "FUNCTION", "TYPE"):
            first_ln = blk.source_code.splitlines()[0] if blk.source_code else ""
            report.add(
                "error", "INVALID_CODE_HEADER", loc,
                f"Code block header {first_ln!r} does not start with 'procedure', 'function', or 'type'.",
                "Ensure the first non-comment line begins with 'procedure Name;', 'function Name: Type;', or 'type Name = ...'.",
            )
            return hdr_kind, hdr_name, pcount, is_fwd, tokens, inner_fwds

        # Sync class_name, type_code_block, defined_name with source_code header
        # Note: Snap2Motion.exe legitimately stores many functions (e.g. CanClose) as TUserProcedure.
        valid_classes = {
            "PROCEDURE": ("TUserProcedure",),
            "FUNCTION": ("TUserFunction", "TUserProcedure"),
            "TYPE": ("TUserType",),
        }[hdr_kind]
        if blk.class_name not in valid_classes:
            expected_cls = valid_classes[0]
            _fix_or_err(
                "CODE_CLASS_MISMATCH", loc,
                f"class_name is {blk.class_name!r} but source_code declares a {hdr_kind.lower()} ({hdr_name!r}).",
                f"Change class_name to {expected_cls!r}.",
                lambda b=blk, c=expected_cls: setattr(b, "class_name", c),
            )
        if hdr_name and blk.defined_name != hdr_name:
            _fix_or_err(
                "DEFINED_NAME_MISMATCH", loc,
                f"defined_name is {blk.defined_name!r} but source_code declares {hdr_name!r}.",
                f"Update defined_name to {hdr_name!r}.",
                lambda b=blk, nm=hdr_name: setattr(b, "defined_name", nm),
            )
        raw_kw, _ = _extract_code_header(blk.source_code.splitlines())
        if raw_kw and blk.type_code_block.lower() != raw_kw.lower():
            _fix_or_err(
                "TYPE_CODE_BLOCK_MISMATCH", loc,
                f"type_code_block is {blk.type_code_block!r} but source_code starts with {raw_kw!r}.",
                f"Update type_code_block to {raw_kw!r}.",
                lambda b=blk, kw=raw_kw: setattr(b, "type_code_block", kw),
            )
        if is_control_event and is_fwd:
            report.add(
                "error", "FORWARD_IN_CONTROL_EVENT", loc,
                f"Control event '{hdr_name}' is marked 'forward;' without an implementation body.",
                "Replace 'forward;' with a 'begin ... end;' body on the control.",
            )
        return hdr_kind, hdr_name, pcount, is_fwd, tokens, inner_fwds

    def _validate_control(ctrl: BaseControl, parent_path: str) -> None:
        loc = f"{parent_path}.{ctrl.name}" if parent_path else (ctrl.name or "<unnamed>")

        # Name & reference suffix
        if not ctrl.name or not _PASCAL_IDENT_RE.match(ctrl.name):
            report.add(
                "error", "INVALID_CONTROL_NAME", loc,
                f"Control name {ctrl.name!r} is not a valid Douloi Pascal identifier.",
                "Rename the control using only letters, digits, and underscores (starting with a letter/_).",
            )
        if "{reference}" not in (ctrl.reference_suffix or ""):
            _fix_or_err(
                "BAD_REFERENCE_SUFFIX", loc,
                f"Missing '{{reference}}' marker in reference_suffix ({ctrl.reference_suffix!r}).",
                "Set reference_suffix to ' {reference}'.",
                lambda c=ctrl: setattr(c, "reference_suffix", " {reference}"),
            )

        # Geometry
        if len(ctrl.top_left) != 2 or len(ctrl.bottom_right) != 2:
            report.add(
                "error", "INVALID_GEOMETRY", loc,
                f"Control coordinates must be 2-tuples, got top_left={ctrl.top_left!r}, bottom_right={ctrl.bottom_right!r}.",
                "Provide [x1, y1] and [x2, y2] integer pairs.",
            )
        else:
            x1, y1 = ctrl.top_left
            x2, y2 = ctrl.bottom_right
            if x2 < x1 or y2 < y1:
                report.add(
                    "warning", "INVERTED_GEOMETRY", loc,
                    f"Control bounding box is inverted: top_left=({x1},{y1}), bottom_right=({x2},{y2}).",
                    "Ensure x2 >= x1 and y2 >= y1.",
                )

        # TBitmapPart has no procedures, block_stream, or diagnostic marker
        if isinstance(ctrl, ControlBitmapPart):
            if ctrl.width < 0 or ctrl.height < 0:
                report.add(
                    "error", "INVALID_BITMAP_SIZE", loc,
                    f"TBitmapPart has negative dimensions ({ctrl.width}x{ctrl.height}).",
                    "Set width and height to non-negative integers.",
                )
            elif len(ctrl.pixels) != ctrl.width * ctrl.height:
                report.add(
                    "error", "BITMAP_PIXEL_COUNT_MISMATCH", loc,
                    f"TBitmapPart declares {ctrl.width}x{ctrl.height}={ctrl.width * ctrl.height} pixels, "
                    f"but has {len(ctrl.pixels)} pixel entries.",
                    "Ensure pixels length equals width * height.",
                )
            return

        # Diagnostic marker (must contain two spaces before 'diagnostic marker'!)
        if "  diagnostic marker" not in (ctrl.diagnostic_marker or ""):
            _fix_or_err(
                "INVALID_DIAGNOSTIC_MARKER", loc,
                f"diagnostic_marker {ctrl.diagnostic_marker!r} is missing the required '  diagnostic marker' sentinel.",
                "Set diagnostic_marker to '0 0  diagnostic marker' (note the two spaces before 'diagnostic').",
                lambda c=ctrl: setattr(c, "diagnostic_marker", "0 0  diagnostic marker"),
            )

        # Block stream & BlockGap validation (prevents NextStorableInFile crashes!)
        has_blocks = any(isinstance(it, BlockNode) for it in ctrl.block_stream)
        if not ctrl.block_stream:
            _fix_or_err(
                "EMPTY_BLOCK_STREAM", loc,
                "Control block_stream is empty (Snap2Motion expects a 'nil' sentinel before the diagnostic marker).",
                "Set block_stream to [{'class_name': 'BlockGap', 'values': ['nil']}].",
                lambda c=ctrl: setattr(c, "block_stream", [BlockGap(values=["nil"])]),
            )
        else:
            for bi, item in enumerate(ctrl.block_stream):
                if isinstance(item, BlockNode):
                    _validate_block_node(item, f"{loc}.block_stream[{bi}]")
                elif isinstance(item, BlockGap):
                    for gv in item.values:
                        if re.fullmatch(r"T(Control|User)[A-Za-z_0-9]*", gv):
                            report.add(
                                "error", "CORRUPT_BLOCK_GAP", f"{loc}.block_stream[{bi}]",
                                f"BlockGap contains record class name {gv!r}, indicating a misaligned stream.",
                                "Inspect the control above this point for a mismatched child/procedure count.",
                            )
                    if not has_blocks and item.values != ["nil"]:
                        _fix_or_err(
                            "INVALID_BLOCK_GAP", loc,
                            f"Text-only control has invalid BlockGap values {item.values!r} (Snap2Motion expects ['nil']; "
                            f"'0' causes 'NextStorableInFile does not know how to construct a 0').",
                            "Set BlockGap.values to ['nil'].",
                            lambda g=item: setattr(g, "values", ["nil"]),
                        )

        # Control-specific fields
        if isinstance(ctrl, ControlEditor):
            if ctrl.text_alignment not in (0, 1, 2):
                report.add(
                    "error", "INVALID_TEXT_ALIGNMENT", loc,
                    f"ControlEditor.text_alignment is {ctrl.text_alignment!r}, expected 0 (left), 1 (center), or 2 (right).",
                    "Set text_alignment to 0, 1, or 2.",
                )
        elif isinstance(ctrl, ControlListBox):
            if ctrl.list_style not in (1, 2):
                report.add(
                    "error", "INVALID_LIST_STYLE", loc,
                    f"ControlListBox.list_style is {ctrl.list_style!r}, expected 1 (full list) or 2 (drop-down).",
                    "Set list_style to 1 or 2.",
                )

        # Control event procedures (Click, MouseDown, MouseUp, EnterKeyPressed, Setup, etc.)
        seen_ev_procs: set[str] = set()
        for pi, pr in enumerate(ctrl.procedures):
            ploc = f"{loc}.{pr.defined_name or f'procedures[{pi}]'}"
            _k, nm, _pc, _fwd, toks, _ifwds = _validate_code_block(pr, ploc, is_control_event=True)
            if toks:
                all_code_tokens.append((ploc, toks))
            if nm:
                uk = nm.upper()
                if uk in seen_ev_procs:
                    report.add(
                        "error", "DUPLICATE_EVENT_PROC", ploc,
                        f"Duplicate event procedure {nm!r} on control {loc}.",
                        f"Remove one of the duplicate '{nm}' entries from {loc}.procedures.",
                    )
                seen_ev_procs.add(uk)

        # Plate-specific validation (child count, sibling names, defined_data, forwards/implementations)
        if isinstance(ctrl, ControlPlate):
            # 1) Child count sync — prevents "NextStorableInFile does not know how to construct a <data_count>"
            if ctrl.declared_child_count is not None and ctrl.declared_child_count != len(ctrl.children):
                old_cnt = ctrl.declared_child_count
                actual_cnt = len(ctrl.children)
                _fix_or_err(
                    "CHILD_COUNT_MISMATCH", loc,
                    f"Plate declared_child_count is {old_cnt}, but plate actually has {actual_cnt} child control(s) "
                    f"(causes 'NextStorableInFile does not know how to construct a {len(ctrl.defined_data)}' in Snap2Motion.exe).",
                    f"Set declared_child_count to {actual_cnt} (or null) on plate '{loc}'.",
                    lambda p=ctrl, n=actual_cnt: setattr(p, "declared_child_count", n),
                )

            members: set[str] = set(_BUILTIN_PLATE_MEMBERS)
            members.update(seen_ev_procs)

            # 2) Validate child controls & detect duplicate sibling names
            seen_children: set[str] = set()
            for ch in ctrl.children:
                if ch.name:
                    uk = ch.name.upper()
                    if uk in seen_children:
                        report.add(
                            "error", "DUPLICATE_CHILD_CONTROL", f"{loc}.{ch.name}",
                            f"Duplicate child control name {ch.name!r} inside plate {loc}.",
                            f"Rename or remove one of the duplicate '{ch.name}' controls in {loc}.children.",
                        )
                    seen_children.add(uk)
                    members.add(uk)
                _validate_control(ch, loc)

            # 3) Validate defined_data (vars, consts, types, procedures, functions, forward decls)
            seen_vars_consts: set[str] = set()
            forwards_map: dict[str, tuple[str, int, str]] = {}   # UPPER name -> (kind, param_count, loc)
            impls_map: dict[str, tuple[str, int, str]] = {}      # UPPER name -> (kind, param_count, loc)

            for di, item in enumerate(ctrl.defined_data):
                if isinstance(item, UserVariable):
                    vloc = f"{loc}.{item.name or f'defined_data[{di}]'}"
                    if not item.name or not _PASCAL_IDENT_RE.match(item.name):
                        report.add(
                            "error", "INVALID_VAR_NAME", vloc,
                            f"Variable name {item.name!r} is not a valid Douloi Pascal identifier.",
                            "Use letters, digits, and underscores starting with a letter or underscore.",
                        )
                    else:
                        uk = item.name.upper()
                        if uk in seen_vars_consts:
                            report.add(
                                "error", "DUPLICATE_VARIABLE", vloc,
                                f"Duplicate variable/constant {item.name!r} in plate {loc}.",
                                f"Rename or remove the duplicate '{item.name}' in {loc}.defined_data.",
                            )
                        seen_vars_consts.add(uk)
                        members.add(uk)
                    if not item.var_type or not item.var_type.strip():
                        report.add(
                            "error", "EMPTY_VAR_TYPE", vloc,
                            f"Variable {item.name!r} has an empty var_type.",
                            "Set var_type to a valid Douloi Pascal type (e.g. 'Number', 'Boolean', 'longint', 'double').",
                        )
                    if item.flag_2:  # IsArray
                        try:
                            ub = int(str(item.initial_value).strip())
                            lb = int(item.param_1)
                            if ub < lb:
                                report.add(
                                    "error", "INVALID_ARRAY_BOUNDS", vloc,
                                    f"Array {item.name!r} has lower bound {lb} > upper bound {ub}.",
                                    f"Set param_1 (lower bound) <= initial_value (upper bound).",
                                )
                        except ValueError:
                            pass  # Symbolic constant upper bound (e.g., 'MaxSlots') is valid
                    if "{reference}" not in (item.reference_suffix or ""):
                        _fix_or_err(
                            "BAD_REFERENCE_SUFFIX", vloc,
                            "Variable missing '{reference}' suffix.",
                            "Set reference_suffix to ' {reference}'.",
                            lambda v=item: setattr(v, "reference_suffix", " {reference}"),
                        )

                elif isinstance(item, UserConstant):
                    cloc = f"{loc}.{item.name or f'defined_data[{di}]'}"
                    if not item.name or not _PASCAL_IDENT_RE.match(item.name):
                        report.add(
                            "error", "INVALID_CONST_NAME", cloc,
                            f"Constant name {item.name!r} is not a valid Douloi Pascal identifier.",
                            "Use letters, digits, and underscores starting with a letter or underscore.",
                        )
                    else:
                        uk = item.name.upper()
                        if uk in seen_vars_consts:
                            report.add(
                                "error", "DUPLICATE_CONSTANT", cloc,
                                f"Duplicate variable/constant {item.name!r} in plate {loc}.",
                                f"Rename or remove the duplicate '{item.name}' in {loc}.defined_data.",
                            )
                        seen_vars_consts.add(uk)
                        members.add(uk)
                    if not str(item.value).strip():
                        report.add(
                            "error", "EMPTY_CONST_VALUE", cloc,
                            f"Constant {item.name!r} has an empty value.",
                            "Provide a valid constant expression.",
                        )

                elif isinstance(item, UserCodeBlock):
                    ploc = f"{loc}.{item.defined_name or f'defined_data[{di}]'}"
                    hdr_kind, hdr_name, pcount, is_fwd, toks, inner_fwds = _validate_code_block(item, ploc)
                    if toks:
                        all_code_tokens.append((ploc, toks))
                    if hdr_name:
                        uk = hdr_name.upper()
                        members.add(uk)
                        if hdr_kind in ("PROCEDURE", "FUNCTION"):
                            if is_fwd:
                                forwards_map[uk] = (hdr_kind, pcount, ploc)
                            else:
                                if uk in impls_map:
                                    report.add(
                                        "error", "DUPLICATE_PROCEDURE", ploc,
                                        f"Duplicate {hdr_kind.lower()} implementation {hdr_name!r} in plate {loc} "
                                        f"(already defined at {impls_map[uk][2]}).",
                                        f"Rename or remove one of the duplicate '{hdr_name}' definitions in {loc}.defined_data.",
                                    )
                                else:
                                    impls_map[uk] = (hdr_kind, pcount, ploc)
                    for fk, fnm, fpc, fln in inner_fwds:
                        forwards_map[fnm.upper()] = (fk, fpc, f"{ploc} (line {fln})")

                elif isinstance(item, UserIncludeFile):
                    if not item.path or not item.path.strip():
                        report.add(
                            "error", "EMPTY_INCLUDE_PATH", f"{loc}.defined_data[{di}]",
                            "TUserIncludeFile has an empty file path.",
                            "Specify a valid .inc/.enc filename or remove this include entry.",
                        )

            # 4) Verify every `forward;` declaration on this plate has a matching implementation
            for fwd_key, (fkind, fpcount, floc) in forwards_map.items():
                impl = impls_map.get(fwd_key)
                if impl is None:
                    report.add(
                        "error", "ORPHAN_FORWARD_DECL", floc,
                        f"Forward declaration '{fkind.lower()} {fwd_key}' has no matching implementation in plate {loc}.",
                        f"Add a matching '{fkind.lower()} {fwd_key}' implementation body in {loc}.defined_data, "
                        f"or remove the unused forward declaration.",
                    )
                else:
                    ikind, ipcount, iloc = impl
                    if ikind != fkind:
                        report.add(
                            "error", "FORWARD_KIND_MISMATCH", floc,
                            f"Forward declaration is a {fkind.lower()} but implementation at {iloc} is a {ikind.lower()}.",
                            "Ensure both the forward declaration and implementation use the same keyword (procedure vs function).",
                        )
                    elif ipcount != fpcount:
                        report.add(
                            "error", "FORWARD_PARAM_MISMATCH", floc,
                            f"Forward declaration expects {fpcount} parameter(s), but implementation at {iloc} has {ipcount}.",
                            "Match the parameter list between the forward declaration and its implementation.",
                        )

            # Also include graphical block procedure names as valid plate members
            for bitem in ctrl.block_stream:
                if isinstance(bitem, BlockNode) and bitem.class_name in ("TBlock_H", "TBlock_Procedure"):
                    for fld in bitem.fields:
                        vals = list(fld.properties.values()) if getattr(fld, "properties", None) else []
                        if vals:
                            cand = strip_syntax_sugar(str(vals[-1]).strip())
                            if cand:
                                members.add(cand.upper())

            plate_members[loc.upper()] = members
            plate_by_short_name.setdefault(ctrl.name.upper(), []).append(loc.upper())

    for root_ctrl in project.controls:
        _validate_control(root_ctrl, "")

    # 6. Scan code blocks for dangling references to removed controls/members (e.g., Main.RemovedEditor)
    ref_severity = "error" if strict_refs else "warning"
    for code_loc, toks in all_code_tokens:
        nt = len(toks)
        i = 0
        while i + 2 < nt:
            if toks[i][0] == "IDENT" and toks[i + 1][1] == "." and toks[i + 2][0] == "IDENT":
                # Follow dotted chain starting from `Main` (e.g., Main.SubPlate.MissingCtrl)
                if toks[i][1].upper() == "MAIN":
                    chain = [toks[i][1]]
                    line_no = toks[i][2]
                    j = i + 1
                    while j + 1 < nt and toks[j][1] == "." and toks[j + 1][0] == "IDENT":
                        chain.append(toks[j + 1][1])
                        j += 2
                    # Walk prefix plates in the chain
                    cur_plate = "MAIN"
                    for step_idx in range(1, len(chain)):
                        member_raw = chain[step_idx]
                        member_up = member_raw.upper()
                        known_members = plate_members.get(cur_plate)
                        if known_members is None:
                            break
                        if member_up not in known_members:
                            report.add(
                                ref_severity, "DANGLING_MEMBER_REF", f"{code_loc} (line {line_no})",
                                f"Reference to '{'.'.join(chain[:step_idx + 1])}' targets member '{member_raw}', "
                                f"which does not exist on plate '{cur_plate}'.",
                                f"Update or remove the reference in {code_loc}, or re-add '{member_raw}' to '{cur_plate}'.",
                            )
                            break
                        next_plate = f"{cur_plate}.{member_up}"
                        if next_plate in plate_members:
                            cur_plate = next_plate
                        else:
                            break
                    i = j
                    continue
            i += 1

    return report


