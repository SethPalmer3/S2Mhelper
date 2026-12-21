"""Tkinter UI control adapters, Delphi TColor conversion, and font mapping for Snap2Motion .DSM projects."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import ttk
from typing import Any

from ui_host.mailbox_service import ERR_OK

# Win32 / Delphi system color index -> standard Windows hex color
_DELPHI_SYS_COLORS: dict[int, str] = {
    0: "#D4D0C8",   # clScrollBar
    1: "#3A6EA5",   # clBackground
    2: "#0A246A",   # clActiveCaption
    3: "#808080",   # clInactiveCaption
    4: "#F0F0F0",   # clMenu
    5: "#FFFFFF",   # clWindow (-16777211)
    6: "#000000",   # clWindowFrame
    7: "#000000",   # clMenuText
    8: "#000000",   # clWindowText (-16777208)
    9: "#FFFFFF",   # clCaptionText
    10: "#D4D0C8",  # clActiveBorder
    11: "#D4D0C8",  # clInactiveBorder
    12: "#808080",  # clAppWorkSpace
    13: "#0A246A",  # clHighlight
    14: "#FFFFFF",  # clHighlightText
    15: "#F0F0F0",  # clBtnFace (-16777201)
    16: "#A0A0A0",  # clBtnShadow
    17: "#808080",  # clGrayText
    18: "#000000",  # clBtnText
    19: "#D4D0C8",  # clInactiveCaptionText
    20: "#FFFFFF",  # clBtnHighlight
    21: "#696969",  # cl3DDkShadow
    22: "#E3E3E3",  # cl3DLight
    23: "#000000",  # clInfoText
    24: "#FFFFE1",  # clInfoBk
}


def delphi_color_to_hex(color: int, default: str = "#F0F0F0") -> str:
    """Convert Delphi TColor integer (BGR or negative system color) to Tk #RRGGBB."""
    if color in (0x1FFFFFFF, 0x20000000):  # clNone, clDefault
        return default
    if color < 0:
        sys_idx = color & 0xFF
        return _DELPHI_SYS_COLORS.get(sys_idx, default)
    r = color & 0xFF
    g = (color >> 8) & 0xFF
    b = (color >> 16) & 0xFF
    return f"#{r:02X}{g:02X}{b:02X}"


def make_tk_font(font_name: str, font_size: int, font_flag: int) -> tuple[Any, ...]:
    family = (font_name or "Tahoma").strip() or "Tahoma"
    size = abs(int(font_size)) if font_size else 8
    size = max(7, min(size, 48))
    styles: list[str] = []
    # In Snap2Motion DSM files, font_flag=1 is regular; bit 1 (0x02) bold / bit 2 (0x04) italic
    if font_flag & 0x02:
        styles.append("bold")
    if font_flag & 0x04:
        styles.append("italic")
    if styles:
        return (family, size, " ".join(styles))
    return (family, size)



# ---------------------------------------------------------------------------
# Tkinter UI Control Adapters (implementing UIControlAdapter)
# ---------------------------------------------------------------------------

class _BaseTkAdapter:
    def __init__(self, handle: int, path: str, kind: str) -> None:
        self.handle = handle
        self.path = path
        self.kind = kind
        self._width = 0
        self._decimals = 4
        self._read_pos = 0

    def write_text(self, text: str, newline: bool = False) -> None:
        pass

    def read_line(self, consume_newline: bool = True) -> tuple[str, int]:
        return "", ERR_OK

    def clear(self) -> None:
        self._read_pos = 0

    def reset_cursor(self) -> None:
        self._read_pos = 0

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


_LINE_DASH_PATTERNS: dict[int, tuple[int, ...] | None] = {
    0: None,               # psSolid
    1: (6, 4),             # psDash
    2: (2, 3),             # psDot
    3: (6, 3, 2, 3),       # psDashDot
    4: (6, 3, 2, 2, 2, 3), # psDashDotDot
}


class TkPlateAdapter(_BaseTkAdapter):
    """Adapter for TControlPlate supporting PopUp/Close and full 2D vector/text/bitmap drawing."""

    def __init__(
        self,
        handle: int,
        path: str,
        on_popup,
        on_close,
        *,
        canvas: tk.Canvas | None = None,
        canvas_w: int = 400,
        canvas_h: int = 300,
        origin_offset: tuple[int, int] = (0, 0),
        on_materialize=None,
    ) -> None:
        super().__init__(handle, path, "plate")
        self._on_popup = on_popup
        self._on_close = on_close
        self._on_materialize = on_materialize
        self.canvas: tk.Canvas | None = canvas
        self.canvas_w = max(1, int(canvas_w))
        self.canvas_h = max(1, int(canvas_h))
        self.off_x, self.off_y = origin_offset

        # Coordinate frame (defaults to 0..width, 0..height Cartesian bottom-up)
        self.frame_x1: float = 0.0
        self.frame_y1: float = 0.0
        self.frame_x2: float = float(self.canvas_w)
        self.frame_y2: float = float(self.canvas_h)

        # Drawing style state
        self.line_color: str = "#000000"
        self.body_color: str = ""  # Transparent / bsClear until SetBodyColor is called
        self.line_style: int = 0
        self.text_height: float = 12.0

        self._drawn_items: list[int] = []
        self._bitmap_refs: list[Any] = []

    def _ensure_canvas(self) -> tk.Canvas | None:
        if self.canvas is None and self._on_materialize is not None:
            res = self._on_materialize(self.path)
            if res is not None:
                self.canvas, self.canvas_w, self.canvas_h, (self.off_x, self.off_y) = res
        return self.canvas

    def map_x(self, x: float) -> float:
        span = self.frame_x2 - self.frame_x1
        if abs(span) < 1e-12:
            span = 1.0
        return self.off_x + (x - self.frame_x1) * (self.canvas_w / span)

    def map_y(self, y: float) -> float:
        # Verified from Snap2Motion.exe @ 0x00748b5c: Cartesian Y (bottom-up)
        span = self.frame_y2 - self.frame_y1
        if abs(span) < 1e-12:
            span = 1.0
        return self.off_y + self.canvas_h - (y - self.frame_y1) * (self.canvas_h / span)

    def _dash(self) -> tuple[int, ...] | None:
        return _LINE_DASH_PATTERNS.get(self.line_style)

    def set_coordinate_frame(self, x1: float, y1: float, x2: float, y2: float) -> None:
        if x1 == x2:
            x2 = x1 + 1.0
        if y1 == y2:
            y1 -= 1.0
            y2 += 1.0
        self.frame_x1 = float(x1)
        self.frame_y1 = float(y1)
        self.frame_x2 = float(x2)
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
        c = self._ensure_canvas()
        if c is None:
            return
        kw: dict[str, Any] = {"fill": self.line_color or "#000000", "width": 1}
        dash = self._dash()
        if dash:
            kw["dash"] = dash
        item = c.create_line(self.map_x(x1), self.map_y(y1), self.map_x(x2), self.map_y(y2), **kw)
        self._drawn_items.append(item)

    def draw_rectangle(self, x1: float, y1: float, x2: float, y2: float) -> None:
        c = self._ensure_canvas()
        if c is None:
            return
        px1, py1, px2, py2 = self.map_x(x1), self.map_y(y1), self.map_x(x2), self.map_y(y2)
        kw: dict[str, Any] = {"outline": self.line_color, "fill": self.body_color, "width": 1}
        dash = self._dash()
        if dash:
            kw["dash"] = dash
        item = c.create_rectangle(min(px1, px2), min(py1, py2), max(px1, px2), max(py1, py2), **kw)
        self._drawn_items.append(item)

    def draw_ellipse(self, x1: float, y1: float, x2: float, y2: float) -> None:
        c = self._ensure_canvas()
        if c is None:
            return
        px1, py1, px2, py2 = self.map_x(x1), self.map_y(y1), self.map_x(x2), self.map_y(y2)
        kw: dict[str, Any] = {"outline": self.line_color, "fill": self.body_color, "width": 1}
        dash = self._dash()
        if dash:
            kw["dash"] = dash
        item = c.create_oval(min(px1, px2), min(py1, py2), max(px1, px2), max(py1, py2), **kw)
        self._drawn_items.append(item)

    def draw_diamond(self, x1: float, y1: float, x2: float, y2: float) -> None:
        c = self._ensure_canvas()
        if c is None:
            return
        px1, py1, px2, py2 = self.map_x(x1), self.map_y(y1), self.map_x(x2), self.map_y(y2)
        lx, rx = min(px1, px2), max(px1, px2)
        ty, by = min(py1, py2), max(py1, py2)
        mx, my = (lx + rx) / 2.0, (ty + by) / 2.0
        kw: dict[str, Any] = {"outline": self.line_color, "fill": self.body_color, "width": 1}
        dash = self._dash()
        if dash:
            kw["dash"] = dash
        item = c.create_polygon(mx, ty, rx, my, mx, by, lx, my, **kw)
        self._drawn_items.append(item)

    def draw_rounded_rectangle(self, x1: float, y1: float, x2: float, y2: float) -> None:
        c = self._ensure_canvas()
        if c is None:
            return
        px1, py1, px2, py2 = self.map_x(x1), self.map_y(y1), self.map_x(x2), self.map_y(y2)
        lx, rx = min(px1, px2), max(px1, px2)
        ty, by = min(py1, py2), max(py1, py2)
        r = max(2.0, min((rx - lx) * 0.15, (by - ty) * 0.15, 14.0))
        pts = [
            lx + r, ty,
            rx - r, ty,
            rx, ty,
            rx, ty + r,
            rx, by - r,
            rx, by,
            rx - r, by,
            lx + r, by,
            lx, by,
            lx, by - r,
            lx, ty + r,
            lx, ty,
        ]
        kw: dict[str, Any] = {"outline": self.line_color, "fill": self.body_color, "width": 1, "smooth": True}
        dash = self._dash()
        if dash:
            kw["dash"] = dash
        item = c.create_polygon(*pts, **kw)
        self._drawn_items.append(item)

    def draw_text(self, x: float, y: float, text: str) -> None:
        c = self._ensure_canvas()
        if c is None:
            return
        px, py = self.map_x(x), self.map_y(y)
        # Convert coordinate-frame text height to approximate Tk point size
        span_y = abs(self.frame_y2 - self.frame_y1)
        if span_y > 1e-12:
            px_h = self.text_height * (self.canvas_h / span_y)
        else:
            px_h = self.text_height
        pt_size = max(7, min(72, int(round(px_h * 0.75))))
        item = c.create_text(
            px,
            py,
            text=text,
            anchor="sw",
            fill=self.line_color or "#000000",
            font=("Tahoma", pt_size),
        )
        self._drawn_items.append(item)

    def draw_bitmap(
        self, x1: float, y1: float, x2: float, y2: float, path: Path, paint: bool = False
    ) -> None:
        c = self._ensure_canvas()
        if c is None:
            return
        px1, py1, px2, py2 = self.map_x(x1), self.map_y(y1), self.map_x(x2), self.map_y(y2)
        lx, rx = min(px1, px2), max(px1, px2)
        ty, by = min(py1, py2), max(py1, py2)
        w = max(1, int(round(rx - lx)))
        h = max(1, int(round(by - ty)))

        img_obj = None
        if path.is_file():
            try:
                from PIL import Image, ImageTk  # Optional Pillow for .bmp/.jpg scaling
                pil_img = Image.open(path)
                if w > 1 and h > 1:
                    pil_img = pil_img.resize((w, h))
                img_obj = ImageTk.PhotoImage(pil_img)
            except Exception:
                try:
                    img_obj = tk.PhotoImage(file=str(path))
                except Exception:
                    img_obj = None

        if img_obj is not None:
            self._bitmap_refs.append(img_obj)
            item = c.create_image(lx, ty, image=img_obj, anchor="nw")
            self._drawn_items.append(item)
        else:
            # Graceful fallback frame showing the bitmap bounding box & filename
            rect = c.create_rectangle(lx, ty, rx, by, outline=self.line_color or "#6B7280", dash=(3, 3))
            lbl = c.create_text((lx + rx) / 2.0, (ty + by) / 2.0, text=path.name, fill="#6B7280", font=("Tahoma", 8))
            self._drawn_items.extend([rect, lbl])

    def clear(self) -> None:
        super().clear()
        if self.canvas is not None:
            for item_id in self._drawn_items:
                try:
                    self.canvas.delete(item_id)
                except tk.TclError:
                    pass
        self._drawn_items.clear()
        self._bitmap_refs.clear()

    def clear_last(self) -> None:
        if self.canvas is not None and self._drawn_items:
            item_id = self._drawn_items.pop()
            try:
                self.canvas.delete(item_id)
            except tk.TclError:
                pass

    def update_plate(self) -> None:
        if self.canvas is not None:
            try:
                self.canvas.update_idletasks()
            except tk.TclError:
                pass

    def popup(self) -> None:
        self._ensure_canvas()
        if self._on_popup:
            self._on_popup(self.path)

    def close_plate(self) -> None:
        if self._on_close:
            self._on_close(self.path)


class TkButtonAdapter(_BaseTkAdapter):
    def __init__(self, handle: int, path: str, widget: tk.Button) -> None:
        super().__init__(handle, path, "button")
        self.widget = widget

    def set_caption(self, text: str) -> None:
        self.widget.configure(text=text)


class TkStaticAdapter(_BaseTkAdapter):
    def __init__(self, handle: int, path: str, widget: tk.Label, initial_text: str = "") -> None:
        super().__init__(handle, path, "static")
        self.widget = widget
        self._buf = initial_text

    def write_text(self, text: str, newline: bool = False) -> None:
        # In Snap2Motion, TStatic displays one live line: Write appends onto the current line,
        # and once Writeln finishes a line (ends with '\n'), the next Write/Writeln replaces it.
        if not self._buf or self._buf.endswith("\n"):
            self._buf = text
        else:
            self._buf += text
        if newline:
            self._buf += "\n"
        self.widget.configure(text=self._buf.rstrip("\n"))

    def read_line(self, consume_newline: bool = True) -> tuple[str, int]:
        return self._buf.strip(), ERR_OK

    def clear(self) -> None:
        super().clear()
        self._buf = ""
        self.widget.configure(text="")


class TkEditorAdapter(_BaseTkAdapter):
    def __init__(self, handle: int, path: str, widget: tk.Entry, var: tk.StringVar) -> None:
        super().__init__(handle, path, "editor")
        self.widget = widget
        self.var = var

    def write_text(self, text: str, newline: bool = False) -> None:
        cur = self.var.get()
        self.var.set((cur + text).rstrip("\r\n"))

    def read_line(self, consume_newline: bool = True) -> tuple[str, int]:
        return self.var.get(), ERR_OK

    def clear(self) -> None:
        super().clear()
        self.var.set("")


class TkListBoxAdapter(_BaseTkAdapter):
    def __init__(self, handle: int, path: str, widget: tk.Listbox) -> None:
        super().__init__(handle, path, "listbox")
        self.widget = widget
        self._pending_line = ""

    def write_text(self, text: str, newline: bool = False) -> None:
        self._pending_line += text
        if newline:
            self.widget.insert(tk.END, self._pending_line)
            self._pending_line = ""
            self.widget.see(tk.END)

    def read_line(self, consume_newline: bool = True) -> tuple[str, int]:
        sel = self.widget.curselection()
        if sel:
            return str(self.widget.get(sel[0])), ERR_OK
        size = self.widget.size()
        if 0 <= self._read_pos < size:
            val = str(self.widget.get(self._read_pos))
            if consume_newline:
                self._read_pos += 1
            return val, ERR_OK
        return "", ERR_OK

    def clear(self) -> None:
        super().clear()
        self._pending_line = ""
        self.widget.delete(0, tk.END)

    def set_selection_index(self, index: int) -> int:
        self.widget.selection_clear(0, tk.END)
        # Douloi ListBox indices are 1-based or 0-based; clamp cleanly
        size = self.widget.size()
        if 0 <= index < size:
            self.widget.selection_set(index)
            self.widget.see(index)
        return ERR_OK

    def get_selection_index(self) -> int:
        sel = self.widget.curselection()
        return int(sel[0]) if sel else -1


class TkComboBoxAdapter(_BaseTkAdapter):
    """Dropdown-style TControlListBox (list_style == 2) backed by ttk.Combobox."""

    def __init__(self, handle: int, path: str, widget: ttk.Combobox, var: tk.StringVar) -> None:
        super().__init__(handle, path, "listbox")
        self.widget = widget
        self.var = var
        self._items: list[str] = []
        self._pending_line = ""

    def write_text(self, text: str, newline: bool = False) -> None:
        self._pending_line += text
        if newline:
            self._items.append(self._pending_line)
            self._pending_line = ""
            self.widget.configure(values=tuple(self._items))
            if len(self._items) == 1:
                self.widget.current(0)

    def read_line(self, consume_newline: bool = True) -> tuple[str, int]:
        cur = self.var.get()
        if cur:
            return cur, ERR_OK
        if 0 <= self._read_pos < len(self._items):
            val = self._items[self._read_pos]
            if consume_newline:
                self._read_pos += 1
            return val, ERR_OK
        return "", ERR_OK

    def clear(self) -> None:
        super().clear()
        self._pending_line = ""
        self._items.clear()
        self.widget.configure(values=())
        self.var.set("")

    def set_selection_index(self, index: int) -> int:
        if 0 <= index < len(self._items):
            self.widget.current(index)
        else:
            self.var.set("")
        return ERR_OK

    def get_selection_index(self) -> int:
        return int(self.widget.current())


class TkPrompterAdapter(_BaseTkAdapter):
    def __init__(self, handle: int, widget: tk.Text, on_prompt_input=None, on_line=None) -> None:
        super().__init__(handle, "Prompter", "prompter")
        self.widget = widget
        self._on_prompt_input = on_prompt_input
        self._on_line = on_line
        self._line_buf = ""

    def write_text(self, text: str, newline: bool = False) -> None:
        self._line_buf += text
        if newline:
            ts = datetime.now().strftime("%H:%M:%S")
            formatted = f"[{ts}] {self._line_buf}"
            self.widget.configure(state=tk.NORMAL)
            self.widget.insert(tk.END, formatted + "\n")
            self.widget.see(tk.END)
            self.widget.configure(state=tk.DISABLED)
            if self._on_line is not None:
                self._on_line(formatted)
            self._line_buf = ""

    def read_line(self, consume_newline: bool = True) -> tuple[str, int]:
        if self._on_prompt_input:
            ans = self._on_prompt_input()
            return (ans or ""), ERR_OK
        return "", ERR_OK

    def clear(self) -> None:
        super().clear()
        self._line_buf = ""
        self.widget.configure(state=tk.NORMAL)
        self.widget.delete("1.0", tk.END)
        self.widget.configure(state=tk.DISABLED)


