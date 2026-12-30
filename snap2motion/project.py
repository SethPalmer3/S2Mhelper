"""Top-level `snap2motion.Project` builder and lifecycle facade."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Any, Callable

from .codegen import generate_project_pascal
from .controls import (
    BitmapPart,
    ControlBase,
    HostFileProxy,
    Plate,
    ProcedureHandle,
    PrompterControl,
)
from .dsm_codec import (
    douloi_project_to_project,
    load_dsm,
    project_to_douloi_project,
    register_project_factory,
    save_dsm,
    serialize_project_to_dsm,
)
from .hardware.dll_client import DEFAULT_SNAP_DIR, create_motion_dll_client, resolve_motion_dll_path
from .hardware.session import (
    AttachSummary,
    ControlAliasBinding,
    DirtyFlagResetRule,
    HardwareSession,
    RamHydrationRule,
    attach_project_without_compile,
    compile_and_write_project,
)
from .hardware.symcache import SymbolCache
from .models import (
    AnalogInput,
    AnalogOutput,
    Axis,
    AxisGroup,
    DefineConstantSpec,
    DigitalInput,
    DigitalOutput,
    LOCAL_MASTER_MODULE_CODE,
    MASTER_CONTROLLER_NODE,
    NamedIO,
    PersistentVar,
    ProcedureSpec,
    ProjectFooterSpec,
    TargetProfile,
    ValidationIssue,
    resolve_target_profile,
)
from .runtime.engine import ProjectRuntime


_RE_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


@dataclass
class EventTrigger:
    """Rising-edge condition trigger (`@project.on_event`) for `OnEventDispatcher`."""

    name: str
    condition_pascal: str
    condition_callable: Callable[[], bool] | None
    handler: ProcedureHandle


class Project:
    """Complete Python representation of a Snap2Motion project.

    Supports pure-Python authoring, `.DSM` v1.41 import/export, Douloi Pascal code generation,
    cooperative multi-tasking offline execution, custom UI bindings, native `MotionLib32`
    compilation & flashing, and zero-compile Fast-Attach.
    """

    def __init__(
        self,
        name: str = "Main",
        *,
        target: str | TargetProfile = "oem-2t",
        sample_rate_hz: int = 1000,
        title: str = "",
        bounds: tuple[int, int, int, int] = (15, 15, 760, 560),
        network_library: str = "",
        startup_screen: int = 2,
        _root_plates: list[Plate] | None = None,
    ) -> None:
        self.name = name
        self.target_profile = resolve_target_profile(target)
        self.target = self.target_profile.name
        self.header = "Douloi Block Program"
        self.version = "Version 1.41"
        self.source_path = ""

        self.axis_groups: list[AxisGroup] = []
        self.named_ios: list[NamedIO] = []
        self.event_triggers: list[EventTrigger] = []

        # Attach-without-compile customization hooks
        self.control_aliases: list[ControlAliasBinding] = []
        self.ram_hydration_rules: list[RamHydrationRule] = []
        self.dirty_flag_resets: list[DirtyFlagResetRule] = []

        self.footer = ProjectFooterSpec(
            startup_screen=int(startup_screen),
            sample_rate=int(sample_rate_hz),
            extra_text=network_library,
        )

        self.prompter = PrompterControl()
        self.block_files: dict[int, HostFileProxy] = {slot: HostFileProxy(slot) for slot in range(1, 6)}

        if _root_plates is not None:
            self.root_plates: list[Plate] = list(_root_plates)
        else:
            root_plate = Plate(
                name="Main" if name != "Main" else name,
                title=title or name,
                top_left=(bounds[0], bounds[1]),
                bottom_right=(bounds[0] + bounds[2], bounds[1] + bounds[3]),
            )
            self.root_plates = [root_plate]

    @property
    def main_plate(self) -> Plate:
        return self.root_plates[0]

    def file(self, slot: int) -> HostFileProxy:
        """Return a `HostFileProxy` for `BlockFile1`..`BlockFile5`."""
        if slot not in self.block_files:
            raise ValueError(f"Host file slot must be in 1..5, got {slot}")
        return self.block_files[slot]

    # --- Hardware Declarations ---

    def add_axis(
        self,
        name: str,
        channel: int = 1,
        *,
        node: int = MASTER_CONTROLLER_NODE,
        speed: float = 10.0,
        accel: float = 50.0,
        decel: float = 50.0,
        counts_per_unit: float = 1000.0,
        microsteps: int = 0,
        invert_coords: bool = False,
    ) -> Axis:
        axis = Axis(
            name=name,
            channel=channel,
            node=node,
            speed=speed,
            accel=accel,
            decel=decel,
            counts_per_unit=counts_per_unit,
            microsteps=microsteps,
            invert_coords=invert_coords,
        )
        self.axis_groups.append(axis)
        return axis

    def add_axis_group(
        self,
        name: str,
        channels: tuple[int, ...] = (1, 2),
        *,
        node: int = MASTER_CONTROLLER_NODE,
        speed: float = 10.0,
        accel: float = 50.0,
        decel: float = 50.0,
        counts_per_unit: float = 1000.0,
        microsteps: int = 0,
        invert_coords: bool = False,
    ) -> AxisGroup:
        group = AxisGroup(
            name=name,
            axis_count=len(channels),
            node=node,
            channels=tuple(int(ch) for ch in channels),
            speed=speed,
            accel=accel,
            decel=decel,
            counts_per_unit=counts_per_unit,
            microsteps=microsteps,
            invert_coords=invert_coords,
        )
        self.axis_groups.append(group)
        return group

    def add_digital_input(
        self, name: str, channel: int = 1, *, node: int = LOCAL_MASTER_MODULE_CODE, inverted: bool = False
    ) -> DigitalInput:
        io_obj = DigitalInput(name, channel, node=node, inverted=inverted)
        self.named_ios.append(io_obj)
        return io_obj

    def add_digital_output(
        self, name: str, channel: int = 1, *, node: int = LOCAL_MASTER_MODULE_CODE, inverted: bool = False
    ) -> DigitalOutput:
        io_obj = DigitalOutput(name, channel, node=node, inverted=inverted)
        self.named_ios.append(io_obj)
        return io_obj

    def add_analog_input(
        self, name: str, channel: int = 1, *, node: int = LOCAL_MASTER_MODULE_CODE
    ) -> AnalogInput:
        io_obj = AnalogInput(name, channel, node=node)
        self.named_ios.append(io_obj)
        return io_obj

    def add_analog_output(
        self, name: str, channel: int = 1, *, node: int = LOCAL_MASTER_MODULE_CODE
    ) -> AnalogOutput:
        io_obj = AnalogOutput(name, channel, node=node)
        self.named_ios.append(io_obj)
        return io_obj

    def add_persistent_var(
        self, name: str, persistent_index: int, var_type: str = "double", *, initial_value: Any = None
    ) -> PersistentVar:
        pvar = PersistentVar(name, persistent_index, var_type, initial_value=initial_value)
        self.named_ios.append(pvar)
        return pvar

    def add_define_constant(self, definition: str, description: str = "", *, enabled: bool = True) -> None:
        self.footer.define_constants.append(DefineConstantSpec(description, definition, enabled))

    # --- Plate & Event Builders ---

    def add_plate(self, name: str, title: str = "", **kwargs: Any) -> Plate:
        """Add a child plate nested under `main_plate` (matching Snap2Motion's single-root tree)."""
        return self.main_plate.add_plate(name, title or name, **kwargs)

    def on_event(
        self,
        condition: Callable[[], bool] | None = None,
        *,
        condition_pascal: str = "",
        name: str | None = None,
    ) -> Callable[[Callable[..., Any]], ProcedureHandle]:
        """Register a rising-edge event handler driven by `OnEventDispatcher`."""

        def decorator(handler_func: Callable[..., Any]) -> ProcedureHandle:
            event_name = name or f"OnEventActions_{len(self.event_triggers) + 1}"
            handle = self.main_plate.procedure(handler_func, name=event_name)
            pascal_cond = condition_pascal
            if not pascal_cond and condition is not None:
                # Best-effort fallback comment/placeholder if user didn't pass explicit Pascal expression
                pascal_cond = "false"
            self.event_triggers.append(
                EventTrigger(
                    name=event_name,
                    condition_pascal=pascal_cond,
                    condition_callable=condition,
                    handler=handle,
                )
            )
            return handle

        return decorator

    # --- Attach-Without-Compile Hooks ---

    def register_control_alias(self, ram_path: str, target_control_path: str) -> None:
        """Register a scalar controller RAM handle alias poked on Attach Without Compile."""
        self.control_aliases.append(ControlAliasBinding(ram_path=ram_path, target_control_path=target_control_path))

    def register_control_array_alias(
        self,
        ram_array_path: str,
        target_control_prefix: str,
        count: int,
        *,
        element_stride_bytes: int = 4,
    ) -> None:
        """Register an array of controller RAM handle aliases (e.g. `PresentBox[0..24]`)."""
        self.control_aliases.append(
            ControlAliasBinding(
                ram_path=ram_array_path,
                target_control_path=target_control_prefix,
                array_count=int(count),
                element_stride_bytes=int(element_stride_bytes),
            )
        )

    def register_ram_hydration(
        self,
        variable_path: str,
        control_path: str,
        *,
        var_type: str = "double",
        formatter: Callable[[Any], str] | None = None,
        width: int = 0,
        decimals: int = 0,
    ) -> None:
        """Hydrate a UI control from live controller RAM on Keep-Running attach."""
        self.ram_hydration_rules.append(
            RamHydrationRule(
                variable_path=variable_path,
                control_path=control_path,
                var_type=var_type,
                formatter=formatter,
                width=width,
                decimals=decimals,
            )
        )

    def register_dirty_flag_reset(
        self, variable_path: str, *, var_type: str = "boolean", reset_value: Any = 0
    ) -> None:
        """Reset a controller dirty-cache flag on attach so display loops repaint immediately."""
        self.dirty_flag_resets.append(
            DirtyFlagResetRule(variable_path=variable_path, var_type=var_type, reset_value=reset_value)
        )

    # --- Tree Traversal ---

    def iter_plates(self) -> list[tuple[str, Plate]]:
        plates: list[tuple[str, Plate]] = []
        for root_plate in self.root_plates:
            plates.extend(root_plate.iter_plates())
        return plates

    def iter_controls(self) -> list[tuple[str, ControlBase | BitmapPart]]:
        controls: list[tuple[str, ControlBase | BitmapPart]] = []
        for root_plate in self.root_plates:
            controls.extend(root_plate.iter_controls())
        return controls

    def find_control(self, path: str) -> ControlBase | BitmapPart | None:
        upper = path.upper()
        for full_path, ctrl in self.iter_controls():
            if full_path.upper() == upper:
                return ctrl
        return None

    # --- Validation ---

    def validate(self) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []

        # 1. Check axis names & hardware slot collisions
        seen_names: set[str] = set()
        seen_axis_slots: dict[tuple[int, int], str] = {}
        for axis_group in self.axis_groups:
            if not _RE_IDENTIFIER.match(axis_group.name):
                issues.append(ValidationIssue("error", "INVALID_AXIS_NAME", f"Invalid identifier {axis_group.name!r}", axis_group.name))
            upper = axis_group.name.upper()
            if upper in seen_names:
                issues.append(ValidationIssue("error", "DUPLICATE_SYMBOL", f"Duplicate symbol {axis_group.name!r}", axis_group.name))
            seen_names.add(upper)
            if axis_group.axis_count == 1:
                slot = (axis_group.node, axis_group.axis_index)
                if slot in seen_axis_slots:
                    issues.append(
                        ValidationIssue(
                            "warning",
                            "AXIS_GROUP_COLLISION",
                            f"Axis {axis_group.name!r} shares node={slot[0]} channel={slot[1]} with {seen_axis_slots[slot]!r}",
                            axis_group.name,
                        )
                    )
                else:
                    seen_axis_slots[slot] = axis_group.name

        # 2. Check named I/O declarations
        for named_io in self.named_ios:
            if not _RE_IDENTIFIER.match(named_io.name):
                issues.append(ValidationIssue("error", "INVALID_IO_NAME", f"Invalid identifier {named_io.name!r}", named_io.name))
            if named_io.io_type in (1, 2, 3, 4) and (named_io.module_or_node == 0 or named_io.channel == 0):
                issues.append(
                    ValidationIssue(
                        "warning",
                        "UNMAPPED_NAMED_IO",
                        f"Physical I/O {named_io.name!r} has node={named_io.module_or_node}, channel={named_io.channel}",
                        named_io.name,
                    )
                )

        # 3. Check control identifiers & duplicate names within each plate
        for plate_path, plate in self.iter_plates():
            child_names: set[str] = set()
            for child in plate.children:
                if not _RE_IDENTIFIER.match(child.name):
                    issues.append(
                        ValidationIssue("error", "INVALID_CONTROL_NAME", f"Invalid identifier {child.name!r}", f"{plate_path}.{child.name}")
                    )
                upper = child.name.upper()
                if upper in child_names:
                    issues.append(
                        ValidationIssue("error", "DUPLICATE_CONTROL", f"Duplicate control {child.name!r} in {plate_path}", plate_path)
                    )
                child_names.add(upper)

        # 4. Check Python procedure transpilation & semicolon-before-ELSE sanity
        from .transpiler import TranspileError, ensure_pascal_source

        for plate_path, plate in self.iter_plates():
            for proc in plate.iter_all_procedures():
                if proc.owner_control is None or proc.owner_path.upper().startswith(plate_path.upper()):
                    try:
                        ensure_pascal_source(proc)
                    except TranspileError as exc:
                        issues.append(ValidationIssue("error", "TRANSPILE_ERROR", str(exc), proc.qualified_path))

        return issues

    # --- Export / Import ---

    def generate_pascal(
        self,
        *,
        target: str | TargetProfile | None = None,
        compile_to_flash: bool = True,
        standard_inc_name: str = "standard.inc",
        override_network_inc: str | None = None,
    ) -> tuple[str, str]:
        return generate_project_pascal(
            self,
            target=target,
            compile_to_flash=compile_to_flash,
            standard_inc_name=standard_inc_name,
            override_network_inc=override_network_inc,
        )

    def to_dsm_text(self) -> str:
        return serialize_project_to_dsm(self)

    def save_dsm(self, path: str | Path) -> Path:
        saved = save_dsm(self, path)
        self.source_path = str(saved)
        return saved

    @classmethod
    def from_dsm(cls, path: str | Path, *, target: str = "oem-2t") -> Project:
        return load_dsm(path, target=target)

    # --- Interoperability with `dsm_tools`, `douloi_compiler` & `snap2motion.verifier` ---

    def to_douloi_project(self) -> Any:
        """Convert this `snap2motion.Project` directly to a `dsm_tools.DouloiProject`."""
        return project_to_douloi_project(self)

    @classmethod
    def from_douloi_project(cls, douloi_project: Any, *, target: str = "oem-2t") -> Project:
        """Construct a `snap2motion.Project` directly from a `dsm_tools.DouloiProject`."""
        return douloi_project_to_project(douloi_project, target=target, project_cls=cls)

    def save_json(self, path: str | Path, *, validate: bool = True) -> Path:
        """Export this project as validated JSON compatible with `dsm_tools`."""
        dp = self.to_douloi_project()
        target_path = Path(path)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        dp.dump_json(target_path, validate=validate)
        return target_path

    @classmethod
    def from_json(cls, path: str | Path, *, target: str = "oem-2t") -> Project:
        """Load a `snap2motion.Project` from a `dsm_tools` JSON export."""
        from dsm_tools import DouloiProject

        dp = DouloiProject.load_json(path)
        return cls.from_douloi_project(dp, target=target)

    def export_workspace(self, out_dir: str | Path, *, validate: bool = False) -> Path:
        """Export a Git-friendly split workspace (`project.json` + `code/*.pas`)."""
        dp = self.to_douloi_project()
        dest = Path(out_dir)
        dp.dump_workspace(dest, validate=validate)
        return dest

    @classmethod
    def from_workspace(cls, workspace_dir: str | Path, *, target: str = "oem-2t") -> Project:
        """Load a `snap2motion.Project` from a split workspace directory."""
        from dsm_tools import DouloiProject

        dp = DouloiProject.load_workspace(workspace_dir)
        return cls.from_douloi_project(dp, target=target)

    def compile_offline(
        self,
        *,
        target: str | None = None,
        compile_to_flash: bool = True,
        snap_dir: str | Path = DEFAULT_SNAP_DIR,
        out_dir: str | Path | None = None,
    ) -> Any:
        """Compile this project to ARM Thumb-2 purely in Python via `douloi_compiler`."""
        from douloi_compiler import (
            DouloiCompiler,
            TARGET_PROFILES as COMPILER_TARGETS,
            generate_project_pascal as gen_comp,
            resolve_extra_include_path,
        )

        chosen_target = (target or self.target).lower()
        profile = COMPILER_TARGETS[chosen_target]
        std_dir = Path(snap_dir) / profile.standard_inc_dir
        search_dirs = [Path.cwd()]
        if std_dir.is_dir():
            search_dirs.append(std_dir)

        dp = self.to_douloi_project()
        std_inc_name = "standard.inc" if any((d / "standard.inc").is_file() for d in search_dirs) else ""
        extra_text = getattr(dp.footer, "extra_text", "").strip()
        resolved_extra = resolve_extra_include_path(extra_text, search_dirs, std_dir=std_dir)
        gen = gen_comp(
            dp,
            target=profile,
            compile_to_flash=compile_to_flash,
            standard_inc_name=std_inc_name,
            include_extra_inc=(resolved_extra is not None),
            override_network_inc=str(resolved_extra) if resolved_extra is not None else None,
        )

        compiler = DouloiCompiler(target=profile, search_dirs=search_dirs)
        compiler.compile_source(gen.standard_aut, filename="standard.aut")
        compiler.compile_source(gen.source_aut, filename="source.aut")
        result = compiler.finalize()

        if out_dir is not None:
            dest = Path(out_dir)
            dest.mkdir(parents=True, exist_ok=True)
            (dest / "standard.aut").write_text(gen.standard_aut, encoding="latin-1", errors="replace")
            (dest / "source.aut").write_text(gen.source_aut, encoding="latin-1", errors="replace")
            (dest / "assembly.lst").write_text(result.assembly_listing, encoding="utf-8")
            (dest / "symbols.txt").write_text(result.symbol_tree, encoding="utf-8")
            (dest / "sram_code.bin").write_bytes(result.sram_code)
        return result

    def verify(
        self,
        *,
        target: str | None = None,
        snap_dir: str | Path = DEFAULT_SNAP_DIR,
        strict: bool = False,
        allow_quirks: bool = False,
        skip_dll: bool = False,
        compile_to_flash: bool = True,
    ) -> tuple[bool, list[Any]]:
        """Run full 4-stage pre-flight verification (`snap2motion.verifier`) in memory."""
        from .verifier import verify_douloi_project

        return verify_douloi_project(
            self.to_douloi_project(),
            sdk_proj=self,
            target=target or self.target,
            snap_dir=Path(snap_dir),
            strict=strict,
            allow_quirks=allow_quirks,
            compile_to_flash=compile_to_flash,
            skip_dll=skip_dll,
        )

    # --- Offline Multi-Tasking Runtime ---

    def create_runtime(
        self,
        dispatcher: Any | None = None,
        *,
        working_dir: str | Path = ".",
        speed_scale: float = 1.0,
        tick_ms: float = 20.0,
        on_log: Callable[[str], None] | None = None,
    ) -> ProjectRuntime:
        return ProjectRuntime(
            self,
            dispatcher=dispatcher,
            working_dir=working_dir,
            speed_scale=speed_scale,
            tick_ms=tick_ms,
            on_log=on_log,
        )

    # --- Hardware Compile / Write & Attach Without Compile ---

    def compile_and_write(
        self,
        *,
        target: str | None = None,
        port: int = 0,
        snap_dir: str | Path = DEFAULT_SNAP_DIR,
        explicit_dll: str | Path | None = None,
        compile_to_flash: bool = True,
        include_standard_inc: bool = True,
        cache_path: str | Path | None = None,
        output_dir: str | Path | None = None,
        dll_client: Any | None = None,
        dispatcher: Any | None = None,
        simulation: bool = False,
        on_status: Callable[[str], None] | None = None,
    ) -> tuple[HardwareSession, SymbolCache]:
        chosen_target = target or self.target
        owns_client = dll_client is None
        client = dll_client
        if client is None:
            dll_path = resolve_motion_dll_path(chosen_target, snap_dir, explicit_dll)
            client = create_motion_dll_client()
            client.start()
            client.load_dll(dll_path)
            client.connect(port=port, simulation=simulation)
        try:
            cache = compile_and_write_project(
                self,
                client,
                target=chosen_target,
                snap_dir=snap_dir,
                compile_to_flash=compile_to_flash,
                include_standard_inc=include_standard_inc,
                cache_path=cache_path,
                output_dir=output_dir,
                on_status=on_status,
            )
            if dispatcher is None:
                from .ui.base import HeadlessUIHost

                dispatcher = HeadlessUIHost.build_dispatcher(self)
            session = HardwareSession(self, client, dispatcher, cache)
            return session, cache
        except Exception:
            if owns_client:
                client.close()
            raise

    def attach_without_compile(
        self,
        symbol_cache: SymbolCache | str | Path,
        *,
        target: str | None = None,
        port: int = 0,
        keep_running: bool = True,
        snap_dir: str | Path = DEFAULT_SNAP_DIR,
        explicit_dll: str | Path | None = None,
        dll_client: Any | None = None,
        dispatcher: Any | None = None,
        connect_first: bool = True,
        on_log: Callable[[str], None] | None = None,
    ) -> tuple[HardwareSession, AttachSummary]:
        cache = symbol_cache if isinstance(symbol_cache, SymbolCache) else SymbolCache.load(symbol_cache)
        chosen_target = target or self.target
        owns_client = dll_client is None
        client = dll_client
        if client is None:
            dll_path = resolve_motion_dll_path(chosen_target, snap_dir, explicit_dll)
            client = create_motion_dll_client()
            client.start()
            client.load_dll(dll_path)
        if dispatcher is None:
            from .ui.base import HeadlessUIHost

            dispatcher = HeadlessUIHost.build_dispatcher(self)
        try:
            summary = attach_project_without_compile(
                self,
                client,
                dispatcher,
                cache,
                port=port,
                keep_running=keep_running,
                connect_first=connect_first,
                on_log=on_log,
            )
            return HardwareSession(self, client, dispatcher, cache), summary
        except Exception:
            if owns_client:
                client.close()
            raise

    # --- Native Tkinter UI ---

    def launch_tk(
        self,
        *,
        port: int = 0,
        snap_dir: str | Path = DEFAULT_SNAP_DIR,
        explicit_dll: str | Path | None = None,
        auto_attach: bool = False,
        keep_running: bool = True,
        offline_sim: bool = True,
        cache_path: str | Path | None = None,
        working_dir: str | Path | None = None,
        enable_log_file: bool = True,
        show_coords: bool = False,
        attach_only: bool = False,
    ) -> int:
        import tkinter as tk
        from .ui.tk_host import TkSnap2MotionApp

        root = tk.Tk()
        TkSnap2MotionApp(
            root,
            project=self,
            port=port,
            snap_dir=snap_dir,
            explicit_dll=explicit_dll,
            auto_attach=auto_attach,
            keep_running=keep_running,
            offline_sim=offline_sim,
            cache_path=cache_path,
            working_dir=working_dir,
            enable_log_file=enable_log_file,
            show_coords=show_coords,
            attach_only=attach_only,
        )
        root.mainloop()
        return 0


# Register `Project` with `dsm_codec` so `dsm_codec` never imports `.project`.
register_project_factory(Project)
