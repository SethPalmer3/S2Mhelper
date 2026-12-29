"""Main-thread Tkinter marshalling bridge for cooperative multi-tasking workers.

Ensures `s2m-task-*` background worker threads never call into `_tkinter` directly,
eliminating Python 3.12 `RuntimeError: main thread is not in main loop` and Tcl lock contention.
"""
from __future__ import annotations

from pathlib import Path
import queue
import threading
from typing import Any, Callable

try:
    import tkinter as tk
    _TCL_ERROR: type[BaseException] = tk.TclError
except Exception:  # pragma: no cover - headless environments without Tk
    _TCL_ERROR = RuntimeError

from ..hardware.mailbox import ERR_OK, MailboxDispatcher


class TkMainThreadBridge:
    """Thread-safe FIFO queue executing UI mutations strictly on the Tkinter main thread."""

    def __init__(self) -> None:
        self._main_thread = threading.current_thread()
        self._queue: queue.SimpleQueue[Callable[[], None]] = queue.SimpleQueue()

    def is_main_thread(self) -> bool:
        return threading.current_thread() is self._main_thread

    def enqueue(self, op: Callable[[], None]) -> None:
        self._queue.put(op)

    def drain(self) -> int:
        """Execute all currently queued UI operations on the main thread."""
        executed = 0
        while True:
            try:
                op = self._queue.get_nowait()
            except queue.Empty:
                break
            try:
                op()
            except _TCL_ERROR:
                pass
            executed += 1
        return executed

    def clear(self) -> None:
        """Discard any pending UI operations without executing them."""
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break


class ThreadSafeTkAdapterProxy:
    """Wraps any `Tk*Adapter` so worker threads only touch pure-Python shadow state."""

    def __init__(self, inner: Any, bridge: TkMainThreadBridge) -> None:
        self.inner = inner
        self._bridge = bridge
        self.handle: int = inner.handle
        self.path: str = inner.path
        self.kind: str = inner.kind
        self._lock = threading.Lock()

        # Static shadow state (with coalesced flush)
        self._buffer: str = str(getattr(inner, "_buffer", ""))
        self._last_rendered: str | None = None
        self._flush_pending: bool = False

        # Editor shadow state
        self._editor_text: str = ""
        self._updating_from_code: bool = False
        if self.kind == "editor":
            if self._bridge.is_main_thread():
                try:
                    self._editor_text, _ = inner.read_line(False)
                except _TCL_ERROR:
                    self._editor_text = ""
            tk_var = getattr(inner, "var", None)
            if tk_var is not None and hasattr(tk_var, "trace_add") and self._bridge.is_main_thread():
                try:
                    tk_var.trace_add("write", self._on_editor_var_changed)
                except _TCL_ERROR:
                    pass

        # ListBox / ComboBox shadow state
        self._items: list[str] = list(getattr(inner, "_items", ()))
        self._pending: str = str(getattr(inner, "_pending", ""))
        self._sel_index: int = 0

    @property
    def _on_popup(self) -> Any:
        return getattr(self.inner, "_on_popup", None)

    @_on_popup.setter
    def _on_popup(self, callback: Any) -> None:
        if hasattr(self.inner, "_on_popup"):
            self.inner._on_popup = callback

    @property
    def text(self) -> str:
        if self.kind == "static":
            with self._lock:
                return self._buffer.rstrip("\n")
        if self.kind == "editor":
            with self._lock:
                return self._editor_text
        if self.kind == "listbox":
            with self._lock:
                if 0 <= self._sel_index < len(self._items):
                    return self._items[self._sel_index]
                return ""
        return ""

    def _on_editor_var_changed(self, *_args: Any) -> None:
        if self._updating_from_code:
            return
        try:
            new_val = self.inner.var.get()
        except _TCL_ERROR:
            return
        with self._lock:
            self._editor_text = str(new_val)

    def _schedule_static_flush_locked(self) -> None:
        if self._flush_pending:
            return
        self._flush_pending = True
        self._bridge.enqueue(self._flush_static_to_widget)

    def _flush_static_to_widget(self) -> None:
        with self._lock:
            self._flush_pending = False
            raw_buf = self._buffer
            rendered = raw_buf.rstrip("\n")
            if rendered == self._last_rendered:
                return
            self._last_rendered = rendered
        self.inner.clear()
        if raw_buf:
            self.inner.write_text(raw_buf, newline=False)

    def _apply_editor_to_widget(self, value: str) -> None:
        self._updating_from_code = True
        try:
            self.inner.clear()
            if value:
                self.inner.write_text(value, newline=False)
        finally:
            self._updating_from_code = False

    def _run_or_enqueue(self, op: Callable[[], None]) -> None:
        if self._bridge.is_main_thread():
            op()
        else:
            self._bridge.enqueue(op)

    # --- UIControlAdapter protocol ---

    def write_text(self, text: str, newline: bool = False) -> None:
        if self.kind == "static":
            with self._lock:
                if not self._buffer or self._buffer.endswith("\n"):
                    self._buffer = text
                else:
                    self._buffer += text
                if newline:
                    self._buffer += "\n"
                if not self._bridge.is_main_thread():
                    self._schedule_static_flush_locked()
                    return
                self._flush_pending = False
                raw_buf = self._buffer
                rendered = raw_buf.rstrip("\n")
                if rendered == self._last_rendered:
                    return
                self._last_rendered = rendered
            self.inner.clear()
            if raw_buf:
                self.inner.write_text(raw_buf, newline=False)
            return

        if self.kind == "editor":
            with self._lock:
                self._editor_text = (self._editor_text + text).rstrip("\r\n")
                new_val = self._editor_text
            if self._bridge.is_main_thread():
                self._apply_editor_to_widget(new_val)
            else:
                self._bridge.enqueue(lambda v=new_val: self._apply_editor_to_widget(v))
            return

        if self.kind == "listbox":
            with self._lock:
                self._pending += text
                if newline:
                    self._items.append(self._pending)
                    self._pending = ""
            self._run_or_enqueue(lambda t=text, nl=newline: self.inner.write_text(t, nl))
            return

        self._run_or_enqueue(lambda t=text, nl=newline: self.inner.write_text(t, nl))

    def read_line(self, consume_newline: bool = True) -> tuple[str, int]:
        if self.kind == "static":
            with self._lock:
                return self._buffer.strip(), ERR_OK
        if self.kind == "editor":
            if self._bridge.is_main_thread():
                val, err = self.inner.read_line(consume_newline)
                with self._lock:
                    self._editor_text = str(val)
                return str(val), err
            with self._lock:
                return self._editor_text, ERR_OK
        if self.kind == "listbox":
            if self._bridge.is_main_thread():
                return self.inner.read_line(consume_newline)
            with self._lock:
                if 0 <= self._sel_index < len(self._items):
                    return self._items[self._sel_index], ERR_OK
                return "", ERR_OK
        if self._bridge.is_main_thread():
            return self.inner.read_line(consume_newline)
        return "", ERR_OK

    def clear(self) -> None:
        if self.kind == "static":
            with self._lock:
                self._buffer = ""
                if not self._bridge.is_main_thread():
                    self._schedule_static_flush_locked()
                    return
                self._flush_pending = False
                if self._last_rendered == "":
                    return
                self._last_rendered = ""
            self.inner.clear()
            return

        if self.kind == "editor":
            with self._lock:
                self._editor_text = ""
            if self._bridge.is_main_thread():
                self._apply_editor_to_widget("")
            else:
                self._bridge.enqueue(lambda: self._apply_editor_to_widget(""))
            return

        if self.kind == "listbox":
            with self._lock:
                self._items.clear()
                self._pending = ""
                self._sel_index = 0
            self._run_or_enqueue(self.inner.clear)
            return

        self._run_or_enqueue(self.inner.clear)

    def reset_cursor(self) -> None:
        self.inner.reset_cursor()

    def set_decimal_place(self, width: int, decimals: int) -> None:
        self.inner.set_decimal_place(width, decimals)

    def get_decimal_place(self) -> tuple[int, int]:
        return self.inner.get_decimal_place()

    def set_caption(self, text: str) -> None:
        self._run_or_enqueue(lambda t=text: self.inner.set_caption(t))

    def popup(self) -> None:
        self._run_or_enqueue(self.inner.popup)

    def close_plate(self) -> None:
        self._run_or_enqueue(self.inner.close_plate)

    def set_selection_index(self, index: int) -> int:
        with self._lock:
            self._sel_index = int(index)
        if self._bridge.is_main_thread():
            return int(self.inner.set_selection_index(index))
        self._bridge.enqueue(lambda i=index: self.inner.set_selection_index(i))
        return ERR_OK

    def get_selection_index(self) -> int:
        if self._bridge.is_main_thread():
            return int(self.inner.get_selection_index())
        with self._lock:
            return self._sel_index

    # --- Plate 2D drawing methods ---

    def set_coordinate_frame(self, x1: float, y1: float, x2: float, y2: float) -> None:
        self._run_or_enqueue(lambda: self.inner.set_coordinate_frame(x1, y1, x2, y2))

    def set_line_style(self, style: int) -> None:
        self._run_or_enqueue(lambda: self.inner.set_line_style(style))

    def set_line_color(self, hex_color: str) -> None:
        self._run_or_enqueue(lambda: self.inner.set_line_color(hex_color))

    def set_body_color(self, hex_color: str) -> None:
        self._run_or_enqueue(lambda: self.inner.set_body_color(hex_color))

    def set_text_height(self, height: float) -> None:
        self._run_or_enqueue(lambda: self.inner.set_text_height(height))

    def draw_line(self, x1: float, y1: float, x2: float, y2: float) -> None:
        self._run_or_enqueue(lambda: self.inner.draw_line(x1, y1, x2, y2))

    def draw_rectangle(self, x1: float, y1: float, x2: float, y2: float) -> None:
        self._run_or_enqueue(lambda: self.inner.draw_rectangle(x1, y1, x2, y2))

    def draw_rounded_rectangle(self, x1: float, y1: float, x2: float, y2: float) -> None:
        self._run_or_enqueue(lambda: self.inner.draw_rounded_rectangle(x1, y1, x2, y2))

    def draw_ellipse(self, x1: float, y1: float, x2: float, y2: float) -> None:
        self._run_or_enqueue(lambda: self.inner.draw_ellipse(x1, y1, x2, y2))

    def draw_diamond(self, x1: float, y1: float, x2: float, y2: float) -> None:
        self._run_or_enqueue(lambda: self.inner.draw_diamond(x1, y1, x2, y2))

    def draw_bitmap(
        self, x1: float, y1: float, x2: float, y2: float, image_path: Path, *, paint: bool = False
    ) -> None:
        self._run_or_enqueue(
            lambda: self.inner.draw_bitmap(x1, y1, x2, y2, image_path, paint=paint)
        )

    def draw_text(self, x: float, y: float, text: str) -> None:
        self._run_or_enqueue(lambda: self.inner.draw_text(x, y, text))

    def clear_last(self) -> None:
        self._run_or_enqueue(self.inner.clear_last)

    def update_plate(self) -> None:
        self._run_or_enqueue(self.inner.update_plate)


def wrap_dispatcher_for_tk_threads(dispatcher: MailboxDispatcher, bridge: TkMainThreadBridge) -> None:
    """Wrap every control adapter in `dispatcher` with `ThreadSafeTkAdapterProxy`."""
    for adapter in list(dispatcher.controls.values()):
        if isinstance(adapter, ThreadSafeTkAdapterProxy):
            continue
        dispatcher.register_control(ThreadSafeTkAdapterProxy(adapter, bridge))
