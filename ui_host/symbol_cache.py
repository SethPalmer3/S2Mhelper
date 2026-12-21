"""Symbol cache manager for Fast-Attach Mode (.symcache.json + SymbolTree.lst parser).

In Snap2Motion.exe, every restart recompiles standard.inc + OEM2T_Network.enc + source.aut
just to rebuild MotionLib32.dll's in-memory symbol table (control addresses & task entry points).
SymbolCache saves those exact addresses once after compiling so subsequent launches connect
and attach to the already-flashed OEM-2T in ~1-2 seconds without recompiling.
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

# Patterns matching MotionLib32.dll's WriteOutSymbolTreeToCStringFilename output
_RE_GLOBAL_VAR = re.compile(
    r"^(?P<indent>\s*)(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s+Global\s+Variable\s+Address:\s*(?P<addr>[0-9A-Fa-f]+)\s+Size:\s*(?P<size>\d+)",
    re.IGNORECASE,
)
_RE_FIELD = re.compile(
    r"^(?P<indent>\s*)(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s+field:\s*(?P<off>[0-9A-Fa-f]+),\s*address:\s*(?P<addr>[0-9A-Fa-f]+)",
    re.IGNORECASE,
)
_RE_PROC = re.compile(
    r"^(?P<indent>\s*)(?:Procedure|Function)\s+(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s+address:\s*(?P<addr>[0-9A-Fa-f]+)",
    re.IGNORECASE,
)
_RE_SCOPE_OPEN = re.compile(
    r"^(?P<indent>\s*)(?:Record|Object|Class)\s+(?P<name>[A-Za-z_][A-Za-z0-9_]*)\b",
    re.IGNORECASE,
)
_RE_SCOPE_PLAIN = re.compile(
    r"^(?P<indent>\s*)(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s*$"
)


def compute_file_sha256(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_symbol_tree_text(text: str) -> tuple[dict[str, int], dict[str, int]]:
    """Parse MotionLib32.dll SymbolTree.lst text into (variables, tasks) dicts (UPPERCASE keys)."""
    variables: dict[str, int] = {}
    tasks: dict[str, int] = {}
    # Stack of (indent_len, scope_name)
    scope_stack: list[tuple[int, str]] = []

    def current_prefix(indent_len: int) -> str:
        while scope_stack and scope_stack[-1][0] >= indent_len:
            scope_stack.pop()
        parts = [nm for _, nm in scope_stack if nm.upper() != "SYSTEM"]
        return ".".join(parts)

    for raw_line in text.splitlines():
        if not raw_line.strip() or raw_line.strip().lower() == "project symbol tree":
            continue

        m = _RE_GLOBAL_VAR.match(raw_line)
        if m:
            indent = len(m.group("indent"))
            prefix = current_prefix(indent)
            name = m.group("name").upper()
            addr = int(m.group("addr"), 16)
            full = f"{prefix}.{name}" if prefix else name
            variables[full] = addr
            scope_stack.append((indent, name))
            continue

        m = _RE_FIELD.match(raw_line)
        if m:
            indent = len(m.group("indent"))
            prefix = current_prefix(indent)
            name = m.group("name").upper()
            addr = int(m.group("addr"), 16)
            full = f"{prefix}.{name}" if prefix else name
            if addr != 0:
                variables[full] = addr
            scope_stack.append((indent, name))
            continue

        m = _RE_PROC.match(raw_line)
        if m:
            indent = len(m.group("indent"))
            prefix = current_prefix(indent)
            name = m.group("name").upper()
            addr = int(m.group("addr"), 16)
            full = f"{prefix}.{name}" if prefix else name
            tasks[full] = addr
            continue

        m = _RE_SCOPE_OPEN.match(raw_line)
        if m:
            indent = len(m.group("indent"))
            current_prefix(indent)
            # Douloi Pascal emits inline `var Foo: Object(...)` as `Record FOOINTERNALTYPE<N>`
            scope_nm = re.sub(r"INTERNALTYPE\d+$", "", m.group("name").upper())
            scope_stack.append((indent, scope_nm))
            continue

        m = _RE_SCOPE_PLAIN.match(raw_line)
        if m:
            indent = len(m.group("indent"))
            current_prefix(indent)
            scope_stack.append((indent, m.group("name").upper()))
            continue

    return variables, tasks


def collect_project_symbol_paths(project: Any) -> tuple[list[str], list[str]]:
    """Collect all control/system variable paths and UI/lifecycle task paths from a DouloiProject."""
    var_paths: list[str] = ["Prompter", "BlockFile1", "BlockFile2", "BlockFile3", "BlockFile4", "BlockFile5"]
    task_paths: list[str] = ["AutostartAll"]

    def walk_control(ctrl: Any, prefix: str) -> None:
        full = f"{prefix}.{ctrl.name}" if prefix else ctrl.name
        var_paths.append(full)

        # Every declared event/lifecycle procedure on this control
        for proc in getattr(ctrl, "procedures", ()):
            pname = getattr(proc, "defined_name", "")
            if pname:
                task_paths.append(f"{full}.{pname}")

        # Standard lifecycle / UI events that may exist on plates & controls
        cls_name = getattr(ctrl, "class_name", "")
        if cls_name == "TControlPlate":
            for std_ev in ("Setup", "CanClose"):
                candidate = f"{full}.{std_ev}"
                if candidate not in task_paths:
                    task_paths.append(candidate)
            for item in getattr(ctrl, "defined_data", ()):
                icls = getattr(item, "class_name", "")
                if icls == "TUserProcedure":
                    pname = getattr(item, "defined_name", "")
                    if pname:
                        task_paths.append(f"{full}.{pname}")
                elif icls == "TUserVariable":
                    vname = getattr(item, "name", "")
                    if vname:
                        var_paths.append(f"{full}.{vname}")
            for child in getattr(ctrl, "children", ()):
                walk_control(child, full)

    for root_ctrl in getattr(project, "controls", ()):
        walk_control(root_ctrl, "")

    # Deduplicate preserving order (case-insensitive)
    def dedup(seq: list[str]) -> list[str]:
        seen: set[str] = set()
        out: list[str] = []
        for s in seq:
            k = s.upper()
            if k not in seen:
                seen.add(k)
                out.append(s)
        return out

    return dedup(var_paths), dedup(task_paths)


@dataclass
class SymbolCache:
    """Cached MotionLib32.dll controller addresses for instant Fast-Attach startup."""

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

    def get_var(self, path: str) -> int | None:
        key = path.upper()
        val = self.variables.get(key)
        if val is not None and val != 0:
            return val
        return None

    def get_task(self, path: str) -> int | None:
        key = path.upper()
        val = self.tasks.get(key)
        if val is not None and val != 0:
            return val
        return None

    def matches_dsm(self, dsm_path: str | Path) -> bool:
        if not self.dsm_sha256:
            return False
        try:
            return compute_file_sha256(dsm_path) == self.dsm_sha256
        except OSError:
            return False

    def save(self, cache_path: str | Path) -> None:
        self.normalize()
        data = {
            "format": "snap2motion_symcache_v1",
            "dsm_path": self.dsm_path,
            "dsm_sha256": self.dsm_sha256,
            "target": self.target,
            "compile_to_flash": self.compile_to_flash,
            "created_utc": self.created_utc or datetime.now(timezone.utc).isoformat(),
            "variables": self.variables,
            "tasks": self.tasks,
        }
        Path(cache_path).write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")

    @classmethod
    def load(cls, cache_path: str | Path) -> SymbolCache:
        raw = json.loads(Path(cache_path).read_text(encoding="utf-8"))
        cache = cls(
            dsm_path=str(raw.get("dsm_path", "")),
            dsm_sha256=str(raw.get("dsm_sha256", "")),
            target=str(raw.get("target", "oem-2t")),
            compile_to_flash=bool(raw.get("compile_to_flash", True)),
            created_utc=str(raw.get("created_utc", "")),
            variables={k.upper(): int(v) for k, v in (raw.get("variables") or {}).items()},
            tasks={k.upper(): int(v) for k, v in (raw.get("tasks") or {}).items()},
        )
        return cache

    @classmethod
    def from_symbol_tree_file(
        cls,
        symtree_path: str | Path,
        *,
        dsm_path: str | Path = "",
        target: str = "oem-2t",
        compile_to_flash: bool = True,
    ) -> SymbolCache:
        text = Path(symtree_path).read_text(encoding="latin-1", errors="replace")
        variables, tasks = parse_symbol_tree_text(text)
        sha = compute_file_sha256(dsm_path) if dsm_path and Path(dsm_path).is_file() else ""
        return cls(
            dsm_path=str(dsm_path),
            dsm_sha256=sha,
            target=target,
            compile_to_flash=compile_to_flash,
            created_utc=datetime.now(timezone.utc).isoformat(),
            variables=variables,
            tasks=tasks,
        )

    @staticmethod
    def default_cache_path(dsm_path: str | Path, target: str = "oem-2t") -> Path:
        p = Path(dsm_path)
        return p.with_name(f"{p.stem}.{target}.symcache.json")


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
    """Run MotionLib32.dll compilation ONCE, flash/download, and save exact symbol cache.

    Generates standard.aut and source.aut via douloi_compiler.generate_project_pascal,
    compiles them with MotionLib32.dll (working directory set to For_<Target>), queries
    all control/task addresses via VariableAddr/TaskAddr + WriteOutSymbolTreeToCStringFilename,
    and saves `<project>.<target>.symcache.json`.
    """
    from douloi_compiler import TARGET_PROFILES, generate_project_pascal

    def report(msg: str) -> None:
        if status_cb:
            status_cb(msg)

    profile = TARGET_PROFILES[target]
    snap_root = Path(snap_dir)
    target_dir = snap_root / profile.standard_inc_dir
    if not target_dir.is_dir():
        raise FileNotFoundError(f"Snap2Motion target directory not found: {target_dir}")

    report("Generating standard.aut and source.aut...")
    generated = generate_project_pascal(project, profile, compile_to_flash=compile_to_flash)

    with tempfile.TemporaryDirectory(prefix="s2m_compile_") as tmp_str:
        tmp_dir = Path(tmp_str)
        std_aut = tmp_dir / "standard.aut"
        src_aut = tmp_dir / "source.aut"
        sym_lst = tmp_dir / "SymbolTree.lst"

        std_aut.write_text(generated.standard_aut, encoding="latin-1", errors="replace")
        src_aut.write_text(generated.source_aut, encoding="latin-1", errors="replace")

        report("Initializing MotionLib32 compiler...")
        bridge.initialize_compiler()

        report(f"Compiling standard.aut ({profile.standard_inc_dir}, flash={compile_to_flash})...")
        r1 = bridge.compile(std_aut, working_dir=target_dir)
        if not r1.get("success"):
            raise RuntimeError(
                f"standard.aut compile failed (code {r1.get('err_code')}) at "
                f"{r1.get('err_file')}:{r1.get('err_line')}:{r1.get('err_col')} — {r1.get('err_msg')}"
            )
        bridge.make_symtab_mark(2)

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

    cache = SymbolCache(
        dsm_path=str(dsm_path),
        dsm_sha256=compute_file_sha256(dsm_path) if Path(dsm_path).is_file() else "",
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
