"""Snap2Motion v1.41 `.DSM` serializer and parser for `snap2motion.Project`."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .blocks import BLOCK_CLASSES, BlockGap, BlockNode, parse_ref_line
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


def _format_bool(value: bool) -> str:
    return "TRUE" if value else "FALSE"


def _parse_bool(raw: str) -> bool:
    return raw.strip().upper() == "TRUE"


def _format_pascal_float(value: float) -> str:
    """Format a float matching Delphi WriteLn scientific notation."""
    sign = "-" if value < 0 else " "
    mantissa, exp = f"{abs(float(value)):.14E}".split("E")
    exp_sign = exp[0]
    exp_num = int(exp[1:])
    return f"{sign}{mantissa}E{exp_sign}{exp_num:04d}"


def _parse_int_pair(raw: str) -> tuple[int, int]:
    parts = raw.strip().split()
    return int(parts[0]), int(parts[1])


def _extract_header_name(code_lines: list[str]) -> str:
    for raw_line in code_lines:
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("{") or stripped.startswith("//"):
            continue
        lowered = stripped.lower()
        for keyword in ("procedure ", "function ", "type "):
            if lowered.startswith(keyword):
                rest = stripped[len(keyword) :].lstrip()
                return rest.split("(")[0].split(":")[0].split(";")[0].split("=")[0].strip()
    return ""


class _DsmLineReader:
    def __init__(self, text: str) -> None:
        self.lines = text.splitlines()
        self.line_index = 0

    def has_more(self) -> bool:
        return self.line_index < len(self.lines)

    def peek(self) -> str:
        return self.lines[self.line_index] if self.line_index < len(self.lines) else ""

    def peek_slice(self, count: int) -> list[str]:
        return self.lines[self.line_index : self.line_index + count]

    def next_line(self) -> str:
        if self.line_index >= len(self.lines):
            raise EOFError(f"Unexpected end of .DSM file at line {self.line_index + 1}")
        raw = self.lines[self.line_index]
        self.line_index += 1
        return raw

    def remaining(self) -> list[str]:
        return self.lines[self.line_index :]


# ---------------------------------------------------------------------------
# Serialization (Project -> .DSM v1.41 text)
# ---------------------------------------------------------------------------

def _serialize_procedure(spec: ProcedureSpec) -> list[str]:
    source_code = ensure_pascal_source(spec)
    code_lines = source_code.split("\n") if source_code else []
    return [
        spec.class_name,
        f"{spec.reference}{spec.reference_suffix}",
        _format_bool(spec.is_public),
        str(len(code_lines)),
        *code_lines,
        _format_bool(spec.enabled),
    ]


def _serialize_defined_item(item: Any) -> list[str]:
    if isinstance(item, ProcedureSpec):
        return _serialize_procedure(item)
    if isinstance(item, PlateVariable):
        return [
            "TUserVariable",
            f"{item.reference}{item.reference_suffix}",
            _format_bool(item.is_public),
            item.name,
            item.var_type,
            _format_bool(item.is_array),
            str(item.upper_bound),
            str(item.lower_bound),
            str(item.persistent_index),
        ]
    if isinstance(item, PlateConstant):
        return [
            "TUserConstant",
            f"{item.reference}{item.reference_suffix}",
            _format_bool(item.is_public),
            item.name,
            item.pascal_literal,
        ]
    if isinstance(item, PlateType):
        code_lines = item.source_code.split("\n") if item.source_code else []
        return [
            "TUserType",
            f"{item.reference}{item.reference_suffix}",
            _format_bool(item.is_public),
            str(len(code_lines)),
            *code_lines,
            _format_bool(item.enabled),
        ]
    if isinstance(item, PlateInclude):
        return [
            "TUserIncludeFile",
            f"{item.reference}{item.reference_suffix}",
            _format_bool(item.is_public),
            item.filename,
            item.path or item.filename,
            item.display_name or item.filename,
        ]
    raise TypeError(f"Unsupported defined_data item type: {type(item).__name__}")


def _serialize_control_base(ctrl: ControlBase) -> list[str]:
    lines = [
        ctrl.class_name,
        f"{ctrl.reference}{ctrl.reference_suffix}",
        ctrl.name,
        f"{ctrl.top_left[0]} {ctrl.top_left[1]}",
        f"{ctrl.bottom_right[0]} {ctrl.bottom_right[1]}",
        str(ctrl.bg_color),
        ctrl.font_name,
        str(ctrl.font_flag),
        str(ctrl.font_color),
        str(ctrl.font_size),
        str(ctrl.extra_int),
        str(len(ctrl.procedures)),
    ]
    for proc_spec in ctrl.procedures:
        lines.extend(_serialize_procedure(proc_spec))
    if ctrl.block_stream:
        for stream_item in ctrl.block_stream:
            lines.extend(stream_item.to_lines())
    else:
        lines.append("nil")
    lines.append(ctrl.diagnostic_marker)
    return lines


def _serialize_control(ctrl: ControlBase | BitmapPart) -> list[str]:
    if isinstance(ctrl, BitmapPart):
        return [
            "TBitmapPart",
            f"{ctrl.reference}{ctrl.reference_suffix}",
            ctrl.name,
            f"{ctrl.top_left[0]} {ctrl.top_left[1]}",
            f"{ctrl.bottom_right[0]} {ctrl.bottom_right[1]}",
            str(ctrl.bg_color),
            f"{ctrl.offset[0]} {ctrl.offset[1]}",
            str(ctrl.pixel_width),
            str(ctrl.pixel_height),
            *ctrl.pixels,
        ]

    lines = _serialize_control_base(ctrl)
    if isinstance(ctrl, Plate):
        lines.append(ctrl.title)
        declared = ctrl.declared_child_count if ctrl.declared_child_count is not None else len(ctrl.children)
        lines.append(str(declared))
        for child in ctrl.children:
            lines.extend(_serialize_control(child))
        ordered_items = (
            ctrl.defined_data_order
            if ctrl.defined_data_order
            else [*ctrl.constants, *ctrl.types, *ctrl.variables, *ctrl.includes, *ctrl.defined_procedures]
        )
        lines.append(str(len(ordered_items)))
        for item in ordered_items:
            lines.extend(_serialize_defined_item(item))
        lines.extend([
            str(ctrl.window_style),
            _format_bool(ctrl.flag_1),
            _format_bool(ctrl.flag_2),
            str(ctrl.tail_int),
        ])
    elif isinstance(ctrl, Button):
        lines.append(ctrl.caption)
        lines.append(_format_bool(ctrl.checked_flag))
    elif isinstance(ctrl, StaticText):
        lines.append(ctrl._text_value)
        lines.append(str(ctrl.trailing_style_flag))
    elif isinstance(ctrl, Editor):
        lines.append(ctrl.default_value)
        lines.append(str(ctrl.text_alignment))
    elif isinstance(ctrl, ListBox):
        lines.append(str(ctrl.list_style))
        lines.append(_format_bool(ctrl.flag_1))
        lines.append(_format_bool(ctrl.flag_2))
    else:
        raise TypeError(f"Unsupported control class: {type(ctrl).__name__}")
    return lines


def serialize_project_to_dsm(project: Any) -> str:
    """Serialize a `snap2motion.Project` to Snap2Motion v1.41 `.DSM` text (CRLF)."""
    lines: list[str] = [
        project.header,
        project.version,
        str(len(project.axis_groups)),
    ]
    for axis_group in project.axis_groups:
        lines.extend([
            "TAxisGroup",
            f"{axis_group.reference}{axis_group.reference_suffix}",
            axis_group.name,
            *[str(param) for param in axis_group.int_params],
            _format_pascal_float(axis_group.speed),
            _format_pascal_float(axis_group.accel),
            _format_pascal_float(axis_group.decel),
            _format_bool(axis_group.invert_coords),
            _format_pascal_float(axis_group.counts_per_unit),
            str(axis_group.microsteps),
            _format_bool(axis_group.secondary_group_flag),
        ])

    lines.append(str(len(project.named_ios)))
    for named_io in project.named_ios:
        lines.extend([
            "TNamedIO",
            f"{named_io.reference}{named_io.reference_suffix}",
            named_io.name,
            str(named_io.module_or_node),
            str(named_io.io_type),
            str(named_io.channel),
            _format_bool(named_io.inverted),
            f"{named_io.persistent_index}{named_io.persistent_suffix}",
        ])

    root_plates = project.root_plates
    lines.append(str(len(root_plates)))
    for root_plate in root_plates:
        lines.extend(_serialize_control(root_plate))

    footer: ProjectFooterSpec = project.footer
    lines.extend([
        str(footer.startup_screen),
        str(footer.sample_rate),
        _format_bool(footer.auto_launch_flag),
        str(len(footer.define_constants)),
    ])
    for define in footer.define_constants:
        lines.extend([define.description, define.definition, _format_bool(define.enabled)])
    lines.append(str(footer.network_type_code))
    lines.append(footer.extra_text)
    if footer.has_custom_colors:
        lines.append(str(len(footer.custom_colors)))
        lines.extend(footer.custom_colors)
    lines.extend(footer.trailing_lines)
    return "\r\n".join(lines) + "\r\n"


def save_dsm(project: Any, path: str | Path) -> Path:
    """Write a `snap2motion.Project` as a Snap2Motion v1.41 `.DSM` file (latin-1, CRLF)."""
    target_path = Path(path)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    dsm_text = serialize_project_to_dsm(project)
    target_path.write_bytes(dsm_text.encode("latin-1", errors="replace"))
    return target_path


# ---------------------------------------------------------------------------
# Deserialization (.DSM v1.41 text -> Project)
# ---------------------------------------------------------------------------

def _parse_procedure(reader: _DsmLineReader, owner_path: str, owner_control: Any = None) -> ProcedureSpec:
    class_name = reader.next_line().strip()
    ref_id, ref_suffix = parse_ref_line(reader.next_line())
    is_public = _parse_bool(reader.next_line())
    line_count = int(reader.next_line())
    code_lines = [reader.next_line() for _ in range(line_count)]
    enabled = _parse_bool(reader.next_line())
    source_code = "\n".join(code_lines)
    proc_name = _extract_header_name(code_lines)
    return ProcedureSpec(
        name=proc_name,
        class_name=class_name,
        pascal_source=source_code,
        is_public=is_public,
        enabled=enabled,
        reference=ref_id,
        reference_suffix=ref_suffix,
        owner_path=owner_path,
        owner_control=owner_control,
        event_name=proc_name,
    )


def _parse_defined_item(reader: _DsmLineReader, owner_plate: Plate) -> Any:
    class_name = reader.peek().strip()
    if class_name in ("TUserProcedure", "TUserFunction"):
        return _parse_procedure(reader, owner_plate.qualified_path, owner_control=owner_plate)
    if class_name == "TUserVariable":
        reader.next_line()
        ref_id, ref_suffix = parse_ref_line(reader.next_line())
        is_public = _parse_bool(reader.next_line())
        var_name = reader.next_line().strip()
        var_type = reader.next_line().strip()
        is_array = _parse_bool(reader.next_line())
        upper_bound = reader.next_line().strip()
        lower_bound = int(reader.next_line())
        persistent_index = int(reader.next_line())
        return PlateVariable(
            name=var_name,
            var_type=var_type,
            is_array=is_array,
            lower_bound=lower_bound,
            upper_bound=upper_bound,
            persistent_index=persistent_index,
            is_public=is_public,
            reference=ref_id,
            reference_suffix=ref_suffix,
            owner_path=owner_plate.qualified_path,
        )
    if class_name == "TUserConstant":
        reader.next_line()
        ref_id, ref_suffix = parse_ref_line(reader.next_line())
        is_public = _parse_bool(reader.next_line())
        const_name = reader.next_line().strip()
        const_val = reader.next_line().strip()
        return PlateConstant(
            name=const_name,
            value=const_val,
            is_public=is_public,
            reference=ref_id,
            reference_suffix=ref_suffix,
            owner_path=owner_plate.qualified_path,
        )
    if class_name == "TUserType":
        reader.next_line()
        ref_id, ref_suffix = parse_ref_line(reader.next_line())
        is_public = _parse_bool(reader.next_line())
        line_count = int(reader.next_line())
        code_lines = [reader.next_line() for _ in range(line_count)]
        enabled = _parse_bool(reader.next_line())
        return PlateType(
            name=_extract_header_name(code_lines),
            source_code="\n".join(code_lines),
            is_public=is_public,
            enabled=enabled,
            reference=ref_id,
            reference_suffix=ref_suffix,
            owner_path=owner_plate.qualified_path,
        )
    if class_name == "TUserIncludeFile":
        reader.next_line()
        ref_id, ref_suffix = parse_ref_line(reader.next_line())
        is_public = _parse_bool(reader.next_line())
        filename = reader.next_line().strip()
        full_path = reader.next_line().strip()
        display_name = reader.next_line().strip()
        return PlateInclude(
            filename=filename,
            path=full_path,
            display_name=display_name,
            is_public=is_public,
            reference=ref_id,
            reference_suffix=ref_suffix,
            owner_path=owner_plate.qualified_path,
        )
    raise ValueError(f"Unsupported defined_data class {class_name!r} at line {reader.line_index + 1}")


def _parse_block_stream(reader: _DsmLineReader) -> tuple[list[BlockNode | BlockGap], str]:
    stream: list[BlockNode | BlockGap] = []
    while reader.has_more() and "  diagnostic marker" not in reader.peek():
        if reader.peek() in BLOCK_CLASSES:
            stream.append(BlockNode.parse(reader))
        else:
            gap_lines: list[str] = []
            while reader.has_more() and reader.peek() not in BLOCK_CLASSES and "  diagnostic marker" not in reader.peek():
                gap_lines.append(reader.next_line())
            stream.append(BlockGap(gap_lines))
    marker = reader.next_line() if reader.has_more() else "0 0  diagnostic marker"
    return stream, marker


def _parse_control(reader: _DsmLineReader, parent: Plate | None) -> ControlBase | BitmapPart:
    class_name = reader.next_line().strip()
    if class_name == "TBitmapPart":
        ref_id, ref_suffix = parse_ref_line(reader.next_line())
        name = reader.next_line().strip()
        top_left = _parse_int_pair(reader.next_line())
        bottom_right = _parse_int_pair(reader.next_line())
        bg_color = int(reader.next_line())
        offset = _parse_int_pair(reader.next_line())
        pixel_width = int(reader.next_line())
        pixel_height = int(reader.next_line())
        pixels = [reader.next_line() for _ in range(max(0, pixel_width) * max(0, pixel_height))]
        return BitmapPart(
            name=name,
            top_left=top_left,
            bottom_right=bottom_right,
            bg_color=bg_color,
            offset=offset,
            pixel_width=pixel_width,
            pixel_height=pixel_height,
            pixels=pixels,
            reference=ref_id,
            reference_suffix=ref_suffix,
            parent=parent,
        )

    ref_id, ref_suffix = parse_ref_line(reader.next_line())
    name = reader.next_line().strip()
    top_left = _parse_int_pair(reader.next_line())
    bottom_right = _parse_int_pair(reader.next_line())
    bg_color = int(reader.next_line())
    font_name = reader.next_line().strip()
    font_flag = int(reader.next_line())
    font_color = int(reader.next_line())
    font_size = int(reader.next_line())
    extra_int = int(reader.next_line())
    proc_count = int(reader.next_line())

    owner_path = f"{parent.qualified_path}.{name}" if parent is not None else name
    procedures = [_parse_procedure(reader, owner_path) for _ in range(proc_count)]
    block_stream, diagnostic_marker = _parse_block_stream(reader)

    common_kwargs = dict(
        top_left=top_left,
        bottom_right=bottom_right,
        bg_color=bg_color,
        font_name=font_name,
        font_color=font_color,
        font_size=font_size,
        extra_int=extra_int,
        reference=ref_id,
        parent=parent,
    )

    if class_name == "TControlPlate":
        title = reader.next_line()
        plate = Plate(name, title, **common_kwargs)
        plate.font_flag = font_flag
        plate.reference_suffix = ref_suffix
        plate.procedures = procedures
        for proc in procedures:
            proc.owner_control = plate
        plate.block_stream = block_stream
        plate.diagnostic_marker = diagnostic_marker

        declared_children = int(reader.next_line())
        for _ in range(declared_children):
            child = _parse_control(reader, parent=plate)
            plate.children.append(child)
        data_count = int(reader.next_line())
        for _ in range(data_count):
            item = _parse_defined_item(reader, plate)
            plate.defined_data_order.append(item)
            if isinstance(item, PlateVariable):
                plate.variables.append(item)
            elif isinstance(item, PlateConstant):
                plate.constants.append(item)
            elif isinstance(item, PlateType):
                plate.types.append(item)
            elif isinstance(item, PlateInclude):
                plate.includes.append(item)
            elif isinstance(item, ProcedureSpec):
                plate.defined_procedures.append(item)
        if reader.has_more():
            plate.window_style = int(reader.next_line())
            plate.flag_1 = _parse_bool(reader.next_line())
            plate.flag_2 = _parse_bool(reader.next_line())
            plate.tail_int = int(reader.next_line())
        return plate

    if class_name == "TControlButton":
        caption = reader.next_line()
        checked_flag = _parse_bool(reader.next_line())
        button = Button(name, caption, checked_flag=checked_flag, **common_kwargs)
        button.font_flag = font_flag
        button.reference_suffix = ref_suffix
        button.procedures = procedures
        for proc in procedures:
            proc.owner_control = button
        button.block_stream = block_stream
        button.diagnostic_marker = diagnostic_marker
        return button

    if class_name == "TControlStatic":
        text = reader.next_line()
        trailing_style = int(reader.next_line())
        # Some legacy .DSM files insert an optional blank line separator after TControlStatic
        if reader.has_more() and reader.peek().strip() == "":
            reader.next_line()
        static = StaticText(name, text, trailing_style_flag=trailing_style, **common_kwargs)
        static.font_flag = font_flag
        static.reference_suffix = ref_suffix
        static.procedures = procedures
        for proc in procedures:
            proc.owner_control = static
        static.block_stream = block_stream
        static.diagnostic_marker = diagnostic_marker
        return static

    if class_name == "TControlEditor":
        default_val = reader.next_line()
        alignment = int(reader.next_line())
        editor = Editor(name, default_val, text_alignment=alignment, **common_kwargs)
        editor.font_flag = font_flag
        editor.reference_suffix = ref_suffix
        editor.procedures = procedures
        for proc in procedures:
            proc.owner_control = editor
        editor.block_stream = block_stream
        editor.diagnostic_marker = diagnostic_marker
        return editor

    if class_name == "TControlListBox":
        list_style = int(reader.next_line())
        flag_1 = _parse_bool(reader.next_line())
        flag_2 = _parse_bool(reader.next_line())
        listbox = ListBox(name, list_style=list_style, flag_1=flag_1, flag_2=flag_2, **common_kwargs)
        listbox.font_flag = font_flag
        listbox.reference_suffix = ref_suffix
        listbox.procedures = procedures
        for proc in procedures:
            proc.owner_control = listbox
        listbox.block_stream = block_stream
        listbox.diagnostic_marker = diagnostic_marker
        return listbox

    raise ValueError(f"Unsupported control class {class_name!r} at line {reader.line_index}")


def parse_dsm_to_project(text: str, *, target: str = "oem-2t", source_path: str = "") -> Any:
    """Parse Snap2Motion v1.41 `.DSM` text into a live `snap2motion.Project`."""
    from .project import Project

    reader = _DsmLineReader(text)
    header = reader.next_line().strip()
    version = reader.next_line().strip()
    if not header.startswith("Douloi Block Program"):
        raise ValueError(f"Unrecognized .DSM header: {header!r}")

    axis_count = int(reader.next_line())
    axis_groups: list[AxisGroup] = []
    for _ in range(axis_count):
        tag = reader.next_line().strip()
        if tag != "TAxisGroup":
            raise ValueError(f"Expected TAxisGroup at line {reader.line_index}, got {tag!r}")
        ref_id, ref_suffix = parse_ref_line(reader.next_line())
        axis_name = reader.next_line().strip()
        int_params = [int(reader.next_line()) for _ in range(8)]
        default_speed = float(reader.next_line())
        default_accel = float(reader.next_line())
        default_decel = float(reader.next_line())
        invert_coords = _parse_bool(reader.next_line())
        counts_per_unit = float(reader.next_line())
        microsteps = int(reader.next_line())
        secondary_flag = _parse_bool(reader.next_line())
        axis_groups.append(
            AxisGroup(
                name=axis_name,
                axis_count=int_params[0],
                node=int_params[1],
                channels=tuple(int_params[2:8]),
                speed=default_speed,
                accel=default_accel,
                decel=default_decel,
                invert_coords=invert_coords,
                counts_per_unit=counts_per_unit,
                microsteps=microsteps,
                secondary_group_flag=secondary_flag,
                reference=ref_id,
                reference_suffix=ref_suffix,
            )
        )

    io_count = int(reader.next_line())
    named_ios: list[NamedIO] = []
    for _ in range(io_count):
        tag = reader.next_line().strip()
        if tag != "TNamedIO":
            raise ValueError(f"Expected TNamedIO at line {reader.line_index}, got {tag!r}")
        ref_id, ref_suffix = parse_ref_line(reader.next_line())
        io_name = reader.next_line().strip()
        module_or_node = int(reader.next_line())
        io_type = int(reader.next_line())
        channel = int(reader.next_line())
        inverted = _parse_bool(reader.next_line())
        persist_index, persist_suffix = parse_ref_line(reader.next_line())
        named_ios.append(
            NamedIO(
                name=io_name,
                module_or_node=module_or_node,
                io_type=io_type,
                channel=channel,
                inverted=inverted,
                persistent_index=persist_index,
                reference=ref_id,
                reference_suffix=ref_suffix,
                persistent_suffix=persist_suffix,
            )
        )

    root_count = int(reader.next_line())
    root_plates: list[Plate] = []
    for _ in range(root_count):
        parsed = _parse_control(reader, parent=None)
        if not isinstance(parsed, Plate):
            raise ValueError(f"Expected root TControlPlate, got {type(parsed).__name__}")
        root_plates.append(parsed)

    footer = ProjectFooterSpec()
    if reader.has_more():
        try:
            footer.startup_screen = int(reader.next_line())
            footer.sample_rate = int(reader.next_line())
            footer.auto_launch_flag = _parse_bool(reader.next_line())
            define_count = int(reader.next_line())
            for _ in range(define_count):
                desc = reader.next_line()
                defn = reader.next_line()
                enabled = _parse_bool(reader.next_line())
                footer.define_constants.append(DefineConstantSpec(desc, defn, enabled))
            if reader.has_more():
                footer.network_type_code = int(reader.next_line())
            if reader.has_more():
                footer.extra_text = reader.next_line()
            if reader.has_more():
                color_count = int(reader.next_line())
                footer.custom_colors = [reader.next_line() for _ in range(color_count)]
                footer.has_custom_colors = True
                footer.trailing_lines = reader.remaining()
            else:
                footer.has_custom_colors = False
        except (ValueError, EOFError):
            pass

    project = Project(
        name=root_plates[0].name if root_plates else "Project",
        target=target,
        sample_rate_hz=footer.sample_rate,
        network_library=footer.extra_text.strip(),
        _root_plates=root_plates,
    )
    project.header = header
    project.version = version
    project.axis_groups = axis_groups
    project.named_ios = named_ios
    project.footer = footer
    project.source_path = source_path
    return project


def load_dsm(path: str | Path, *, target: str = "oem-2t") -> Any:
    """Load a Snap2Motion `.DSM` file into a `snap2motion.Project`."""
    dsm_path = Path(path)
    raw_text = dsm_path.read_text(encoding="latin-1", errors="replace")
    return parse_dsm_to_project(raw_text, target=target, source_path=str(dsm_path))
