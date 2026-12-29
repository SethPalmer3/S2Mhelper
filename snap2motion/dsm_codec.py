"""Direct in-memory adapter between `snap2motion.Project` and canonical `dsm_tools.DouloiProject`.

All `.DSM` v1.41 wire parsing and serialization is performed exclusively by `dsm_tools.ast`
so there is only one `.DSM` codec in the repository.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from dsm_tools import (
    AxisGroup as DsmAxisGroup,
    BlockGap,
    ControlBitmapPart,
    ControlButton,
    ControlEditor,
    ControlListBox,
    ControlPlate,
    ControlStatic,
    DouloiProject,
    NamedIO as DsmNamedIO,
    ProjectFooter,
    UserCodeBlock,
    UserConstant,
    UserIncludeFile,
    UserVariable,
)
from dsm_tools.ast import _extract_code_header

from .controls import (
    BitmapPart,
    Button,
    ControlBase,
    Editor,
    ListBox,
    Plate,
    StaticText,
)
from .models import (
    Axis,
    AxisGroup,
    DefineConstantSpec,
    NamedIO,
    PlateConstant,
    PlateInclude,
    PlateType,
    PlateVariable,
    ProcedureSpec,
    ProjectFooterSpec,
)
from .transpiler import ensure_pascal_source


# Registered by `snap2motion.project` to prevent any `dsm_codec <-> project` cycle.
_PROJECT_FACTORY: Callable[..., Any] | None = None


def register_project_factory(project_cls: Callable[..., Any]) -> None:
    """Register the `Project` constructor used by `douloi_project_to_project`."""
    global _PROJECT_FACTORY
    _PROJECT_FACTORY = project_cls


def _proc_to_code_block(spec: ProcedureSpec) -> UserCodeBlock:
    source_code = ensure_pascal_source(spec)
    code_lines = source_code.split("\n") if source_code else []
    type_kw, defined_name = _extract_code_header(code_lines)
    return UserCodeBlock(
        class_name=spec.class_name,
        reference=spec.reference,
        reference_suffix=spec.reference_suffix,
        pre_flag=spec.is_public,
        source_code=source_code,
        post_flag=spec.enabled,
        type_code_block=type_kw,
        defined_name=defined_name or spec.name,
    )


def _defined_item_to_dsm(item: Any) -> Any:
    if isinstance(item, ProcedureSpec):
        return _proc_to_code_block(item)
    if isinstance(item, PlateVariable):
        return UserVariable(
            class_name="TUserVariable",
            reference=item.reference,
            reference_suffix=item.reference_suffix,
            flag_1=item.is_public,
            name=item.name,
            var_type=item.var_type,
            flag_2=item.is_array,
            initial_value=str(item.upper_bound),
            param_1=int(item.lower_bound),
            param_2=int(item.persistent_index),
        )
    if isinstance(item, PlateConstant):
        return UserConstant(
            class_name="TUserConstant",
            reference=item.reference,
            reference_suffix=item.reference_suffix,
            flag_1=item.is_public,
            name=item.name,
            value=item.pascal_literal,
        )
    if isinstance(item, PlateType):
        code_lines = item.source_code.split("\n") if item.source_code else []
        type_kw, defined_name = _extract_code_header(code_lines)
        return UserCodeBlock(
            class_name="TUserType",
            reference=item.reference,
            reference_suffix=item.reference_suffix,
            pre_flag=item.is_public,
            source_code=item.source_code,
            post_flag=item.enabled,
            type_code_block=type_kw or "type",
            defined_name=defined_name or item.name,
        )
    if isinstance(item, PlateInclude):
        return UserIncludeFile(
            class_name="TUserIncludeFile",
            reference=item.reference,
            reference_suffix=item.reference_suffix,
            flag_1=item.is_public,
            filename=item.filename,
            path=item.path or item.filename,
            display_name=item.display_name or item.filename,
        )
    raise TypeError(f"Unsupported defined_data item type: {type(item).__name__}")


def _control_to_dsm(ctrl: ControlBase | BitmapPart) -> Any:
    if isinstance(ctrl, BitmapPart):
        return ControlBitmapPart(
            class_name="TBitmapPart",
            reference=ctrl.reference,
            reference_suffix=ctrl.reference_suffix,
            name=ctrl.name,
            top_left=tuple(ctrl.top_left),
            bottom_right=tuple(ctrl.bottom_right),
            bg_color=int(ctrl.bg_color),
            offset=tuple(ctrl.offset),
            width=int(ctrl.pixel_width),
            height=int(ctrl.pixel_height),
            pixels=list(ctrl.pixels),
        )

    base = dict(
        class_name=ctrl.class_name,
        reference=ctrl.reference,
        reference_suffix=ctrl.reference_suffix,
        name=ctrl.name,
        top_left=tuple(ctrl.top_left),
        bottom_right=tuple(ctrl.bottom_right),
        bg_color=int(ctrl.bg_color),
        font_name=ctrl.font_name,
        font_flag=int(ctrl.font_flag),
        font_color=int(ctrl.font_color),
        font_size=int(ctrl.font_size),
        extra_int=int(ctrl.extra_int),
        procedures=[_proc_to_code_block(p) for p in ctrl.procedures],
        block_stream=list(ctrl.block_stream) if ctrl.block_stream else [BlockGap(["nil"])],
        diagnostic_marker=ctrl.diagnostic_marker,
    )

    if isinstance(ctrl, Plate):
        ordered_items = (
            ctrl.defined_data_order
            if ctrl.defined_data_order
            else [*ctrl.constants, *ctrl.types, *ctrl.variables, *ctrl.includes, *ctrl.defined_procedures]
        )
        declared = ctrl.declared_child_count if ctrl.declared_child_count is not None else len(ctrl.children)
        return ControlPlate(
            **base,
            title=ctrl.title,
            children=[_control_to_dsm(child) for child in ctrl.children],
            defined_data=[_defined_item_to_dsm(item) for item in ordered_items],
            window_style=int(ctrl.window_style),
            flag_1=bool(ctrl.flag_1),
            flag_2=bool(ctrl.flag_2),
            tail_int=int(ctrl.tail_int),
            declared_child_count=declared,
        )
    if isinstance(ctrl, Button):
        return ControlButton(**base, caption=ctrl.caption, checked_flag=bool(ctrl.checked_flag))
    if isinstance(ctrl, StaticText):
        return ControlStatic(**base, text=ctrl._text_value, tail_int=int(ctrl.trailing_style_flag))
    if isinstance(ctrl, Editor):
        return ControlEditor(**base, default_value=ctrl.default_value, text_alignment=int(ctrl.text_alignment))
    if isinstance(ctrl, ListBox):
        return ControlListBox(
            **base, list_style=int(ctrl.list_style), flag_1=bool(ctrl.flag_1), flag_2=bool(ctrl.flag_2)
        )
    raise TypeError(f"Unsupported control class: {type(ctrl).__name__}")


def project_to_douloi_project(project: Any) -> DouloiProject:
    """Translate a `snap2motion.Project` directly into a `dsm_tools.DouloiProject` in memory."""
    axis_groups = [
        DsmAxisGroup(
            reference=ag.reference,
            reference_suffix=ag.reference_suffix,
            name=ag.name,
            int_params=[int(v) for v in ag.int_params],
            default_speed=float(ag.speed),
            default_accel=float(ag.accel),
            default_decel=float(ag.decel),
            invert_coords=bool(ag.invert_coords),
            counts_per_unit=float(ag.counts_per_unit),
            micro_steps_per_step=int(ag.microsteps),
            flag_2=bool(ag.secondary_group_flag),
        )
        for ag in project.axis_groups
    ]
    named_ios = [
        DsmNamedIO(
            reference=io.reference,
            reference_suffix=io.reference_suffix,
            name=io.name,
            param_1=int(io.module_or_node),
            io_type=int(io.io_type),
            channel=int(io.channel),
            inverted=bool(io.inverted),
            persistent_index=int(io.persistent_index),
            persistent_suffix=io.persistent_suffix,
        )
        for io in project.named_ios
    ]
    footer_spec: ProjectFooterSpec = project.footer
    footer = ProjectFooter(
        startup_screen=int(footer_spec.startup_screen),
        sample_rate=int(footer_spec.sample_rate),
        flag_1=bool(footer_spec.auto_launch_flag),
        num_defines=len(footer_spec.define_constants),
        define_constants=[(d.description, d.definition, bool(d.enabled)) for d in footer_spec.define_constants],
        param_4=int(footer_spec.network_type_code),
        extra_text=footer_spec.extra_text,
        custom_colors=list(footer_spec.custom_colors),
        trailing_lines=list(footer_spec.trailing_lines),
        has_custom_colors=bool(footer_spec.has_custom_colors),
    )
    return DouloiProject(
        header=project.header,
        version=project.version,
        axis_groups=axis_groups,
        named_ios=named_ios,
        controls=[_control_to_dsm(root_plate) for root_plate in project.root_plates],
        footer=footer,
    )


def _code_block_to_proc(block: UserCodeBlock, owner_path: str, owner_control: Any = None) -> ProcedureSpec:
    code_lines = block.source_code.split("\n") if block.source_code else []
    _kw, header_name = _extract_code_header(code_lines)
    proc_name = block.defined_name or header_name
    return ProcedureSpec(
        name=proc_name,
        class_name=block.class_name,
        pascal_source=block.source_code,
        is_public=bool(block.pre_flag),
        enabled=bool(block.post_flag),
        reference=block.reference,
        reference_suffix=block.reference_suffix,
        owner_path=owner_path,
        owner_control=owner_control,
        event_name=proc_name,
    )


def _dsm_defined_to_sdk(item: Any, owner_plate: Plate) -> Any:
    if isinstance(item, UserCodeBlock):
        if item.class_name == "TUserType":
            code_lines = item.source_code.split("\n") if item.source_code else []
            _kw, header_name = _extract_code_header(code_lines)
            return PlateType(
                name=item.defined_name or header_name,
                source_code=item.source_code,
                is_public=bool(item.pre_flag),
                enabled=bool(item.post_flag),
                reference=item.reference,
                reference_suffix=item.reference_suffix,
                owner_path=owner_plate.qualified_path,
            )
        return _code_block_to_proc(item, owner_plate.qualified_path, owner_control=owner_plate)
    if isinstance(item, UserVariable):
        return PlateVariable(
            name=item.name,
            var_type=item.var_type,
            is_array=bool(item.flag_2),
            lower_bound=int(item.param_1),
            upper_bound=str(item.initial_value),
            persistent_index=int(item.param_2),
            is_public=bool(item.flag_1),
            reference=item.reference,
            reference_suffix=item.reference_suffix,
            owner_path=owner_plate.qualified_path,
        )
    if isinstance(item, UserConstant):
        return PlateConstant(
            name=item.name,
            value=item.value,
            is_public=bool(item.flag_1),
            reference=item.reference,
            reference_suffix=item.reference_suffix,
            owner_path=owner_plate.qualified_path,
        )
    if isinstance(item, UserIncludeFile):
        return PlateInclude(
            filename=item.filename,
            path=item.path,
            display_name=item.display_name,
            is_public=bool(item.flag_1),
            reference=item.reference,
            reference_suffix=item.reference_suffix,
            owner_path=owner_plate.qualified_path,
        )
    raise TypeError(f"Unsupported DouloiProject defined_data item: {type(item).__name__}")


def _dsm_control_to_sdk(ctrl: Any, parent: Plate | None) -> ControlBase | BitmapPart:
    if isinstance(ctrl, ControlBitmapPart):
        return BitmapPart(
            name=ctrl.name,
            top_left=tuple(ctrl.top_left),
            bottom_right=tuple(ctrl.bottom_right),
            bg_color=int(ctrl.bg_color),
            offset=tuple(ctrl.offset),
            pixel_width=int(ctrl.width),
            pixel_height=int(ctrl.height),
            pixels=list(ctrl.pixels),
            reference=ctrl.reference,
            reference_suffix=ctrl.reference_suffix,
            parent=parent,
        )

    owner_path = f"{parent.qualified_path}.{ctrl.name}" if parent is not None else ctrl.name
    procedures = [_code_block_to_proc(p, owner_path) for p in ctrl.procedures]
    common_kwargs = dict(
        top_left=tuple(ctrl.top_left),
        bottom_right=tuple(ctrl.bottom_right),
        bg_color=int(ctrl.bg_color),
        font_name=ctrl.font_name,
        font_color=int(ctrl.font_color),
        font_size=int(ctrl.font_size),
        extra_int=int(ctrl.extra_int),
        reference=ctrl.reference,
        parent=parent,
    )

    if isinstance(ctrl, ControlPlate):
        sdk_ctrl: ControlBase = Plate(ctrl.name, ctrl.title, **common_kwargs)
        sdk_ctrl.window_style = int(ctrl.window_style)
        sdk_ctrl.flag_1 = bool(ctrl.flag_1)
        sdk_ctrl.flag_2 = bool(ctrl.flag_2)
        sdk_ctrl.tail_int = int(ctrl.tail_int)
        for child in ctrl.children:
            sdk_ctrl.children.append(_dsm_control_to_sdk(child, parent=sdk_ctrl))
        for item in ctrl.defined_data:
            sdk_item = _dsm_defined_to_sdk(item, sdk_ctrl)
            sdk_ctrl.defined_data_order.append(sdk_item)
            if isinstance(sdk_item, PlateVariable):
                sdk_ctrl.variables.append(sdk_item)
            elif isinstance(sdk_item, PlateConstant):
                sdk_ctrl.constants.append(sdk_item)
            elif isinstance(sdk_item, PlateType):
                sdk_ctrl.types.append(sdk_item)
            elif isinstance(sdk_item, PlateInclude):
                sdk_ctrl.includes.append(sdk_item)
            elif isinstance(sdk_item, ProcedureSpec):
                sdk_ctrl.defined_procedures.append(sdk_item)
    elif isinstance(ctrl, ControlButton):
        sdk_ctrl = Button(ctrl.name, ctrl.caption, checked_flag=bool(ctrl.checked_flag), **common_kwargs)
    elif isinstance(ctrl, ControlStatic):
        sdk_ctrl = StaticText(ctrl.name, ctrl.text, trailing_style_flag=int(ctrl.tail_int), **common_kwargs)
    elif isinstance(ctrl, ControlEditor):
        sdk_ctrl = Editor(
            ctrl.name, ctrl.default_value, text_alignment=int(ctrl.text_alignment), **common_kwargs
        )
    elif isinstance(ctrl, ControlListBox):
        sdk_ctrl = ListBox(
            ctrl.name, list_style=int(ctrl.list_style), flag_1=bool(ctrl.flag_1), flag_2=bool(ctrl.flag_2),
            **common_kwargs,
        )
    else:
        raise TypeError(f"Unsupported DouloiProject control class: {type(ctrl).__name__}")

    sdk_ctrl.font_flag = int(ctrl.font_flag)
    sdk_ctrl.reference_suffix = ctrl.reference_suffix
    sdk_ctrl.procedures = procedures
    for proc in procedures:
        proc.owner_control = sdk_ctrl
    sdk_ctrl.block_stream = list(ctrl.block_stream)
    sdk_ctrl.diagnostic_marker = ctrl.diagnostic_marker
    return sdk_ctrl


def douloi_project_to_project(
    douloi_project: DouloiProject,
    *,
    target: str = "oem-2t",
    source_path: str = "",
    project_cls: Callable[..., Any] | None = None,
) -> Any:
    """Translate a `dsm_tools.DouloiProject` directly into a `snap2motion.Project` in memory."""
    factory = project_cls or _PROJECT_FACTORY
    if factory is None:
        raise RuntimeError("Project factory not registered; import snap2motion.project first.")

    axis_groups: list[AxisGroup] = []
    for ag in douloi_project.axis_groups:
        params = list(ag.int_params)
        axis_count = params[0] if params else 1
        node = params[1] if len(params) > 1 else 0
        channels = tuple(params[2:8])
        if axis_count == 1:
            axis_obj: AxisGroup = Axis(
                name=ag.name,
                channel=channels[0] if channels else 1,
                node=node,
                speed=float(ag.default_speed),
                accel=float(ag.default_accel),
                decel=float(ag.default_decel),
                invert_coords=bool(ag.invert_coords),
                counts_per_unit=float(ag.counts_per_unit),
                microsteps=int(ag.micro_steps_per_step),
                secondary_group_flag=bool(ag.flag_2),
                reference=ag.reference,
            )
            axis_obj.reference_suffix = ag.reference_suffix
        else:
            axis_obj = AxisGroup(
                name=ag.name,
                axis_count=axis_count,
                node=node,
                channels=channels,
                speed=float(ag.default_speed),
                accel=float(ag.default_accel),
                decel=float(ag.default_decel),
                invert_coords=bool(ag.invert_coords),
                counts_per_unit=float(ag.counts_per_unit),
                microsteps=int(ag.micro_steps_per_step),
                secondary_group_flag=bool(ag.flag_2),
                reference=ag.reference,
                reference_suffix=ag.reference_suffix,
            )
        axis_groups.append(axis_obj)

    named_ios = [
        NamedIO(
            name=io.name,
            module_or_node=int(io.param_1),
            io_type=int(io.io_type),
            channel=int(io.channel),
            inverted=bool(io.inverted),
            persistent_index=int(io.persistent_index),
            reference=io.reference,
            reference_suffix=io.reference_suffix,
            persistent_suffix=io.persistent_suffix,
        )
        for io in douloi_project.named_ios
    ]

    root_plates: list[Plate] = []
    for ctrl in douloi_project.controls:
        converted = _dsm_control_to_sdk(ctrl, parent=None)
        if not isinstance(converted, Plate):
            raise ValueError(f"Expected root TControlPlate, got {type(converted).__name__}")
        root_plates.append(converted)

    src_footer = douloi_project.footer
    footer = ProjectFooterSpec(
        startup_screen=int(src_footer.startup_screen),
        sample_rate=int(src_footer.sample_rate),
        auto_launch_flag=bool(src_footer.flag_1),
        define_constants=[
            DefineConstantSpec(desc, defn, bool(enabled))
            for desc, defn, enabled in src_footer.define_constants
        ],
        network_type_code=int(src_footer.param_4),
        extra_text=src_footer.extra_text,
        custom_colors=list(src_footer.custom_colors),
        trailing_lines=list(src_footer.trailing_lines),
        has_custom_colors=bool(src_footer.has_custom_colors),
    )

    project = factory(
        name=root_plates[0].name if root_plates else "Project",
        target=target,
        sample_rate_hz=footer.sample_rate,
        network_library=footer.extra_text.strip(),
        _root_plates=root_plates,
    )
    project.header = douloi_project.header
    project.version = douloi_project.version
    project.axis_groups = axis_groups
    project.named_ios = named_ios
    project.footer = footer
    project.source_path = source_path
    return project


def serialize_project_to_dsm(project: Any) -> str:
    """Serialize a `snap2motion.Project` to Snap2Motion v1.41 `.DSM` text (CRLF)."""
    return project_to_douloi_project(project).dumps(validate=False, verify_roundtrip=False)


def save_dsm(project: Any, path: str | Path) -> Path:
    """Write a `snap2motion.Project` as a Snap2Motion v1.41 `.DSM` file (latin-1, CRLF)."""
    target_path = Path(path)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    dsm_text = serialize_project_to_dsm(project)
    target_path.write_bytes(dsm_text.encode("latin-1", errors="replace"))
    return target_path


def parse_dsm_to_project(text: str, *, target: str = "oem-2t", source_path: str = "") -> Any:
    """Parse Snap2Motion v1.41 `.DSM` text into a live `snap2motion.Project`."""
    dp = DouloiProject.loads(text, strict=False)
    return douloi_project_to_project(dp, target=target, source_path=source_path)


def load_dsm(path: str | Path, *, target: str = "oem-2t") -> Any:
    """Load a Snap2Motion `.DSM` file into a `snap2motion.Project`."""
    dsm_path = Path(path)
    raw_text = dsm_path.read_text(encoding="latin-1", errors="replace")
    return parse_dsm_to_project(raw_text, target=target, source_path=str(dsm_path))


__all__ = [
    "douloi_project_to_project",
    "load_dsm",
    "parse_dsm_to_project",
    "project_to_douloi_project",
    "register_project_factory",
    "save_dsm",
    "serialize_project_to_dsm",
]
