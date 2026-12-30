"""Heuristic .DSM project trimmer / code-size optimizer for Snap2Motion projects.

Safely shrinks compiled Flash/SRAM code size, Data RAM usage, and .DSM file size
without altering observable runtime behavior, using conservative static analysis:

1. **Empty Control Event Stub Elimination**:
   Removes empty `MouseDown`/`MouseUp` stubs on `TControlButton` controls (which
   Snap2Motion legitimately supports as 1-procedure Click-only records). In
   `aggressive` mode, also removes unreferenced empty `Click`/`EnterKeyPressed`/
   `DoubleClick` stubs on buttons/editors/listboxes. Never removes `TControlPlate`
   lifecycle handlers (`Setup`, `CanClose`, etc.).

2. **Reachability-Based Dead Procedure/Function Elimination (DCE)**:
   Builds a conservative call/reference graph rooted at all control event handlers,
   Snap2Motion lifecycle hooks (`Setup`, `AutoSetup`, `AutoUpdateDisplay`,
   `AutoStart`, `AutoStartLast`, `AutoInitialize`, `CanClose`, `OnEventActions_*`,
   etc.), and all graphical `BlockNode` references. Unreachable `TUserProcedure` /
   `TUserFunction` definitions (and their matching `forward;` declarations) are
   safely pruned in a fixed-point pass.

3. **Dead Variable (& Optional Dead Constant) Elimination**:
   Removes `TUserVariable` records (and `TUserConstant` records in `aggressive`
   mode) that have zero references across all live code blocks, `TUserType`
   definitions, array bounds, and graphical blocks.

4. **Repeated Call-Pair Factoring & Redundant Call Simplification**:
   Detects consecutive statement pairs of the form
   `<lhs> := <KnownReader>(<args>); <AdvanceProc>(<args>);` repeating >= N times
   in a procedure (e.g., `FileReadDouble(BlockFile1); FileAdvanceToNextLine(BlockFile1);`)
   and factors them into a compact helper function on the owning plate.
   Also simplifies `Delay(round(<int>))` -> `Delay(<int>)`.

5. **Optional Non-Directive Comment & Blank-Line Stripping** (`strip_comments` / `aggressive`):
   Strips `{ ... }`, `(* ... *)`, and `// ...` comments while strictly preserving
   all `{$...}` compiler directives and `'...'` string literals.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import Any

from .ast import DouloiProject

# Snap2Motion runtime / lifecycle hooks that must always be treated as live roots
_LIFECYCLE_ROOT_NAMES: frozenset[str] = frozenset({
    "SETUP",
    "CANCLOSE",
    "AUTOSETUP",
    "AUTOINITIALIZE",
    "AUTOUPDATEDISPLAY",
    "AUTOSTART",
    "AUTOSTARTLAST",
    "WAITFOROTHERAUTOSTARTSTOFINISH",
    "AUTOSTARTALL",
    "FLASHAUTOSTARTALL",
    "SOFTWARESTOP",
    "ONEVENTDISPATCHER",
    "MOUSEDOWN",
    "MOUSEDRAG",
    "MOUSEUP",
    "DOUBLECLICKLEFT",
    "BEGINDRAG",
    "DRAG",
    "ENDDRAG",
})

# Variables never pruned even if only touched by compiler/runtime conventions
_PROTECTED_VAR_NAMES: frozenset[str] = frozenset({
    "COMPILETOFLASH",
    "MAXPERSISTENTWORDS",
    "MAXPERSISTENTLONGINTS",
    "MAXPERSISTENTDOUBLES",
    "NAMEDVARIABLES",
})

# Known scalar reader functions eligible for automatic call-pair factoring
_KNOWN_READER_TYPES: dict[str, str] = {
    "FILEREADDOUBLE": "double",
    "EDITORREADLNDOUBLE": "double",
    "FILEREADLONGINT": "longint",
    "EDITORREADLNLONGINT": "longint",
    "FILEREADSINGLE": "single",
    "FILEREADINTEGER": "integer",
    "FILEREADBOOLEAN": "Boolean",
}

_DELAY_ROUND_INT_RE = re.compile(
    r"\bDelay\s*\(\s*round\s*\(\s*(\d+)\s*\)\s*\)",
    re.IGNORECASE,
)

_CALL_PAIR_RE = re.compile(
    r"(?P<indent>[ \t]*)(?P<lhs>[A-Za-z_][A-Za-z0-9_.]*)\s*:=\s*"
    r"(?P<fn>[A-Za-z_][A-Za-z0-9_]*)\(\s*(?P<arg>[A-Za-z_][A-Za-z0-9_.]*)\s*\)\s*;\s*\n"
    r"[ \t]*(?P<next_fn>[A-Za-z_][A-Za-z0-9_]*)\(\s*(?P<next_arg>[A-Za-z_][A-Za-z0-9_.]*)\s*\)\s*;",
    re.IGNORECASE,
)


@dataclass
class TrimOptions:
    """Configuration flags controlling which trimming heuristics run."""

    strip_empty_stubs: bool = True
    eliminate_dead_procs: bool = True
    eliminate_dead_vars: bool = True
    eliminate_dead_consts: bool = False
    factor_call_pairs: bool = True
    min_pair_occurrences: int = 6
    simplify_delay_round: bool = True
    strip_comments: bool = False
    aggressive: bool = False
    keep_symbols: set[str] = field(default_factory=set)

    def resolved(self) -> TrimOptions:
        """Return a normalized copy with `aggressive` presets expanded."""
        if not self.aggressive:
            return self
        return TrimOptions(
            strip_empty_stubs=self.strip_empty_stubs,
            eliminate_dead_procs=self.eliminate_dead_procs,
            eliminate_dead_vars=self.eliminate_dead_vars,
            eliminate_dead_consts=True,
            factor_call_pairs=self.factor_call_pairs,
            min_pair_occurrences=min(self.min_pair_occurrences, 4),
            simplify_delay_round=self.simplify_delay_round,
            strip_comments=True,
            aggressive=True,
            keep_symbols=set(self.keep_symbols),
        )


@dataclass
class CompiledSizeSnapshot:
    """Compiled binary size measurements for before/after comparison."""

    target: str
    compile_to_flash: bool
    data_used: int
    sram_code_used: int
    flash_code_used: int
    labels: int


@dataclass
class TrimReport:
    """Detailed summary of every optimization applied by `trim_project`."""

    removed_empty_stubs: list[str] = field(default_factory=list)
    removed_dead_procs: list[str] = field(default_factory=list)
    removed_dead_vars: list[str] = field(default_factory=list)
    removed_dead_consts: list[str] = field(default_factory=list)
    factored_helpers: list[tuple[str, int]] = field(default_factory=list)
    simplified_delay_calls: int = 0
    stripped_comment_chars: int = 0
    dsm_bytes_before: int = 0
    dsm_bytes_after: int = 0
    dsm_lines_before: int = 0
    dsm_lines_after: int = 0
    size_before: CompiledSizeSnapshot | None = None
    size_after: CompiledSizeSnapshot | None = None

    @property
    def total_changes(self) -> int:
        return (
            len(self.removed_empty_stubs)
            + len(self.removed_dead_procs)
            + len(self.removed_dead_vars)
            + len(self.removed_dead_consts)
            + len(self.factored_helpers)
            + self.simplified_delay_calls
            + (1 if self.stripped_comment_chars > 0 else 0)
        )

    def format(self, *, verbose: bool = False) -> str:
        lines = [
            "=== DSM Trim Summary ===",
            f"  Empty event stubs removed : {len(self.removed_empty_stubs)}",
            f"  Dead procedures removed   : {len(self.removed_dead_procs)}",
            f"  Dead variables removed    : {len(self.removed_dead_vars)}",
            f"  Dead constants removed    : {len(self.removed_dead_consts)}",
            f"  Call-pair helpers factored: {len(self.factored_helpers)}"
            + (
                f" ({sum(cnt for _, cnt in self.factored_helpers)} pairs)"
                if self.factored_helpers
                else ""
            ),
            f"  Delay(round(N)) simplified: {self.simplified_delay_calls}",
        ]
        if self.stripped_comment_chars:
            lines.append(f"  Comments/whitespace cut   : {self.stripped_comment_chars:,} chars")
        if self.dsm_bytes_before:
            delta_b = self.dsm_bytes_before - self.dsm_bytes_after
            delta_l = self.dsm_lines_before - self.dsm_lines_after
            lines.append(
                f"  .DSM file size            : {self.dsm_bytes_before:,} B -> {self.dsm_bytes_after:,} B "
                f"({delta_b:+,} B saved, {delta_l:+,} lines)"
            )
        if self.size_before and self.size_after:
            b, a = self.size_before, self.size_after
            lines.append(f"  Compiled ({b.target}, flash={b.compile_to_flash}):")
            lines.append(
                f"    Data RAM   : {b.data_used:,} B -> {a.data_used:,} B "
                f"({b.data_used - a.data_used:+,} B saved)"
            )
            lines.append(
                f"    SRAM Code  : {b.sram_code_used:,} B -> {a.sram_code_used:,} B "
                f"({b.sram_code_used - a.sram_code_used:+,} B saved)"
            )
            if b.flash_code_used or a.flash_code_used:
                lines.append(
                    f"    Flash Code : {b.flash_code_used:,} B -> {a.flash_code_used:,} B "
                    f"({b.flash_code_used - a.flash_code_used:+,} B saved)"
                )
        if verbose:
            for label, items in (
                ("Removed dead procedures", self.removed_dead_procs),
                ("Removed dead variables", self.removed_dead_vars),
                ("Removed dead constants", self.removed_dead_consts),
                ("Removed empty stubs", self.removed_empty_stubs),
            ):
                if items:
                    lines.append(f"  {label}:")
                    for it in items:
                        lines.append(f"    - {it}")
            if self.factored_helpers:
                lines.append("  Factored helpers:")
                for hname, cnt in self.factored_helpers:
                    lines.append(f"    - {hname} ({cnt} occurrences)")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Internal Pascal Token & Reference Helpers
# ---------------------------------------------------------------------------

def _tokenize_code(source: str) -> list[tuple[str, str]]:
    """Lightweight Douloi Pascal tokenizer -> [(kind, text)] skipping comments & whitespace."""
    tokens: list[tuple[str, str]] = []
    n = len(source)
    i = 0
    while i < n:
        ch = source[i]
        if ch in " \t\r\n":
            i += 1
            continue
        if ch == "/" and i + 1 < n and source[i + 1] == "/":
            nl = source.find("\n", i + 2)
            if nl == -1:
                break
            i = nl + 1
            continue
        if ch == "{":
            end = source.find("}", i + 1)
            if end == -1:
                break
            # Preserve symbols referenced inside {$IFDEF Foo} / {$IFNDEF Foo} / {$IF Foo = 1}
            if i + 1 < n and source[i + 1] == "$":
                inner = source[i + 2 : end].strip()
                parts = re.findall(r"[A-Za-z_][A-Za-z0-9_]*", inner)
                if parts and parts[0].upper() in ("IFDEF", "IFNDEF", "IF", "ELSEIF"):
                    for sym in parts[1:]:
                        tokens.append(("IDENT", sym))
            i = end + 1
            continue
        if ch == "(" and i + 1 < n and source[i + 1] == "*":
            end = source.find("*)", i + 2)
            if end == -1:
                break
            i = end + 2
            continue
        if ch == "'":
            j = i + 1
            while j < n:
                if source[j] == "\n":
                    break
                if source[j] == "'":
                    if j + 1 < n and source[j + 1] == "'":
                        j += 2
                        continue
                    j += 1
                    break
                j += 1
            tokens.append(("STR", source[i:j]))
            i = j
            continue
        if ch.isalpha() or ch == "_":
            j = i + 1
            while j < n and (source[j].isalnum() or source[j] == "_"):
                j += 1
            tokens.append(("IDENT", source[i:j]))
            i = j
            continue
        if ch.isdigit() or (ch == "$" and i + 1 < n and source[i + 1] in "0123456789abcdefABCDEF"):
            j = i + 1
            while j < n and (source[j].isalnum() or source[j] == "."):
                j += 1
            tokens.append(("NUM", source[i:j]))
            i = j
            continue
        tokens.append(("SYM", ch))
        i += 1
    return tokens


def _extract_body_references(source: str) -> tuple[set[str], set[str]]:
    """Extract (qualified_chains_upper, unqualified_idents_upper) referenced in a code block.

    Skips the leading `procedure|function <Name>` header name itself so a procedure
    does not self-reference via its own declaration line (recursive calls in the
    body ARE still captured).
    """
    tokens = _tokenize_code(source)
    n = len(tokens)
    start = 0
    # Skip `procedure|function <Name>(...) [: RetType];` header up to first `;` after params
    if n >= 2 and tokens[0][0] == "IDENT" and tokens[0][1].upper() in ("PROCEDURE", "FUNCTION"):
        i = 2
        # Skip dotted method name if present
        while i + 1 < n and tokens[i][1] == "." and tokens[i + 1][0] == "IDENT":
            i += 2
        depth = 0
        while i < n:
            if tokens[i][1] == "(":
                depth += 1
            elif tokens[i][1] == ")":
                depth = max(0, depth - 1)
            elif tokens[i][1] == ";" and depth == 0:
                start = i + 1
                break
            i += 1
        # Keep parameter types & return types referenced in header!
        header_toks = tokens[2:start]
    else:
        header_toks = []

    qualified: set[str] = set()
    unqualified: set[str] = set()

    for tok_slice in (header_toks, tokens[start:]):
        m = len(tok_slice)
        i = 0
        while i < m:
            if tok_slice[i][0] == "IDENT":
                chain = [tok_slice[i][1].upper()]
                j = i + 1
                while j + 1 < m and tok_slice[j][1] == "." and tok_slice[j + 1][0] == "IDENT":
                    chain.append(tok_slice[j + 1][1].upper())
                    j += 2
                if len(chain) > 1:
                    # Record full chain and every prefix chain (e.g. MAIN.CONFIGP.RESETCONFIGS & MAIN.CONFIGP)
                    for k in range(2, len(chain) + 1):
                        qualified.add(".".join(chain[:k]))
                    # Root identifier of the chain is itself referenced unqualified (e.g. `GrabWaferP` or `Main`)
                    unqualified.add(chain[0])
                else:
                    unqualified.add(chain[0])
                i = j
            else:
                i += 1

    return qualified, unqualified


def _is_empty_event_stub(source: str, expected_name: str) -> bool:
    """Return True iff `source` is strictly an empty `procedure <expected_name>; begin end;` stub."""
    tokens = _tokenize_code(source)
    up = [(k, t.upper()) for k, t in tokens]
    return up == [
        ("IDENT", "PROCEDURE"),
        ("IDENT", expected_name.upper()),
        ("SYM", ";"),
        ("IDENT", "BEGIN"),
        ("IDENT", "END"),
        ("SYM", ";"),
    ]


def _is_forward_decl(source: str) -> bool:
    """Return True iff the code block is a `procedure/function ...; forward;` stub."""
    tokens = _tokenize_code(source)
    n = len(tokens)
    if n < 4 or tokens[0][0] != "IDENT" or tokens[0][1].upper() not in ("PROCEDURE", "FUNCTION"):
        return False
    depth = 0
    i = 2
    while i < n:
        if tokens[i][1] == "(":
            depth += 1
        elif tokens[i][1] == ")":
            depth = max(0, depth - 1)
        elif tokens[i][1] == ";" and depth == 0:
            return i + 1 < n and tokens[i + 1][0] == "IDENT" and tokens[i + 1][1].upper() == "FORWARD"
        i += 1
    return False


def _strip_pascal_comments(source: str) -> str:
    """Strip non-directive comments and collapse blank lines while preserving `{$...}` directives."""
    out: list[str] = []
    n = len(source)
    i = 0
    while i < n:
        ch = source[i]
        # String literal: copy verbatim
        if ch == "'":
            j = i + 1
            while j < n:
                if source[j] == "\n":
                    break
                if source[j] == "'":
                    if j + 1 < n and source[j + 1] == "'":
                        j += 2
                        continue
                    j += 1
                    break
                j += 1
            out.append(source[i:j])
            i = j
            continue
        # // comment -> strip to end of line
        if ch == "/" and i + 1 < n and source[i + 1] == "/":
            nl = source.find("\n", i + 2)
            if nl == -1:
                break
            i = nl
            continue
        # { ... } comment -> keep ONLY if compiler directive `{$...}`
        if ch == "{":
            end = source.find("}", i + 1)
            if end == -1:
                out.append(source[i:])
                break
            if i + 1 < n and source[i + 1] == "$":
                out.append(source[i : end + 1])
            i = end + 1
            continue
        # (* ... *) comment -> strip
        if ch == "(" and i + 1 < n and source[i + 1] == "*":
            end = source.find("*)", i + 2)
            if end == -1:
                out.append(source[i:])
                break
            i = end + 2
            continue
        out.append(ch)
        i += 1

    cleaned_lines = [ln.rstrip() for ln in "".join(out).splitlines() if ln.strip()]
    return "\n".join(cleaned_lines)


def _collect_graphical_references(project: DouloiProject) -> tuple[set[str], set[str], set[int]]:
    """Collect (qualified_upper, unqualified_upper, ref_links) from all graphical BlockNodes."""
    qualified: set[str] = set()
    unqualified: set[str] = set()
    ref_links: set[int] = set()

    for node in project.iter_graphical_blocks():
        if getattr(node, "reference_link", 0):
            ref_links.add(int(node.reference_link))
        for fld in getattr(node, "fields", ()):
            for val in (getattr(fld, "properties", None) or {}).values():
                text = str(val)
                if not text:
                    continue
                for m in re.finditer(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*", text):
                    tok = m.group(0).upper()
                    if "." in tok:
                        parts = tok.split(".")
                        for k in range(2, len(parts) + 1):
                            qualified.add(".".join(parts[:k]))
                        for part in parts:
                            unqualified.add(part)
                    else:
                        unqualified.add(tok)
    return qualified, unqualified, ref_links


def _is_plate(obj: Any) -> bool:
    return getattr(obj, "class_name", "") == "TControlPlate"


def _is_button(obj: Any) -> bool:
    return getattr(obj, "class_name", "") == "TControlButton"


def _is_editor(obj: Any) -> bool:
    return getattr(obj, "class_name", "") == "TControlEditor"


def _is_listbox(obj: Any) -> bool:
    return getattr(obj, "class_name", "") == "TControlListBox"


def _is_code_block(obj: Any) -> bool:
    return hasattr(obj, "source_code") and hasattr(obj, "defined_name")


def _is_user_var(obj: Any) -> bool:
    return getattr(obj, "class_name", "") == "TUserVariable"


def _is_user_const(obj: Any) -> bool:
    return getattr(obj, "class_name", "") == "TUserConstant"


def _collect_all_code_blocks(project: DouloiProject) -> list[tuple[str, Any, Any, bool]]:
    """Return [(plate_path, owner_ctrl, UserCodeBlock, is_control_event)] across the project."""
    items: list[tuple[str, Any, Any, bool]] = []

    def _walk(ctrl: Any, parent_path: str) -> None:
        cur_path = f"{parent_path}.{ctrl.name}" if parent_path else ctrl.name
        plate_path = cur_path if _is_plate(ctrl) else parent_path
        for pr in getattr(ctrl, "procedures", ()):
            if _is_code_block(pr):
                items.append((cur_path, ctrl, pr, True))
        if _is_plate(ctrl):
            for d in ctrl.defined_data:
                if _is_code_block(d):
                    items.append((plate_path, ctrl, d, False))
            for ch in ctrl.children:
                _walk(ch, cur_path)

    for root_ctrl in project.controls:
        _walk(root_ctrl, "")
    return items


# ---------------------------------------------------------------------------
# Individual Trimming Passes
# ---------------------------------------------------------------------------

def _pass_strip_empty_stubs(
    project: DouloiProject,
    opts: TrimOptions,
    report: TrimReport,
) -> None:
    # Gather all references across the whole project so we never strip a referenced stub
    all_qual, all_unqual, _ = _collect_graphical_references(project)
    for _loc, _owner, blk, _is_ev in _collect_all_code_blocks(project):
        q, u = _extract_body_references(blk.source_code)
        all_qual.update(q)
        all_unqual.update(u)

    keep_up = {s.upper() for s in opts.keep_symbols}

    def _walk(ctrls: list[Any], parent_path: str) -> None:
        for ch in ctrls:
            cur_path = f"{parent_path}.{ch.name}" if parent_path else ch.name
            if _is_plate(ch):
                _walk(ch.children, cur_path)
                continue

            if _is_button(ch):
                candidates = {"MOUSEDOWN", "MOUSEUP"}
                if opts.aggressive:
                    candidates.add("CLICK")
            elif opts.aggressive and _is_editor(ch):
                candidates = {"ENTERKEYPRESSED"}
            elif opts.aggressive and _is_listbox(ch):
                candidates = {"DOUBLECLICK"}
            else:
                continue

            kept = []
            for pr in getattr(ch, "procedures", ()):
                p_up = (pr.defined_name or "").upper()
                full_up = f"{cur_path}.{pr.defined_name}".upper()
                if (
                    p_up in candidates
                    and full_up not in all_qual
                    and full_up not in keep_up
                    and _is_empty_event_stub(pr.source_code, pr.defined_name)
                ):
                    report.removed_empty_stubs.append(f"{cur_path}.{pr.defined_name}")
                    continue
                kept.append(pr)
            ch.procedures = kept

    _walk(project.controls, "")


def _pass_eliminate_dead_procedures(
    project: DouloiProject,
    opts: TrimOptions,
    report: TrimReport,
) -> None:
    # 1. Index all ControlPlates and their defined_data procedures/functions
    plate_by_path: dict[str, Any] = {}
    plate_orig_path: dict[str, str] = {}
    plate_ancestors: dict[str, list[str]] = {}
    # Map UPPER full path (e.g. MAIN.CONFIGP.RESETCONFIGS) -> list of UserCodeBlock indices
    defined_procs: dict[str, tuple[str, str, list[Any]]] = {}  # full_up -> (plate_path_up, proc_name_up, [blks])
    procs_by_short: dict[str, list[str]] = {}                  # proc_name_up -> [full_up, ...]
    plates_by_short: dict[str, list[str]] = {}                 # plate_short_up -> [plate_path_up, ...]

    def _index_plates(ctrl: Any, parent_path: str, ancestors: list[str]) -> None:
        if not _is_plate(ctrl):
            return
        cur_path = f"{parent_path}.{ctrl.name}" if parent_path else ctrl.name
        cur_up = cur_path.upper()
        plate_by_path[cur_up] = ctrl
        plate_orig_path[cur_up] = cur_path
        chain = [cur_up, *ancestors]
        plate_ancestors[cur_up] = chain
        plates_by_short.setdefault(ctrl.name.upper(), []).append(cur_up)

        for d in ctrl.defined_data:
            if not _is_code_block(d):
                continue
            if d.class_name not in ("TUserProcedure", "TUserFunction"):
                continue
            pname = (d.defined_name or "").strip()
            if not pname or "." in pname:
                # Never prune dotted OOP type methods (`TMyObj.Method`) — treated as live
                continue
            p_up = pname.upper()
            full_up = f"{cur_up}.{p_up}"
            if full_up not in defined_procs:
                defined_procs[full_up] = (cur_up, p_up, [])
                procs_by_short.setdefault(p_up, []).append(full_up)
            defined_procs[full_up][2].append(d)

        for ch in ctrl.children:
            _index_plates(ch, cur_path, chain)

    for root_ctrl in project.controls:
        _index_plates(root_ctrl, "", [])

    if not defined_procs:
        return

    # 2. Helper to resolve references found inside a block owned by `caller_plate_up`
    def _resolve_targets(caller_plate_up: str, qual: set[str], unqual: set[str]) -> set[str]:
        hits: set[str] = set()
        # Direct qualified matches: exact full path OR suffix match `<ParentShort>.<Proc>`
        for q in qual:
            if q in defined_procs:
                hits.add(q)
                continue
            parts = q.split(".")
            proc_part = parts[-1]
            cands = procs_by_short.get(proc_part)
            if not cands:
                continue
            prefix_suffix = "." + ".".join(parts)
            for cand in cands:
                if cand == q or cand.endswith(prefix_suffix):
                    hits.add(cand)
        # Unqualified matches: walk caller's plate hierarchy (self -> parent -> ... -> Main)
        anc_chain = plate_ancestors.get(caller_plate_up, [caller_plate_up])
        for u in unqual:
            cands = procs_by_short.get(u)
            if not cands:
                continue
            matched_in_scope = False
            for anc in anc_chain:
                cand = f"{anc}.{u}"
                if cand in defined_procs:
                    hits.add(cand)
                    matched_in_scope = True
                    break
            if not matched_in_scope and not caller_plate_up:
                # Graphical/global reference with unknown plate scope: keep all matching short names
                hits.update(cands)
        return hits

    # 3. Seed BFS worklist from all root-live code sources
    live: set[str] = set()
    worklist: list[tuple[str, str]] = []  # (caller_plate_up, source_code)
    keep_up = {s.upper() for s in opts.keep_symbols}

    # 3a. Graphical blocks
    gq, gu, _ = _collect_graphical_references(project)
    for target in _resolve_targets("", gq, gu):
        if target not in live:
            live.add(target)
            for blk in defined_procs[target][2]:
                worklist.append((defined_procs[target][0], blk.source_code))

    # 3b. Control event handlers, TUserType blocks, dotted OOP methods, lifecycle hooks, user keep_symbols
    for loc, owner, blk, is_ev in _collect_all_code_blocks(project):
        if is_ev:
            # Determine owning plate path (for a plate event `Main.Setup`, plate is `Main`;
            # for a child control `Main.Btn.Click`, plate is `Main`)
            parts = loc.upper().split(".")
            owner_plate_up = loc.upper() if _is_plate(owner) else ".".join(parts[:-1])
            worklist.append((owner_plate_up, blk.source_code))
        else:
            plate_up = loc.upper()
            pname = (blk.defined_name or "").strip()
            p_up = pname.upper()
            full_up = f"{plate_up}.{p_up}"
            is_root = (
                blk.class_name == "TUserType"
                or "." in pname
                or p_up in _LIFECYCLE_ROOT_NAMES
                or p_up.startswith("ONEVENTACTIONS_")
                or p_up in keep_up
                or full_up in keep_up
            )
            if is_root:
                if full_up in defined_procs and full_up not in live:
                    live.add(full_up)
                worklist.append((plate_up, blk.source_code))

    # 4. Fixed-point BFS
    while worklist:
        caller_plate_up, src = worklist.pop()
        q, u = _extract_body_references(src)
        for target in _resolve_targets(caller_plate_up, q, u):
            if target not in live:
                live.add(target)
                for blk in defined_procs[target][2]:
                    worklist.append((defined_procs[target][0], blk.source_code))

    # 5. Prune unreachable procedures/functions (and their forward declarations)
    dead_full = set(defined_procs.keys()) - live
    if not dead_full:
        return

    for plate_up, plate in plate_by_path.items():
        new_data = []
        for d in plate.defined_data:
            if _is_code_block(d) and d.class_name in ("TUserProcedure", "TUserFunction"):
                pname = (d.defined_name or "").strip()
                full_up = f"{plate_up}.{pname.upper()}"
                if full_up in dead_full:
                    if not _is_forward_decl(d.source_code):
                        report.removed_dead_procs.append(f"{plate_orig_path[plate_up]}.{pname}")
                    continue
            new_data.append(d)
        plate.defined_data = new_data

    # Make reported names match actual casing cleanly
    report.removed_dead_procs = sorted(set(report.removed_dead_procs))


def _pass_eliminate_dead_vars_and_consts(
    project: DouloiProject,
    opts: TrimOptions,
    report: TrimReport,
) -> None:
    gq, gu, g_refs = _collect_graphical_references(project)
    all_qual: set[str] = set(gq)
    all_unqual: set[str] = set(gu)

    # Scan all remaining code blocks (procedures, functions, types, control events)
    for _loc, _owner, blk, _is_ev in _collect_all_code_blocks(project):
        q, u = _extract_body_references(blk.source_code)
        all_qual.update(q)
        all_unqual.update(u)

    # Scan array upper bounds (`UserVariable.initial_value`) & `UserConstant.value` expressions
    def _scan_decl_exprs(ctrl: Any) -> None:
        if not _is_plate(ctrl):
            return
        for d in ctrl.defined_data:
            if _is_user_var(d) and d.flag_2 and d.initial_value:
                for m in re.finditer(r"[A-Za-z_][A-Za-z0-9_]*", str(d.initial_value)):
                    all_unqual.add(m.group(0).upper())
            elif _is_user_const(d) and d.value:
                for m in re.finditer(r"[A-Za-z_][A-Za-z0-9_]*", str(d.value)):
                    all_unqual.add(m.group(0).upper())
        for ch in ctrl.children:
            _scan_decl_exprs(ch)

    for root_ctrl in project.controls:
        _scan_decl_exprs(root_ctrl)

    # Collect every referenced short name (including tail of any qualified chain)
    all_referenced_names: set[str] = set(all_unqual)
    for q in all_qual:
        for seg in q.split("."):
            all_referenced_names.add(seg)

    keep_up = {s.upper() for s in opts.keep_symbols}

    def _prune_plate(ctrl: Any, parent_path: str) -> None:
        if not _is_plate(ctrl):
            return
        cur_path = f"{parent_path}.{ctrl.name}" if parent_path else ctrl.name
        new_data = []
        for d in ctrl.defined_data:
            if _is_user_var(d) and opts.eliminate_dead_vars:
                v_up = (d.name or "").upper()
                full_up = f"{cur_path}.{d.name}".upper()
                is_protected = (
                    not v_up
                    or v_up in _PROTECTED_VAR_NAMES
                    or v_up.endswith("LASTVALUE")
                    or v_up in keep_up
                    or full_up in keep_up
                    or (d.reference and d.reference in g_refs)
                    or v_up in all_referenced_names
                )
                if not is_protected:
                    report.removed_dead_vars.append(f"{cur_path}.{d.name}")
                    continue
            elif _is_user_const(d) and opts.eliminate_dead_consts:
                c_up = (d.name or "").upper()
                full_up = f"{cur_path}.{d.name}".upper()
                is_protected = (
                    not c_up
                    or c_up in _PROTECTED_VAR_NAMES
                    or c_up in keep_up
                    or full_up in keep_up
                    or (d.reference and d.reference in g_refs)
                    or c_up in all_referenced_names
                )
                if not is_protected:
                    report.removed_dead_consts.append(f"{cur_path}.{d.name}")
                    continue
            new_data.append(d)
        ctrl.defined_data = new_data
        for ch in ctrl.children:
            _prune_plate(ch, cur_path)

    for root_ctrl in project.controls:
        _prune_plate(root_ctrl, "")


def _pass_factor_call_pairs_and_simplify(
    project: DouloiProject,
    opts: TrimOptions,
    report: TrimReport,
) -> None:
    def _existing_names(plate: Any) -> set[str]:
        names = {ch.name.upper() for ch in plate.children}
        for d in plate.defined_data:
            nm = getattr(d, "name", "") or getattr(d, "defined_name", "")
            if nm:
                names.add(nm.upper())
        for pr in plate.procedures:
            if pr.defined_name:
                names.add(pr.defined_name.upper())
        return names

    def _walk(ctrl: Any, parent_path: str) -> None:
        cur_path = f"{parent_path}.{ctrl.name}" if parent_path else ctrl.name

        # 1. Simplify Delay(round(<int>)) -> Delay(<int>) on all code blocks
        if opts.simplify_delay_round:
            for pr in getattr(ctrl, "procedures", ()):
                if _is_code_block(pr):
                    new_src, cnt = _DELAY_ROUND_INT_RE.subn(r"Delay(\1)", pr.source_code)
                    if cnt:
                        pr.source_code = new_src
                        report.simplified_delay_calls += cnt

        if not _is_plate(ctrl):
            return

        if opts.simplify_delay_round:
            for d in ctrl.defined_data:
                if _is_code_block(d):
                    new_src, cnt = _DELAY_ROUND_INT_RE.subn(r"Delay(\1)", d.source_code)
                    if cnt:
                        d.source_code = new_src
                        report.simplified_delay_calls += cnt

        # 2. Factor repeated `lhs := Reader(arg); NextProc(arg);` pairs in plate procedures
        if opts.factor_call_pairs:
            used_names = _existing_names(ctrl)
            helper_seq = 1
            insertions: list[tuple[int, Any]] = []

            for idx, d in enumerate(ctrl.defined_data):
                if not _is_code_block(d) or d.class_name not in ("TUserProcedure", "TUserFunction"):
                    continue
                if _is_forward_decl(d.source_code):
                    continue

                counts: Counter[tuple[str, str, str, str]] = Counter()
                for m in _CALL_PAIR_RE.finditer(d.source_code):
                    fn_up = m.group("fn").upper()
                    if fn_up not in _KNOWN_READER_TYPES:
                        continue
                    key = (fn_up, m.group("arg").upper(), m.group("next_fn").upper(), m.group("next_arg").upper())
                    counts[key] += 1

                for (fn_up, arg_up, next_up, next_arg_up), cnt in counts.items():
                    if cnt < opts.min_pair_occurrences:
                        continue
                    # Pick a fresh helper function name on this plate
                    while f"_TRIMREAD{helper_seq}" in used_names:
                        helper_seq += 1
                    helper_name = f"_TrimRead{helper_seq}"
                    used_names.add(helper_name.upper())
                    helper_seq += 1

                    # Capture original casing from first match
                    first_m = next(
                        m for m in _CALL_PAIR_RE.finditer(d.source_code)
                        if (m.group("fn").upper(), m.group("arg").upper(), m.group("next_fn").upper(), m.group("next_arg").upper())
                        == (fn_up, arg_up, next_up, next_arg_up)
                    )
                    fn_raw = first_m.group("fn")
                    arg_raw = first_m.group("arg")
                    next_raw = first_m.group("next_fn")
                    next_arg_raw = first_m.group("next_arg")
                    ret_type = _KNOWN_READER_TYPES[fn_up]

                    def _repl(m: re.Match[str]) -> str:
                        if (
                            m.group("fn").upper() == fn_up
                            and m.group("arg").upper() == arg_up
                            and m.group("next_fn").upper() == next_up
                            and m.group("next_arg").upper() == next_arg_up
                        ):
                            return f"{m.group('indent')}{m.group('lhs')}:={helper_name};"
                        return m.group(0)

                    d.source_code = _CALL_PAIR_RE.sub(_repl, d.source_code)
                    helper_blk = type(d)(
                        class_name="TUserFunction",
                        reference=0,
                        reference_suffix=" {reference}",
                        pre_flag=True,
                        source_code=(
                            f"function {helper_name}:{ret_type};\n"
                            f"  var _v:{ret_type};\n"
                            f"  begin\n"
                            f"  _v:={fn_raw}({arg_raw});\n"
                            f"  {next_raw}({next_arg_raw});\n"
                            f"  {helper_name}:=_v;\n"
                            f"  end;"
                        ),
                        post_flag=True,
                        type_code_block="function",
                        defined_name=helper_name,
                    )
                    insertions.append((idx, helper_blk))
                    report.factored_helpers.append((f"{cur_path}.{helper_name}", cnt))

            # Insert synthesized helpers right before the procedures that call them (reverse index order)
            for ins_idx, helper_blk in reversed(insertions):
                ctrl.defined_data.insert(ins_idx, helper_blk)

        for ch in ctrl.children:
            _walk(ch, cur_path)

    for root_ctrl in project.controls:
        _walk(root_ctrl, "")


def _pass_strip_comments(project: DouloiProject, report: TrimReport) -> None:
    for _loc, _owner, blk, _is_ev in _collect_all_code_blocks(project):
        orig = blk.source_code
        cleaned = _strip_pascal_comments(orig)
        if cleaned and len(cleaned) < len(orig):
            report.stripped_comment_chars += len(orig) - len(cleaned)
            blk.source_code = cleaned


# ---------------------------------------------------------------------------
# Compiled Size Measurement & Public Entrypoint
# ---------------------------------------------------------------------------

def measure_compiled_size(
    project: DouloiProject,
    *,
    target: str = "oem-2t-512",
    compile_to_flash: bool = True,
    snap_dir: str | Path = r"C:\Program Files (x86)\Snap2Motion",
) -> CompiledSizeSnapshot:
    """Compile `project` in memory with the Python DouloiCompiler and return exact byte sizes."""
    from douloi_compiler import TARGET_PROFILES, DouloiCompiler, generate_project_pascal, resolve_extra_include_path

    profile = TARGET_PROFILES[target]
    std_dir = Path(snap_dir) / profile.standard_inc_dir
    search_dirs = [std_dir] if std_dir.is_dir() else []
    has_standard_inc = any((d / "standard.inc").is_file() for d in search_dirs)
    extra_inc = getattr(getattr(project, "footer", None), "extra_text", "").strip()
    resolved_extra = resolve_extra_include_path(extra_inc, search_dirs, std_dir=std_dir)
    gen = generate_project_pascal(
        project,
        profile,
        compile_to_flash=compile_to_flash,
        standard_inc_name="standard.inc" if has_standard_inc else "",
        include_extra_inc=(resolved_extra is not None),
        override_network_inc=str(resolved_extra) if resolved_extra is not None else None,
    )
    comp = DouloiCompiler(profile, search_dirs=search_dirs, emit_comments=False)
    comp.compile_source(gen.standard_aut, filename="standard.aut")
    comp.compile_source(gen.source_aut, filename="source.aut")
    res = comp.finalize()
    return CompiledSizeSnapshot(
        target=target,
        compile_to_flash=compile_to_flash,
        data_used=res.data_used,
        sram_code_used=res.sram_code_used,
        flash_code_used=res.flash_code_used,
        labels=len(res.label_addresses),
    )


def trim_project(
    project: DouloiProject,
    options: TrimOptions | None = None,
    *,
    measure_target: str | None = None,
    compile_to_flash: bool = True,
    snap_dir: str | Path = r"C:\Program Files (x86)\Snap2Motion",
) -> TrimReport:
    """Trim `project` in place using safe heuristics and return a `TrimReport`."""
    opts = (options or TrimOptions()).resolved()
    report = TrimReport()

    before_text = project.dumps(validate=False)
    report.dsm_bytes_before = len(before_text.encode("latin-1", errors="replace"))
    report.dsm_lines_before = len(before_text.splitlines())

    if measure_target:
        try:
            report.size_before = measure_compiled_size(
                project,
                target=measure_target,
                compile_to_flash=compile_to_flash,
                snap_dir=snap_dir,
            )
        except Exception:
            report.size_before = None

    if opts.strip_empty_stubs:
        _pass_strip_empty_stubs(project, opts, report)
    if opts.eliminate_dead_procs:
        _pass_eliminate_dead_procedures(project, opts, report)
    if opts.eliminate_dead_vars or opts.eliminate_dead_consts:
        _pass_eliminate_dead_vars_and_consts(project, opts, report)
    if opts.factor_call_pairs or opts.simplify_delay_round:
        _pass_factor_call_pairs_and_simplify(project, opts, report)
    if opts.strip_comments:
        _pass_strip_comments(project, report)

    after_text = project.dumps(validate=False)
    report.dsm_bytes_after = len(after_text.encode("latin-1", errors="replace"))
    report.dsm_lines_after = len(after_text.splitlines())

    if measure_target:
        try:
            report.size_after = measure_compiled_size(
                project,
                target=measure_target,
                compile_to_flash=compile_to_flash,
                snap_dir=snap_dir,
            )
        except Exception:
            report.size_after = None

    return report
