"""ProjectRuntime: binds a `Project`, virtual hardware, UI adapters & `TaskScheduler`."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from ..controls import ControlBase, ProcedureHandle
from ..models import ProcedureSpec
from .pascal_interp import PascalInterpreter
from .scheduler import TaskScheduler, TaskSlot, yield_task
from .virtual_hw import VirtualHardwareState


class ProjectRuntime:
    """Executes a `snap2motion.Project` offline with full cooperative multi-tasking."""

    def __init__(
        self,
        project: Any,
        dispatcher: Any | None = None,
        *,
        working_dir: str | Path = ".",
        speed_scale: float = 1.0,
        tick_ms: float = 20.0,
        on_log: Callable[[str], None] | None = None,
    ) -> None:
        self.project = project
        self.working_dir = Path(working_dir)
        self.speed_scale = max(0.1, float(speed_scale))
        self.tick_ms = float(tick_ms)
        self.on_log = on_log

        if dispatcher is None:
            from ..ui.base import HeadlessUIHost

            self.dispatcher = HeadlessUIHost.build_dispatcher(project, working_dir=self.working_dir)
        else:
            self.dispatcher = dispatcher

        self.hardware = VirtualHardwareState(project.axis_groups, project.named_ios)
        self.hardware.sample_rate_hz = int(project.footer.sample_rate)
        self.scheduler = TaskScheduler(self, on_log=self._log)
        self.interpreter = PascalInterpreter(self)

        # Plate variables & constants (keyed by UPPERCASE qualified path)
        self.variables: dict[str, Any] = {}
        self.variable_lower_bounds: dict[str, int] = {}
        self.constants: dict[str, Any] = {}
        self.procedures: dict[str, ProcedureSpec] = {}
        self._event_prev_states: dict[int, bool] = {}

        self._index_project_symbols()

    def _log(self, message: str) -> None:
        if self.on_log:
            self.on_log(message)
        if self.dispatcher.prompter is not None:
            self.dispatcher.prompter.write_text(message, newline=True)

    def _index_project_symbols(self) -> None:
        for _plate_path, plate in self.project.iter_plates():
            for plate_var in plate.variables:
                key = plate_var.pascal_path.upper()
                self.variables[key] = plate_var.make_default_python_value()
                if plate_var.is_array:
                    self.variable_lower_bounds[key] = plate_var.lower_bound
            for plate_const in plate.constants:
                self.constants[plate_const.pascal_path.upper()] = plate_const.value
            for proc_spec in plate.defined_procedures:
                self.procedures[proc_spec.qualified_path.upper()] = proc_spec
            for proc_spec in plate.procedures:
                self.procedures[proc_spec.qualified_path.upper()] = proc_spec
        for ctrl_path, ctrl in self.project.iter_controls():
            if isinstance(ctrl, ControlBase):
                for proc_spec in ctrl.procedures:
                    self.procedures[f"{ctrl_path}.{proc_spec.name}".upper()] = proc_spec
        for trigger in getattr(self.project, "event_triggers", ()):
            spec = trigger.handler.spec
            self.procedures[spec.qualified_path.upper()] = spec

    # --- Variable accessors ---

    def get_variable(self, path: str) -> Any:
        return self.variables[path.upper()]

    def set_variable(self, path: str, value: Any) -> None:
        self.variables[path.upper()] = value

    # --- Task & Procedure Dispatch ---

    def yield_current_task(self) -> None:
        yield_task()

    def _resolve_procedure_spec(self, target: Any, owner_path: str = "") -> ProcedureSpec | None:
        if isinstance(target, ProcedureHandle):
            return target.spec
        if isinstance(target, ProcedureSpec):
            return target
        if isinstance(target, str):
            upper = target.upper()
            if upper in self.procedures:
                return self.procedures[upper]
            if owner_path:
                parts = [p for p in owner_path.split(".") if p]
                for depth in range(len(parts), 0, -1):
                    candidate = ".".join(parts[:depth]).upper() + "." + upper
                    if candidate in self.procedures:
                        return self.procedures[candidate]
            for key, spec in self.procedures.items():
                if key.endswith("." + upper):
                    return spec
        return None

    def begin_task(self, target: Any, *args: Any, **kwargs: Any) -> TaskSlot | None:
        spec = self._resolve_procedure_spec(target)
        if spec is not None:
            if spec.python_callable is not None:
                return self.scheduler.spawn(
                    spec.python_callable, name=spec.qualified_path, args=args, kwargs=kwargs
                )
            if spec.pascal_source.strip():
                return self.scheduler.spawn(
                    lambda: self.interpreter.run(spec.pascal_source, spec.owner_path, list(args)),
                    name=spec.qualified_path,
                )
            return None
        if callable(target):
            return self.scheduler.spawn(target, args=args, kwargs=kwargs)
        self._log(f"[Runtime] Unknown task target: {target!r}")
        return None

    def abort_task(self, target: Any) -> int:
        return self.scheduler.abort(target)

    def task_present(self, target: Any) -> bool:
        return self.scheduler.is_present(target)

    def call_pascal_procedure(self, path: str, args: list[Any] | None = None) -> Any:
        spec = self._resolve_procedure_spec(path)
        if spec is None or not spec.pascal_source.strip():
            return None
        return self.interpreter.run(spec.pascal_source, spec.owner_path, args)

    def call_procedure_by_name(self, path: str, args: list[Any] | None = None, owner_path: str = "") -> Any:
        spec = self._resolve_procedure_spec(path, owner_path=owner_path)
        if spec is None:
            return None
        if spec.python_callable is not None:
            return spec.python_callable(*(args or []))
        if spec.pascal_source.strip():
            return self.interpreter.run(spec.pascal_source, spec.owner_path, args)
        return None

    def trigger_ui_event(self, control_path: str, event_name: str) -> TaskSlot | None:
        task_path = f"{control_path}.{event_name}"
        spec = self._resolve_procedure_spec(task_path)
        if spec is None:
            return None
        return self.begin_task(spec)

    # --- Lifecycle ---

    def _run_event_dispatcher(self) -> None:
        triggers = list(getattr(self.project, "event_triggers", ()))
        if not triggers:
            return
        while True:
            for index, trigger in enumerate(triggers):
                try:
                    current_state = bool(trigger.condition_callable()) if trigger.condition_callable else False
                except Exception:
                    current_state = False
                previous_state = self._event_prev_states.get(index, False)
                if current_state and not previous_state:
                    self.begin_task(trigger.handler)
                self._event_prev_states[index] = current_state
            yield_task()

    def start(self, *, run_startup: bool = True) -> None:
        if not run_startup:
            return
        # 1. Run synchronous lifecycle hooks: AutoInitialize -> Setup
        for hook_name in ("AutoInitialize", "Setup"):
            for plate_path, plate in self.project.iter_plates():
                spec = plate.get_procedure(hook_name)
                if spec is not None:
                    slot = self.begin_task(spec)
                    if slot is not None:
                        while self.scheduler.is_present(spec.qualified_path):
                            self.step()

        # 2. Launch AutoSetup, AutoUpdateDisplay, and Autostart background tasks
        for plate_path, plate in self.project.iter_plates():
            for bg_name in ("AutoSetup", "AutoUpdateDisplay"):
                for spec in plate.defined_procedures:
                    if spec.name.upper() == bg_name.upper():
                        self.begin_task(spec)
            autostart_spec = plate.get_procedure("Autostart")
            if autostart_spec is not None:
                self.begin_task(autostart_spec)

        # 3. Launch rising-edge @project.on_event dispatcher if any triggers exist
        if getattr(self.project, "event_triggers", ()):
            self.scheduler.spawn(self._run_event_dispatcher, name="OnEventDispatcher")

        # 4. Launch AutostartLast tasks
        for plate_path, plate in self.project.iter_plates():
            last_spec = plate.get_procedure("AutostartLast")
            if last_spec is not None:
                self.begin_task(last_spec)

    def step(self) -> int:
        dt_ms = self.tick_ms * self.speed_scale
        self.hardware.step(dt_ms / 1000.0)
        return self.scheduler.step(dt_ms=dt_ms)

    def run_ticks(self, count: int) -> None:
        for _ in range(int(count)):
            self.step()

    def run_until_idle(self, max_ticks: int = 1000) -> int:
        ticks = 0
        while self.scheduler.active_slots() and ticks < max_ticks:
            self.step()
            ticks += 1
        return ticks

    def stop_all_tasks(self) -> int:
        for axis in self.hardware.axes.values():
            axis.abort()
        return self.scheduler.shutdown_all()
