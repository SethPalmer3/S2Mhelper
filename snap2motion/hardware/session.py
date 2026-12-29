"""High-level hardware compilation, flashing, Fast-Attach, and live session management."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
import tempfile
from typing import Any, Callable

from ..models import resolve_target_profile
from .dll_client import DEFAULT_SNAP_DIR
from .symcache import SymbolCache, collect_project_symbol_paths, compute_text_sha256, parse_symbol_tree_text


# ---------------------------------------------------------------------------
# Generalized Attach-Without-Compile Hooks (configured per Project)
# ---------------------------------------------------------------------------

@dataclass
class ControlAliasBinding:
    """Pokes a UI control handle into an extra controller RAM alias slot or array."""

    ram_path: str
    target_control_path: str  # control path (scalar) or prefix (when array_count > 0)
    array_count: int = 0
    element_stride_bytes: int = 4


@dataclass
class RamHydrationRule:
    """Reads a live controller RAM variable on Keep-Running attach and updates a UI control."""

    variable_path: str
    control_path: str
    var_type: str = "double"  # "boolean", "word", "smallint", "longint", "single", "double", "string"
    formatter: Callable[[Any], str] | None = None
    width: int = 0
    decimals: int = 0


@dataclass
class DirtyFlagResetRule:
    """Resets a controller dirty-cache flag on attach so AutoUpdateDisplay repaints immediately."""

    variable_path: str
    var_type: str = "boolean"  # "boolean", "word", "smallint", "longint", "double"
    reset_value: Any = 0


@dataclass
class AttachSummary:
    identity: int
    simulation: bool
    controls_linked: int
    controls_missing: int
    aliases_linked: int
    hydrated_controls: int
    dirty_flags_reset: int
    display_tasks_started: list[str] = field(default_factory=list)
    startup_tasks_started: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Compile & Write to Device
# ---------------------------------------------------------------------------

def compile_and_write_project(
    project: Any,
    dll_client: Any,
    *,
    target: str | None = None,
    snap_dir: str | Path = DEFAULT_SNAP_DIR,
    compile_to_flash: bool = True,
    include_standard_inc: bool = True,
    standard_inc_name: str = "standard.inc",
    cache_path: str | Path | None = None,
    output_dir: str | Path | None = None,
    on_status: Callable[[str], None] | None = None,
) -> SymbolCache:
    """Compile a `Project` through MotionLib32, write to Flash/RAM, and save `SymbolCache`."""

    def report(message: str) -> None:
        if on_status:
            on_status(message)

    profile = resolve_target_profile(target if target is not None else project.target)
    target_dir = Path(snap_dir) / profile.folder_name
    standard_aut_text, source_aut_text = project.generate_pascal(
        target=profile,
        compile_to_flash=compile_to_flash,
        standard_inc_name=standard_inc_name,
    )
    source_sha = compute_text_sha256(standard_aut_text + "\n---\n" + source_aut_text)

    if output_dir is not None:
        out_root = Path(output_dir)
        out_root.mkdir(parents=True, exist_ok=True)
        (out_root / "standard.aut").write_text(standard_aut_text, encoding="latin-1", errors="replace")
        (out_root / "source.aut").write_text(source_aut_text, encoding="latin-1", errors="replace")

    with tempfile.TemporaryDirectory(prefix="s2m_compile_") as temp_dir_str:
        temp_dir = Path(temp_dir_str)
        std_path = temp_dir / "standard.aut"
        src_path = temp_dir / "source.aut"
        sym_path = temp_dir / "SymbolTree.lst"
        std_path.write_text(standard_aut_text, encoding="latin-1", errors="replace")
        src_path.write_text(source_aut_text, encoding="latin-1", errors="replace")

        report("Initializing MotionLib32 compiler...")
        dll_client.initialize_compiler()

        working_dir = target_dir if target_dir.is_dir() else None
        if include_standard_inc and (working_dir is None or (working_dir / standard_inc_name).is_file()):
            report(f"Compiling standard.aut ({profile.folder_name}, flash={compile_to_flash})...")
            std_result = dll_client.compile(std_path, working_dir=working_dir)
            if not std_result.get("success"):
                raise RuntimeError(
                    f"standard.aut compile failed (code {std_result.get('err_code')}) at "
                    f"{std_result.get('err_file')}:{std_result.get('err_line')}:{std_result.get('err_col')} — "
                    f"{std_result.get('err_msg')}"
                )
            dll_client.save_symbol_table_mark(2)

        report("Compiling source.aut (writing to device)...")
        src_result = dll_client.compile(src_path, working_dir=working_dir)
        if not src_result.get("success"):
            raise RuntimeError(
                f"source.aut compile failed (code {src_result.get('err_code')}) at "
                f"{src_result.get('err_file')}:{src_result.get('err_line')}:{src_result.get('err_col')} — "
                f"{src_result.get('err_msg')}"
            )

        if output_dir is not None:
            out_root = Path(output_dir)
            if hasattr(dll_client, "write_assembly_listing"):
                try:
                    dll_client.write_assembly_listing(out_root / "assembly.lst")
                except Exception:
                    pass
            if hasattr(dll_client, "write_object_code"):
                try:
                    dll_client.write_object_code(out_root / "object.bin")
                except Exception:
                    pass

        report("Exporting SymbolTree.lst and querying symbol addresses...")
        variables: dict[str, int] = {}
        tasks: dict[str, int] = {}
        try:
            dll_client.write_symbol_tree(sym_path)
            if sym_path.is_file():
                tree_text = sym_path.read_text(encoding="latin-1", errors="replace")
                tree_vars, tree_tasks = parse_symbol_tree_text(tree_text)
                variables.update(tree_vars)
                tasks.update(tree_tasks)
                if output_dir is not None:
                    (Path(output_dir) / "SymbolTree.lst").write_text(tree_text, encoding="utf-8")
        except Exception:
            pass

        var_paths, task_paths = collect_project_symbol_paths(project)
        queried_vars, queried_tasks = dll_client.batch_query_symbols(var_paths, task_paths)
        for name, addr in queried_vars.items():
            if addr:
                variables[name.upper()] = addr
        for name, addr in queried_tasks.items():
            if addr:
                tasks[name.upper()] = addr

    cache = SymbolCache(
        project_name=project.name,
        source_sha256=source_sha,
        target=profile.name,
        compile_to_flash=compile_to_flash,
        created_utc=datetime.now(timezone.utc).isoformat(),
        variables=variables,
        tasks=tasks,
    )
    if cache_path is not None:
        cache.save(cache_path)
        report(f"Saved symbol cache ({len(variables)} vars, {len(tasks)} tasks) to {Path(cache_path).name}")
    return cache


# ---------------------------------------------------------------------------
# Attach Without Compile
# ---------------------------------------------------------------------------

def _peek_typed(dll_client: Any, address: int, var_type: str) -> Any:
    key = var_type.strip().lower()
    if key in ("boolean", "bool"):
        return dll_client.peek_word(address) != 0
    if key == "word":
        return dll_client.peek_word(address)
    if key in ("smallint", "integer"):
        return dll_client.peek_smallint(address)
    if key == "longint":
        return dll_client.peek_longint(address)
    if key == "single":
        return dll_client.peek_single(address)
    if key in ("string", "str"):
        return dll_client.get_string(address)
    return dll_client.peek_double(address)


def _poke_typed(dll_client: Any, address: int, var_type: str, value: Any) -> None:
    key = var_type.strip().lower()
    if key in ("boolean", "bool"):
        dll_client.poke_word(address, 1 if value else 0)
    elif key == "word":
        dll_client.poke_word(address, int(value))
    elif key in ("smallint", "integer"):
        dll_client.poke_smallint(address, int(value))
    elif key == "longint":
        dll_client.poke_longint(address, int(value))
    elif key == "single":
        dll_client.poke_single(address, float(value))
    elif key in ("string", "str"):
        dll_client.set_string(address, str(value))
    else:
        dll_client.poke_double(address, float(value))


def _discover_display_task_paths(project: Any) -> list[str]:
    paths: list[str] = []
    for _plate_path, plate in project.iter_plates():
        for proc_spec in plate.defined_procedures:
            if proc_spec.name.upper() == "AUTOUPDATEDISPLAY":
                paths.append(proc_spec.qualified_path)
    return paths


def attach_project_without_compile(
    project: Any,
    dll_client: Any,
    dispatcher: Any,
    symbol_cache: SymbolCache,
    *,
    port: int = 0,
    keep_running: bool = True,
    connect_first: bool = True,
    on_log: Callable[[str], None] | None = None,
) -> AttachSummary:
    """Attach UI handles to an already-programmed controller with ZERO compile or upload."""

    def log(message: str) -> None:
        if on_log:
            on_log(message)

    identity = 0
    is_sim = False
    if connect_first:
        conn_info = dll_client.connect(port=port, simulation=False)
        identity = int(conn_info.get("identity", 0))
        is_sim = bool(conn_info.get("simulation", False))
    else:
        is_sim = bool(getattr(dll_client, "simulation", False))

    dispatcher.symbol_cache = symbol_cache

    # 1. Batch-poke primary UI controls & Prompter
    primary_pokes: list[tuple[int, int]] = []
    controls_missing = 0
    for handle, adapter in dispatcher.controls.items():
        addr = symbol_cache.get_variable_address(adapter.path)
        if addr:
            primary_pokes.append((addr, handle))
        else:
            controls_missing += 1

    # 2. Batch-poke registered ControlAliasBindings
    alias_pokes: list[tuple[int, int]] = []
    for alias in getattr(project, "control_aliases", ()):
        base_addr = symbol_cache.get_variable_address(alias.ram_path)
        if not base_addr:
            continue
        if alias.array_count > 0:
            for index in range(alias.array_count):
                ctrl = dispatcher.controls_by_path.get(f"{alias.target_control_path}{index + 1}".upper())
                if ctrl is not None:
                    alias_pokes.append((base_addr + index * alias.element_stride_bytes, ctrl.handle))
        else:
            ctrl = dispatcher.controls_by_path.get(alias.target_control_path.upper())
            if ctrl is not None:
                alias_pokes.append((base_addr, ctrl.handle))

    all_pokes = primary_pokes + alias_pokes
    if all_pokes:
        dll_client.batch_poke_longint(all_pokes)

    # 3. Inform DLL that host UI is present
    dll_client.inform_host_present()

    hydrated_count = 0
    dirty_reset_count = 0
    display_started: list[str] = []
    startup_started: list[str] = []

    if keep_running:
        # 4. Run project-defined RAM hydration rules
        for rule in getattr(project, "ram_hydration_rules", ()):
            addr = symbol_cache.get_variable_address(rule.variable_path)
            ctrl = dispatcher.controls_by_path.get(rule.control_path.upper())
            if not addr or ctrl is None:
                continue
            raw_val = _peek_typed(dll_client, addr, rule.var_type)
            rendered = rule.formatter(raw_val) if rule.formatter else str(raw_val)
            if rule.width > 0:
                ctrl.set_decimal_place(rule.width, rule.decimals)
            ctrl.clear()
            ctrl.write_text(rendered, newline=True)
            hydrated_count += 1

        # 5. Reset dirty-cache flags so AutoUpdateDisplay repaints immediately
        for flag in getattr(project, "dirty_flag_resets", ()):
            addr = symbol_cache.get_variable_address(flag.variable_path)
            if addr:
                _poke_typed(dll_client, addr, flag.var_type, flag.reset_value)
                dirty_reset_count += 1

        # 6. Ensure AutoUpdateDisplay background tasks are running (never restart AutostartAll/Setup)
        for task_path in _discover_display_task_paths(project):
            task_addr = symbol_cache.get_task_address(task_path)
            if not task_addr:
                continue
            try:
                is_running, _esc = dll_client.task_present(task_addr)
            except Exception:
                is_running = False
            if not is_running:
                dll_client.begin_task(task_addr)
                display_started.append(task_path)

        log(
            f"Attached WITHOUT compile (keep running): linked {len(primary_pokes)} controls + "
            f"{len(alias_pokes)} aliases, hydrated {hydrated_count}, reset {dirty_reset_count} flags, "
            f"started {len(display_started)} display tasks"
        )
    else:
        startup_candidates = ["AutostartAll"]
        if project.root_plates:
            startup_candidates.append(f"{project.root_plates[0].name}.Setup")
        for task_path in startup_candidates:
            task_addr = symbol_cache.get_task_address(task_path)
            if task_addr:
                dll_client.begin_task(task_addr)
                startup_started.append(task_path)
        log(
            f"Attached WITHOUT compile (run setup): linked {len(primary_pokes)} controls + "
            f"{len(alias_pokes)} aliases, started {startup_started}"
        )

    return AttachSummary(
        identity=identity,
        simulation=is_sim,
        controls_linked=len(primary_pokes),
        controls_missing=controls_missing,
        aliases_linked=len(alias_pokes),
        hydrated_controls=hydrated_count,
        dirty_flags_reset=dirty_reset_count,
        display_tasks_started=display_started,
        startup_tasks_started=startup_started,
    )


class HardwareSession:
    """Active hardware connection pairing a `MotionDllClient`, `MailboxDispatcher`, and `SymbolCache`."""

    def __init__(self, project: Any, dll_client: Any, dispatcher: Any, symbol_cache: SymbolCache) -> None:
        self.project = project
        self.dll_client = dll_client
        self.dispatcher = dispatcher
        self.symbol_cache = symbol_cache

    @property
    def connected(self) -> bool:
        return bool(getattr(self.dll_client, "connected", False))

    def poll(self) -> int:
        return int(self.dispatcher.poll_and_dispatch(self.dll_client))

    def begin_task(self, target: Any) -> int:
        task_path = target.qualified_path if hasattr(target, "qualified_path") else str(target)
        task_addr = self.symbol_cache.get_task_address(task_path)
        if not task_addr:
            raise KeyError(f"Task address not found in symbol cache for {task_path!r}")
        return int(self.dll_client.begin_task(task_addr))

    def abort_task(self, target: Any) -> int:
        task_path = target.qualified_path if hasattr(target, "qualified_path") else str(target)
        task_addr = self.symbol_cache.get_task_address(task_path)
        if not task_addr:
            raise KeyError(f"Task address not found in symbol cache for {task_path!r}")
        return int(self.dll_client.abort_task(task_addr))

    def is_task_running(self, target: Any) -> bool:
        task_path = target.qualified_path if hasattr(target, "qualified_path") else str(target)
        task_addr = self.symbol_cache.get_task_address(task_path)
        if not task_addr:
            return False
        present, _esc = self.dll_client.task_present(task_addr)
        return bool(present)

    def shutdown_tasks(self) -> None:
        self.dll_client.shutdown_tasks()

    def trigger_ui_event(self, control_path: str, event_name: str) -> int:
        return self.begin_task(f"{control_path}.{event_name}")

    def read_variable(self, variable_path: str, var_type: str = "double") -> Any:
        addr = self.symbol_cache.get_variable_address(variable_path)
        if not addr:
            raise KeyError(f"Variable address not found in symbol cache for {variable_path!r}")
        return _peek_typed(self.dll_client, addr, var_type)

    def write_variable(self, variable_path: str, value: Any, var_type: str = "double") -> None:
        addr = self.symbol_cache.get_variable_address(variable_path)
        if not addr:
            raise KeyError(f"Variable address not found in symbol cache for {variable_path!r}")
        _poke_typed(self.dll_client, addr, var_type, value)

    def confirm_pending_prompts(self) -> int:
        return int(self.dispatcher.confirm_pending_prompts(self.dll_client))

    def close(self) -> None:
        try:
            self.dll_client.close()
        except Exception:
            pass
