"""Native Tkinter control adapters, 2D Cartesian plate canvas & `TkWidgetBinder`."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from ..controls import BitmapPart, ControlBase
from ..hardware.mailbox import ERR_OK, MailboxDispatcher
from ..models import FONT_FLAG_BOLD, FONT_FLAG_ITALIC

try:
    import tkinter as tk
    from tkinter import ttk
except Exception:  # pragma: no cover - headless environments without Tk
    tk = None  # type: ignore[assignment]
    ttk = None  # type: ignore[assignment]


DEFAULT_FONT_FAMILY = "Tahoma"
DEFAULT_FONT_SIZE = 8
MIN_FONT_SIZE = 7
MAX_FONT_SIZE = 48
DEFAULT_LINE_COLOR_HEX = "#000000"

_LINE_DASH_PATTERNS: dict[int, tuple[int, ...] | None] = {
    0: None,
    1: (6, 4),
    2: (2, 3),
    3: (6, 3, 2, 3),
    4: (6, 3, 2, 2, 2, 3),
}


def build_tkinter_font(font_name: str, font_size: int, font_flag: int) -> tuple[Any, ...]:
    family = (font_name or DEFAULT_FONT_FAMILY).strip() or DEFAULT_FONT_FAMILY
    size = max(MIN_FONT_SIZE, min(abs(int(font_size)) if font_size else DEFAULT_FONT_SIZE, MAX_FONT_SIZE))
    styles: list[str] = []
    if font_flag & FONT_FLAG_BOLD:
        styles.append("bold")
    if font_flag & FONT_FLAG_ITALIC:
        styles.append("italic")
    return (family, size, " ".join(styles)) if styles else (family, size)


# Backwards-compatible alias matching `ui_host.tk_adapters`
make_tk_font = build_tkinter_font


class _BaseTkAdapter:
    def __init__(self, handle: int, path: str, kind: str) -> None:
        self.handle = handle
        self.path = path
        self.kind = kind
        self._width = 0
        self._decimals = 4
        self._read_index = 0

    def write_text(self, text: str, newline: bool = False) -> None:
        pass

    def read_line(self, consume_newline: bool = True) -> tuple[str, int]:
        return "", ERR_OK

    def clear(self) -> None:
        self._read_index = 0

    def reset_cursor(self) -> None:
        self._read_index = 0

    def set_decimal_place(self, width: int, decimals: int) -> None:
        self._width = int(width)
        self._decimals = int(decimals)

    def get_decimal_place(self) -> tuple[int, int]:
        return self._width, self._decimals

    def set_caption(self, text: str) -> None:
        pass

    def popup(self) -> None:
        pass

    def close_plate(self) -> None:
        pass

    def set_selection_index(self, index: int) -> int:
        return ERR_OK

    def get_selection_index(self) -> int:
        return 0


class TkPlateAdapter(_BaseTkAdapter):
    """Tkinter `tk.Canvas` adapter implementing Cartesian bottom-up 2D plate drawing."""

    def __init__(
        self,
        handle: int,
        path: str,
        on_popup: Any,
        on_close: Any,
        *,
        canvas: Any = None,
        canvas_w: int = 400,
        canvas_h: int = 300,
        origin_offset: tuple[int, int] = (0, 0),
        on_materialize: Any = None,
    ) -> None:
        super().__init__(handle, path, "plate")
        self._on_popup = on_popup
        self._on_close = on_close
        self._on_materialize = on_materialize
        self.canvas = canvas
        self.canvas_w = max(1, int(canvas_w))
        self.canvas_h = max(1, int(canvas_h))
        self.offset_x, self.offset_y = origin_offset
        self.frame_x1, self.frame_y1 = 0.0, 0.0
        self.frame_x2, self.frame_y2 = float(self.canvas_w), float(self.canvas_h)
        self.line_color = DEFAULT_LINE_COLOR_HEX
        self.body_color = ""
        self.line_style = 0
        self.text_height = 12.0
        self._drawn_items: list[int] = []
        self._images: list[Any] = []

    def _ensure_canvas(self) -> Any:
        if self.canvas is None and self._on_materialize is not None:
            materialized = self._on_materialize(self.path)
            if materialized is not None:
                self.canvas, self.canvas_w, self.canvas_h, (self.offset_x, self.offset_y) = materialized
        return self.canvas

    def map_x(self, logical_x: float) -> float:
        span_x = (self.frame_x2 - self.frame_x1) or 1.0
        return self.offset_x + (logical_x - self.frame_x1) * (self.canvas_w / span_x)

    def map_y(self, logical_y: float) -> float:
        span_y = (self.frame_y2 - self.frame_y1) or 1.0
        return self.offset_y + self.canvas_h - (logical_y - self.frame_y1) * (self.canvas_h / span_y)

    def set_coordinate_frame(self, x1: float, y1: float, x2: float, y2: float) -> None:
        self.frame_x1, self.frame_y1 = float(x1), float(y1)
        self.frame_x2 = float(x2) if x2 != x1 else float(x1) + 1.0
        if y1 == y2:
            self.frame_y1 -= 1.0
            self.frame_y2 = float(y2) + 1.0
        else:
            self.frame_y2 = float(y2)

    def set_line_style(self, style: int) -> None:
        self.line_style = int(style)

    def set_line_color(self, hex_color: str) -> None:
        self.line_color = hex_color

    def set_body_color(self, hex_color: str) -> None:
        self.body_color = hex_color

    def set_text_height(self, height: float) -> None:
        self.text_height = max(4.0, float(height))

    def draw_line(self, x1: float, y1: float, x2: float, y2: float) -> None:
        canvas = self._ensure_canvas()
        if canvas is None:
            return
        options: dict[str, Any] = {"fill": self.line_color or DEFAULT_LINE_COLOR_HEX, "width": 1}
        dash = _LINE_DASH_PATTERNS.get(self.line_style)
        if dash:
            options["dash"] = dash
        self._drawn_items.append(
            canvas.create_line(self.map_x(x1), self.map_y(y1), self.map_x(x2), self.map_y(y2), **options)
        )

    def draw_rectangle(self, x1: float, y1: float, x2: float, y2: float) -> None:
        canvas = self._ensure_canvas()
        if canvas is None:
            return
        px1, py1, px2, py2 = self.map_x(x1), self.map_y(y1), self.map_x(x2), self.map_y(y2)
        options: dict[str, Any] = {"outline": self.line_color, "fill": self.body_color, "width": 1}
        dash = _LINE_DASH_PATTERNS.get(self.line_style)
        if dash:
            options["dash"] = dash
        self._drawn_items.append(
            canvas.create_rectangle(min(px1, px2), min(py1, py2), max(px1, px2), max(py1, py2), **options)
        )

    def draw_rounded_rectangle(self, x1: float, y1: float, x2: float, y2: float) -> None:
        canvas = self._ensure_canvas()
        if canvas is None:
            return
        px1, py1, px2, py2 = self.map_x(x1), self.map_y(y1), self.map_x(x2), self.map_y(y2)
        left_x, right_x = min(px1, px2), max(px1, px2)
        top_y, bottom_y = min(py1, py2), max(py1, py2)
        r = max(2.0, min((right_x - left_x) * 0.15, (bottom_y - top_y) * 0.15, 14.0))
        pts = [
            left_x + r, top_y, right_x - r, top_y, right_x, top_y, right_x, top_y + r,
            right_x, bottom_y - r, right_x, bottom_y, right_x - r, bottom_y, left_x + r, bottom_y,
            left_x, bottom_y, left_x, bottom_y - r, left_x, top_y + r, left_x, top_y,
        ]
        options: dict[str, Any] = {"outline": self.line_color, "fill": self.body_color, "width": 1, "smooth": True}
        dash = _LINE_DASH_PATTERNS.get(self.line_style)
        if dash:
            options["dash"] = dash
        self._drawn_items.append(canvas.create_polygon(*pts, **options))

    def draw_ellipse(self, x1: float, y1: float, x2: float, y2: float) -> None:
        canvas = self._ensure_canvas()
        if canvas is None:
            return
        px1, py1, px2, py2 = self.map_x(x1), self.map_y(y1), self.map_x(x2), self.map_y(y2)
        options: dict[str, Any] = {"outline": self.line_color, "fill": self.body_color, "width": 1}
        dash = _LINE_DASH_PATTERNS.get(self.line_style)
        if dash:
            options["dash"] = dash
        self._drawn_items.append(
            canvas.create_oval(min(px1, px2), min(py1, py2), max(px1, px2), max(py1, py2), **options)
        )

    def draw_diamond(self, x1: float, y1: float, x2: float, y2: float) -> None:
        canvas = self._ensure_canvas()
        if canvas is None:
            return
        px1, py1, px2, py2 = self.map_x(x1), self.map_y(y1), self.map_x(x2), self.map_y(y2)
        left_x, right_x = min(px1, px2), max(px1, px2)
        top_y, bottom_y = min(py1, py2), max(py1, py2)
        options: dict[str, Any] = {"outline": self.line_color, "fill": self.body_color, "width": 1}
        dash = _LINE_DASH_PATTERNS.get(self.line_style)
        if dash:
            options["dash"] = dash
        self._drawn_items.append(
            canvas.create_polygon(
                (left_x + right_x) / 2, top_y, right_x, (top_y + bottom_y) / 2,
                (left_x + right_x) / 2, bottom_y, left_x, (top_y + bottom_y) / 2,
                **options,
            )
        )

    def draw_bitmap(
        self, x1: float, y1: float, x2: float, y2: float, image_path: Path, *, paint: bool = False
    ) -> None:
        canvas = self._ensure_canvas()
        if canvas is None:
            return
        px1, py1, px2, py2 = self.map_x(x1), self.map_y(y1), self.map_x(x2), self.map_y(y2)
        left_x, right_x = min(px1, px2), max(px1, px2)
        top_y, bottom_y = min(py1, py2), max(py1, py2)
        width = max(1, int(round(right_x - left_x)))
        height = max(1, int(round(bottom_y - top_y)))

        photo = None
        if image_path.is_file():
            try:
                from PIL import Image, ImageTk  # Optional Pillow for .bmp/.jpg scaling
                pil_img = Image.open(image_path)
                if width > 1 and height > 1:
                    pil_img = pil_img.resize((width, height))
                photo = ImageTk.PhotoImage(pil_img)
            except Exception:
                if tk is not None:
                    try:
                        photo = tk.PhotoImage(file=str(image_path))
                    except Exception:
                        photo = None

        if photo is not None:
            self._images.append(photo)
            self._drawn_items.append(canvas.create_image(left_x, top_y, image=photo, anchor="nw"))
        else:
            rect = canvas.create_rectangle(
                left_x, top_y, right_x, bottom_y, outline=self.line_color or "#6B7280", dash=(3, 3)
            )
            lbl = canvas.create_text(
                (left_x + right_x) / 2.0, (top_y + bottom_y) / 2.0,
                text=image_path.name, fill="#6B7280", font=(DEFAULT_FONT_FAMILY, DEFAULT_FONT_SIZE),
            )
            self._drawn_items.extend([rect, lbl])

    def draw_text(self, x: float, y: float, text: str) -> None:
        canvas = self._ensure_canvas()
        if canvas is None:
            return
        span_y = abs(self.frame_y2 - self.frame_y1)
        px_h = self.text_height * (self.canvas_h / span_y) if span_y > 1e-12 else self.text_height
        pt_size = max(MIN_FONT_SIZE, min(72, int(round(px_h * 0.75))))
        self._drawn_items.append(
            canvas.create_text(
                self.map_x(x), self.map_y(y), text=text, anchor="sw",
                fill=self.line_color or DEFAULT_LINE_COLOR_HEX,
                font=(DEFAULT_FONT_FAMILY, pt_size),
            )
        )

    def clear(self) -> None:
        super().clear()
        if self.canvas is not None:
            for item_id in self._drawn_items:
                try:
                    self.canvas.delete(item_id)
                except Exception:
                    pass
        self._drawn_items.clear()
        self._images.clear()

    def clear_last(self) -> None:
        if self.canvas is not None and self._drawn_items:
            try:
                self.canvas.delete(self._drawn_items.pop())
            except Exception:
                pass

    def update_plate(self) -> None:
        if self.canvas is not None:
            try:
                self.canvas.update_idletasks()
            except Exception:
                pass

    def popup(self) -> None:
        self._ensure_canvas()
        if self._on_popup:
            self._on_popup(self.path)

    def close_plate(self) -> None:
        if self._on_close:
            self._on_close(self.path)


class TkButtonAdapter(_BaseTkAdapter):
    def __init__(self, handle: int, path: str, widget: Any) -> None:
        super().__init__(handle, path, "button")
        self.widget = widget

    def set_caption(self, text: str) -> None:
        self.widget.configure(text=text)


class TkStaticAdapter(_BaseTkAdapter):
    def __init__(self, handle: int, path: str, widget: Any, initial_text: str = "") -> None:
        super().__init__(handle, path, "static")
        self.widget = widget
        self._buffer = initial_text

    def write_text(self, text: str, newline: bool = False) -> None:
        if not self._buffer or self._buffer.endswith("\n"):
            self._buffer = text
        else:
            self._buffer += text
        if newline:
            self._buffer += "\n"
        self.widget.configure(text=self._buffer.rstrip("\n"))

    def read_line(self, consume_newline: bool = True) -> tuple[str, int]:
        return self._buffer.strip(), ERR_OK

    def clear(self) -> None:
        super().clear()
        self._buffer = ""
        self.widget.configure(text="")


class TkEditorAdapter(_BaseTkAdapter):
    def __init__(self, handle: int, path: str, widget: Any, tk_var: Any) -> None:
        super().__init__(handle, path, "editor")
        self.widget = widget
        self.var = tk_var

    def write_text(self, text: str, newline: bool = False) -> None:
        self.var.set((self.var.get() + text).rstrip("\r\n"))

    def read_line(self, consume_newline: bool = True) -> tuple[str, int]:
        return self.var.get(), ERR_OK

    def clear(self) -> None:
        super().clear()
        self.var.set("")


class TkListBoxAdapter(_BaseTkAdapter):
    def __init__(self, handle: int, path: str, widget: Any) -> None:
        super().__init__(handle, path, "listbox")
        self.widget = widget
        self._pending = ""

    def write_text(self, text: str, newline: bool = False) -> None:
        self._pending += text
        if newline:
            self.widget.insert("end", self._pending)
            self._pending = ""

    def read_line(self, consume_newline: bool = True) -> tuple[str, int]:
        sel = self.widget.curselection()
        return (str(self.widget.get(sel[0])), ERR_OK) if sel else ("", ERR_OK)

    def clear(self) -> None:
        super().clear()
        self._pending = ""
        self.widget.delete(0, "end")

    def set_selection_index(self, index: int) -> int:
        self.widget.selection_clear(0, "end")
        if 0 <= index < self.widget.size():
            self.widget.selection_set(index)
        return ERR_OK

    def get_selection_index(self) -> int:
        sel = self.widget.curselection()
        return int(sel[0]) if sel else -1


class TkComboBoxAdapter(_BaseTkAdapter):
    def __init__(self, handle: int, path: str, widget: Any, tk_var: Any) -> None:
        super().__init__(handle, path, "listbox")
        self.widget = widget
        self.var = tk_var
        self._items: list[str] = []
        self._pending = ""

    def write_text(self, text: str, newline: bool = False) -> None:
        self._pending += text
        if newline:
            self._items.append(self._pending)
            self._pending = ""
            self.widget.configure(values=tuple(self._items))
            if len(self._items) == 1:
                self.widget.current(0)

    def read_line(self, consume_newline: bool = True) -> tuple[str, int]:
        return self.var.get(), ERR_OK

    def clear(self) -> None:
        super().clear()
        self._items.clear()
        self._pending = ""
        self.widget.configure(values=())
        self.var.set("")

    def set_selection_index(self, index: int) -> int:
        if 0 <= index < len(self._items):
            self.widget.current(index)
        return ERR_OK

    def get_selection_index(self) -> int:
        return int(self.widget.current())


class TkPrompterAdapter(_BaseTkAdapter):
    def __init__(self, handle: int, widget: Any, on_prompt_input: Any = None, on_line: Any = None) -> None:
        super().__init__(handle, "Prompter", "prompter")
        self.widget = widget
        self._on_prompt_input = on_prompt_input
        self._on_line = on_line
        self._line_buffer = ""

    def write_text(self, text: str, newline: bool = False) -> None:
        self._line_buffer += text
        if newline:
            timestamp = datetime.now().strftime("%H:%M:%S")
            formatted = f"[{timestamp}] {self._line_buffer}"
            self.widget.configure(state="normal")
            self.widget.insert("end", formatted + "\n")
            self.widget.see("end")
            self.widget.configure(state="disabled")
            if self._on_line:
                self._on_line(formatted)
            self._line_buffer = ""

    def read_line(self, consume_newline: bool = True) -> tuple[str, int]:
        return ((self._on_prompt_input() or "") if self._on_prompt_input else ""), ERR_OK

    def clear(self) -> None:
        super().clear()
        self._line_buffer = ""
        self.widget.configure(state="normal")
        self.widget.delete("1.0", "end")
        self.widget.configure(state="disabled")


class TkWidgetBinder:
    """Bind existing user-created Tkinter/ttk widgets directly to a `snap2motion.Project`."""

    def __init__(self, project: Any, *, working_dir: str | Path = ".", confirm_prompts: bool = False) -> None:
        self.project = project
        self.dispatcher = MailboxDispatcher(working_dir=working_dir, confirm_prompts=confirm_prompts)
        self._next_handle = 1001
        self._backend: Any = None

    def attach_backend(self, backend: Any) -> None:
        self._backend = backend

    def _alloc_handle(self) -> int:
        handle = self._next_handle
        self._next_handle += 1
        return handle

    def _path(self, control_or_path: ControlBase | str) -> str:
        return control_or_path.qualified_path if isinstance(control_or_path, ControlBase) else str(control_or_path)

    def _fire(self, path: str, event_name: str) -> None:
        if self._backend is not None:
            self._backend.trigger_ui_event(path, event_name)

    def bind_button(self, control_or_path: ControlBase | str, widget: Any) -> TkButtonAdapter:
        path = self._path(control_or_path)
        widget.configure(command=lambda p=path: self._fire(p, "Click"))
        widget.bind("<ButtonPress-1>", lambda _e, p=path: self._fire(p, "MouseDown"))
        widget.bind("<ButtonRelease-1>", lambda _e, p=path: self._fire(p, "MouseUp"))
        adapter = TkButtonAdapter(self._alloc_handle(), path, widget)
        self.dispatcher.register_control(adapter)
        return adapter

    def bind_label(self, control_or_path: ControlBase | str, widget: Any, initial_text: str = "") -> TkStaticAdapter:
        adapter = TkStaticAdapter(self._alloc_handle(), self._path(control_or_path), widget, initial_text)
        self.dispatcher.register_control(adapter)
        return adapter

    def bind_entry(self, control_or_path: ControlBase | str, widget: Any, tk_var: Any) -> TkEditorAdapter:
        path = self._path(control_or_path)
        widget.bind("<Return>", lambda _e, p=path: self._fire(p, "EnterKeyPressed"))
        adapter = TkEditorAdapter(self._alloc_handle(), path, widget, tk_var)
        self.dispatcher.register_control(adapter)
        return adapter

    def bind_listbox(self, control_or_path: ControlBase | str, widget: Any) -> TkListBoxAdapter:
        path = self._path(control_or_path)
        widget.bind("<<ListboxSelect>>", lambda _e, p=path: self._fire(p, "Click"))
        widget.bind("<Double-Button-1>", lambda _e, p=path: self._fire(p, "DoubleClick"))
        adapter = TkListBoxAdapter(self._alloc_handle(), path, widget)
        self.dispatcher.register_control(adapter)
        return adapter

    def bind_combobox(self, control_or_path: ControlBase | str, widget: Any, tk_var: Any) -> TkComboBoxAdapter:
        adapter = TkComboBoxAdapter(self._alloc_handle(), self._path(control_or_path), widget, tk_var)
        self.dispatcher.register_control(adapter)
        return adapter

    def bind_prompter(self, text_widget: Any) -> TkPrompterAdapter:
        adapter = TkPrompterAdapter(self._alloc_handle(), text_widget)
        self.dispatcher.register_control(adapter)
        return adapter

    def finalize_missing_with_headless(self) -> MailboxDispatcher:
        from .base import HeadlessControlAdapter

        if self.dispatcher.prompter is None:
            self.dispatcher.register_control(HeadlessControlAdapter(self._alloc_handle(), "Prompter", "prompter"))
        for full_path, ctrl in self.project.iter_controls():
            if isinstance(ctrl, BitmapPart) or full_path.upper() in self.dispatcher.controls_by_path:
                continue
            self.dispatcher.register_control(HeadlessControlAdapter(self._alloc_handle(), full_path, "static"))
        return self.dispatcher


# ---------------------------------------------------------------------------
# Render-Window Coordinate Overlay Helpers (exact inverse of _place_child_widget)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class PlateCoordinateInfo:
    """Snapshot of mouse, hovered control, and right-drag box coordinates inside a plate."""

    plate_path: str
    surface_xy: tuple[int, int]
    relative_xy: tuple[int, int]
    absolute_xy: tuple[int, int]
    hovered_control_name: str = ""
    hovered_bounds: tuple[int, int, int, int] | None = None
    hovered_top_left: tuple[int, int] | None = None
    hovered_bottom_right: tuple[int, int] | None = None
    drag_bounds: tuple[int, int, int, int] | None = None
    drag_top_left: tuple[int, int] | None = None
    drag_bottom_right: tuple[int, int] | None = None

    def to_python_snippet(self) -> str:
        """Return a ready-to-paste `bounds=(...)` snippet matching Snap2Motion placement."""
        if self.drag_bounds is not None:
            return (
                f"bounds={self.drag_bounds}  "
                f"# top_left={self.drag_top_left}, bottom_right={self.drag_bottom_right}"
            )
        if self.hovered_bounds is not None:
            return (
                f"bounds={self.hovered_bounds}  "
                f"# {self.hovered_control_name}: top_left={self.hovered_top_left}, bottom_right={self.hovered_bottom_right}"
            )
        return f"bounds=({self.relative_xy[0]}, {self.relative_xy[1]}, 120, 32)  # top_left={self.absolute_xy}"


def compute_drag_box_coordinates(
    start_surface_xy: tuple[int, int],
    end_surface_xy: tuple[int, int],
    plate_top_left: tuple[int, int],
    origin_offset: tuple[int, int] = (0, 0),
) -> tuple[tuple[int, int, int, int], tuple[int, int], tuple[int, int]]:
    """Convert surface drag corners to `(bounds, top_left, bottom_right)` in placement coords."""
    x1 = min(int(start_surface_xy[0]), int(end_surface_xy[0]))
    y1 = min(int(start_surface_xy[1]), int(end_surface_xy[1]))
    x2 = max(int(start_surface_xy[0]), int(end_surface_xy[0]))
    y2 = max(int(start_surface_xy[1]), int(end_surface_xy[1]))
    ox, oy = int(origin_offset[0]), int(origin_offset[1])
    px1, py1 = int(plate_top_left[0]), int(plate_top_left[1])
    rel_x = x1 - ox
    rel_y = y1 - oy
    width = x2 - x1
    height = y2 - y1
    top_left = (px1 + rel_x, py1 + rel_y)
    bottom_right = (top_left[0] + width, top_left[1] + height)
    return (rel_x, rel_y, width, height), top_left, bottom_right


def compute_plate_coordinates(
    plate_path: str,
    surface_x: int,
    surface_y: int,
    plate_top_left: tuple[int, int],
    origin_offset: tuple[int, int] = (0, 0),
    *,
    hovered_control: Any | None = None,
    drag_start_surface_xy: tuple[int, int] | None = None,
) -> PlateCoordinateInfo:
    """Map canvas surface pixel `(surface_x, surface_y)` to plate-relative and `.DSM` coords."""
    sx, sy = int(surface_x), int(surface_y)
    ox, oy = int(origin_offset[0]), int(origin_offset[1])
    px1, py1 = int(plate_top_left[0]), int(plate_top_left[1])
    rel_x = sx - ox
    rel_y = sy - oy
    abs_x = px1 + rel_x
    abs_y = py1 + rel_y

    hovered_name = ""
    hovered_bounds: tuple[int, int, int, int] | None = None
    hovered_tl: tuple[int, int] | None = None
    hovered_br: tuple[int, int] | None = None
    if hovered_control is not None:
        hovered_name = str(hovered_control.name)
        hovered_tl = (int(hovered_control.top_left[0]), int(hovered_control.top_left[1]))
        hovered_br = (int(hovered_control.bottom_right[0]), int(hovered_control.bottom_right[1]))
        hovered_bounds = (
            hovered_tl[0] - px1,
            hovered_tl[1] - py1,
            int(hovered_control.width),
            int(hovered_control.height),
        )

    drag_bounds: tuple[int, int, int, int] | None = None
    drag_tl: tuple[int, int] | None = None
    drag_br: tuple[int, int] | None = None
    if drag_start_surface_xy is not None:
        dsx, dsy = int(drag_start_surface_xy[0]), int(drag_start_surface_xy[1])
        if abs(sx - dsx) >= 3 or abs(sy - dsy) >= 3:
            drag_bounds, drag_tl, drag_br = compute_drag_box_coordinates(
                (dsx, dsy), (sx, sy), (px1, py1), (ox, oy)
            )

    return PlateCoordinateInfo(
        plate_path=plate_path,
        surface_xy=(sx, sy),
        relative_xy=(rel_x, rel_y),
        absolute_xy=(abs_x, abs_y),
        hovered_control_name=hovered_name,
        hovered_bounds=hovered_bounds,
        hovered_top_left=hovered_tl,
        hovered_bottom_right=hovered_br,
        drag_bounds=drag_bounds,
        drag_top_left=drag_tl,
        drag_bottom_right=drag_br,
    )


def format_plate_coordinates(info: PlateCoordinateInfo | None) -> str:
    """Format `PlateCoordinateInfo` into a compact single-line status bar readout."""
    if info is None:
        return "Coords: move mouse over a plate (right-drag to measure a box)"
    parts = [
        f"[{info.plate_path}]",
        f"rel=({info.relative_xy[0]}, {info.relative_xy[1]})",
        f"abs=({info.absolute_xy[0]}, {info.absolute_xy[1]})",
    ]
    if info.drag_bounds is not None:
        parts.append(
            f"| BOX bounds={info.drag_bounds} tl={info.drag_top_left} br={info.drag_bottom_right}"
        )
    elif info.hovered_bounds is not None:
        parts.append(
            f"| {info.hovered_control_name}: bounds={info.hovered_bounds} "
            f"tl={info.hovered_top_left} br={info.hovered_bottom_right}"
        )
    return " ".join(parts)
