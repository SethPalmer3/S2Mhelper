"""Offline Douloi Pascal Simulator & Cooperative RTOS Runtime for ui_host.

Parses the Douloi Pascal source generated from any Snap2Motion `.DSM` project
(`generate_project_pascal`) into a compact AST and executes user procedures,
functions, object methods, graphical-block procedures, and cooperative RTOS tasks
directly in Python — driving the live Tkinter UI adapters (`TkStaticAdapter`,
`TkButtonAdapter`, `TkEditorAdapter`, `TkListBoxAdapter`, `TkComboBoxAdapter`,
`TkPlateAdapter`, `TkPrompterAdapter`), `HostFileHandle` file I/O, and virtual
motion axes / digital & analog I/O.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import math
from pathlib import Path
import time
from typing import Any, Callable, Generator

from douloi_compiler.lexer import DouloiLexer, Token
from douloi_compiler.project_codegen import generate_project_pascal
from douloi_compiler.symbols import TARGET_PROFILES
from ui_host.mailbox_service import (
    DOULOI_DRAW_COLORS,
    ERR_OK,
    TYPE_BOOLEAN,
    TYPE_DOUBLE,
    TYPE_LONGINT,
    TYPE_SINGLE,
    TYPE_SMALLINT,
    TYPE_STRING,
    HostFileHandle,
    MailboxDispatcher,
    clamp_rgb_hex,
    format_numeric,
)


from ui_host.sim_parser import (
    AddrExpr,
    AssignStmt,
    BinaryExpr,
    BlockStmt,
    CallExpr,
    CallStmt,
    CaseStmt,
    DerefExpr,
    ExitStmt,
    ForStmt,
    IdentExpr,
    IfStmt,
    IndexExpr,
    LiteralExpr,
    LoopStmt,
    MemberExpr,
    ParamDecl,
    ProcDecl,
    ProgramAST,
    RepeatStmt,
    TaskAddrExpr,
    TryRecoverStmt,
    TypeSpec,
    UnaryExpr,
    VarDeclNode,
    WhileStmt,
    _ASTParser,
)

# ---------------------------------------------------------------------------
# Runtime Values, Virtual Hardware & RTOS Signals
# ---------------------------------------------------------------------------

class _YieldSig:
    pass


@dataclass
class _DelaySig:
    until_monotonic: float


@dataclass
class _WaitTaskSig:
    task_key: str


class _ExitFunc(Exception):
    pass


class _SimEscape(Exception):
    def __init__(self, code: int, message: str = "") -> None:
        super().__init__(message or f"Escape {code}")
        self.code = int(code)
        self.message = message


class Cell:
    """Mutable storage cell enabling true Douloi Pascal `var` pass-by-reference."""
    __slots__ = ("value", "type_spec")

    def __init__(self, value: Any, type_spec: TypeSpec | None = None) -> None:
        self.value = value
        self.type_spec = type_spec


class SimArray:
    """Bounds-indexed Douloi Pascal array backed by Cell elements."""

    def __init__(self, lower: int, upper: int, factory: Callable[[], Any]) -> None:
        self.lower = lower
        self.upper = upper
        self._factory = factory
        self.cells: dict[int, Cell] = {i: Cell(factory()) for i in range(lower, upper + 1)}

    def get_cell(self, index: int) -> Cell:
        idx = int(index)
        if idx not in self.cells:
            self.cells[idx] = Cell(self._factory())
        return self.cells[idx]

    def clone(self) -> SimArray:
        cp = SimArray(self.lower, self.upper, self._factory)
        for i, c in self.cells.items():
            cp.cells[i] = Cell(_clone_value(c.value), c.type_spec)
        return cp


class SimObject:
    """Runtime Douloi Pascal object/plate/record/control/hardware instance."""

    def __init__(
        self,
        type_name: str,
        path: str = "",
        *,
        parent_scope: SimObject | None = None,
        ui_adapter: Any = None,
        hardware: Any = None,
        file_handle: HostFileHandle | None = None,
    ) -> None:
        self.type_name = type_name
        self.path = path
        self.parent_scope = parent_scope
        self.fields: dict[str, Cell] = {}
        self.consts: dict[str, Any] = {}
        self.methods: dict[str, ProcDecl] = {}
        self.ui_adapter = ui_adapter
        self.hardware = hardware
        self.file_handle = file_handle

    def lookup_field(self, name: str) -> Cell | None:
        return self.fields.get(name.upper())

    def lookup_method(self, name: str) -> ProcDecl | None:
        return self.methods.get(name.upper())

    def clone(self) -> SimObject:
        cp = SimObject(
            self.type_name,
            self.path,
            parent_scope=self.parent_scope,
            ui_adapter=self.ui_adapter,
            hardware=self.hardware,
            file_handle=self.file_handle,
        )
        cp.consts = dict(self.consts)
        cp.methods = dict(self.methods)
        for k, cell in self.fields.items():
            cp.fields[k] = Cell(_clone_value(cell.value), cell.type_spec)
        return cp


def _clone_value(val: Any) -> Any:
    if isinstance(val, SimArray):
        return val.clone()
    if isinstance(val, SimObject):
        # UI/hardware handles are shallow-copied (just like 4-byte handles in Douloi Pascal!)
        if val.ui_adapter is not None or val.hardware is not None or val.file_handle is not None:
            return val
        return val.clone()
    return val


@dataclass
class VirtualAxis:
    name: str
    hw_index: int = 0
    motor_on: bool = False
    enabled: bool = True
    position: float = 0.0
    target: float = 0.0
    start_pos: float = 0.0
    speed: float = 100.0
    accel: float = 500.0
    decel: float = 500.0
    counts_per_unit: float = 1.0
    microsteps: int = 1
    inverted: bool = False
    moving: bool = False
    jogging: bool = False
    jog_velocity: float = 0.0
    move_start_t: float = 0.0
    move_duration: float = 0.0

    def begin_move_to(self, goal: float, move_scale: float = 0.12) -> None:
        self.update()
        self.jogging = False
        self.jog_velocity = 0.0
        self.start_pos = self.position
        self.target = float(goal)
        dist = abs(self.target - self.position)
        if dist < 1e-9:
            self.moving = False
            self.position = self.target
            return
        spd = max(abs(self.speed), 1.0)
        # Clamp simulated travel time so sequences run smoothly & briskly in offline UI
        raw_dur = dist / spd
        max_dur = 0.55 if dist > 60.0 else 0.35
        self.move_duration = max(0.03, min(max_dur, raw_dur * move_scale + 0.04))
        self.move_start_t = time.monotonic()
        self.moving = True

    def begin_jog(self, velocity: float) -> None:
        self.update()
        vel = float(velocity)
        if abs(vel) < 1e-12:
            self.stop()
            return
        self.start_pos = self.position
        self.jog_velocity = vel
        self.move_start_t = time.monotonic()
        self.jogging = True
        self.moving = True

    def stop(self) -> None:
        self.update()
        self.target = self.position
        self.jogging = False
        self.jog_velocity = 0.0
        self.moving = False

    def update(self) -> None:
        if not self.moving:
            return
        now = time.monotonic()
        elapsed = now - self.move_start_t
        if self.jogging:
            self.position = self.start_pos + self.jog_velocity * elapsed
            self.target = self.position
            return
        if elapsed >= self.move_duration or self.move_duration <= 0:
            self.position = self.target
            self.moving = False
        else:
            frac = elapsed / self.move_duration
            self.position = self.start_pos + (self.target - self.start_pos) * frac


@dataclass
class VirtualDigitalIO:
    name: str
    is_output: bool
    channel: int = 0
    inverted: bool = False
    state: bool = False


@dataclass
class VirtualAnalogIO:
    name: str
    is_output: bool
    channel: int = 0
    voltage: float = 2.5


@dataclass
class VirtualPersistent:
    name: str
    kind: str
    index: int = 0
    value: Any = 0


@dataclass
class SimTask:
    key: str
    display_name: str
    gen: Generator[Any, None, Any]
    sleep_until: float = 0.0
    wait_task_key: str | None = None
    finished: bool = False
    call_stack: list[str] = field(default_factory=list)


# Built-in UI methods that may be invoked unqualified inside a TPlate/control method
_UI_BUILTIN_METHODS: frozenset[str] = frozenset({
    "WRITE", "WRITELN", "READ", "READLN", "CLEAR", "RESET",
    "SETDECIMALPLACE", "SETCAPTION", "POPUP", "CLOSE",
    "SETSELECTIONINDEX", "GETSELECTIONINDEX",
    "SETCOORDINATEFRAME", "SETLINESTYLE", "SETLINECOLOR", "SETLINECOLORRGB",
    "SETBODYCOLOR", "SETBODYCOLORRGB", "SETTEXTHEIGHT",
    "DRAWLINE", "DRAWRECTANGLE", "DRAWELLIPSE", "DRAWCIRCLE",
    "DRAWTEXT", "DRAWBITMAP", "CLEARLAST", "UPDATE",
})


# ---------------------------------------------------------------------------
# Offline Simulator Engine
# ---------------------------------------------------------------------------

class OfflineSimulator:
    """Cooperative Douloi Pascal simulator wired to live Tkinter UI adapters & virtual hardware."""

    MAX_TASKS = 32

    def __init__(
        self,
        project: Any,
        dispatcher: MailboxDispatcher,
        *,
        target: str = "oem-2t",
        working_dir: Path | None = None,
        on_log: Callable[[str], None] | None = None,
        delay_scale: float = 0.25,
    ) -> None:
        self.project = project
        self.dispatcher = dispatcher
        self.target = target
        self.working_dir = Path(working_dir or dispatcher.working_dir)
        self.on_log = on_log or (lambda _m: None)
        self.delay_scale = delay_scale  # Scale Delay(ms) slightly so offline testing feels snappy

        self.globals: dict[str, Cell] = {}
        self.consts: dict[str, Any] = {
            "TRUE": True,
            "FALSE": False,
            "ON": True,
            "OFF": False,
            "PI": math.pi,
            "NIL": None,
            "XAXIS": 0, "YAXIS": 1, "ZAXIS": 2, "UAXIS": 3, "VAXIS": 4, "WAXIS": 5,
            "RAXIS": 6, "SAXIS": 7, "TAXIS": 8, "OAXIS": 9, "PAXIS": 10, "QAXIS": 11,
            "LAXIS": 12, "MAXIS": 13, "NAXIS": 14, "IAXIS": 15,
            # Douloi TPlate drawing colors (matching DOULOI_DRAW_COLORS)
            "BLACK": 0, "RED": 1, "GREEN": 2, "BLUE": 3, "YELLOW": 4,
            "MAGENTA": 5, "CYAN": 6, "WHITE": 7, "TRANSPARENT": 8,
            # Douloi TPlate line styles
            "SOLID": 0, "DASH": 1, "DOT": 2, "DASHDOT": 3, "DASHDOTDOT": 4, "NONE": 5,
        }
        self.types: dict[str, TypeSpec] = {}
        self.procs: dict[str, ProcDecl] = {}  # UPPER qualified path -> ProcDecl
        self._static_locals: dict[tuple[str, str], Cell] = {}

        # Virtual hardware registries (exposed to the Sim I/O & Axes window)
        self.axes: dict[str, VirtualAxis] = {}
        self.digital_inputs: dict[str, VirtualDigitalIO] = {}
        self.digital_outputs: dict[str, VirtualDigitalIO] = {}
        self.analog_ios: dict[str, VirtualAnalogIO] = {}
        self.persistents: dict[str, VirtualPersistent] = {}
        self.mem: dict[int, int] = {}

        # Extensible simulator physics hooks: fn(sim, event_name, target)
        # Events: "step", "read_digital", "write_digital", "read_analog", "proc_exit"
        self._physics_hooks: list[Callable[[OfflineSimulator, str, Any], None]] = []
        self._current_task_key: str = ""
        self._current_task: SimTask | None = None

        self.escape_code: int = 0
        self.sample_rate: int = 1000
        self._start_t = time.monotonic()

        self.tasks: dict[str, SimTask] = {}
        self._task_seq = 0
        self.running = False
        self.parse_error: str | None = None
        self.auto_sim_limits: bool = True
        self._dio_poll_counts: dict[str, tuple[int, float]] = {}
        self._step_dio_polls: dict[str, int] = {}

        self._load_project_ast()

    def _log(self, msg: str) -> None:
        self.on_log(msg)

    # --- Project AST Loading & Instantiation ---

    def _load_project_ast(self) -> None:
        gen = generate_project_pascal(self.project, target=self.target)
        profile = TARGET_PROFILES.get(self.target.lower())
        init_consts: dict[str, Any] = {}
        if profile is not None:
            init_consts[profile.controller_const.upper()] = profile.controller_const_val
        for _desc, defn, enabled in getattr(self.project.footer, "define_constants", ()):
            if enabled and "=" in defn:
                lhs, rhs = defn.split("=", 1)
                cname = lhs.replace("const", "").replace("CONST", "").strip().upper()
                rval = rhs.strip().rstrip(";").strip()
                try:
                    init_consts[cname] = int(rval, 0)
                except ValueError:
                    pass

        parser = _ASTParser(gen.source_aut, filename="source.aut", consts=init_consts)
        ast = parser.parse()
        self.consts.update(ast.consts)
        self.types.update(ast.types)
        self.procs.update(ast.procs)

        # Register global built-ins: Prompter, Server, IsoIo, BlockFile1..5, Axis[1..16]
        prompter_obj = SimObject("TPrompter", "Prompter", ui_adapter=self.dispatcher.prompter)
        self.globals["PROMPTER"] = Cell(prompter_obj)
        self.globals["SERVER"] = Cell(SimObject("TServer", "Server"))
        self.globals["ISOIO"] = Cell(SimObject("TIsoIo", "IsoIo"))

        for i in range(1, 6):
            fh = HostFileHandle(handle=60000 + i, path=self.working_dir / f"BlockFile{i}.txt")
            self.globals[f"BLOCKFILE{i}"] = Cell(SimObject("TFile", f"BlockFile{i}", file_handle=fh))

        axis_arr = SimArray(1, 16, lambda: SimObject("T1Axis", "Axis", hardware=VirtualAxis("Axis")))
        for i in range(1, 17):
            ax = VirtualAxis(f"Axis[{i}]", hw_index=i - 1)
            axis_arr.cells[i] = Cell(SimObject("T1Axis", f"Axis[{i}]", hardware=ax))
        self.globals["AXIS"] = Cell(axis_arr)

        # Instantiate all top-level project variables (axes, named I/Os, Main plate tree)
        for vd in ast.vars:
            val = self._instantiate_type(vd.type_spec, path=vd.name, parent_scope=None)
            self.globals[vd.name.upper()] = Cell(val, vd.type_spec)

        # Attach out-of-line qualified procedure definitions to their owning SimObject instances
        for qkey, pd in self.procs.items():
            if len(pd.qualified_path) >= 2:
                owner = self._resolve_object_by_path(pd.qualified_path[:-1])
                if owner is not None:
                    owner.methods[pd.name.upper()] = pd

    def _resolve_object_by_path(self, parts: list[str]) -> SimObject | None:
        if not parts:
            return None
        cell = self.globals.get(parts[0].upper())
        if cell is None or not isinstance(cell.value, SimObject):
            return None
        cur: SimObject = cell.value
        for part in parts[1:]:
            fc = cur.fields.get(part.upper())
            if fc is None or not isinstance(fc.value, SimObject):
                return None
            cur = fc.value
        return cur

    def _instantiate_type(self, ts: TypeSpec, path: str, parent_scope: SimObject | None) -> Any:
        if ts.kind == "primitive":
            u = ts.name.upper()
            if u == "BOOLEAN":
                return False
            if u in ("SINGLE", "DOUBLE", "NUMBER"):
                return 0.0
            return 0
        if ts.kind == "string":
            return ""
        if ts.kind == "pointer":
            return None
        if ts.kind == "array" and ts.elem_type is not None:
            return SimArray(
                ts.lower,
                ts.upper,
                lambda et=ts.elem_type, p=path, ps=parent_scope: self._instantiate_type(et, p, ps),
            )
        if ts.kind == "alias":
            u = ts.name.upper()
            # Built-in hardware & UI types
            if u in (
                "T1AXIS", "T2AXIS", "T3AXIS", "T4AXIS", "T5AXIS", "T6AXIS",
                "TDISTRIBUTEDT1AXIS", "TDISTRIBUTEDT2AXIS", "TDISTRIBUTEDT3AXIS",
                "TDISTRIBUTEDT4AXIS", "TDISTRIBUTEDT5AXIS", "TDISTRIBUTEDT6AXIS",
            ):
                ax = VirtualAxis(name=path or u)
                if path and "." not in path:
                    self.axes[path] = ax
                return SimObject(u, path, hardware=ax)
            if u in ("TDIGITALINPUT", "TDISTRIBUTEDDIGITALINPUT"):
                dio = VirtualDigitalIO(name=path or u, is_output=False)
                if path and "." not in path:
                    self.digital_inputs[path] = dio
                return SimObject(u, path, hardware=dio)
            if u in ("TDIGITALOUTPUT", "TDISTRIBUTEDDIGITALOUTPUT"):
                dio = VirtualDigitalIO(name=path or u, is_output=True)
                if path and "." not in path:
                    self.digital_outputs[path] = dio
                return SimObject(u, path, hardware=dio)
            if u in ("TANALOGINPUT", "TDISTRIBUTEDANALOGINPUT"):
                aio = VirtualAnalogIO(name=path or u, is_output=False)
                if path and "." not in path:
                    self.analog_ios[path] = aio
                return SimObject(u, path, hardware=aio)
            if u in ("TANALOGOUTPUT", "TDISTRIBUTEDANALOGOUTPUT"):
                aio = VirtualAnalogIO(name=path or u, is_output=True)
                if path and "." not in path:
                    self.analog_ios[path] = aio
                return SimObject(u, path, hardware=aio)
            if u.startswith("TPERSISTENT"):
                init_v: Any = False if "BOOLEAN" in u else (0.0 if ("SINGLE" in u or "DOUBLE" in u) else 0)
                pv = VirtualPersistent(name=path or u, kind=u, value=init_v)
                if path:
                    self.persistents[path] = pv
                return SimObject(u, path, hardware=pv)
            if u in ("TSTATIC", "TBUTTON", "TEDITOR", "TLISTBOX", "TPLATE", "TPROMPTER"):
                adapter = self.dispatcher.controls_by_path.get(path.upper()) if path else None
                return SimObject(u, path, parent_scope=parent_scope, ui_adapter=adapter)
            if u == "TFILE":
                fh = HostFileHandle(handle=61000, path=self.working_dir / f"{path or 'file'}.txt")
                return SimObject("TFile", path, file_handle=fh)
            # User-defined type alias
            resolved = self.types.get(u)
            if resolved is not None:
                return self._instantiate_type(resolved, path, parent_scope)
            return SimObject(ts.name, path, parent_scope=parent_scope)

        if ts.kind in ("record", "object"):
            adapter = self.dispatcher.controls_by_path.get(path.upper()) if path else None
            obj = SimObject(ts.name, path, parent_scope=parent_scope, ui_adapter=adapter)
            obj.consts.update(ts.consts)
            obj.methods.update(ts.methods)
            for fnm, fts, _is_static in ts.fields:
                child_path = f"{path}.{fnm}" if path else fnm
                fval = self._instantiate_type(fts, path=child_path, parent_scope=obj)
                obj.fields[fnm.upper()] = Cell(fval, fts)
            return obj

        return 0

    # --- Task Lifecycle ---

    def start_startup(self) -> None:
        self.running = True
        if "AUTOSTARTALL" in self.procs:
            self.start_task("AutostartAll")
        elif "MAIN.SETUP" in self.procs:
            self.start_task("Main.Setup")

        # Match Snap2Motion PC host startup: run plate AutoSetup procedures
        # (which initialize display managers & spawn their AutoUpdateDisplay tasks),
        # plus any plate AutoUpdateDisplay that does not have a sibling AutoSetup.
        auto_setup_owners: set[str] = set()
        for key, pd in self.procs.items():
            if pd.body is None:
                continue
            if key.endswith(".AUTOSETUP"):
                owner_prefix = key.rsplit(".", 1)[0]
                auto_setup_owners.add(owner_prefix)
                self.start_task(".".join(pd.qualified_path))

        for key, pd in self.procs.items():
            if pd.body is None:
                continue
            if key.endswith(".AUTOUPDATEDISPLAY"):
                owner_prefix = key.rsplit(".", 1)[0]
                if owner_prefix not in auto_setup_owners:
                    self.start_task(".".join(pd.qualified_path))

    def resolve_proc(self, proc_path: str) -> tuple[ProcDecl | None, SimObject | None]:
        key = proc_path.upper()
        pd = self.procs.get(key)
        owner: SimObject | None = None
        if pd is None:
            parts = proc_path.split(".")
            if len(parts) >= 2:
                owner = self._resolve_object_by_path(parts[:-1])
                if owner is not None:
                    pd = owner.lookup_method(parts[-1])
        else:
            if len(pd.qualified_path) >= 2:
                owner = self._resolve_object_by_path(pd.qualified_path[:-1])
        return pd, owner

    def is_empty_proc(self, proc_path: str) -> bool:
        pd, _ = self.resolve_proc(proc_path)
        return pd is not None and pd.body is not None and len(pd.body.stmts) == 0

    def start_task(self, proc_path: str, args: list[Any] | None = None) -> bool:
        key = proc_path.upper()
        pd, owner = self.resolve_proc(proc_path)

        if pd is None or pd.body is None:
            self._log(f"[Offline Sim] No body found for procedure {proc_path}")
            return False

        # Quietly succeed for empty stub procedures (e.g., default empty MouseDown/MouseUp)
        if not pd.body.stmts:
            return True

        # If this exact task is already running (e.g., AutoUpdateDisplay), don't spawn a duplicate
        if key in self.tasks and not self.tasks[key].finished:
            self._log(f"[Offline Sim] Task {proc_path} is already running")
            return True

        if len(self.tasks) >= self.MAX_TASKS:
            self._log(f"[Offline Sim] Escape 20: max tasks ({self.MAX_TASKS}) reached for {proc_path}")
            return False

        self.running = True
        gen = self._run_task_wrapper(proc_path, pd, owner, args or [])
        self.tasks[key] = SimTask(key=key, display_name=proc_path, gen=gen)
        return True

    def abort_task(self, proc_path: str) -> None:
        key = proc_path.upper()
        t = self.tasks.pop(key, None)
        if t is not None:
            t.finished = True
            try:
                t.gen.close()
            except Exception:
                pass

    def task_present(self, proc_path: str) -> bool:
        t = self.tasks.get(proc_path.upper())
        return t is not None and not t.finished

    def stop_all_tasks(self) -> None:
        for t in list(self.tasks.values()):
            t.finished = True
            try:
                t.gen.close()
            except Exception:
                pass
        self.tasks.clear()
        for ax in self.axes.values():
            ax.stop()
        self.running = False

    def step(
        self,
        max_steps_per_task: int = 350,
        *,
        max_rounds: int = 24,
        time_budget_ms: float = 6.0,
    ) -> int:
        """Advance all ready simulated tasks cooperatively; returns count of active tasks."""
        for ax in self.axes.values():
            ax.update()
        self._dispatch_physics_hooks("step", None)

        deadline = time.monotonic() + max(0.5, float(time_budget_ms)) / 1000.0
        # Background polling loops (AutoUpdateDisplay / MaintainFifo) only need 1 pass per UI tick
        bg_ran_once: set[str] = set()
        self._step_dio_polls: dict[str, int] = {}

        for _round in range(max(1, max_rounds)):
            now = time.monotonic()
            done_keys: list[str] = []
            progressed_non_bg = False

            for key, task in list(self.tasks.items()):
                if task.finished:
                    done_keys.append(key)
                    continue
                if key in bg_ran_once:
                    continue
                if task.wait_task_key is not None:
                    if self.task_present(task.wait_task_key):
                        continue
                    task.wait_task_key = None
                if task.sleep_until > now:
                    continue

                is_bg = key.endswith(".AUTOUPDATEDISPLAY") or key.endswith(".MAINTAINFIFO")
                self._current_task_key = key
                self._current_task = task
                steps = 0
                while steps < max_steps_per_task:
                    steps += 1
                    try:
                        sig = next(task.gen)
                    except StopIteration:
                        task.finished = True
                        done_keys.append(key)
                        break
                    except Exception as exc:
                        self._log(f"[Offline Sim] Error in {task.display_name}: {exc}")
                        task.finished = True
                        done_keys.append(key)
                        break

                    if isinstance(sig, _YieldSig):
                        if is_bg:
                            bg_ran_once.add(key)
                        else:
                            progressed_non_bg = True
                        break
                    if isinstance(sig, _DelaySig):
                        task.sleep_until = sig.until_monotonic
                        break
                    if isinstance(sig, _WaitTaskSig):
                        task.wait_task_key = sig.task_key
                        break
                self._current_task_key = ""
                self._current_task = None

            for k in done_keys:
                self.tasks.pop(k, None)

            if not progressed_non_bg or time.monotonic() >= deadline:
                break

        return len(self.tasks)

    def _run_task_wrapper(
        self, task_name: str, pd: ProcDecl, owner: SimObject | None, args: list[Any]
    ) -> Generator[Any, None, None]:
        try:
            yield from self._exec_proc(pd, owner, args)
        except _SimEscape as esc:
            self.escape_code = esc.code
            self._log(f"[Offline Sim] Unhandled Escape {esc.code} in {task_name}" + (f": {esc.message}" if esc.message else ""))

    # --- Execution Engine ---

    def _exec_proc(
        self,
        pd: ProcDecl,
        owner: SimObject | None,
        arg_cells_or_vals: list[Any],
    ) -> Generator[Any, None, Any]:
        locals_map: dict[str, Cell] = {}
        proc_key = ".".join(pd.qualified_path).upper()

        # Bind parameters
        for i, pdecl in enumerate(pd.params):
            passed = arg_cells_or_vals[i] if i < len(arg_cells_or_vals) else None
            if pdecl.is_var:
                if isinstance(passed, Cell):
                    locals_map[pdecl.name.upper()] = passed
                else:
                    locals_map[pdecl.name.upper()] = Cell(passed, pdecl.type_spec)
            else:
                val = passed.value if isinstance(passed, Cell) else passed
                locals_map[pdecl.name.upper()] = Cell(_clone_value(val), pdecl.type_spec)

        # Function return cell (accessible by function name and Result)
        result_cell: Cell | None = None
        if pd.is_func and pd.return_type is not None:
            init_r = self._instantiate_type(pd.return_type, "", owner)
            result_cell = Cell(init_r, pd.return_type)
            locals_map[pd.name.upper()] = result_cell
            locals_map["RESULT"] = result_cell

        # Local variables (static locals persist across calls!)
        for vd in pd.local_vars:
            ukey = vd.name.upper()
            if vd.is_static:
                skey = (proc_key, ukey)
                if skey not in self._static_locals:
                    self._static_locals[skey] = Cell(
                        self._instantiate_type(vd.type_spec, "", owner), vd.type_spec
                    )
                locals_map[ukey] = self._static_locals[skey]
            else:
                locals_map[ukey] = Cell(
                    self._instantiate_type(vd.type_spec, "", owner), vd.type_spec
                )

        if pd.body is not None:
            cur_task = self._current_task
            if cur_task is not None:
                cur_task.call_stack.append(proc_key)
            try:
                yield from self._exec_stmt(pd.body, owner, locals_map, pd.local_consts)
            except _ExitFunc:
                pass
            finally:
                if cur_task is not None and cur_task.call_stack:
                    cur_task.call_stack.pop()
            if self._physics_hooks:
                self._dispatch_physics_hooks("proc_exit", (proc_key, arg_cells_or_vals))

        return result_cell.value if result_cell is not None else None

    def _exec_stmt(
        self,
        stmt: Any,
        owner: SimObject | None,
        locals_map: dict[str, Cell],
        local_consts: dict[str, Any],
    ) -> Generator[Any, None, None]:
        if stmt is None:
            return
        if isinstance(stmt, BlockStmt):
            for s in stmt.stmts:
                yield from self._exec_stmt(s, owner, locals_map, local_consts)
            return

        if isinstance(stmt, AssignStmt):
            cell = yield from self._eval_lvalue(stmt.target, owner, locals_map, local_consts)
            val = yield from self._eval_expr(stmt.value, owner, locals_map, local_consts)
            if cell is not None:
                cell.value = _clone_value(val)
            return

        if isinstance(stmt, CallStmt):
            yield from self._eval_call_or_proc(stmt.expr, owner, locals_map, local_consts)
            return

        if isinstance(stmt, IfStmt):
            cond = yield from self._eval_expr(stmt.cond, owner, locals_map, local_consts)
            if bool(cond):
                yield from self._exec_stmt(stmt.then_stmt, owner, locals_map, local_consts)
            elif stmt.else_stmt is not None:
                yield from self._exec_stmt(stmt.else_stmt, owner, locals_map, local_consts)
            return

        if isinstance(stmt, WhileStmt):
            iters = 0
            while True:
                cond = yield from self._eval_expr(stmt.cond, owner, locals_map, local_consts)
                if not bool(cond):
                    break
                yield from self._exec_stmt(stmt.body, owner, locals_map, local_consts)
                iters += 1
                if iters % 64 == 0:
                    yield _YieldSig()
            return

        if isinstance(stmt, RepeatStmt):
            iters = 0
            while True:
                for s in stmt.stmts:
                    yield from self._exec_stmt(s, owner, locals_map, local_consts)
                cond = yield from self._eval_expr(stmt.cond, owner, locals_map, local_consts)
                if bool(cond):
                    break
                iters += 1
                if iters % 64 == 0:
                    yield _YieldSig()
            return

        if isinstance(stmt, ForStmt):
            cell = self._lookup_var_cell(stmt.var_name, owner, locals_map)
            start_v = int(round(float((yield from self._eval_expr(stmt.start_expr, owner, locals_map, local_consts)) or 0)))
            end_v = int(round(float((yield from self._eval_expr(stmt.end_expr, owner, locals_map, local_consts)) or 0)))
            step = -1 if stmt.downto else 1
            cur = start_v
            while (cur >= end_v) if stmt.downto else (cur <= end_v):
                if cell is not None:
                    cell.value = cur
                yield from self._exec_stmt(stmt.body, owner, locals_map, local_consts)
                cur += step
            return

        if isinstance(stmt, LoopStmt):
            cnt = int(round(float((yield from self._eval_expr(stmt.count_expr, owner, locals_map, local_consts)) or 0)))
            for i in range(max(0, cnt)):
                yield from self._exec_stmt(stmt.body, owner, locals_map, local_consts)
                if i % 64 == 63:
                    yield _YieldSig()
            return

        if isinstance(stmt, CaseStmt):
            val = yield from self._eval_expr(stmt.expr, owner, locals_map, local_consts)
            matched = False
            for labels, branch_stmt in stmt.branches:
                for lo_e, hi_e in labels:
                    lo_v = yield from self._eval_expr(lo_e, owner, locals_map, local_consts)
                    if hi_e is not None:
                        hi_v = yield from self._eval_expr(hi_e, owner, locals_map, local_consts)
                        if lo_v <= val <= hi_v:
                            matched = True
                            break
                    elif val == lo_v:
                        matched = True
                        break
                if matched:
                    yield from self._exec_stmt(branch_stmt, owner, locals_map, local_consts)
                    break
            if not matched and stmt.else_stmt is not None:
                yield from self._exec_stmt(stmt.else_stmt, owner, locals_map, local_consts)
            return

        if isinstance(stmt, TryRecoverStmt):
            try:
                yield from self._exec_stmt(stmt.try_stmt, owner, locals_map, local_consts)
            except _SimEscape as esc:
                self.escape_code = esc.code
                yield from self._exec_stmt(stmt.recover_stmt, owner, locals_map, local_consts)
            return

        if isinstance(stmt, ExitStmt):
            raise _ExitFunc()

    # --- Scope & Designator Resolution ---

    def _lookup_var_cell(self, name: str, owner: SimObject | None, locals_map: dict[str, Cell]) -> Cell | None:
        u = name.upper()
        if u in locals_map:
            return locals_map[u]
        cur = owner
        while cur is not None:
            c = cur.fields.get(u)
            if c is not None:
                return c
            cur = cur.parent_scope
        return self.globals.get(u)

    def _lookup_const(self, name: str, owner: SimObject | None, local_consts: dict[str, Any]) -> tuple[bool, Any]:
        u = name.upper()
        if u in local_consts:
            return True, local_consts[u]
        cur = owner
        while cur is not None:
            if u in cur.consts:
                return True, cur.consts[u]
            cur = cur.parent_scope
        if u in self.consts:
            return True, self.consts[u]
        return False, None

    def _lookup_method_in_scope(self, name: str, owner: SimObject | None) -> tuple[ProcDecl | None, SimObject | None]:
        u = name.upper()
        cur = owner
        while cur is not None:
            m = cur.methods.get(u)
            if m is not None:
                return m, cur
            cur = cur.parent_scope
        if u in self.procs:
            return self.procs[u], None
        return None, None

    def _eval_lvalue(
        self,
        expr: Any,
        owner: SimObject | None,
        locals_map: dict[str, Cell],
        local_consts: dict[str, Any],
    ) -> Generator[Any, None, Cell | None]:
        if isinstance(expr, IdentExpr):
            return self._lookup_var_cell(expr.name, owner, locals_map)
        if isinstance(expr, MemberExpr):
            obj_val = yield from self._eval_expr(expr.obj, owner, locals_map, local_consts)
            if isinstance(obj_val, SimObject):
                return obj_val.fields.get(expr.member.upper())
            return None
        if isinstance(expr, IndexExpr):
            arr_val = yield from self._eval_expr(expr.obj, owner, locals_map, local_consts)
            cell: Cell | None = None
            cur = arr_val
            for idx_e in expr.indices:
                iv = int(round(float((yield from self._eval_expr(idx_e, owner, locals_map, local_consts)) or 0)))
                if isinstance(cur, SimArray):
                    cell = cur.get_cell(iv)
                    cur = cell.value
                else:
                    return None
            return cell
        if isinstance(expr, DerefExpr):
            v = yield from self._eval_expr(expr.obj, owner, locals_map, local_consts)
            return v if isinstance(v, Cell) else None
        return None

    def _resolve_task_path(self, target: Any, owner: SimObject | None) -> str:
        if isinstance(target, IdentExpr):
            pd, m_owner = self._lookup_method_in_scope(target.name, owner)
            if pd is not None:
                if m_owner is not None and m_owner.path:
                    return f"{m_owner.path}.{pd.name}"
                return ".".join(pd.qualified_path)
            return target.name
        if isinstance(target, MemberExpr):
            prefix = self._resolve_task_path(target.obj, owner)
            return f"{prefix}.{target.member}"
        return ""

    def _eval_expr(
        self,
        expr: Any,
        owner: SimObject | None,
        locals_map: dict[str, Cell],
        local_consts: dict[str, Any],
    ) -> Generator[Any, None, Any]:
        if isinstance(expr, LiteralExpr):
            return expr.value

        if isinstance(expr, TaskAddrExpr):
            return self._resolve_task_path(expr.target, owner)

        if isinstance(expr, AddrExpr):
            return (yield from self._eval_lvalue(expr.target, owner, locals_map, local_consts))

        if isinstance(expr, UnaryExpr):
            v = yield from self._eval_expr(expr.operand, owner, locals_map, local_consts)
            if expr.op == "-":
                return -(v or 0)
            if expr.op == "+":
                return +(v or 0)
            if expr.op == "NOT":
                if isinstance(v, bool):
                    return not v
                return ~int(v or 0)
            return v

        if isinstance(expr, BinaryExpr):
            op = expr.op
            lv = yield from self._eval_expr(expr.left, owner, locals_map, local_consts)
            rv = yield from self._eval_expr(expr.right, owner, locals_map, local_consts)
            if op == "+":
                if isinstance(lv, str) or isinstance(rv, str):
                    return str(lv) + str(rv)
                return (lv or 0) + (rv or 0)
            if op == "-":
                return (lv or 0) - (rv or 0)
            if op == "*":
                return (lv or 0) * (rv or 0)
            if op == "/":
                return float(lv or 0) / float(rv) if rv else 0.0
            if op == "DIV":
                return int(lv or 0) // int(rv) if int(rv or 0) else 0
            if op == "MOD":
                return int(lv or 0) % int(rv) if int(rv or 0) else 0
            if op == "AND":
                if isinstance(lv, bool) and isinstance(rv, bool):
                    return lv and rv
                return int(lv or 0) & int(rv or 0)
            if op == "OR":
                if isinstance(lv, bool) and isinstance(rv, bool):
                    return lv or rv
                return int(lv or 0) | int(rv or 0)
            if op == "XOR":
                if isinstance(lv, bool) and isinstance(rv, bool):
                    return lv ^ rv
                return int(lv or 0) ^ int(rv or 0)
            if op == "SHL":
                return int(lv or 0) << int(rv or 0)
            if op == "SHR":
                return int(lv or 0) >> int(rv or 0)
            if op == "=":
                return lv == rv
            if op == "<>":
                return lv != rv
            if op == "<":
                return (lv or 0) < (rv or 0)
            if op == "<=":
                return (lv or 0) <= (rv or 0)
            if op == ">":
                return (lv or 0) > (rv or 0)
            if op == ">=":
                return (lv or 0) >= (rv or 0)
            return 0

        if isinstance(expr, IdentExpr):
            u = expr.name.upper()
            if u == "ESCAPECODE":
                return self.escape_code
            if u == "SAMPLECOUNTER":
                return int((time.monotonic() - self._start_t) * self.sample_rate)
            cell = self._lookup_var_cell(expr.name, owner, locals_map)
            if cell is not None:
                return cell.value
            found, cval = self._lookup_const(expr.name, owner, local_consts)
            if found:
                return cval
            # Zero-arg function call without parentheses (Pascal style!)
            pd, m_owner = self._lookup_method_in_scope(expr.name, owner)
            if pd is not None:
                return (yield from self._exec_proc(pd, m_owner, []))
            return (yield from self._call_builtin_free(u, [], owner, locals_map, local_consts))

        if isinstance(expr, MemberExpr):
            obj_val = yield from self._eval_expr(expr.obj, owner, locals_map, local_consts)
            if isinstance(obj_val, SimObject):
                u = expr.member.upper()
                fc = obj_val.fields.get(u)
                if fc is not None:
                    return fc.value
                if u in obj_val.consts:
                    return obj_val.consts[u]
                # Zero-arg method call without parentheses (e.g. Sensor.IsOn, Axis.ActualPosition, Axis.MoveIsFinished)
                return (yield from self._invoke_object_method(obj_val, expr.member, [], owner, locals_map, local_consts))
            return 0

        if isinstance(expr, IndexExpr):
            arr_val = yield from self._eval_expr(expr.obj, owner, locals_map, local_consts)
            cur = arr_val
            for idx_e in expr.indices:
                iv = int(round(float((yield from self._eval_expr(idx_e, owner, locals_map, local_consts)) or 0)))
                if isinstance(cur, SimArray):
                    cur = cur.get_cell(iv).value
                elif isinstance(cur, str):
                    # Pascal 1-based string indexing
                    cur = ord(cur[iv - 1]) if 1 <= iv <= len(cur) else 0
                else:
                    return 0
            return cur

        if isinstance(expr, DerefExpr):
            v = yield from self._eval_expr(expr.obj, owner, locals_map, local_consts)
            return v.value if isinstance(v, Cell) else v

        if isinstance(expr, CallExpr):
            return (yield from self._eval_call_or_proc(expr, owner, locals_map, local_consts))

        return 0

    def _eval_call_or_proc(
        self,
        expr: Any,
        owner: SimObject | None,
        locals_map: dict[str, Cell],
        local_consts: dict[str, Any],
    ) -> Generator[Any, None, Any]:
        if isinstance(expr, CallExpr):
            callee = expr.callee
            raw_args = expr.args
        else:
            callee = expr
            raw_args = []

        # Method call: obj.Method(args)
        if isinstance(callee, MemberExpr):
            obj_val = yield from self._eval_expr(callee.obj, owner, locals_map, local_consts)
            if isinstance(obj_val, SimObject):
                return (yield from self._invoke_object_method(obj_val, callee.member, raw_args, owner, locals_map, local_consts))
            return None

        # Free procedure / function / typecast / built-in
        if isinstance(callee, IdentExpr):
            u = callee.name.upper()
            # Explicit type cast like T1Axis(Traverse) or TDistributedT1Axis(anAxis)
            if len(raw_args) == 1 and (
                u in self.types
                or u in ("T1AXIS", "T2AXIS", "T3AXIS", "T4AXIS", "T5AXIS", "T6AXIS", "TDISTRIBUTEDT1AXIS", "LONGINT", "INTEGER", "DOUBLE", "SINGLE", "BOOLEAN")
            ):
                v = yield from self._eval_expr(raw_args[0], owner, locals_map, local_consts)
                if u in ("LONGINT", "INTEGER"):
                    return int(v or 0)
                if u in ("DOUBLE", "SINGLE"):
                    return float(v or 0)
                if u == "BOOLEAN":
                    return bool(v)
                return v

            pd, m_owner = self._lookup_method_in_scope(callee.name, owner)
            if pd is not None:
                eval_args = yield from self._eval_call_args(pd.params, raw_args, owner, locals_map, local_consts)
                return (yield from self._exec_proc(pd, m_owner, eval_args))

            # Unqualified built-in UI method called from inside a TPlate / control method
            # (e.g., LED1.Turn calling SetBodyColor(red), DrawRectangle(...), Clear)
            if owner is not None and owner.ui_adapter is not None and u in _UI_BUILTIN_METHODS:
                return (yield from self._invoke_object_method(owner, callee.name, raw_args, owner, locals_map, local_consts))

            return (yield from self._call_builtin_free(u, raw_args, owner, locals_map, local_consts))

        return None

    def _eval_call_args(
        self,
        params: list[ParamDecl],
        raw_args: list[Any],
        owner: SimObject | None,
        locals_map: dict[str, Cell],
        local_consts: dict[str, Any],
    ) -> Generator[Any, None, list[Any]]:
        out: list[Any] = []
        for i, arg_expr in enumerate(raw_args):
            is_var = i < len(params) and params[i].is_var
            if is_var:
                cell = yield from self._eval_lvalue(arg_expr, owner, locals_map, local_consts)
                if cell is not None:
                    out.append(cell)
                else:
                    val = yield from self._eval_expr(arg_expr, owner, locals_map, local_consts)
                    out.append(Cell(val))
            else:
                val = yield from self._eval_expr(arg_expr, owner, locals_map, local_consts)
                out.append(val)
        return out

    # --- Built-in Object Methods (UI Controls, Files, Virtual Axes, I/O) ---

    def _invoke_object_method(
        self,
        obj: SimObject,
        method_name: str,
        raw_args: list[Any],
        caller_owner: SimObject | None,
        locals_map: dict[str, Cell],
        local_consts: dict[str, Any],
    ) -> Generator[Any, None, Any]:
        u = method_name.upper()

        # 1. User-defined method on the object
        pd = obj.lookup_method(u)
        if pd is not None:
            eval_args = yield from self._eval_call_args(pd.params, raw_args, caller_owner, locals_map, local_consts)
            return (yield from self._exec_proc(pd, obj, eval_args))

        # 1b. Read / Readln take var lvalues on UI controls and TFile handles
        if u in ("READ", "READLN") and (obj.ui_adapter is not None or obj.file_handle is not None):
            consume_nl = (u == "READLN")
            if obj.ui_adapter is not None:
                ad = obj.ui_adapter
                if not raw_args:
                    ad.read_line(consume_newline=consume_nl)
                    return None
                for idx, arg_expr in enumerate(raw_args):
                    cell = yield from self._eval_lvalue(arg_expr, caller_owner, locals_map, local_consts)
                    line, err = ad.read_line(consume_newline=(consume_nl and idx == len(raw_args) - 1))
                    if err != ERR_OK:
                        raise _SimEscape(err, f"Read failed on {obj.path}")
                    if cell is not None:
                        cell.value = self._coerce_read_value(line, cell)
                return None
            fh = obj.file_handle
            assert fh is not None
            if not raw_args:
                fh.read_typed(TYPE_STRING, consume_newline=consume_nl)
                return None
            for idx, arg_expr in enumerate(raw_args):
                cell = yield from self._eval_lvalue(arg_expr, caller_owner, locals_map, local_consts)
                tcode = self._cell_mailbox_type(cell)
                val, _tname, err = fh.read_typed(tcode, consume_newline=(consume_nl and idx == len(raw_args) - 1))
                if err != ERR_OK:
                    raise _SimEscape(err, f"File read error ({err}) on {fh.path}")
                if cell is not None:
                    cell.value = bool(val) if tcode == TYPE_BOOLEAN else val
            return None

        # Evaluate arguments for built-in methods
        vals: list[Any] = []
        for a in raw_args:
            vals.append((yield from self._eval_expr(a, caller_owner, locals_map, local_consts)))

        # 2. UI Control Adapters (TStatic, TButton, TEditor, TListBox, TPlate, TPrompter)
        if obj.ui_adapter is not None:
            ad = obj.ui_adapter
            if u in ("WRITE", "WRITELN"):
                parts = []
                w, dec = ad.get_decimal_place()
                for v in vals:
                    if isinstance(v, bool):
                        parts.append("TRUE" if v else "FALSE")
                    elif isinstance(v, float):
                        parts.append(format_numeric(v, w, dec, True))
                    elif isinstance(v, int):
                        parts.append(format_numeric(v, w, dec, False))
                    else:
                        parts.append(str(v))
                ad.write_text("".join(parts), newline=(u == "WRITELN"))
                return None
            if u == "CLEAR":
                ad.clear()
                return None
            if u == "RESET":
                ad.reset_cursor()
                return None
            if u == "SETDECIMALPLACE" and len(vals) >= 2:
                ad.set_decimal_place(int(vals[0]), int(vals[1]))
                return None
            if u == "SETCAPTION" and vals:
                ad.set_caption(str(vals[0]))
                return None
            if u == "POPUP":
                ad.popup()
                return None
            if u == "CLOSE":
                ad.close_plate()
                return None
            if u == "SETSELECTIONINDEX" and vals:
                ad.set_selection_index(int(vals[0]))
                return None
            if u == "GETSELECTIONINDEX":
                return ad.get_selection_index()
            # TPlate 2D drawing methods
            if u == "SETCOORDINATEFRAME" and len(vals) >= 4:
                ad.set_coordinate_frame(float(vals[0]), float(vals[1]), float(vals[2]), float(vals[3]))
                return None
            if u == "SETLINESTYLE" and vals:
                ad.set_line_style(int(vals[0]))
                return None
            if u == "SETLINECOLOR" and vals:
                ad.set_line_color(DOULOI_DRAW_COLORS.get(int(vals[0]), "#000000"))
                return None
            if u == "SETLINECOLORRGB" and len(vals) >= 3:
                ad.set_line_color(clamp_rgb_hex(int(vals[0]), int(vals[1]), int(vals[2])))
                return None
            if u == "SETBODYCOLOR" and vals:
                ad.set_body_color(DOULOI_DRAW_COLORS.get(int(vals[0]), ""))
                return None
            if u == "SETBODYCOLORRGB" and len(vals) >= 3:
                ad.set_body_color(clamp_rgb_hex(int(vals[0]), int(vals[1]), int(vals[2])))
                return None
            if u == "SETTEXTHEIGHT" and vals:
                ad.set_text_height(float(vals[0]))
                return None
            if u == "DRAWLINE" and len(vals) >= 4:
                ad.draw_line(float(vals[0]), float(vals[1]), float(vals[2]), float(vals[3]))
                return None
            if u == "DRAWRECTANGLE" and len(vals) >= 4:
                ad.draw_rectangle(float(vals[0]), float(vals[1]), float(vals[2]), float(vals[3]))
                return None
            if u == "DRAWELLIPSE" and len(vals) >= 4:
                ad.draw_ellipse(float(vals[0]), float(vals[1]), float(vals[2]), float(vals[3]))
                return None
            if u == "DRAWCIRCLE" and len(vals) >= 3:
                ad.draw_circle(float(vals[0]), float(vals[1]), float(vals[2]))
                return None
            if u == "DRAWTEXT" and len(vals) >= 3:
                ad.draw_text(float(vals[0]), float(vals[1]), str(vals[2]))
                return None
            if u == "DRAWBITMAP" and len(vals) >= 3:
                if hasattr(ad, "draw_bitmap"):
                    ad.draw_bitmap(float(vals[0]), float(vals[1]), str(vals[2]))
                return None
            if u == "CLEARLAST":
                ad.clear_last()
                return None
            if u == "UPDATE":
                if hasattr(ad, "update_plate"):
                    ad.update_plate()
                elif hasattr(ad, "update_canvas"):
                    ad.update_canvas()
                return None
            return None

        # 3. Host File I/O (TFile / BlockFile1..5)
        if obj.file_handle is not None:
            fh = obj.file_handle
            if u == "ASSIGN" and vals:
                fh.path = self.dispatcher._resolve_file_path(str(vals[0]))
                return None
            if u == "RESET":
                err = fh.reset()
                if err != ERR_OK:
                    raise _SimEscape(err, f"File not found: {fh.path}")
                return None
            if u == "REWRITE":
                err = fh.rewrite()
                if err != ERR_OK:
                    raise _SimEscape(err, f"Cannot create file: {fh.path}")
                return None
            if u == "CLOSE":
                fh.close()
                return None
            if u in ("ENDOFFILE", "EOF"):
                eof, _ = fh.is_eof()
                return eof
            if u in ("WRITE", "WRITELN"):
                text = "".join(str(v) for v in vals)
                fh.write(text, newline=(u == "WRITELN"))
                return None
            return None

        # 4. Virtual Hardware Objects
        hw = obj.hardware
        if isinstance(hw, VirtualAxis):
            hw.update()
            if u in ("INITIALIZE", "INIT"):
                if len(vals) >= 2 and isinstance(vals[0], SimObject) and isinstance(vals[1], (int, float)):
                    hw.hw_index = int(vals[1])
                elif vals and isinstance(vals[0], (int, float)):
                    hw.hw_index = int(vals[0])
                return None
            if u == "SETMOTOR":
                hw.motor_on = bool(vals[0]) if vals else False
                return None
            if u == "MOTORISON":
                return hw.motor_on
            if u == "SETENABLE":
                hw.enabled = bool(vals[0]) if vals else False
                return None
            if u == "ENABLEISON":
                return hw.enabled
            if u == "SETSPEED" and vals:
                hw.speed = float(vals[0])
                return None
            if u == "SPEED":
                return hw.speed
            if u == "SETACCEL" and vals:
                hw.accel = float(vals[0])
                return None
            if u == "ACCEL":
                return hw.accel
            if u == "SETDECEL" and vals:
                hw.decel = float(vals[0])
                return None
            if u == "DECEL":
                return hw.decel
            if u == "SETCOUNTSPERUSERUNIT" and vals:
                hw.counts_per_unit = float(vals[0])
                return None
            if u == "SETMICROSTEPSPERSTEP" and vals:
                hw.microsteps = int(vals[0])
                return None
            if u == "SETCOORDINATEINVERSION" and vals:
                hw.inverted = bool(vals[0])
                return None
            if u in ("SETACTUALPOSITION", "SETCOMMANDEDPOSITION", "SETCOMMANDPOSITION", "SETPOSITION") and vals:
                hw.position = float(vals[0])
                hw.target = hw.position
                hw.moving = False
                return None
            if u in ("ACTUALPOSITION", "COMMANDEDPOSITION", "COMMANDPOSITION", "PROFILEPOSITION", "POSITION"):
                return hw.position
            if u in ("PROFILEVELOCITY", "ACTUALVELOCITY", "VELOCITY"):
                if hw.jogging:
                    return hw.jog_velocity
                return hw.speed if hw.moving else 0.0
            if u == "JOG" and vals:
                hw.begin_jog(float(vals[0]))
                return None
            if u == "ISMOVING":
                return hw.moving
            if u in ("WAITFORMOVE", "WAITUNTILMOVEISFINISHED"):
                while hw.moving:
                    hw.update()
                    yield _YieldSig()
                return None
            if u == "BEGINMOVETO" and vals:
                hw.begin_move_to(float(vals[0]))
                return None
            if u == "MOVETO" and vals:
                hw.begin_move_to(float(vals[0]))
                while hw.moving:
                    hw.update()
                    yield _YieldSig()
                return None
            if u == "BEGINMOVEBY" and vals:
                hw.begin_move_to(hw.position + float(vals[0]))
                return None
            if u == "MOVEBY" and vals:
                hw.begin_move_to(hw.position + float(vals[0]))
                while hw.moving:
                    hw.update()
                    yield _YieldSig()
                return None
            if u in ("STOP", "BEGINSTOP", "ABORT"):
                hw.stop()
                return None
            if u == "MOVEISFINISHED":
                return not hw.moving
            if u == "AXISDESCRIPTION":
                return 23040  # Local axis descriptor
            if u == "SETCURRENT":
                return None
            return 0

        if isinstance(hw, VirtualDigitalIO):
            if u == "INITIALIZE":
                if len(vals) >= 3:
                    if isinstance(vals[1], (int, float)):
                        hw.channel = int(vals[1])
                    hw.inverted = bool(vals[2])
                else:
                    if len(vals) >= 1 and isinstance(vals[0], (int, float)):
                        hw.channel = int(vals[0])
                    if len(vals) >= 2:
                        hw.inverted = bool(vals[1])
                return None
            if u == "ISON":
                self._dispatch_physics_hooks("read_digital", hw)
                self._maybe_auto_trip_sensor(hw)
                return bool(hw.state)
            if u == "ISOFF":
                self._dispatch_physics_hooks("read_digital", hw)
                self._maybe_auto_trip_sensor(hw)
                return not bool(hw.state)
            if u == "TURN" and vals:
                hw.state = bool(vals[0])
                self._dispatch_physics_hooks("write_digital", hw)
                return None
            if u == "TURNON":
                hw.state = True
                self._dispatch_physics_hooks("write_digital", hw)
                return None
            if u == "TURNOFF":
                hw.state = False
                self._dispatch_physics_hooks("write_digital", hw)
                return None
            if u == "TOGGLE":
                hw.state = not hw.state
                self._dispatch_physics_hooks("write_digital", hw)
                return None
            if u == "VALUE":
                return bool(hw.state)
            return False

        if isinstance(hw, VirtualAnalogIO):
            if u == "INITIALIZE" and vals:
                if len(vals) >= 2 and isinstance(vals[1], (int, float)):
                    hw.channel = int(vals[1])
                elif isinstance(vals[0], (int, float)):
                    hw.channel = int(vals[0])
                return None
            if u == "VOLTAGE":
                self._dispatch_physics_hooks("read_analog", hw)
                return float(hw.voltage)
            if u == "SETVOLTAGE" and vals:
                hw.voltage = float(vals[0])
                return None
            return 0.0

        if isinstance(hw, VirtualPersistent):
            if u == "INITIALIZE" and vals:
                if isinstance(vals[0], (int, float)):
                    hw.index = int(vals[0])
                return None
            if u == "VALUE":
                return hw.value
            if u in ("SETVALUE", "TURN") and vals:
                hw.value = vals[0]
                return None
            if u == "ISON":
                return bool(hw.value)
            if u == "ISOFF":
                return not bool(hw.value)
            return hw.value

        # 5. Server / IsoIo / Distributed Controller
        if obj.type_name.upper() == "TDISTRIBUTEDCONTROLLER":
            if u == "INITIALIZE" and vals and isinstance(vals[0], (int, float)):
                obj.fields["NODENUMBER"] = Cell(int(vals[0]))
                return None
            if u == "NODENUMBER":
                c = obj.fields.get("NODENUMBER")
                return int(c.value) if c is not None else 0
            return None
        if obj.type_name.upper() == "TSERVER":
            if u in ("MEMREADBYTE", "MEMREADWORD", "MEMREADLONGINT") and vals:
                return self.mem.get(int(vals[0]), 0)
            if u in ("MEMWRITEBYTE", "MEMWRITEWORD", "MEMWRITELONGINT") and len(vals) >= 2:
                self.mem[int(vals[0])] = int(vals[1])
                return None
            return 0

        return None

    # --- Built-in Free Procedures & Functions ---

    def _call_builtin_free(
        self,
        name_upper: str,
        raw_args: list[Any],
        owner: SimObject | None,
        locals_map: dict[str, Cell],
        local_consts: dict[str, Any],
    ) -> Generator[Any, None, Any]:
        # Special by-reference built-in: AddToNumber(var x, delta)
        if name_upper == "ADDTONUMBER" and len(raw_args) >= 2:
            cell = yield from self._eval_lvalue(raw_args[0], owner, locals_map, local_consts)
            delta = yield from self._eval_expr(raw_args[1], owner, locals_map, local_consts)
            if cell is not None:
                cell.value = (cell.value or 0) + (delta or 0)
            return None

        vals: list[Any] = []
        for a in raw_args:
            vals.append((yield from self._eval_expr(a, owner, locals_map, local_consts)))

        # Cooperative RTOS primitives
        if name_upper == "YIELD":
            yield _YieldSig()
            return None
        if name_upper == "DELAY" and vals:
            ms = max(0.0, float(vals[0]))
            if ms > 0:
                scaled_s = min(ms * 0.001 * self.delay_scale, 2.0)
                yield _DelaySig(time.monotonic() + scaled_s)
            else:
                yield _YieldSig()
            return None
        if name_upper == "BEGINTASK" and vals:
            tpath = str(vals[0])
            if tpath:
                self.start_task(tpath)
            return None
        if name_upper == "ABORTTASK" and vals:
            self.abort_task(str(vals[0]))
            return None
        if name_upper == "TASKPRESENT" and vals:
            return self.task_present(str(vals[0]))
        if name_upper == "WAITUNTILTASKISFINISHED" and vals:
            tkey = str(vals[0]).upper()
            if self.task_present(tkey):
                yield _WaitTaskSig(tkey)
            return None
        if name_upper == "ESCAPE":
            code = int(vals[0]) if vals else 1
            raise _SimEscape(code)

        # Math & conversions
        if name_upper == "ROUND" and vals:
            return int(round(float(vals[0] or 0)))
        if name_upper == "TRUNC" and vals:
            return int(math.trunc(float(vals[0] or 0)))
        if name_upper == "ABS" and vals:
            return abs(vals[0] or 0)
        if name_upper == "SQRT" and vals:
            return math.sqrt(max(0.0, float(vals[0] or 0)))
        if name_upper == "SQR" and vals:
            v = float(vals[0] or 0)
            return v * v
        if name_upper == "SIN" and vals:
            return math.sin(float(vals[0] or 0))
        if name_upper == "COS" and vals:
            return math.cos(float(vals[0] or 0))
        if name_upper == "ARCTAN" and vals:
            return math.atan(float(vals[0] or 0))
        if name_upper == "LN" and vals:
            v = float(vals[0] or 0)
            return math.log(v) if v > 0 else 0.0
        if name_upper == "EXP" and vals:
            return math.exp(float(vals[0] or 0))
        if name_upper == "INT" and vals:
            return float(math.trunc(float(vals[0] or 0)))
        if name_upper == "FRAC" and vals:
            v = float(vals[0] or 0)
            return v - math.trunc(v)
        if name_upper in ("HIGHINTEGER", "HIGHSMALLINT") and vals:
            return (int(vals[0] or 0) >> 16) & 0xFFFF
        if name_upper in ("LOWINTEGER", "LOWSMALLINT") and vals:
            return int(vals[0] or 0) & 0xFFFF
        if name_upper == "LOWLONGINT" and vals:
            return int(vals[0] or 0) & 0xFFFFFFFF
        if name_upper == "HIGHLONGINT" and vals:
            return (int(vals[0] or 0) >> 32) & 0xFFFFFFFF

        # String helpers
        if name_upper == "LENGTH" and vals:
            return len(str(vals[0]))
        if name_upper == "CHR" and vals:
            return chr(int(vals[0]) & 0xFF)
        if name_upper == "ORD" and vals:
            s = str(vals[0])
            return ord(s[0]) if s else 0
        if name_upper == "COPY" and len(vals) >= 3:
            s = str(vals[0])
            idx = max(1, int(vals[1]))
            cnt = max(0, int(vals[2]))
            return s[idx - 1 : idx - 1 + cnt]
        if name_upper == "POS" and len(vals) >= 2:
            i = str(vals[1]).find(str(vals[0]))
            return i + 1 if i >= 0 else 0

        # UI Editor / ListBox read helpers
        if name_upper in ("EDITORREADLNDOUBLE", "EDITORREADDOUBLE", "LISTBOXREADLNDOUBLE") and vals:
            ad = vals[0].ui_adapter if isinstance(vals[0], SimObject) else None
            if ad is not None:
                txt, err = ad.read_line(consume_newline=True)
                if err != ERR_OK:
                    raise _SimEscape(err)
                try:
                    return float(txt.strip()) if txt.strip() else 0.0
                except ValueError:
                    return 0.0
            return 0.0
        if name_upper in ("EDITORREADLNLONGINT", "EDITORREADLONGINT") and vals:
            ad = vals[0].ui_adapter if isinstance(vals[0], SimObject) else None
            if ad is not None:
                txt, _ = ad.read_line(consume_newline=True)
                try:
                    return int(float(txt.strip())) if txt.strip() else 0
                except ValueError:
                    return 0
            return 0
        if name_upper in ("EDITORREADLNSTRING", "LISTBOXREADLNSTRING") and vals:
            ad = vals[0].ui_adapter if isinstance(vals[0], SimObject) else None
            if ad is not None:
                txt, _ = ad.read_line(consume_newline=True)
                return txt
            return ""

        # File read helpers
        if name_upper in ("FILEREADDOUBLE", "FILEREADLNDOUBLE") and vals:
            fh = vals[0].file_handle if isinstance(vals[0], SimObject) else None
            if fh is not None:
                v, _, err = fh.read_typed(TYPE_DOUBLE, consume_newline=(name_upper == "FILEREADLNDOUBLE"))
                if err != ERR_OK:
                    raise _SimEscape(err)
                return float(v)
            return 0.0
        if name_upper in ("FILEREADLONGINT", "FILEREADLNLONGINT") and vals:
            fh = vals[0].file_handle if isinstance(vals[0], SimObject) else None
            if fh is not None:
                v, _, err = fh.read_typed(TYPE_LONGINT, consume_newline=(name_upper == "FILEREADLNLONGINT"))
                if err != ERR_OK:
                    raise _SimEscape(err)
                return int(v)
            return 0
        if name_upper in ("FILEREADSTRING", "FILEREADLNSTRING") and vals:
            fh = vals[0].file_handle if isinstance(vals[0], SimObject) else None
            if fh is not None:
                v, _, err = fh.read_typed(TYPE_STRING, consume_newline=(name_upper == "FILEREADLNSTRING"))
                if err != ERR_OK:
                    raise _SimEscape(err)
                return str(v)
            return ""
        if name_upper == "FILEADVANCETONEXTLINE" and vals:
            fh = vals[0].file_handle if isinstance(vals[0], SimObject) else None
            if fh is not None:
                fh.read_typed(TYPE_STRING, consume_newline=True)
            return None
        if name_upper in ("FILEASSIGNFROMDIALOG", "FILEASSIGNFROMDIALOGUSESAVEANDMASK") and vals:
            fh = vals[0].file_handle if isinstance(vals[0], SimObject) else None
            if fh is not None:
                use_save = bool(vals[1]) if len(vals) >= 2 else False
                mask = str(vals[2]) if len(vals) >= 3 else ""
                cb = self.dispatcher.on_save_dialog if use_save else self.dispatcher.on_open_dialog
                chosen = cb(mask) if cb else None
                if chosen:
                    fh.path = Path(chosen)
            return None

        # Global I/O & system stubs
        if name_upper == "SETSAMPLERATE" and vals:
            self.sample_rate = max(1, int(vals[0]))
            return None
        if name_upper == "SHUTDOWNALLAXES":
            for ax in self.axes.values():
                ax.stop()
                ax.motor_on = False
            return None
        if name_upper in (
            "INITIALIZE", "SYSTEMSETCURRENT", "HANDLEONEVENTDISPATCHERFAULT",
            "REMOTENETWORKMOUNT", "REMOTENETWORKDISMOUNT", "REMOTENETWORKMAINTAIN",
        ):
            return None
        if name_upper == "SETOUTPUTBIT" and len(vals) >= 2:
            ch = int(vals[0])
            st = bool(vals[1])
            for dio in self.digital_outputs.values():
                if dio.channel == ch:
                    dio.state = st
            return None
        if name_upper == "INPUTBIT" and vals:
            ch = int(vals[0])
            for dio in self.digital_inputs.values():
                if dio.channel == ch:
                    return dio.state
            return False

        return None

    def _maybe_auto_trip_sensor(self, hw: VirtualDigitalIO) -> None:
        """When auto_sim_limits is enabled, simulate limit/home/mapper switches tripping while axes move."""
        if not self.auto_sim_limits or hw.is_output:
            return
        low = hw.name.lower()
        is_limit = any(tok in low for tok in ("limit", "upperl", "lowerl", "home"))
        is_mapper = "mapper" in low
        if is_limit:
            if not any(ax.jogging for ax in self.axes.values()):
                self._dio_poll_counts.pop(hw.name, None)
                return
        elif is_mapper:
            if not any(ax.moving for ax in self.axes.values()):
                self._dio_poll_counts.pop(hw.name, None)
                return
        else:
            return

        if is_mapper:
            # Only auto-trip Mapper on a tight spin-wait (`while not Mapper.IsOn/IsOff do yield;`)
            # that polls Mapper >= 10 times within a SINGLE step() tick — never during periodic slot sampling!
            sc = self._step_dio_polls.get(hw.name, 0) + 1
            if sc >= 10:
                hw.state = not hw.state
                self._step_dio_polls[hw.name] = 0
            else:
                self._step_dio_polls[hw.name] = sc
            return

        now = time.monotonic()
        cnt, last_t = self._dio_poll_counts.get(hw.name, (0, 0.0))
        if now - last_t > 0.15:
            cnt = 1
        else:
            cnt += 1
        if cnt >= 12:
            hw.state = not hw.state
            self._dio_poll_counts[hw.name] = (0, now)
        else:
            self._dio_poll_counts[hw.name] = (cnt, now)

    # --- Extensible Physics Hooks, Variable Access & Snapshot Save/Load ---

    def register_physics_hook(
        self, hook: Callable[[OfflineSimulator, str, Any], None]
    ) -> None:
        """Register a custom hardware-physics callback `hook(sim, event, target)`.

        Events emitted: `"step"`, `"read_digital"`, `"write_digital"`,
        `"read_analog"`, and `"proc_exit"`.
        """
        if hook not in self._physics_hooks:
            self._physics_hooks.append(hook)

    def clear_physics_hooks(self) -> None:
        """Remove all registered custom physics hooks."""
        self._physics_hooks.clear()

    def _dispatch_physics_hooks(self, event: str, target: Any) -> None:
        for hook in self._physics_hooks:
            hook(self, event, target)

    def _resolve_var_cell(self, dotted_path: str) -> Cell | None:
        parts = dotted_path.split(".")
        if not parts:
            return None
        cell = self.globals.get(parts[0].upper())
        if cell is None:
            return None
        for part in parts[1:]:
            cur = cell.value
            if isinstance(cur, SimObject):
                cell = cur.fields.get(part.upper())
                if cell is None:
                    return None
            else:
                return None
        return cell

    def get_var(self, dotted_path: str, default: Any = None) -> Any:
        """Read a global or nested plate variable by dotted path (e.g. `'Main.Counter'`)."""
        cell = self._resolve_var_cell(dotted_path)
        return default if cell is None else cell.value

    def set_var(self, dotted_path: str, value: Any) -> bool:
        """Write a global or nested plate variable by dotted path; returns True if found."""
        cell = self._resolve_var_cell(dotted_path)
        if cell is None:
            return False
        cell.value = value
        return True

    _get_var_value = get_var

    def export_snapshot(self) -> dict[str, Any]:
        """Serialize virtual hardware state and inspectable variables to a JSON-safe dict."""
        for ax in self.axes.values():
            ax.update()
        return {
            "format": "s2m-sim-snapshot-v1",
            "auto_sim_limits": bool(self.auto_sim_limits),
            "digital_inputs": {k: bool(v.state) for k, v in self.digital_inputs.items()},
            "digital_outputs": {k: bool(v.state) for k, v in self.digital_outputs.items()},
            "analog_ios": {k: float(v.voltage) for k, v in self.analog_ios.items()},
            "axes": {
                k: {
                    "position": float(ax.position),
                    "target": float(ax.target),
                    "speed": float(ax.speed),
                    "motor_on": bool(ax.motor_on),
                }
                for k, ax in self.axes.items()
            },
            "variables": {path: cell.value for path, cell in self.iter_inspectable_vars()},
        }

    def load_snapshot(self, data: dict[str, Any]) -> None:
        """Restore virtual hardware state and inspectable variables from a snapshot dict."""
        if not isinstance(data, dict):
            raise ValueError("Snapshot must be a JSON object")
        if "auto_sim_limits" in data:
            self.auto_sim_limits = bool(data["auto_sim_limits"])
        for name, val in (data.get("digital_inputs") or {}).items():
            if name in self.digital_inputs:
                self.digital_inputs[name].state = bool(val)
        for name, val in (data.get("digital_outputs") or {}).items():
            if name in self.digital_outputs:
                self.digital_outputs[name].state = bool(val)
        for name, val in (data.get("analog_ios") or {}).items():
            if name in self.analog_ios:
                self.analog_ios[name].voltage = float(val)
        for name, ax_data in (data.get("axes") or {}).items():
            if name in self.axes and isinstance(ax_data, dict):
                ax = self.axes[name]
                ax.stop()
                if "position" in ax_data:
                    ax.position = float(ax_data["position"])
                    ax.target = float(ax_data.get("target", ax.position))
                if "speed" in ax_data:
                    ax.speed = float(ax_data["speed"])
                if "motor_on" in ax_data:
                    ax.motor_on = bool(ax_data["motor_on"])

        vars_map = data.get("variables") or {}
        if vars_map:
            by_path = {path: cell for path, cell in self.iter_inspectable_vars()}
            for path, raw_val in vars_map.items():
                cell = by_path.get(path)
                if cell is None:
                    continue
                cur = cell.value
                try:
                    if isinstance(cur, bool):
                        cell.value = bool(raw_val)
                    elif isinstance(cur, float):
                        cell.value = float(raw_val)
                    elif isinstance(cur, int):
                        cell.value = int(raw_val)
                    elif isinstance(cur, str):
                        cell.value = str(raw_val)
                except (TypeError, ValueError):
                    pass

        self._dispatch_physics_hooks("step", None)

    def iter_inspectable_vars(self) -> list[tuple[str, Cell]]:
        """Return (dotted_path, Cell) pairs for scalar & small-array user variables (for Sim Inspector)."""
        out: list[tuple[str, Cell]] = []

        def walk_obj(obj: SimObject, prefix: str) -> None:
            for fname, cell in obj.fields.items():
                v = cell.value
                # Skip UI controls, hardware objects, and file handles
                if isinstance(v, SimObject):
                    if v.ui_adapter is not None or v.hardware is not None or v.file_handle is not None:
                        # Still descend into nested TPlate objects (e.g., Main.ControlPanel)
                        if v.type_name.upper() in ("TPLATE", "OBJECT") or v.fields:
                            child_prefix = f"{prefix}.{v.path.split('.')[-1] if v.path else fname}"
                            walk_obj(v, child_prefix)
                        continue
                    child_prefix = f"{prefix}.{v.path.split('.')[-1] if v.path else fname}"
                    walk_obj(v, child_prefix)
                elif isinstance(v, SimArray):
                    size = v.upper - v.lower + 1
                    if 0 < size <= 32 and isinstance(v.get_cell(v.lower).value, (bool, int, float, str)):
                        for idx in range(v.lower, v.upper + 1):
                            out.append((f"{prefix}.{fname}[{idx}]", v.get_cell(idx)))
                elif isinstance(v, (bool, int, float, str)):
                    out.append((f"{prefix}.{fname}", cell))

        main_cell = self.globals.get("MAIN")
        if main_cell is not None and isinstance(main_cell.value, SimObject):
            walk_obj(main_cell.value, "Main")
        return out

    @staticmethod
    def _cell_mailbox_type(cell: Cell | None) -> int:
        if cell is None:
            return TYPE_STRING
        ts = cell.type_spec
        if ts is not None:
            if ts.kind == "string":
                return TYPE_STRING
            if ts.kind == "primitive":
                nm = ts.name.upper()
                if nm == "BOOLEAN":
                    return TYPE_BOOLEAN
                if nm in ("DOUBLE", "EXTENDED", "REAL"):
                    return TYPE_DOUBLE
                if nm == "SINGLE":
                    return TYPE_SINGLE
                if nm in ("SMALLINT", "INTEGER", "WORD", "BYTE", "SHORTINT"):
                    return TYPE_SMALLINT
                if nm in ("LONGINT", "CARDINAL"):
                    return TYPE_LONGINT
        v = cell.value
        if isinstance(v, bool):
            return TYPE_BOOLEAN
        if isinstance(v, float):
            return TYPE_DOUBLE
        if isinstance(v, int):
            return TYPE_LONGINT
        return TYPE_STRING

    @staticmethod
    def _coerce_read_value(text: str, cell: Cell) -> Any:
        tcode = OfflineSimulator._cell_mailbox_type(cell)
        if tcode == TYPE_STRING:
            return text
        s = text.strip()
        if tcode == TYPE_BOOLEAN:
            return s.lower() in ("true", "1", "yes", "on")
        if not s:
            return 0.0 if tcode in (TYPE_DOUBLE, TYPE_SINGLE) else 0
        try:
            if tcode in (TYPE_DOUBLE, TYPE_SINGLE):
                return float(s)
            return int(float(s))
        except ValueError:
            return 0.0 if tcode in (TYPE_DOUBLE, TYPE_SINGLE) else 0
