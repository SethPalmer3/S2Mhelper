"""Framework-agnostic UI integration binders (`CustomWidgetBinder`, `QtWidgetBinder`).

Lets you connect any custom UI library (PySide6/PyQt6/PyQt5, wxPython, web/FastAPI, CLI,
or proprietary widgets) directly to a `snap2motion.Project`'s `MailboxDispatcher`,
`ProjectRuntime`, or live `HardwareSession`.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from ..controls import BitmapPart, ControlBase
from ..hardware.mailbox import ERR_OK, MailboxDispatcher


class CallbackControlAdapter:
    """Generic callback-driven `UIControlAdapter` for integrating any custom UI library."""

    def __init__(
        self,
        handle: int,
        path: str,
        kind: str,
        *,
        on_write: Callable[[str, bool], None] | None = None,
        on_read: Callable[[], str] | None = None,
        on_clear: Callable[[], None] | None = None,
        on_caption: Callable[[str], None] | None = None,
        on_popup: Callable[[], None] | None = None,
        on_close: Callable[[], None] | None = None,
        on_select: Callable[[int], None] | None = None,
        on_get_select: Callable[[], int] | None = None,
        on_draw: Callable[[str, tuple[Any, ...]], None] | None = None,
        initial_text: str = "",
    ) -> None:
        self.handle = handle
        self.path = path
        self.kind = kind
        self._on_write = on_write
        self._on_read = on_read
        self._on_clear = on_clear
        self._on_caption = on_caption
        self._on_popup = on_popup
        self._on_close = on_close
        self._on_select = on_select
        self._on_get_select = on_get_select
        self._on_draw = on_draw
        self._width = 0
        self._decimals = 4
        self._buffer = initial_text
        self.lines: list[str] = []
        self.selection_index = -1

    def write_text(self, text: str, newline: bool = False) -> None:
        if self.kind in ("prompter", "listbox"):
            self._buffer += text
            if newline:
                line = self._buffer
                self.lines.append(line)
                self._buffer = ""
                if self._on_write:
                    self._on_write(line, True)
            elif self._on_write:
                self._on_write(text, False)
            return
        if not self._buffer or self._buffer.endswith("\n"):
            self._buffer = text
        else:
            self._buffer += text
        if newline:
            self._buffer += "\n"
        if self._on_write:
            self._on_write(self._buffer.rstrip("\n"), newline)

    def read_line(self, consume_newline: bool = True) -> tuple[str, int]:
        if self._on_read:
            return str(self._on_read()), ERR_OK
        if self.kind == "listbox" and 0 <= self.selection_index < len(self.lines):
            return self.lines[self.selection_index], ERR_OK
        return self._buffer.rstrip("\n"), ERR_OK

    def clear(self) -> None:
        self._buffer = ""
        self.lines.clear()
        if self._on_clear:
            self._on_clear()

    def reset_cursor(self) -> None:
        pass

    def set_decimal_place(self, width: int, decimals: int) -> None:
        self._width = int(width)
        self._decimals = int(decimals)

    def get_decimal_place(self) -> tuple[int, int]:
        return self._width, self._decimals

    def set_caption(self, text: str) -> None:
        if self._on_caption:
            self._on_caption(text)

    def popup(self) -> None:
        if self._on_popup:
            self._on_popup()

    def close_plate(self) -> None:
        if self._on_close:
            self._on_close()

    def set_selection_index(self, index: int) -> int:
        self.selection_index = int(index)
        if self._on_select:
            self._on_select(self.selection_index)
        return ERR_OK

    def get_selection_index(self) -> int:
        if self._on_get_select:
            return int(self._on_get_select())
        return self.selection_index

    def draw_rectangle(self, x1: float, y1: float, x2: float, y2: float) -> None:
        if self._on_draw:
            self._on_draw("rectangle", (x1, y1, x2, y2))

    def draw_line(self, x1: float, y1: float, x2: float, y2: float) -> None:
        if self._on_draw:
            self._on_draw("line", (x1, y1, x2, y2))

    def draw_ellipse(self, x1: float, y1: float, x2: float, y2: float) -> None:
        if self._on_draw:
            self._on_draw("ellipse", (x1, y1, x2, y2))

    def draw_text(self, x: float, y: float, text: str) -> None:
        if self._on_draw:
            self._on_draw("text", (x, y, text))


class CustomWidgetBinder:
    """Bind arbitrary UI widgets or callbacks to a `snap2motion.Project`."""

    def __init__(self, project: Any, *, working_dir: str | Path = ".", confirm_prompts: bool = False) -> None:
        self.project = project
        self.dispatcher = MailboxDispatcher(working_dir=working_dir, confirm_prompts=confirm_prompts)
        self._next_handle = 1001
        self._backend: Any = None

    def attach_backend(self, backend: Any) -> None:
        """Connect either a `ProjectRuntime` or a `HardwareSession` to receive UI events."""
        self._backend = backend

    def _alloc_handle(self) -> int:
        handle = self._next_handle
        self._next_handle += 1
        return handle

    def _resolve_path(self, control_or_path: ControlBase | str) -> str:
        return control_or_path.qualified_path if isinstance(control_or_path, ControlBase) else str(control_or_path)

    def fire_event(self, control_or_path: ControlBase | str, event_name: str = "Click") -> Any:
        if self._backend is None:
            return None
        return self._backend.trigger_ui_event(self._resolve_path(control_or_path), event_name)

    def bind(
        self,
        control_or_path: ControlBase | str,
        kind: str = "static",
        *,
        on_write: Callable[[str, bool], None] | None = None,
        on_read: Callable[[], str] | None = None,
        on_clear: Callable[[], None] | None = None,
        on_caption: Callable[[str], None] | None = None,
        on_popup: Callable[[], None] | None = None,
        on_close: Callable[[], None] | None = None,
        on_select: Callable[[int], None] | None = None,
        on_get_select: Callable[[], int] | None = None,
        on_draw: Callable[[str, tuple[Any, ...]], None] | None = None,
        initial_text: str = "",
    ) -> CallbackControlAdapter:
        path = self._resolve_path(control_or_path)
        adapter = CallbackControlAdapter(
            self._alloc_handle(),
            path,
            kind,
            on_write=on_write,
            on_read=on_read,
            on_clear=on_clear,
            on_caption=on_caption,
            on_popup=on_popup,
            on_close=on_close,
            on_select=on_select,
            on_get_select=on_get_select,
            on_draw=on_draw,
            initial_text=initial_text,
        )
        self.dispatcher.register_control(adapter)
        return adapter

    def bind_prompter(
        self,
        *,
        on_write: Callable[[str, bool], None] | None = None,
        on_read: Callable[[], str] | None = None,
        on_clear: Callable[[], None] | None = None,
    ) -> CallbackControlAdapter:
        return self.bind("Prompter", "prompter", on_write=on_write, on_read=on_read, on_clear=on_clear)

    def finalize_missing_with_headless(self) -> MailboxDispatcher:
        """Auto-register headless adapters for any project control not explicitly bound."""
        from .base import HeadlessControlAdapter

        if self.dispatcher.prompter is None:
            self.dispatcher.register_control(HeadlessControlAdapter(self._alloc_handle(), "Prompter", "prompter"))
        kind_map = {
            "TControlPlate": "plate",
            "TControlButton": "button",
            "TControlStatic": "static",
            "TControlEditor": "editor",
            "TControlListBox": "listbox",
        }
        for full_path, ctrl in self.project.iter_controls():
            if isinstance(ctrl, BitmapPart) or full_path.upper() in self.dispatcher.controls_by_path:
                continue
            kind = kind_map.get(ctrl.class_name, "static")
            self.dispatcher.register_control(HeadlessControlAdapter(self._alloc_handle(), full_path, kind))
        return self.dispatcher


class QtWidgetBinder(CustomWidgetBinder):
    """Duck-typed binder for PySide6 / PyQt6 / PyQt5 widgets (zero hard Qt dependency).

    Compatible with any widget implementing standard Qt methods:
      - Button (`QPushButton`): `.clicked.connect(...)`, `.setText(...)`
      - Label (`QLabel`): `.setText(...)`, `.text()`, `.clear()`
      - Editor (`QLineEdit`): `.returnPressed.connect(...)`, `.setText(...)`, `.text()`, `.clear()`
      - List (`QListWidget`): `.addItem(...)`, `.clear()`, `.currentRow()`, `.setCurrentRow(...)`,
        `.itemClicked.connect(...)`, `.itemDoubleClicked.connect(...)`
      - Combo (`QComboBox`): `.addItem(...)`, `.clear()`, `.currentIndex()`, `.setCurrentIndex(...)`, `.currentText()`
      - Prompter (`QPlainTextEdit`/`QTextEdit`): `.appendPlainText(...)` or `.append(...)`, `.clear()`
    """

    def bind_button(self, control_or_path: ControlBase | str, qbutton: Any) -> CallbackControlAdapter:
        path = self._resolve_path(control_or_path)
        adapter = self.bind(path, "button", on_caption=lambda text: qbutton.setText(text))
        if hasattr(qbutton, "clicked") and hasattr(qbutton.clicked, "connect"):
            qbutton.clicked.connect(lambda *_a: self.fire_event(path, "Click"))
        return adapter

    def bind_label(self, control_or_path: ControlBase | str, qlabel: Any) -> CallbackControlAdapter:
        return self.bind(
            control_or_path,
            "static",
            on_write=lambda text, _nl: qlabel.setText(text),
            on_read=lambda: str(qlabel.text()),
            on_clear=lambda: qlabel.clear(),
        )

    def bind_line_edit(self, control_or_path: ControlBase | str, qedit: Any) -> CallbackControlAdapter:
        path = self._resolve_path(control_or_path)
        adapter = self.bind(
            path,
            "editor",
            on_write=lambda text, _nl: qedit.setText(text),
            on_read=lambda: str(qedit.text()),
            on_clear=lambda: qedit.clear(),
        )
        if hasattr(qedit, "returnPressed") and hasattr(qedit.returnPressed, "connect"):
            qedit.returnPressed.connect(lambda *_a: self.fire_event(path, "EnterKeyPressed"))
        return adapter

    def bind_list_widget(self, control_or_path: ControlBase | str, qlist: Any) -> CallbackControlAdapter:
        path = self._resolve_path(control_or_path)
        adapter = self.bind(
            path,
            "listbox",
            on_write=lambda text, nl: qlist.addItem(text) if nl else None,
            on_read=lambda: str(qlist.currentItem().text()) if qlist.currentItem() else "",
            on_clear=lambda: qlist.clear(),
            on_select=lambda idx: qlist.setCurrentRow(idx),
            on_get_select=lambda: int(qlist.currentRow()),
        )
        if hasattr(qlist, "itemClicked") and hasattr(qlist.itemClicked, "connect"):
            qlist.itemClicked.connect(lambda *_a: self.fire_event(path, "Click"))
        if hasattr(qlist, "itemDoubleClicked") and hasattr(qlist.itemDoubleClicked, "connect"):
            qlist.itemDoubleClicked.connect(lambda *_a: self.fire_event(path, "DoubleClick"))
        return adapter

    def bind_combo_box(self, control_or_path: ControlBase | str, qcombo: Any) -> CallbackControlAdapter:
        return self.bind(
            control_or_path,
            "listbox",
            on_write=lambda text, nl: qcombo.addItem(text) if nl else None,
            on_read=lambda: str(qcombo.currentText()),
            on_clear=lambda: qcombo.clear(),
            on_select=lambda idx: qcombo.setCurrentIndex(idx),
            on_get_select=lambda: int(qcombo.currentIndex()),
        )

    def bind_prompter_widget(self, qtext: Any) -> CallbackControlAdapter:
        def append_line(text: str, newline: bool) -> None:
            if not newline:
                return
            if hasattr(qtext, "appendPlainText"):
                qtext.appendPlainText(text)
            elif hasattr(qtext, "append"):
                qtext.append(text)

        return self.bind_prompter(on_write=append_line, on_clear=lambda: qtext.clear())

    def bind_qtimer(self, qtimer: Any, *, interval_ms: int = 10) -> None:
        """Pump `HardwareSession.poll()` or `ProjectRuntime.step()` on a Qt `QTimer`."""

        def on_tick() -> None:
            if self._backend is None:
                return
            if hasattr(self._backend, "poll"):
                self._backend.poll()
            elif hasattr(self._backend, "step"):
                self._backend.step()

        qtimer.timeout.connect(on_tick)
        qtimer.start(int(interval_ms))
