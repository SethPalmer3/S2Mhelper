"""Symbol cache (`.symcache.json` & `SymbolTree.lst`) for zero-compile hardware attachment.

Supports both Python-authored `snap2motion.Project` objects and `.DSM`-decompiled
`dsm_decompiler.DouloiProject` objects with unified JSON schema compatibility.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import tempfile
from typing import Any, Callable

from ..controls import BitmapPart, ControlBase, Plate


_RE_GLOBAL_VAR = re.compile(
    r"^(?P<indent>\s*)(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s+Global\s+Variable\s+"
    r"Address:\s*(?P<addr>[0-9A-Fa-f]+)\s+Size:\s*(?P<size>\d+)",
    re.IGNORECASE,
)
_RE_FIELD = re.compile(
    r"^(?P<indent>\s*)(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s+field:\s*(?P<off>[0-9A-Fa-f]+),\s*"
    r"address:\s*(?P<addr>[0-9A-Fa-f]+)",
    re.IGNORECASE,
)
_RE_PROC = re.compile(
    r"^(?P<indent>\s*)(?:Procedure|Function)\s+(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s+"
    r"address:\s*(?P<addr>[0-9A-Fa-f]+)",
    re.IGNORECASE,
)
_RE_SCOPE_OPEN = re.compile(
    r"^(?P<indent>\s*)(?:Record|Object|Class)\s+(?P<name>[A-Za-z_][A-Za-z0-9_]*)\b",
    re.IGNORECASE,
)
_RE_SCOPE_PLAIN = re.compile(r"^(?P<indent>\s*)(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s*$")


def compute_text_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def compute_file_sha256(path: str | Path) -> str:
    hasher = hashlib.sha256()
    with open(path, "rb") as file_handle:
        for chunk in iter(lambda: file_handle.read(65536), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


# Backwards-compatible alias matching `ui_host.symbol_cache`
dsm_sha256 = compute_file_sha256


def parse_symbol_tree_text(text: str) -> tuple[dict[str, int], dict[str, int]]:
    """Parse `WriteOutSymbolTreeToCStringFilename` output into `(variables, tasks)` dicts."""
    variables: dict[str, int] = {}
    tasks: dict[str, int] = {}
    scope_stack: list[tuple[int, str]] = []

    def current_prefix(indent_length: int) -> str:
        while scope_stack and scope_stack[-1][0] >= indent_length:
            scope_stack.pop()
        return ".".join(scope_name for _, scope_name in scope_stack if scope_name.upper() != "SYSTEM")

    for raw_line in text.splitlines():
        if not raw_line.strip() or raw_line.strip().lower() == "project symbol tree":
            continue

        match = _RE_GLOBAL_VAR.match(raw_line) or _RE_FIELD.match(raw_line)
        if match:
            indent_len = len(match.group("indent"))
            prefix = current_prefix(indent_len)
            name = match.group("name").upper()
            address = int(match.group("addr"), 16)
            full_path = f"{prefix}.{name}" if prefix else name
            if address != 0:
                variables[full_path] = address
            scope_stack.append((indent_len, name))
            continue

        match = _RE_PROC.match(raw_line)
        if match:
            indent_len = len(match.group("indent"))
            prefix = current_prefix(indent_len)
            name = match.group("name").upper()
            address = int(match.group("addr"), 16)
            full_path = f"{prefix}.{name}" if prefix else name
            if address != 0:
                tasks[full_path] = address
            continue

        match = _RE_SCOPE_OPEN.match(raw_line)
        if match:
            indent_len = len(match.group("indent"))
            current_prefix(indent_len)
            cleaned_scope = re.sub(r"INTERNALTYPE\d+$", "", match.group("name").upper())
            scope_stack.append((indent_len, cleaned_scope))
            continue

        match = _RE_SCOPE_PLAIN.match(raw_line)
        if match:
            indent_len = len(match.group("indent"))
            current_prefix(indent_len)
            scope_stack.append((indent_len, match.group("name").upper()))

    return variables, tasks


def _dedup_case_insensitive(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for entry in items:
        upper = entry.upper()
        if upper not in seen:
            seen.add(upper)
            out.append(entry)
    return out


def collect_project_symbol_paths(project: Any) -> tuple[list[str], list[str]]:
    """Collect all variable, control, alias, state, event, and task paths.

    Accepts either a `snap2motion.Project` or a `dsm_decompiler.DouloiProject`.
    """
    variable_paths: list[str] = ["Prompter", "BlockFile1", "BlockFile2", "BlockFile3", "BlockFile4", "BlockFile5"]
    task_paths: list[str] = ["AutostartAll", "SoftwareStop", "FlashAutostartAll", "OnEventDispatcher"]

    for axis_group in getattr(project, "axis_groups", ()):
        variable_paths.append(axis_group.name)
    for named_io in getattr(project, "named_ios", ()):
        variable_paths.append(named_io.name)

    if hasattr(project, "iter_controls"):
        # `snap2motion.Project` path
        for full_path, ctrl in project.iter_controls():
            if isinstance(ctrl, BitmapPart):
                continue
            variable_paths.append(full_path)
            if isinstance(ctrl, ControlBase):
                for proc_spec in ctrl.procedures:
                    if proc_spec.name:
                        task_paths.append(f"{full_path}.{proc_spec.name}")
            if isinstance(ctrl, Plate):
                for lifecycle_name in ("Setup", "AutoInitialize", "Autostart", "AutostartLast", "CanClose"):
                    task_paths.append(f"{full_path}.{lifecycle_name}")
                for plate_var in ctrl.variables:
                    variable_paths.append(plate_var.pascal_path)
                for proc_spec in ctrl.defined_procedures:
                    if proc_spec.name:
                        task_paths.append(f"{full_path}.{proc_spec.name}")

        for alias in getattr(project, "control_aliases", ()):
            variable_paths.append(alias.ram_path)
        for rule in getattr(project, "ram_hydration_rules", ()):
            variable_paths.append(rule.variable_path)
        for flag in getattr(project, "dirty_flag_resets", ()):
            variable_paths.append(flag.variable_path)
        for trigger in getattr(project, "event_triggers", ()):
            task_paths.append(trigger.handler.qualified_path)
    else:
        # `dsm_decompiler.DouloiProject` path
        def walk_control(ctrl: Any, prefix: str) -> None:
            class_name = getattr(ctrl, "class_name", "")
            if class_name == "TBitmapPart":
                return
            full_path = f"{prefix}.{ctrl.name}" if prefix else ctrl.name
            variable_paths.append(full_path)
            for proc in getattr(ctrl, "procedures", ()):
                pname = getattr(proc, "name", "")
                if pname:
                    task_paths.append(f"{full_path}.{pname}")
            if class_name == "TControlPlate":
                for lifecycle_name in ("Setup", "AutoInitialize", "Autostart", "AutostartLast", "CanClose"):
                    task_paths.append(f"{full_path}.{lifecycle_name}")
                for item in getattr(ctrl, "defined_data", ()):
                    iname = getattr(item, "name", "")
                    if not iname:
                        continue
                    icls = getattr(item, "class_name", "")
                    if icls == "TUserVariable":
                        variable_paths.append(f"{full_path}.{iname}")
                    elif icls in ("TUserProcedure", "TUserFunction"):
                        task_paths.append(f"{full_path}.{iname}")
                for child in getattr(ctrl, "children", ()):
                    walk_control(child, full_path)

        for root_ctrl in getattr(project, "controls", ()):
            walk_control(root_ctrl, "")

    return _dedup_case_insensitive(variable_paths), _dedup_case_insensitive(task_paths)


@dataclass
class SymbolCache:
    """Persisted controller RAM/Flash addresses for zero-compile Attach."""

    project_name: str = ""
    source_sha256: str = ""
    dsm_path: str = ""
    dsm_sha256: str = ""
    target: str = "oem-2t"
    compile_to_flash: bool = True
    created_utc: str = ""
    variables: dict[str, int] = field(default_factory=dict)
    tasks: dict[str, int] = field(default_factory=dict)

    def normalize(self) -> None:
        self.variables = {k.upper(): int(v) for k, v in self.variables.items()}
        self.tasks = {k.upper(): int(v) for k, v in self.tasks.items()}

    def get_variable_address(self, path: str) -> int | None:
        value = self.variables.get(path.upper())
        return value if value else None

    def get_task_address(self, path: str) -> int | None:
        value = self.tasks.get(path.upper())
        return value if value else None

    # Backwards-compatible aliases matching legacy `ui_host.symbol_cache`
    get_var = get_variable_address
    get_task = get_task_address

    def matches_hash(self, expected_sha256: str) -> bool:
        if not expected_sha256:
            return False
        return (self.source_sha256 == expected_sha256) or (self.dsm_sha256 == expected_sha256)

    def matches_dsm(self, dsm_path: str | Path) -> bool:
        expected = self.dsm_sha256 or self.source_sha256
        if not expected:
            return False
        try:
            return compute_file_sha256(dsm_path) == expected
        except OSError:
            return False

    def save(self, cache_path: str | Path) -> Path:
        self.normalize()
        target_path = Path(cache_path)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "format": "snap2motion_symcache_v1",
            "project_name": self.project_name or self.dsm_path,
            "source_sha256": self.source_sha256 or self.dsm_sha256,
            "dsm_path": self.dsm_path,
            "dsm_sha256": self.dsm_sha256 or self.source_sha256,
            "target": self.target,
            "compile_to_flash": self.compile_to_flash,
            "created_utc": self.created_utc or datetime.now(timezone.utc).isoformat(),
            "variables": self.variables,
            "tasks": self.tasks,
        }
        target_path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
        return target_path

    @classmethod
    def load(cls, cache_path: str | Path) -> SymbolCache:
        raw = json.loads(Path(cache_path).read_text(encoding="utf-8"))
        dsm_path = str(raw.get("dsm_path", ""))
        dsm_hash = str(raw.get("dsm_sha256", ""))
        project_name = str(raw.get("project_name", "") or dsm_path)
        source_hash = str(raw.get("source_sha256", "") or dsm_hash)
        return cls(
            project_name=project_name,
            source_sha256=source_hash,
            dsm_path=dsm_path or project_name,
            dsm_sha256=dsm_hash or source_hash,
            target=str(raw.get("target", "oem-2t")),
            compile_to_flash=bool(raw.get("compile_to_flash", True)),
            created_utc=str(raw.get("created_utc", "")),
            variables={k.upper(): int(v) for k, v in (raw.get("variables") or {}).items()},
            tasks={k.upper(): int(v) for k, v in (raw.get("tasks") or {}).items()},
        )

    @classmethod
    def from_symbol_tree_file(
        cls,
        symtree_path: str | Path,
        *,
        project_name: str = "",
        source_sha256: str = "",
        dsm_path: str | Path = "",
        target: str = "oem-2t",
        compile_to_flash: bool = True,
    ) -> SymbolCache:
        text = Path(symtree_path).read_text(encoding="latin-1", errors="replace")
        variables, tasks = parse_symbol_tree_text(text)
        sha = source_sha256
        if not sha and dsm_path and Path(dsm_path).is_file():
            sha = compute_file_sha256(dsm_path)
        return cls(
            project_name=project_name or str(dsm_path),
            source_sha256=sha,
            dsm_path=str(dsm_path),
            dsm_sha256=sha,
            target=target,
            compile_to_flash=compile_to_flash,
            created_utc=datetime.now(timezone.utc).isoformat(),
            variables=variables,
            tasks=tasks,
        )

    @staticmethod
    def default_cache_path(base_path: str | Path, target: str = "oem-2t") -> Path:
        path = Path(base_path)
        return path.with_name(f"{path.stem}.{target}.symcache.json")


def compile_project_and_cache_symbols(
    project: Any,
    dsm_path: str | Path,
    bridge: Any,
    *,
    target: str = "oem-2t",
    snap_dir: str | Path = r"C:\Program Files (x86)\Snap2Motion",
    compile_to_flash: bool = True,
    cache_path: str | Path | None = None,
    status_cb: Callable[[str], None] | None = None,
) -> SymbolCache:
    """Compile a `DouloiProject` or `snap2motion.Project` via MotionLib32 once and save `.symcache.json`."""
    from douloi_compiler import TARGET_PROFILES, generate_project_pascal, resolve_extra_include_path

    def report(msg: str) -> None:
        if status_cb:
            status_cb(msg)

    profile = TARGET_PROFILES[target.lower()]
    snap_root = Path(snap_dir)
    target_dir = snap_root / profile.standard_inc_dir
    if not target_dir.is_dir():
        raise FileNotFoundError(f"Snap2Motion target directory not found: {target_dir}")

    report("Generating standard.aut and source.aut...")
    if hasattr(project, "generate_pascal"):
        std_text, src_text = project.generate_pascal(target=target, compile_to_flash=compile_to_flash)
    else:
        extra_inc = getattr(getattr(project, "footer", None), "extra_text", "").strip()
        resolved_extra = resolve_extra_include_path(
            extra_inc, [Path(dsm_path).resolve().parent, target_dir], std_dir=target_dir
        )
        generated = generate_project_pascal(
            project,
            profile,
            compile_to_flash=compile_to_flash,
            override_network_inc=str(resolved_extra) if resolved_extra is not None else None,
        )
        std_text, src_text = generated.standard_aut, generated.source_aut

    with tempfile.TemporaryDirectory(prefix="s2m_compile_") as tmp_str:
        tmp_dir = Path(tmp_str)
        std_aut = tmp_dir / "standard.aut"
        src_aut = tmp_dir / "source.aut"
        sym_lst = tmp_dir / "SymbolTree.lst"

        std_aut.write_text(std_text, encoding="latin-1", errors="replace")
        src_aut.write_text(src_text, encoding="latin-1", errors="replace")

        report("Initializing MotionLib32 compiler...")
        bridge.initialize_compiler()

        report(f"Compiling standard.aut ({profile.standard_inc_dir}, flash={compile_to_flash})...")
        r1 = bridge.compile(std_aut, working_dir=target_dir)
        if not r1.get("success"):
            raise RuntimeError(
                f"standard.aut compile failed (code {r1.get('err_code')}) at "
                f"{r1.get('err_file')}:{r1.get('err_line')}:{r1.get('err_col')} — {r1.get('err_msg')}"
            )
        if hasattr(bridge, "make_symtab_mark"):
            bridge.make_symtab_mark(2)
        else:
            bridge.save_symbol_table_mark(2)

        report("Compiling project source.aut (downloading to controller)...")
        r2 = bridge.compile(src_aut, working_dir=target_dir)
        if not r2.get("success"):
            raise RuntimeError(
                f"source.aut compile failed (code {r2.get('err_code')}) at "
                f"{r2.get('err_file')}:{r2.get('err_line')}:{r2.get('err_col')} — {r2.get('err_msg')}"
            )

        report("Exporting SymbolTree.lst & querying control/task addresses...")
        variables: dict[str, int] = {}
        tasks: dict[str, int] = {}
        try:
            bridge.write_symbol_tree(sym_lst)
            if sym_lst.is_file():
                tv, tt = parse_symbol_tree_text(sym_lst.read_text(encoding="latin-1", errors="replace"))
                variables.update(tv)
                tasks.update(tt)
        except Exception:
            pass

        var_paths, task_paths = collect_project_symbol_paths(project)
        qv, qt = bridge.batch_query_symbols(var_paths, task_paths)
        for k, addr in qv.items():
            if addr != 0:
                variables[k.upper()] = addr
        for k, addr in qt.items():
            if addr != 0:
                tasks[k.upper()] = addr

    file_hash = compute_file_sha256(dsm_path) if Path(dsm_path).is_file() else compute_text_sha256(std_text + "\n---\n" + src_text)
    cache = SymbolCache(
        project_name=getattr(project, "name", "") or str(dsm_path),
        source_sha256=file_hash,
        dsm_path=str(dsm_path),
        dsm_sha256=file_hash,
        target=target,
        compile_to_flash=compile_to_flash,
        created_utc=datetime.now(timezone.utc).isoformat(),
        variables=variables,
        tasks=tasks,
    )
    out_path = Path(cache_path) if cache_path else SymbolCache.default_cache_path(dsm_path, target)
    cache.save(out_path)
    report(f"Saved symbol cache ({len(variables)} vars, {len(tasks)} tasks) to {out_path.name}")
    return cache
