"""Headless UI control adapters & dispatcher builder for tests and automation."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from ..controls import BitmapPart, Editor, ListBox, StaticText
from ..hardware.mailbox import ERR_OK, MailboxDispatcher


class HeadlessControlAdapter:
    """In-memory `UIControlAdapter` mirroring Tkinter adapter semantics."""

    def __init__(self, handle: int, path: str, kind: str, initial_text: str = "") -> None:
        self.handle = handle
        self.path = path
        self.kind = kind
        self.text = initial_text
        self.caption = initial_text
        self.lines: list[str] = []
        self.selection_index = -1
        self.popup_count = 0
        self.close_count = 0
        self.is_open = False
        self.drawn_commands: list[tuple[str, tuple[Any, ...]]] = []
        self._width = 0
        self._decimals = 4
        self._buffer = initial_text

    def write_text(self, text: str, newline: bool = False) -> None:
        if self.kind in ("prompter", "listbox"):
            self._buffer += text
            if newline:
                self.lines.append(self._buffer)
                self.text = self._buffer
                self._buffer = ""
            return
        if self.kind == "editor":
            self.text = (self.text + text).rstrip("\r\n")
            return
        if not self._buffer or self._buffer.endswith("\n"):
            self._buffer = text
        else:
            self._buffer += text
        if newline:
            self._buffer += "\n"
        self.text = self._buffer.rstrip("\n")

    def read_line(self, consume_newline: bool = True) -> tuple[str, int]:
        if self.kind == "listbox" and 0 <= self.selection_index < len(self.lines):
            return self.lines[self.selection_index], ERR_OK
        return self.text, ERR_OK

    def clear(self) -> None:
        self._buffer = ""
        self.text = ""
        self.lines.clear()
        self.drawn_commands.clear()

    def reset_cursor(self) -> None:
        pass

    def set_decimal_place(self, width: int, decimals: int) -> None:
        self._width = int(width)
        self._decimals = int(decimals)

    def get_decimal_place(self) -> tuple[int, int]:
        return self._width, self._decimals

    def set_caption(self, text: str) -> None:
        self.caption = text

    def popup(self) -> None:
        self.popup_count += 1
        self.is_open = True

    def close_plate(self) -> None:
        self.close_count += 1
        self.is_open = False

    def set_selection_index(self, index: int) -> int:
        self.selection_index = int(index)
        return ERR_OK

    def get_selection_index(self) -> int:
        return self.selection_index

    # Optional 2D drawing recording (mirrors TkPlateAdapter)
    def set_coordinate_frame(self, x1: float, y1: float, x2: float, y2: float) -> None:
        self.drawn_commands.append(("frame", (x1, y1, x2, y2)))

    def set_line_style(self, style: int) -> None:
        self.drawn_commands.append(("line_style", (style,)))

    def set_line_color(self, hex_color: str) -> None:
        self.drawn_commands.append(("line_color", (hex_color,)))

    def set_body_color(self, hex_color: str) -> None:
        self.drawn_commands.append(("body_color", (hex_color,)))

    def draw_line(self, x1: float, y1: float, x2: float, y2: float) -> None:
        self.drawn_commands.append(("line", (x1, y1, x2, y2)))

    def draw_rectangle(self, x1: float, y1: float, x2: float, y2: float) -> None:
        self.drawn_commands.append(("rect", (x1, y1, x2, y2)))

    def draw_rounded_rectangle(self, x1: float, y1: float, x2: float, y2: float) -> None:
        self.drawn_commands.append(("round_rect", (x1, y1, x2, y2)))

    def draw_ellipse(self, x1: float, y1: float, x2: float, y2: float) -> None:
        self.drawn_commands.append(("ellipse", (x1, y1, x2, y2)))

    def draw_diamond(self, x1: float, y1: float, x2: float, y2: float) -> None:
        self.drawn_commands.append(("diamond", (x1, y1, x2, y2)))

    def draw_text(self, x: float, y: float, text: str) -> None:
        self.drawn_commands.append(("text", (x, y, text)))

    def set_text_height(self, height: float) -> None:
        self.drawn_commands.append(("text_height", (height,)))

    def update_plate(self) -> None:
        pass

    def clear_last(self) -> None:
        if self.drawn_commands:
            self.drawn_commands.pop()


class HeadlessUIHost:
    """Builds a `MailboxDispatcher` with in-memory adapters for every control in a `Project`."""

    @staticmethod
    def build_dispatcher(
        project: Any,
        *,
        working_dir: str | Path = ".",
        confirm_prompts: bool = False,
        on_log: Any = None,
    ) -> MailboxDispatcher:
        dispatcher = MailboxDispatcher(
            working_dir=working_dir,
            confirm_prompts=confirm_prompts,
            on_log=on_log,
        )
        next_handle = 1001
        dispatcher.register_control(HeadlessControlAdapter(next_handle, "Prompter", "prompter"))
        next_handle += 1

        kind_map = {
            "TControlPlate": "plate",
            "TControlButton": "button",
            "TControlStatic": "static",
            "TControlEditor": "editor",
            "TControlListBox": "listbox",
        }
        for full_path, ctrl in project.iter_controls():
            if isinstance(ctrl, BitmapPart):
                continue
            kind = kind_map.get(ctrl.class_name)
            if kind is None:
                continue
            if isinstance(ctrl, StaticText):
                initial = ctrl._text_value
            elif isinstance(ctrl, Editor):
                initial = ctrl.default_value
            elif isinstance(ctrl, ListBox):
                initial = ""
            else:
                initial = getattr(ctrl, "caption", "")
            dispatcher.register_control(HeadlessControlAdapter(next_handle, full_path, kind, initial))
            next_handle += 1
        return dispatcher
