"""Snap2Motion UI control classes, plates, Prompter, HostFileProxy, and ProcedureHandle.

Every control supports:
  - Relative `bounds=(x, y, width, height)` OR explicit `top_left=(x1, y1), bottom_right=(x2, y2)`
  - Flexible colors (`"#RRGGBB"`, `"white"`, or Delphi TColor int) & font flags (`bold`, `italic`)
  - Attaching Python event/helper procedures via decorators (`@btn.on_click`, `@plate.on_autostart`, etc.)
  - Attaching raw Douloi Pascal source via `attach_pascal_procedure(...)` / `add_pascal_procedure(...)`
  - Live runtime proxy methods/properties (`text`, `caption`, `write`, `writeln`, `clear`, `readln`,
    `draw_rectangle`, `popup`, `close`, etc.) that operate against the active `ProjectRuntime`
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from .blocks import BlockGap, BlockNode, GraphicalBlockBuilder
from .models import (
    CL_NONE,
    CL_WINDOW,
    CL_WINDOW_TEXT,
    PlateConstant,
    PlateInclude,
    PlateType,
    PlateVariable,
    ProcedureSpec,
    RefBox,
    encode_font_flags,
    get_active_runtime,
    hex_to_delphi_color,
)


def _extract_pascal_proc_name(source_code: str, fallback_name: str = "") -> str:
    for raw_line in source_code.splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("{") or stripped.startswith("//"):
            continue
        lowered = stripped.lower()
        for keyword in ("procedure ", "function "):
            if lowered.startswith(keyword):
                remainder = stripped[len(keyword) :].lstrip()
                token = remainder.split("(")[0].split(":")[0].split(";")[0].strip()
                if "." in token:
                    token = token.rsplit(".", 1)[1].strip()
                return token or fallback_name
    return fallback_name


def _require_runtime_for(control_path: str) -> Any:
    runtime = get_active_runtime()
    if runtime is None:
        raise RuntimeError(
            f"Control {control_path!r} accessed outside an active ProjectRuntime. "
            "Start a runtime via `project.create_runtime()`."
        )
    return runtime


class ProcedureHandle:
    """Handle returned by `@plate.procedure`, `@plate.on_autostart`, `@btn.on_click`, etc.

    Can be called directly like a Python function, or passed to `s2m.begin_task(handle)`,
    `s2m.abort_task(handle)`, `s2m.task_present(handle)`, and `s2m.wait_for_task(handle)`.
    """

    def __init__(self, spec: ProcedureSpec, owner_control: ControlBase | None = None) -> None:
        self.spec = spec
        self.owner_control = owner_control

    @property
    def name(self) -> str:
        return self.spec.name

    @property
    def qualified_path(self) -> str:
        return self.spec.qualified_path

    @property
    def pascal_path(self) -> str:
        return self.spec.qualified_path

    @property
    def python_callable(self) -> Callable[..., Any] | None:
        return self.spec.python_callable

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        if self.spec.python_callable is not None:
            return self.spec.python_callable(*args, **kwargs)
        runtime = _require_runtime_for(self.qualified_path)
        return runtime.call_pascal_procedure(self.qualified_path, list(args))

    def __repr__(self) -> str:
        return f"ProcedureHandle({self.qualified_path!r})"


def _resolve_geometry(
    parent: ControlBase | None,
    *,
    bounds: tuple[int, int, int, int] | None,
    top_left: tuple[int, int] | None,
    bottom_right: tuple[int, int] | None,
    default_size: tuple[int, int],
) -> tuple[tuple[int, int], tuple[int, int]]:
    if top_left is not None and bottom_right is not None:
        return (int(top_left[0]), int(top_left[1])), (int(bottom_right[0]), int(bottom_right[1]))
    parent_x, parent_y = parent.top_left if parent is not None else (0, 0)
    if bounds is not None:
        rel_x, rel_y, width, height = bounds
        abs_x = parent_x + int(rel_x)
        abs_y = parent_y + int(rel_y)
        return (abs_x, abs_y), (abs_x + int(width), abs_y + int(height))
    origin_x = parent_x + (15 if parent is None else 12)
    origin_y = parent_y + (15 if parent is None else 12)
    return (origin_x, origin_y), (origin_x + default_size[0], origin_y + default_size[1])


@dataclass
class ControlBase:
    """Common base for all Snap2Motion `.DSM` UI controls (`TControl*`)."""

    class_name: str
    name: str
    top_left: tuple[int, int]
    bottom_right: tuple[int, int]
    bg_color: int = CL_WINDOW
    font_name: str = "Tahoma"
    font_flag: int = 1
    font_color: int = CL_WINDOW_TEXT
    font_size: int = 9
    extra_int: int = 0
    reference: int = 0
    reference_suffix: str = " {reference}"
    procedures: list[ProcedureSpec] = field(default_factory=list)
    block_stream: list[BlockNode | BlockGap] = field(default_factory=lambda: [BlockGap(["nil"])])
    diagnostic_marker: str = "0 0  diagnostic marker"
    parent: ControlBase | None = field(default=None, repr=False, compare=False)

    @property
    def qualified_path(self) -> str:
        if self.parent is not None:
            return f"{self.parent.qualified_path}.{self.name}"
        return self.name

    @property
    def pascal_path(self) -> str:
        return self.qualified_path

    @property
    def width(self) -> int:
        return max(0, self.bottom_right[0] - self.top_left[0])

    @property
    def height(self) -> int:
        return max(0, self.bottom_right[1] - self.top_left[1])

    @property
    def relative_bounds(self) -> tuple[int, int, int, int]:
        if self.parent is None:
            return (self.top_left[0], self.top_left[1], self.width, self.height)
        return (
            self.top_left[0] - self.parent.top_left[0],
            self.top_left[1] - self.parent.top_left[1],
            self.width,
            self.height,
        )

    def _adapter(self) -> Any:
        runtime = _require_runtime_for(self.qualified_path)
        adapter = runtime.dispatcher.controls_by_path.get(self.qualified_path.upper())
        if adapter is None:
            raise KeyError(f"No UI adapter registered for control {self.qualified_path!r}")
        return adapter

    def attach_pascal_procedure(
        self,
        source_code: str,
        *,
        event_name: str | None = None,
        is_public: bool = False,
        enabled: bool = True,
    ) -> ProcedureHandle:
        inferred_name = event_name or _extract_pascal_proc_name(source_code, "Procedure1")
        spec = ProcedureSpec(
            name=inferred_name,
            class_name="TUserFunction" if "function " in source_code.lower()[:40] else "TUserProcedure",
            pascal_source=source_code.strip(),
            python_callable=None,
            is_public=is_public,
            enabled=enabled,
            owner_path=self.qualified_path,
            owner_control=self,
            event_name=event_name or inferred_name,
        )
        self._replace_or_append_procedure(spec)
        return ProcedureHandle(spec, owner_control=self)

    def attach_python_event(
        self,
        event_name: str,
        func: Callable[..., Any],
        *,
        return_type: str | None = None,
        is_public: bool = False,
    ) -> ProcedureHandle:
        is_func = return_type is not None
        spec = ProcedureSpec(
            name=event_name,
            class_name="TUserFunction" if is_func else "TUserProcedure",
            pascal_source="",
            python_callable=func,
            return_type=return_type,
            is_public=is_public,
            enabled=True,
            owner_path=self.qualified_path,
            owner_control=self,
            event_name=event_name,
        )
        self._replace_or_append_procedure(spec)
        return ProcedureHandle(spec, owner_control=self)

    def _replace_or_append_procedure(self, spec: ProcedureSpec) -> None:
        upper_name = spec.name.upper()
        for index, existing in enumerate(self.procedures):
            if existing.name.upper() == upper_name:
                self.procedures[index] = spec
                return
        self.procedures.append(spec)

    def get_procedure(self, name: str) -> ProcedureSpec | None:
        upper_name = name.upper()
        for spec in self.procedures:
            if spec.name.upper() == upper_name:
                return spec
        return None

    def blocks(self) -> GraphicalBlockBuilder:
        """Return a fluent `GraphicalBlockBuilder` for this control's visual `block_stream`."""
        return GraphicalBlockBuilder(self)

    # Common TStatic/control runtime helpers
    def write(self, *values: Any) -> None:
        self._adapter().write_text("".join(str(v) for v in values), newline=False)

    def writeln(self, *values: Any) -> None:
        self._adapter().write_text("".join(str(v) for v in values), newline=True)

    def clear(self) -> None:
        self._adapter().clear()

    def reset(self) -> None:
        self._adapter().reset_cursor()

    def set_decimal_place(self, width: int, decimals: int) -> None:
        self._adapter().set_decimal_place(int(width), int(decimals))

    def readln(self) -> str:
        text, _err = self._adapter().read_line(consume_newline=True)
        return text

    def read_int(self, default: int = 0) -> int:
        raw = self.readln().strip()
        try:
            return int(float(raw)) if raw else default
        except ValueError:
            return default

    def read_float(self, default: float = 0.0) -> float:
        raw = self.readln().strip()
        try:
            return float(raw) if raw else default
        except ValueError:
            return default

    def readln_into(self, target: RefBox[Any]) -> None:
        raw = self.readln()
        if isinstance(target.value, bool):
            target.value = raw.strip().lower() in ("true", "1", "yes", "on")
        elif isinstance(target.value, int):
            target.value = int(float(raw.strip())) if raw.strip() else 0
        elif isinstance(target.value, float):
            target.value = float(raw.strip()) if raw.strip() else 0.0
        else:
            target.value = raw


class Button(ControlBase):
    """Push button (`TControlButton` / `TButton`)."""

    def __init__(
        self,
        name: str,
        caption: str = "",
        *,
        parent: ControlBase | None = None,
        bounds: tuple[int, int, int, int] | None = None,
        top_left: tuple[int, int] | None = None,
        bottom_right: tuple[int, int] | None = None,
        bg_color: str | int = CL_NONE,
        font_color: str | int = CL_WINDOW_TEXT,
        font_name: str = "Tahoma",
        font_size: int = 9,
        bold: bool = False,
        italic: bool = False,
        checked_flag: bool = False,
        extra_int: int = 0,
        reference: int = 0,
    ) -> None:
        resolved_tl, resolved_br = _resolve_geometry(
            parent, bounds=bounds, top_left=top_left, bottom_right=bottom_right, default_size=(120, 36)
        )
        super().__init__(
            class_name="TControlButton",
            name=name,
            top_left=resolved_tl,
            bottom_right=resolved_br,
            bg_color=hex_to_delphi_color(bg_color, default=CL_NONE),
            font_name=font_name,
            font_flag=encode_font_flags(bold=bold, italic=italic),
            font_color=hex_to_delphi_color(font_color, default=CL_WINDOW_TEXT),
            font_size=font_size,
            extra_int=extra_int,
            reference=reference,
            parent=parent,
        )
        self._caption_value = caption
        self.checked_flag = bool(checked_flag)

    @property
    def caption(self) -> str:
        return self._caption_value

    @caption.setter
    def caption(self, text: str) -> None:
        self._caption_value = str(text)
        runtime = get_active_runtime()
        if runtime is not None:
            adapter = runtime.dispatcher.controls_by_path.get(self.qualified_path.upper())
            if adapter is not None:
                adapter.set_caption(self._caption_value)

    def set_caption(self, text: str) -> None:
        self.caption = str(text)

    def on_click(self, func: Callable[..., Any]) -> ProcedureHandle:
        return self.attach_python_event("Click", func)

    def on_mouse_down(self, func: Callable[..., Any]) -> ProcedureHandle:
        return self.attach_python_event("MouseDown", func)

    def on_mouse_up(self, func: Callable[..., Any]) -> ProcedureHandle:
        return self.attach_python_event("MouseUp", func)


class StaticText(ControlBase):
    """Read-only label / live numeric readout (`TControlStatic` / `TStatic`)."""

    def __init__(
        self,
        name: str,
        initial_text: str = "",
        *,
        parent: ControlBase | None = None,
        bounds: tuple[int, int, int, int] | None = None,
        top_left: tuple[int, int] | None = None,
        bottom_right: tuple[int, int] | None = None,
        bg_color: str | int = CL_WINDOW,
        font_color: str | int = CL_WINDOW_TEXT,
        font_name: str = "Tahoma",
        font_size: int = 9,
        bold: bool = False,
        italic: bool = False,
        trailing_style_flag: int = 1,
        extra_int: int = 0,
        reference: int = 0,
    ) -> None:
        resolved_tl, resolved_br = _resolve_geometry(
            parent, bounds=bounds, top_left=top_left, bottom_right=bottom_right, default_size=(140, 24)
        )
        super().__init__(
            class_name="TControlStatic",
            name=name,
            top_left=resolved_tl,
            bottom_right=resolved_br,
            bg_color=hex_to_delphi_color(bg_color, default=CL_WINDOW),
            font_name=font_name,
            font_flag=encode_font_flags(bold=bold, italic=italic),
            font_color=hex_to_delphi_color(font_color, default=CL_WINDOW_TEXT),
            font_size=font_size,
            extra_int=extra_int,
            reference=reference,
            parent=parent,
        )
        self._text_value = initial_text
        self.trailing_style_flag = int(trailing_style_flag)

    @property
    def text(self) -> str:
        runtime = get_active_runtime()
        if runtime is not None:
            adapter = runtime.dispatcher.controls_by_path.get(self.qualified_path.upper())
            if adapter is not None:
                value, _err = adapter.read_line(consume_newline=False)
                return value
        return self._text_value

    @text.setter
    def text(self, value: Any) -> None:
        formatted = str(value)
        self._text_value = formatted
        runtime = get_active_runtime()
        if runtime is not None:
            adapter = runtime.dispatcher.controls_by_path.get(self.qualified_path.upper())
            if adapter is not None:
                adapter.clear()
                adapter.write_text(formatted, newline=True)


class Editor(ControlBase):
    """Editable text/numeric input (`TControlEditor` / `TEditor`)."""

    def __init__(
        self,
        name: str,
        default_value: str = "",
        *,
        parent: ControlBase | None = None,
        bounds: tuple[int, int, int, int] | None = None,
        top_left: tuple[int, int] | None = None,
        bottom_right: tuple[int, int] | None = None,
        bg_color: str | int = "#FFFFFF",
        font_color: str | int = CL_WINDOW_TEXT,
        font_name: str = "Tahoma",
        font_size: int = 9,
        bold: bool = False,
        italic: bool = False,
        text_alignment: int = 0,  # 0=left, 1=center, 2=right
        extra_int: int = 0,
        reference: int = 0,
    ) -> None:
        resolved_tl, resolved_br = _resolve_geometry(
            parent, bounds=bounds, top_left=top_left, bottom_right=bottom_right, default_size=(120, 26)
        )
        super().__init__(
            class_name="TControlEditor",
            name=name,
            top_left=resolved_tl,
            bottom_right=resolved_br,
            bg_color=hex_to_delphi_color(bg_color, default=CL_WINDOW),
            font_name=font_name,
            font_flag=encode_font_flags(bold=bold, italic=italic),
            font_color=hex_to_delphi_color(font_color, default=CL_WINDOW_TEXT),
            font_size=font_size,
            extra_int=extra_int,
            reference=reference,
            parent=parent,
        )
        self.default_value = str(default_value)
        self.text_alignment = int(text_alignment)

    @property
    def text(self) -> str:
        runtime = get_active_runtime()
        if runtime is not None:
            adapter = runtime.dispatcher.controls_by_path.get(self.qualified_path.upper())
            if adapter is not None:
                value, _err = adapter.read_line(consume_newline=False)
                return value
        return self.default_value

    @text.setter
    def text(self, value: Any) -> None:
        formatted = str(value)
        self.default_value = formatted
        runtime = get_active_runtime()
        if runtime is not None:
            adapter = runtime.dispatcher.controls_by_path.get(self.qualified_path.upper())
            if adapter is not None:
                adapter.clear()
                adapter.write_text(formatted, newline=False)

    def on_enter_key(self, func: Callable[..., Any]) -> ProcedureHandle:
        return self.attach_python_event("EnterKeyPressed", func)


class ListBox(ControlBase):
    """Scrollable list (`TControlListBox`, `list_style=1`) or dropdown (`list_style=2`)."""

    def __init__(
        self,
        name: str,
        *,
        parent: ControlBase | None = None,
        bounds: tuple[int, int, int, int] | None = None,
        top_left: tuple[int, int] | None = None,
        bottom_right: tuple[int, int] | None = None,
        bg_color: str | int = "#FFFFFF",
        font_color: str | int = CL_WINDOW_TEXT,
        font_name: str = "Tahoma",
        font_size: int = 9,
        bold: bool = False,
        italic: bool = False,
        list_style: int = 1,
        flag_1: bool = False,
        flag_2: bool = True,
        extra_int: int = 0,
        reference: int = 0,
    ) -> None:
        resolved_tl, resolved_br = _resolve_geometry(
            parent, bounds=bounds, top_left=top_left, bottom_right=bottom_right, default_size=(160, 100)
        )
        super().__init__(
            class_name="TControlListBox",
            name=name,
            top_left=resolved_tl,
            bottom_right=resolved_br,
            bg_color=hex_to_delphi_color(bg_color, default=CL_WINDOW),
            font_name=font_name,
            font_flag=encode_font_flags(bold=bold, italic=italic),
            font_color=hex_to_delphi_color(font_color, default=CL_WINDOW_TEXT),
            font_size=font_size,
            extra_int=extra_int,
            reference=reference,
            parent=parent,
        )
        self.list_style = int(list_style)
        self.flag_1 = bool(flag_1)
        self.flag_2 = bool(flag_2)

    def add_item(self, item_text: str) -> None:
        self.writeln(str(item_text))

    def set_selection_index(self, index: int) -> None:
        self._adapter().set_selection_index(int(index))

    def get_selection_index(self) -> int:
        return int(self._adapter().get_selection_index())

    def on_click(self, func: Callable[..., Any]) -> ProcedureHandle:
        return self.attach_python_event("Click", func)

    def on_double_click(self, func: Callable[..., Any]) -> ProcedureHandle:
        return self.attach_python_event("DoubleClick", func)


class Dropdown(ListBox):
    """Drop-down combo list (`TControlListBox` with `list_style=2`)."""

    def __init__(self, name: str, **kwargs: Any) -> None:
        kwargs.setdefault("list_style", 2)
        if "bounds" not in kwargs and "bottom_right" not in kwargs:
            kwargs.setdefault("bounds", (12, 12, 160, 26))
        super().__init__(name, **kwargs)


@dataclass
class BitmapPart:
    """Visual bitmap graphic child on a plate (`TBitmapPart`). Not a Pascal runtime variable."""

    name: str
    top_left: tuple[int, int]
    bottom_right: tuple[int, int]
    bg_color: int = CL_NONE
    offset: tuple[int, int] = (0, 0)
    pixel_width: int = 0
    pixel_height: int = 0
    pixels: list[str] = field(default_factory=list)
    reference: int = 0
    reference_suffix: str = " {reference}"
    class_name: str = "TBitmapPart"
    parent: ControlBase | None = field(default=None, repr=False, compare=False)

    @property
    def width(self) -> int:
        return max(0, self.bottom_right[0] - self.top_left[0])

    @property
    def height(self) -> int:
        return max(0, self.bottom_right[1] - self.top_left[1])

    @property
    def qualified_path(self) -> str:
        return f"{self.parent.qualified_path}.{self.name}" if self.parent is not None else self.name


class Plate(ControlBase):
    """Snap2Motion `TControlPlate` window / tab / headless logic module."""

    def __init__(
        self,
        name: str,
        title: str = "",
        *,
        parent: Plate | None = None,
        bounds: tuple[int, int, int, int] | None = None,
        top_left: tuple[int, int] | None = None,
        bottom_right: tuple[int, int] | None = None,
        bg_color: str | int = CL_WINDOW,
        font_color: str | int = CL_WINDOW_TEXT,
        font_name: str = "Tahoma",
        font_size: int = 8,
        bold: bool = False,
        italic: bool = False,
        window_style: int = 0,
        flag_1: bool = True,
        flag_2: bool = False,
        tail_int: int = 1,
        extra_int: int = 0,
        reference: int = 0,
    ) -> None:
        resolved_tl, resolved_br = _resolve_geometry(
            parent, bounds=bounds, top_left=top_left, bottom_right=bottom_right, default_size=(640, 480)
        )
        super().__init__(
            class_name="TControlPlate",
            name=name,
            top_left=resolved_tl,
            bottom_right=resolved_br,
            bg_color=hex_to_delphi_color(bg_color, default=CL_WINDOW),
            font_name=font_name,
            font_flag=encode_font_flags(bold=bold, italic=italic),
            font_color=hex_to_delphi_color(font_color, default=CL_WINDOW_TEXT),
            font_size=font_size,
            extra_int=extra_int,
            reference=reference,
            parent=parent,
        )
        self.title = title or name
        self.children: list[ControlBase | BitmapPart] = []
        self.variables: list[PlateVariable] = []
        self.constants: list[PlateConstant] = []
        self.types: list[PlateType] = []
        self.includes: list[PlateInclude] = []
        self.defined_procedures: list[ProcedureSpec] = []
        self.window_style = int(window_style)
        self.flag_1 = bool(flag_1)
        self.flag_2 = bool(flag_2)
        self.tail_int = int(tail_int)
        self.declared_child_count: int | None = None
        # Track original order of defined_data items for lossless .DSM round-trips
        self.defined_data_order: list[Any] = []

    def _register_child(self, child: ControlBase | BitmapPart) -> Any:
        child.parent = self
        self.children.append(child)
        return child

    # --- UI Child Builders ---

    def add_plate(self, name: str, title: str = "", **kwargs: Any) -> Plate:
        return self._register_child(Plate(name, title or name, parent=self, **kwargs))

    def add_button(self, name: str, caption: str = "", **kwargs: Any) -> Button:
        return self._register_child(Button(name, caption or name, parent=self, **kwargs))

    def add_static(self, name: str, initial_text: str = "", **kwargs: Any) -> StaticText:
        return self._register_child(StaticText(name, initial_text, parent=self, **kwargs))

    def add_editor(self, name: str, default_value: str = "", **kwargs: Any) -> Editor:
        return self._register_child(Editor(name, default_value, parent=self, **kwargs))

    def add_listbox(self, name: str, **kwargs: Any) -> ListBox:
        return self._register_child(ListBox(name, parent=self, **kwargs))

    def add_dropdown(self, name: str, **kwargs: Any) -> Dropdown:
        return self._register_child(Dropdown(name, parent=self, **kwargs))

    def add_bitmap(
        self,
        name: str,
        *,
        bounds: tuple[int, int, int, int] | None = None,
        top_left: tuple[int, int] | None = None,
        bottom_right: tuple[int, int] | None = None,
        pixel_width: int = 0,
        pixel_height: int = 0,
        pixels: list[str] | None = None,
        bg_color: str | int = CL_NONE,
    ) -> BitmapPart:
        resolved_tl, resolved_br = _resolve_geometry(
            self, bounds=bounds, top_left=top_left, bottom_right=bottom_right, default_size=(80, 80)
        )
        return self._register_child(
            BitmapPart(
                name=name,
                top_left=resolved_tl,
                bottom_right=resolved_br,
                bg_color=hex_to_delphi_color(bg_color, default=CL_NONE),
                pixel_width=pixel_width,
                pixel_height=pixel_height,
                pixels=list(pixels or []),
                parent=self,
            )
        )

    def get_child(self, name: str) -> ControlBase | BitmapPart | None:
        upper_name = name.upper()
        for child in self.children:
            if child.name.upper() == upper_name:
                return child
        return None

    # --- Plate-Scoped Declarations (`defined_data`) ---

    def add_variable(
        self,
        name: str,
        var_type: str = "double",
        *,
        initial_value: Any = None,
        is_array: bool = False,
        lower_bound: int = 0,
        upper_bound: int | str = 10,
        persistent_index: int = 0,
        is_public: bool = True,
    ) -> PlateVariable:
        plate_var = PlateVariable(
            name=name,
            var_type=var_type,
            is_array=bool(is_array),
            lower_bound=int(lower_bound),
            upper_bound=str(upper_bound),
            persistent_index=int(persistent_index),
            initial_value=initial_value,
            is_public=bool(is_public),
            owner_path=self.qualified_path,
        )
        self.variables.append(plate_var)
        self.defined_data_order.append(plate_var)
        return plate_var

    def add_constant(self, name: str, value: Any, *, is_public: bool = True) -> PlateConstant:
        plate_const = PlateConstant(
            name=name,
            value=value,
            is_public=bool(is_public),
            owner_path=self.qualified_path,
        )
        self.constants.append(plate_const)
        self.defined_data_order.append(plate_const)
        return plate_const

    def add_type(self, name: str, source_code: str, *, is_public: bool = True) -> PlateType:
        plate_type = PlateType(
            name=name,
            source_code=source_code.strip(),
            is_public=bool(is_public),
            owner_path=self.qualified_path,
        )
        self.types.append(plate_type)
        self.defined_data_order.append(plate_type)
        return plate_type

    def add_include(self, filename: str, path: str = "", display_name: str = "") -> PlateInclude:
        plate_inc = PlateInclude(
            filename=filename,
            path=path or filename,
            display_name=display_name or filename.rsplit(".", 1)[0],
            owner_path=self.qualified_path,
        )
        self.includes.append(plate_inc)
        self.defined_data_order.append(plate_inc)
        return plate_inc

    # --- Plate Procedures & Functions ---

    def _register_defined_procedure(self, spec: ProcedureSpec) -> ProcedureHandle:
        upper_name = spec.name.upper()
        for index, existing in enumerate(self.defined_procedures):
            if existing.name.upper() == upper_name:
                self.defined_procedures[index] = spec
                for order_idx, item in enumerate(self.defined_data_order):
                    if item is existing:
                        self.defined_data_order[order_idx] = spec
                        break
                return ProcedureHandle(spec, owner_control=self)
        self.defined_procedures.append(spec)
        self.defined_data_order.append(spec)
        return ProcedureHandle(spec, owner_control=self)

    def procedure(
        self,
        func: Callable[..., Any] | None = None,
        *,
        name: str | None = None,
        is_public: bool = True,
    ) -> Any:
        """Decorator attaching a Python procedure as a method of this plate."""

        def decorator(target_func: Callable[..., Any]) -> ProcedureHandle:
            proc_name = name or target_func.__name__
            spec = ProcedureSpec(
                name=proc_name,
                class_name="TUserProcedure",
                python_callable=target_func,
                is_public=is_public,
                enabled=True,
                owner_path=self.qualified_path,
                owner_control=self,
            )
            return self._register_defined_procedure(spec)

        return decorator(func) if func is not None else decorator

    def function(
        self,
        returns: str = "double",
        *,
        name: str | None = None,
        is_public: bool = True,
    ) -> Callable[[Callable[..., Any]], ProcedureHandle]:
        """Decorator attaching a Python function with explicit Douloi Pascal return type."""

        def decorator(target_func: Callable[..., Any]) -> ProcedureHandle:
            func_name = name or target_func.__name__
            spec = ProcedureSpec(
                name=func_name,
                class_name="TUserFunction",
                python_callable=target_func,
                return_type=returns,
                is_public=is_public,
                enabled=True,
                owner_path=self.qualified_path,
                owner_control=self,
            )
            return self._register_defined_procedure(spec)

        return decorator

    def add_pascal_procedure(
        self,
        source_code: str,
        *,
        name: str | None = None,
        is_public: bool = True,
        enabled: bool = True,
    ) -> ProcedureHandle:
        inferred = name or _extract_pascal_proc_name(source_code, "Procedure1")
        spec = ProcedureSpec(
            name=inferred,
            class_name="TUserProcedure",
            pascal_source=source_code.strip(),
            is_public=is_public,
            enabled=enabled,
            owner_path=self.qualified_path,
            owner_control=self,
        )
        return self._register_defined_procedure(spec)

    def add_pascal_function(
        self,
        source_code: str,
        *,
        name: str | None = None,
        is_public: bool = True,
        enabled: bool = True,
    ) -> ProcedureHandle:
        inferred = name or _extract_pascal_proc_name(source_code, "Function1")
        spec = ProcedureSpec(
            name=inferred,
            class_name="TUserFunction",
            pascal_source=source_code.strip(),
            is_public=is_public,
            enabled=enabled,
            owner_path=self.qualified_path,
            owner_control=self,
        )
        return self._register_defined_procedure(spec)

    # Standard Snap2Motion Plate Lifecycle Hooks
    def on_setup(self, func: Callable[..., Any]) -> ProcedureHandle:
        return self.attach_python_event("Setup", func)

    def on_auto_initialize(self, func: Callable[..., Any]) -> ProcedureHandle:
        return self.attach_python_event("AutoInitialize", func)

    def on_auto_setup(self, func: Callable[..., Any]) -> ProcedureHandle:
        return self.procedure(func, name="AutoSetup")

    def on_autostart(self, func: Callable[..., Any]) -> ProcedureHandle:
        return self.attach_python_event("Autostart", func)

    def on_autostart_last(self, func: Callable[..., Any]) -> ProcedureHandle:
        return self.attach_python_event("AutostartLast", func)

    def on_auto_update_display(self, func: Callable[..., Any]) -> ProcedureHandle:
        return self.procedure(func, name="AutoUpdateDisplay")

    def on_can_close(self, func: Callable[..., Any]) -> ProcedureHandle:
        return self.attach_python_event("CanClose", func, return_type="boolean")

    def on_mouse_down(self, func: Callable[..., Any]) -> ProcedureHandle:
        return self.attach_python_event("MouseDown", func)

    def on_mouse_drag(self, func: Callable[..., Any]) -> ProcedureHandle:
        return self.attach_python_event("MouseDrag", func)

    def on_mouse_up(self, func: Callable[..., Any]) -> ProcedureHandle:
        return self.attach_python_event("MouseUp", func)

    def on_double_click_left(self, func: Callable[..., Any]) -> ProcedureHandle:
        return self.attach_python_event("DoubleClickLeft", func)

    # --- Plate Runtime Window & 2D Drawing API ---

    def popup(self) -> None:
        self._adapter().popup()

    def close(self) -> None:
        self._adapter().close_plate()

    def set_coordinate_frame(self, x1: float, y1: float, x2: float, y2: float) -> None:
        adapter = self._adapter()
        if hasattr(adapter, "set_coordinate_frame"):
            adapter.set_coordinate_frame(float(x1), float(y1), float(x2), float(y2))

    def set_line_style(self, style: int) -> None:
        adapter = self._adapter()
        if hasattr(adapter, "set_line_style"):
            adapter.set_line_style(int(style))

    def set_line_color(self, color_index: int) -> None:
        from .models import DOULOI_DRAW_COLORS_HEX

        adapter = self._adapter()
        if hasattr(adapter, "set_line_color"):
            adapter.set_line_color(DOULOI_DRAW_COLORS_HEX.get(int(color_index), "#000000"))

    def set_body_color(self, color_index: int) -> None:
        from .models import DOULOI_DRAW_COLORS_HEX

        adapter = self._adapter()
        if hasattr(adapter, "set_body_color"):
            adapter.set_body_color(DOULOI_DRAW_COLORS_HEX.get(int(color_index), ""))

    def set_line_color_rgb(self, red: int, green: int, blue: int) -> None:
        from .models import clamp_rgb_hex

        adapter = self._adapter()
        if hasattr(adapter, "set_line_color"):
            adapter.set_line_color(clamp_rgb_hex(red, green, blue))

    def set_body_color_rgb(self, red: int, green: int, blue: int) -> None:
        from .models import clamp_rgb_hex

        adapter = self._adapter()
        if hasattr(adapter, "set_body_color"):
            adapter.set_body_color(clamp_rgb_hex(red, green, blue))

    def draw_line(self, x1: float, y1: float, x2: float, y2: float) -> None:
        adapter = self._adapter()
        if hasattr(adapter, "draw_line"):
            adapter.draw_line(float(x1), float(y1), float(x2), float(y2))

    def draw_rectangle(self, x1: float, y1: float, x2: float, y2: float) -> None:
        adapter = self._adapter()
        if hasattr(adapter, "draw_rectangle"):
            adapter.draw_rectangle(float(x1), float(y1), float(x2), float(y2))

    def draw_rounded_rectangle(self, x1: float, y1: float, x2: float, y2: float) -> None:
        adapter = self._adapter()
        if hasattr(adapter, "draw_rounded_rectangle"):
            adapter.draw_rounded_rectangle(float(x1), float(y1), float(x2), float(y2))

    def draw_ellipse(self, x1: float, y1: float, x2: float, y2: float) -> None:
        adapter = self._adapter()
        if hasattr(adapter, "draw_ellipse"):
            adapter.draw_ellipse(float(x1), float(y1), float(x2), float(y2))

    def draw_diamond(self, x1: float, y1: float, x2: float, y2: float) -> None:
        adapter = self._adapter()
        if hasattr(adapter, "draw_diamond"):
            adapter.draw_diamond(float(x1), float(y1), float(x2), float(y2))

    def draw_text(self, x: float, y: float, text: str) -> None:
        adapter = self._adapter()
        if hasattr(adapter, "draw_text"):
            adapter.draw_text(float(x), float(y), str(text))

    def set_text_height(self, height: float) -> None:
        adapter = self._adapter()
        if hasattr(adapter, "set_text_height"):
            adapter.set_text_height(float(height))

    def update(self) -> None:
        adapter = self._adapter()
        if hasattr(adapter, "update_plate"):
            adapter.update_plate()

    def clear_last(self) -> None:
        adapter = self._adapter()
        if hasattr(adapter, "clear_last"):
            adapter.clear_last()

    # --- Tree Traversal ---

    def iter_plates(self) -> list[tuple[str, Plate]]:
        result: list[tuple[str, Plate]] = [(self.qualified_path, self)]
        for child in self.children:
            if isinstance(child, Plate):
                result.extend(child.iter_plates())
        return result

    def iter_controls(self) -> list[tuple[str, ControlBase | BitmapPart]]:
        result: list[tuple[str, ControlBase | BitmapPart]] = [(self.qualified_path, self)]
        for child in self.children:
            if isinstance(child, Plate):
                result.extend(child.iter_controls())
            else:
                result.append((child.qualified_path, child))
        return result

    def iter_all_procedures(self) -> list[ProcedureSpec]:
        result: list[ProcedureSpec] = list(self.defined_procedures) + list(self.procedures)
        for child in self.children:
            if isinstance(child, Plate):
                result.extend(child.iter_all_procedures())
            elif isinstance(child, ControlBase):
                result.extend(child.procedures)
        return result

    def is_visible(self) -> bool:
        if self.parent is None:
            return True
        return any(not isinstance(child, Plate) for child in self.children)


class PrompterControl:
    """Global `Prompter` console proxy."""

    pascal_path = "Prompter"
    qualified_path = "Prompter"

    def _adapter(self) -> Any:
        runtime = _require_runtime_for("Prompter")
        return runtime.dispatcher.prompter

    def write(self, *values: Any) -> None:
        adapter = self._adapter()
        if adapter is not None:
            adapter.write_text("".join(str(v) for v in values), newline=False)

    def writeln(self, *values: Any) -> None:
        adapter = self._adapter()
        if adapter is not None:
            adapter.write_text("".join(str(v) for v in values), newline=True)

    def clear(self) -> None:
        adapter = self._adapter()
        if adapter is not None:
            adapter.clear()

    def readln(self) -> str:
        adapter = self._adapter()
        if adapter is None:
            return ""
        text, _err = adapter.read_line(consume_newline=True)
        return text


class HostFileProxy:
    """Proxy for Douloi Pascal `BlockFile1..5` (`TFile`) host file handles."""

    def __init__(self, slot: int) -> None:
        self.slot = int(slot)
        self.pascal_path = f"BlockFile{self.slot}"
        self._handle_id: int | None = None

    def _dispatcher(self) -> Any:
        return _require_runtime_for(self.pascal_path).dispatcher

    def assign(self, filename: str) -> None:
        from .hardware.mailbox import HostFileHandle

        dispatcher = self._dispatcher()
        resolved_path = dispatcher._resolve_file_path(filename)
        handle_id = dispatcher._next_file_handle
        dispatcher._next_file_handle += 1
        dispatcher.files[handle_id] = HostFileHandle(handle=handle_id, path=resolved_path)
        self._handle_id = handle_id

    def reset(self) -> None:
        if self._handle_id is not None:
            self._dispatcher().files[self._handle_id].reset()

    def rewrite(self) -> None:
        if self._handle_id is not None:
            self._dispatcher().files[self._handle_id].rewrite()

    def close(self) -> None:
        if self._handle_id is not None:
            host_file = self._dispatcher().files.pop(self._handle_id, None)
            if host_file is not None:
                host_file.close()
            self._handle_id = None

    @property
    def end_of_file(self) -> bool:
        if self._handle_id is None:
            return True
        host_file = self._dispatcher().files.get(self._handle_id)
        if host_file is None:
            return True
        is_eof, _err = host_file.is_eof()
        return is_eof

    def write(self, *values: Any) -> None:
        if self._handle_id is not None:
            self._dispatcher().files[self._handle_id].write("".join(str(v) for v in values), newline=False)

    def writeln(self, *values: Any) -> None:
        if self._handle_id is not None:
            self._dispatcher().files[self._handle_id].write("".join(str(v) for v in values), newline=True)

    def readln(self) -> str:
        from .hardware.mailbox import TYPE_STRING

        if self._handle_id is None:
            return ""
        val, _dtype, _err = self._dispatcher().files[self._handle_id].read_typed(TYPE_STRING, consume_newline=True)
        return str(val)
