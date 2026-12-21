"""Git-friendly split/merge workspace (`project.json` + per-plate `code/*.pas`) for Snap2Motion projects."""
from __future__ import annotations

import json
from pathlib import Path
import re
from typing import TYPE_CHECKING

from .validator import DSMValidationError, ValidationReport

if TYPE_CHECKING:
    from dsm_decompiler import DouloiProject

# ---------------------------------------------------------------------------
# Split / Merge Git-Friendly Workspace (.json + per-plate code/*.pas)
# ---------------------------------------------------------------------------

_DSM_BLOCK_START_RE = re.compile(
    r"^\{ === @DSM_BLOCK id=(\S+) kind=(\S+) === \}\s*$"
)
_DSM_BLOCK_END_LINE = "{ === @DSM_END === }"


def _sanitize_ws_filename(plate_path: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", plate_path).strip(".")
    return f"{safe or 'Plate'}.pas"


def export_workspace(
    project: DouloiProject,
    workspace_dir: str | Path,
    *,
    validate: bool = True,
    auto_fix: bool = True,
    strict_refs: bool = False,
) -> tuple[ValidationReport | None, int]:
    """Export a DouloiProject into `workspace_dir/project.json` + `workspace_dir/code/*.pas`.

    Each ControlPlate gets its own `.pas` file containing its `defined_data` code
    blocks, its own event `procedures`, and all of its non-plate child controls'
    event `procedures`. Non-code layout, I/O, axes, variables, and graphical blocks
    remain in `project.json` with `source_ref` pointers into the `.pas` files.
    """
    report: ValidationReport | None = None
    if validate:
        report = project.validate(auto_fix=auto_fix, strict_refs=strict_refs)
        if not report.ok:
            raise DSMValidationError(report)

    out_root = Path(workspace_dir)
    code_dir = out_root / "code"
    code_dir.mkdir(parents=True, exist_ok=True)

    data = project.to_dict()
    data["_workspace_format"] = "dsm-split-v1"
    pas_files: dict[str, list[tuple[str, str, str]]] = {}  # rel_file -> [(block_id, kind, source_code)]

    def _extract_code_list(
        code_list: list[dict],
        plate_path: str,
        rel_file: str,
        section: str,
    ) -> None:
        for idx, item in enumerate(code_list):
            if item.get("class_name") not in ("TUserProcedure", "TUserFunction", "TUserType"):
                continue
            name_tag = re.sub(r"[^A-Za-z0-9_]+", "_", item.get("defined_name") or "unnamed")
            block_id = f"{plate_path}::{section}::{idx}::{name_tag}"
            src = item.get("source_code", "")
            pas_files.setdefault(rel_file, []).append((block_id, item["class_name"], src))
            item["source_code"] = ""
            item["source_ref"] = {"file": rel_file, "id": block_id}

    def _walk_plate_dict(ctrl: dict, parent_path: str) -> None:
        name = ctrl.get("name") or "Plate"
        plate_path = f"{parent_path}.{name}" if parent_path else name
        rel_file = f"code/{_sanitize_ws_filename(plate_path)}"

        _extract_code_list(ctrl.get("defined_data", []), plate_path, rel_file, "defined")
        _extract_code_list(ctrl.get("procedures", []), plate_path, rel_file, "plate_event")

        for ch in ctrl.get("children", []):
            if ch.get("class_name") == "TControlPlate":
                _walk_plate_dict(ch, plate_path)
            elif "procedures" in ch:
                ch_name = ch.get("name") or "Control"
                _extract_code_list(ch.get("procedures", []), f"{plate_path}.{ch_name}", rel_file, "event")

    for top_ctrl in data.get("controls", []):
        if top_ctrl.get("class_name") == "TControlPlate":
            _walk_plate_dict(top_ctrl, "")
        elif "procedures" in top_ctrl:
            _extract_code_list(
                top_ctrl.get("procedures", []),
                top_ctrl.get("name") or "Root",
                "code/Root.pas",
                "event",
            )

    # Remove stale .pas files from previous exports of the same workspace
    expected_files = {out_root / rel for rel in pas_files}
    for existing in code_dir.glob("*.pas"):
        if existing not in expected_files:
            existing.unlink()

    for rel_file, blocks in pas_files.items():
        header_lines = [
            f"{{ Snap2Motion Split Workspace Pascal File: {rel_file} }}",
            "{ Edit Douloi Pascal bodies freely between @DSM_BLOCK / @DSM_END markers. }",
            "{ Do not edit or delete the @DSM_BLOCK / @DSM_END marker lines. }",
            "",
        ]
        parts = ["\n".join(header_lines)]
        for block_id, kind, src in blocks:
            parts.append(f"{{ === @DSM_BLOCK id={block_id} kind={kind} === }}")
            parts.append(src)
            parts.append(_DSM_BLOCK_END_LINE)
            parts.append("")
        (out_root / rel_file).write_text("\n".join(parts), encoding="utf-8")

    (out_root / "project.json").write_text(
        json.dumps(data, indent=2, ensure_ascii=True) + "\n",
        encoding="utf-8",
    )
    return report, len(pas_files)


def _parse_workspace_pas_file(pas_path: Path) -> dict[str, str]:
    text = pas_path.read_text(encoding="utf-8")
    lines = text.splitlines()
    blocks: dict[str, str] = {}
    cur_id: str | None = None
    buf: list[str] = []
    for lineno, line in enumerate(lines, start=1):
        m = _DSM_BLOCK_START_RE.match(line)
        if m:
            if cur_id is not None:
                raise ValueError(
                    f"{pas_path}:{lineno}: Nested @DSM_BLOCK {m.group(1)!r} before closing {cur_id!r}"
                )
            cur_id = m.group(1)
            if cur_id in blocks:
                raise ValueError(f"{pas_path}:{lineno}: Duplicate @DSM_BLOCK id {cur_id!r}")
            buf = []
            continue
        if line.strip() == _DSM_BLOCK_END_LINE:
            if cur_id is None:
                raise ValueError(f"{pas_path}:{lineno}: Unexpected @DSM_END without open @DSM_BLOCK")
            blocks[cur_id] = "\n".join(buf)
            cur_id = None
            buf = []
            continue
        if cur_id is not None:
            buf.append(line)
    if cur_id is not None:
        raise ValueError(f"{pas_path}: Unterminated @DSM_BLOCK {cur_id!r} (missing {_DSM_BLOCK_END_LINE})")
    return blocks


def import_workspace(workspace_dir: str | Path) -> DouloiProject:
    """Reconstruct a DouloiProject from a split workspace (`project.json` + `code/*.pas`)."""
    from dsm_decompiler import DouloiProject, _extract_code_header
    root = Path(workspace_dir)
    manifest = root / "project.json"
    if not manifest.is_file():
        raise FileNotFoundError(f"Split workspace manifest not found: {manifest}")

    data = json.loads(manifest.read_text(encoding="utf-8"))
    data.pop("_workspace_format", None)

    parsed_cache: dict[str, dict[str, str]] = {}

    def _load_file_blocks(rel_file: str) -> dict[str, str]:
        if rel_file not in parsed_cache:
            pas_path = root / rel_file
            if not pas_path.is_file():
                raise FileNotFoundError(f"Referenced workspace Pascal file not found: {pas_path}")
            parsed_cache[rel_file] = _parse_workspace_pas_file(pas_path)
        return parsed_cache[rel_file]

    def _hydrate_code_list(code_list: list[dict]) -> None:
        for item in code_list:
            ref = item.pop("source_ref", None)
            if ref is None:
                continue
            rel_file = ref["file"]
            block_id = ref["id"]
            file_blocks = _load_file_blocks(rel_file)
            if block_id not in file_blocks:
                raise KeyError(
                    f"Missing @DSM_BLOCK id={block_id!r} in {root / rel_file}. "
                    "Restore the block markers or re-export the workspace."
                )
            src = file_blocks[block_id]
            item["source_code"] = src
            # Keep header metadata synchronized if the user renamed the procedure/function in .pas
            kw, nm = _extract_code_header(src.splitlines())
            if kw:
                item["type_code_block"] = kw
            if nm:
                item["defined_name"] = nm

    def _walk_ctrl_dict(ctrl: dict) -> None:
        if "defined_data" in ctrl:
            _hydrate_code_list(ctrl["defined_data"])
        if "procedures" in ctrl:
            _hydrate_code_list(ctrl["procedures"])
        for ch in ctrl.get("children", []):
            _walk_ctrl_dict(ch)

    for top_ctrl in data.get("controls", []):
        _walk_ctrl_dict(top_ctrl)

    return DouloiProject.from_dict(data)


