"""Snap2Motion Shared-Memory Mailbox Protocol Service (UI Controls, Prompter, TFile I/O).

Implements the exact controller <-> PC shared-memory mailbox protocol reverse-engineered
from Snap2Motion.exe (@ 0x0073d630..0x00740100) and For_OEM-2T/MotionLib32.dll:
  - 0x01: Show escape / status message
  - 0x02: TStatic.SetDecimalPlace(width, decimals)
  - 0x05: TPlate.PopUp
  - 0x07: TPlate.Close
  - 0x09: Unhandled escape in task
  - 0x0A: Control.Clear (TStatic / TEditor / TListBox / TPlate / TPrompter)
  - 0x0C: Control.Reset (reset read cursor)
  - 0x0D: Write / Writeln (UI control if flags & 0x04 == 0, TFile if flags & 0x04 != 0; newline if flags & 0x02)
  - 0x0E: Read / Readln  (UI control if flags & 0x04 == 0, TFile if flags & 0x04 != 0; newline if flags & 0x02)
  - 0x75: GetSaveFileName
  - 0x76: GetOpenFileName
  - 0x77: TFile.Assign(filename) -> returns handle at +0x1c, err at +0x08
  - 0x78: TFile.Close
  - 0x79: TFile.Reset -> err at +0x08
  - 0x7A: TFile.Rewrite -> err at +0x08
  - 0x7B: TFile.EOF -> err at +0x08, bool at +0x0a
  - 0xB4: TListBox.SetSelectionIndex
  - 0xB5: TListBox.GetSelectionIndex
  - 0xCB: Task stack overflow warning
  - 0xE6: VariableAddrAtName -> addr at +0x1c
  - 0xE7: TaskAddrAtName -> addr at +0x1c
  - 0xE9: TButton.SetCaption
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Protocol


# Mailbox I/O flag constants (verified from Snap2Motion.exe @ 0x0073da7a..0x0073e3f6)
FLAG_NEWLINE = 0x0002
FLAG_IS_FILE = 0x0004
TYPE_MASK = 0xFF00
TYPE_LONGINT = 0x0100
TYPE_SMALLINT = 0x0200
TYPE_BOOLEAN = 0x0300
TYPE_STRING = 0x0400
TYPE_SINGLE = 0x0500
TYPE_DOUBLE = 0x0600

# Standard Douloi/Snap2Motion escape codes
ERR_OK = 0
ERR_FILE_NOT_FOUND = 2
ERR_INVALID_HANDLE = 0x1D
ERR_PARSE_NUMBER = 0x1A
ERR_EOF = 0x1B

# Verified Douloi TPlate drawing color palette (from Snap2Motion.exe @ 0x00748b94)
DOULOI_DRAW_COLORS: dict[int, str] = {
    0: "#000000",  # Black
    1: "#FF0000",  # Red
    2: "#008000",  # Green
    3: "#0000FF",  # Blue
    4: "#FFFF00",  # Yellow
    5: "#FF00FF",  # Magenta
    6: "#00FFFF",  # Cyan
    7: "#FFFFFF",  # White
    8: "",         # Transparent / bsClear
}


def clamp_rgb_hex(r: int, g: int, b: int) -> str:
    return f"#{max(0, min(255, int(r))):02X}{max(0, min(255, int(g))):02X}{max(0, min(255, int(b))):02X}"


class UIControlAdapter(Protocol):
    """Interface implemented by Tkinter controls (and headless mock controls in tests)."""

    handle: int
    path: str
    kind: str  # "plate" | "button" | "static" | "editor" | "listbox" | "prompter"

    def write_text(self, text: str, newline: bool = False) -> None: ...
    def read_line(self, consume_newline: bool = True) -> tuple[str, int]: ...
    def clear(self) -> None: ...
    def reset_cursor(self) -> None: ...
    def set_decimal_place(self, width: int, decimals: int) -> None: ...
    def get_decimal_place(self) -> tuple[int, int]: ...
    def set_caption(self, text: str) -> None: ...
    def popup(self) -> None: ...
    def close_plate(self) -> None: ...
    def set_selection_index(self, index: int) -> int: ...
    def get_selection_index(self) -> int: ...


def format_numeric(value: int | float, width: int, decimals: int, is_float: bool) -> str:
    """Format an int or float respecting TStatic.SetDecimalPlace(width, decimals)."""
    if is_float:
        if decimals >= 0:
            s = f"{float(value):.{decimals}f}"
        else:
            s = f"{float(value):g}"
    else:
        s = str(int(value))
    if width > 0 and len(s) < width:
        s = s.rjust(width)
    return s


def _parse_token_from_text(text: str, pos: int, consume_newline: bool) -> tuple[str, int]:
    """Read next whitespace-delimited token (or full line if needed) from buffer."""
    n = len(text)
    i = pos
    # Skip leading spaces/tabs/CR/LF when reading numbers/tokens
    while i < n and text[i] in " \t\r\n":
        i += 1
    start = i
    while i < n and text[i] not in " \t\r\n":
        i += 1
    token = text[start:i]
    if consume_newline:
        nl = text.find("\n", i)
        i = (nl + 1) if nl != -1 else n
    return token, i


def _parse_string_from_text(text: str, pos: int, consume_newline: bool) -> tuple[str, int]:
    """Read string up to newline (Pascal Read/Readln(string))."""
    n = len(text)
    if pos >= n:
        return "", n
    nl = text.find("\n", pos)
    if nl == -1:
        line = text[pos:].rstrip("\r")
        return line, n
    line = text[pos:nl].rstrip("\r")
    new_pos = (nl + 1) if consume_newline else nl
    return line, new_pos


@dataclass
class HostFileHandle:
    """Host PC implementation of Douloi Pascal TFile (BlockFile1..5)."""

    handle: int
    path: Path
    mode: str = ""  # "", "r", "w"
    _content: str = ""
    _pos: int = 0
    _write_buf: list[str] | None = None
    width: int = 0
    decimals: int = 4

    def reset(self) -> int:
        if not self.path.is_file():
            return ERR_FILE_NOT_FOUND
        self._content = self.path.read_text(encoding="latin-1", errors="replace")
        self._pos = 0
        self.mode = "r"
        return ERR_OK

    def rewrite(self) -> int:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._write_buf = []
            self.mode = "w"
            return ERR_OK
        except OSError:
            return ERR_FILE_NOT_FOUND

    def close(self) -> int:
        if self.mode == "w" and self._write_buf is not None:
            try:
                self.path.write_text("".join(self._write_buf), encoding="latin-1", errors="replace")
            except OSError:
                return ERR_FILE_NOT_FOUND
        self.mode = ""
        self._write_buf = None
        return ERR_OK

    def is_eof(self) -> tuple[bool, int]:
        if self.mode != "r":
            return True, ERR_OK
        return self._pos >= len(self._content), ERR_OK

    def write(self, text: str, newline: bool = False) -> int:
        if self.mode != "w" or self._write_buf is None:
            return ERR_INVALID_HANDLE
        self._write_buf.append(text + ("\n" if newline else ""))
        return ERR_OK

    def read_typed(self, type_code: int, consume_newline: bool) -> tuple[Any, str, int]:
        if self.mode != "r":
            return 0, "smallint", ERR_INVALID_HANDLE
        if self._pos >= len(self._content):
            if type_code == TYPE_STRING:
                return "", "string", ERR_OK
            return 0, "longint", ERR_EOF

        if type_code == TYPE_STRING:
            s, self._pos = _parse_string_from_text(self._content, self._pos, consume_newline)
            return s, "string", ERR_OK

        tok, self._pos = _parse_token_from_text(self._content, self._pos, consume_newline)
        if not tok:
            return 0, "longint", ERR_EOF
        try:
            if type_code == TYPE_LONGINT:
                return int(float(tok)), "longint", ERR_OK
            if type_code == TYPE_SMALLINT:
                return int(float(tok)), "smallint", ERR_OK
            if type_code == TYPE_BOOLEAN:
                low = tok.strip().lower()
                val = 1 if low in ("true", "1", "yes", "on") else 0
                return val, "boolean", ERR_OK
            if type_code == TYPE_SINGLE:
                return float(tok), "single", ERR_OK
            if type_code == TYPE_DOUBLE:
                return float(tok), "double", ERR_OK
        except ValueError:
            return 0, "longint", ERR_PARSE_NUMBER
        return 0, "longint", ERR_INVALID_HANDLE


class MailboxDispatcher:
    """Services controller shared-memory mailbox requests from MotionBridge32."""

    def __init__(
        self,
        *,
        working_dir: str | Path = ".",
        symbol_cache: Any = None,
        on_log: Callable[[str], None] | None = None,
        on_escape: Callable[[int, str], None] | None = None,
        on_open_dialog: Callable[[str], str | None] | None = None,
        on_save_dialog: Callable[[str], str | None] | None = None,
    ) -> None:
        self.working_dir = Path(working_dir)
        self.symbol_cache = symbol_cache
        self.on_log = on_log
        self.on_escape = on_escape
        self.on_open_dialog = on_open_dialog
        self.on_save_dialog = on_save_dialog

        self.controls: dict[int, UIControlAdapter] = {}
        self.controls_by_path: dict[str, UIControlAdapter] = {}
        self.prompter: UIControlAdapter | None = None
        self.files: dict[int, HostFileHandle] = {}
        self._next_file_handle = 50001
        self.dispatched_count = 0

    def register_control(self, adapter: UIControlAdapter) -> None:
        self.controls[adapter.handle] = adapter
        self.controls_by_path[adapter.path.upper()] = adapter
        if adapter.kind == "prompter":
            self.prompter = adapter

    def _log(self, msg: str) -> None:
        if self.on_log:
            self.on_log(msg)

    def _resolve_file_path(self, filename: str) -> Path:
        p = Path(filename.strip())
        if not p.is_absolute():
            p = self.working_dir / p
        return p

    def poll_and_dispatch(self, bridge: Any) -> int:
        """Poll controller mailbox status bits and service every pending request."""
        items = bridge.poll_mailboxes()
        for item in items:
            self._handle_item(bridge, item)
            self.dispatched_count += 1
        return len(items)

    def _handle_item(self, bridge: Any, item: dict[str, Any]) -> None:
        bit = int(item["bit"])
        mb = int(item["mb_base"])
        op = int(item["opcode"])
        handle = int(item.get("handle", 0))

        # No-op / idle
        if op == 0 or op == 0xC8:
            bridge.ack_mailbox(bit, mb)
            return

        # 0x01: Show escape / status code
        if op == 0x01:
            code = int(item.get("arg1_u16", 0))
            msg = f"Controller message / escape code: {code}"
            self._log(msg)
            if self.on_escape:
                self.on_escape(code, msg)
            bridge.ack_mailbox(bit, mb)
            return

        # 0x02: SetDecimalPlace(width=+0x0c, decimals=+0x0a)
        if op == 0x02:
            decimals = int(item.get("arg1_u16", 0))
            width = int(item.get("arg2_u16", 0))
            ctrl = self.controls.get(handle)
            if ctrl is not None:
                ctrl.set_decimal_place(width, decimals)
            elif handle in self.files:
                self.files[handle].width = width
                self.files[handle].decimals = decimals
            bridge.ack_mailbox(bit, mb)
            return

        # 0x05: TPlate.PopUp
        if op == 0x05:
            ctrl = self.controls.get(handle)
            if ctrl is not None:
                ctrl.popup()
            bridge.ack_mailbox(bit, mb)
            return

        # 0x07: TPlate.Close
        if op == 0x07:
            ctrl = self.controls.get(handle)
            if ctrl is not None:
                ctrl.close_plate()
            bridge.ack_mailbox(bit, mb)
            return

        # 0x09: Unhandled escape in task
        if op == 0x09:
            code = int(item.get("arg1_u16", 0))
            taddr = int(item.get("task_proc_addr", 0))
            msg = f"Unhandled controller escape {code} in task @ 0x{taddr:08X}"
            self._log(msg)
            if self.prompter is not None:
                self.prompter.write_text(msg, newline=True)
            if self.on_escape:
                self.on_escape(code, msg)
            bridge.ack_mailbox(bit, mb)
            return

        # 0x0A: Control.Clear
        if op == 0x0A:
            ctrl = self.controls.get(handle)
            if ctrl is not None:
                ctrl.clear()
            bridge.ack_mailbox(bit, mb)
            return

        # 0x0C: Control.Reset (reset read cursor)
        if op == 0x0C:
            ctrl = self.controls.get(handle)
            if ctrl is not None:
                ctrl.reset_cursor()
            bridge.ack_mailbox(bit, mb)
            return

        # 0x0D: Write / Writeln (UI control or TFile)
        if op == 0x0D:
            self._handle_write(bridge, bit, mb, handle, item)
            return

        # 0x0E: Read / Readln (UI control or TFile)
        if op == 0x0E:
            self._handle_read(bridge, bit, mb, handle, item)
            return

        # 0x75: GetSaveFileName / 0x76: GetOpenFileName
        if op in (0x75, 0x76):
            initial = str(item.get("str_val", ""))
            sptr = int(item.get("str_ptr", 0))
            cb = self.on_save_dialog if op == 0x75 else self.on_open_dialog
            chosen = cb(initial) if cb else None
            if chosen:
                bridge.ack_mailbox(
                    bit, mb, arg1_word=1, dst_ptr=sptr, dst_type="string", dst_val=chosen
                )
            else:
                bridge.ack_mailbox(bit, mb, arg1_word=0)
            return

        # 0x77: TFile.Assign(filename) -> handle at +0x1c, err at +0x08
        if op == 0x77:
            fname = str(item.get("str_val", ""))
            fhandle = self._next_file_handle
            self._next_file_handle += 1
            path = self._resolve_file_path(fname)
            self.files[fhandle] = HostFileHandle(handle=fhandle, path=path)
            self._log(f"TFile.Assign({fname!r}) -> handle {fhandle} ({path})")
            bridge.ack_mailbox(bit, mb, err_word=ERR_OK, val_longint=fhandle)
            return

        # 0x78: TFile.Close
        if op == 0x78:
            fh = self.files.pop(handle, None)
            if fh is not None:
                fh.close()
            bridge.ack_mailbox(bit, mb)
            return

        # 0x79: TFile.Reset
        if op == 0x79:
            fh = self.files.get(handle)
            err = fh.reset() if fh is not None else ERR_INVALID_HANDLE
            bridge.ack_mailbox(bit, mb, err_word=err)
            return

        # 0x7A: TFile.Rewrite
        if op == 0x7A:
            fh = self.files.get(handle)
            err = fh.rewrite() if fh is not None else ERR_INVALID_HANDLE
            bridge.ack_mailbox(bit, mb, err_word=err)
            return

        # 0x7B: TFile.EOF -> err at +0x08, bool (0/1) at +0x0a
        if op == 0x7B:
            fh = self.files.get(handle)
            if fh is None:
                bridge.ack_mailbox(bit, mb, err_word=ERR_INVALID_HANDLE, arg1_word=1)
            else:
                eof, err = fh.is_eof()
                bridge.ack_mailbox(bit, mb, err_word=err, arg1_word=(1 if eof else 0))
            return

        # 0xB4: TListBox.SetSelectionIndex
        if op == 0xB4:
            idx = int(item.get("arg1_u16", 0))
            ctrl = self.controls.get(handle)
            err = ctrl.set_selection_index(idx) if ctrl is not None else ERR_INVALID_HANDLE
            bridge.ack_mailbox(bit, mb, err_word=err)
            return

        # 0xB5: TListBox.GetSelectionIndex
        if op == 0xB5:
            ctrl = self.controls.get(handle)
            idx = ctrl.get_selection_index() if ctrl is not None else 0
            bridge.ack_mailbox(bit, mb, arg1_word=idx)
            return

        # 0xCB: Stack overflow warning
        if op == 0xCB:
            msg = "Controller warning: Task stack overflow (0xCB)"
            self._log(msg)
            if self.prompter is not None:
                self.prompter.write_text(msg, newline=True)
            bridge.ack_mailbox(bit, mb)
            return

        # 0xE6: VariableAddrAtName -> addr at +0x1c
        if op == 0xE6:
            name = str(item.get("str_val", ""))
            addr = 0
            if self.symbol_cache is not None:
                addr = self.symbol_cache.get_var(name) or 0
            if addr == 0:
                try:
                    addr = bridge.variable_addr(name)
                except Exception:
                    addr = 0
            bridge.ack_mailbox(bit, mb, val_longint=addr)
            return

        # 0xE7: TaskAddrAtName -> addr at +0x1c
        if op == 0xE7:
            name = str(item.get("str_val", ""))
            addr = 0
            if self.symbol_cache is not None:
                addr = self.symbol_cache.get_task(name) or 0
            if addr == 0:
                try:
                    addr = bridge.task_addr(name)
                except Exception:
                    addr = 0
            bridge.ack_mailbox(bit, mb, val_longint=addr)
            return

        # 0xE9: TButton.SetCaption
        if op == 0xE9:
            caption = str(item.get("str_val", ""))
            ctrl = self.controls.get(handle)
            if ctrl is not None:
                ctrl.set_caption(caption)
                bridge.ack_mailbox(bit, mb, err_word=ERR_OK)
            else:
                bridge.ack_mailbox(bit, mb, err_word=ERR_INVALID_HANDLE)
            return

        # --- TPlate Vector / Text / Bitmap Drawing Opcodes ---
        # 0x80: SetCoordinateFrame(x1, y1, x2, y2)
        if op == 0x80:
            ctrl = self.controls.get(handle)
            if ctrl is not None and hasattr(ctrl, "set_coordinate_frame"):
                ctrl.set_coordinate_frame(
                    float(item.get("x1", 0.0)),
                    float(item.get("y1", 0.0)),
                    float(item.get("x2", 100.0)),
                    float(item.get("y2", 100.0)),
                )
            bridge.ack_mailbox(bit, mb)
            return

        # 0x7D: SetLineStyle(style)
        if op == 0x7D:
            ctrl = self.controls.get(handle)
            if ctrl is not None and hasattr(ctrl, "set_line_style"):
                ctrl.set_line_style(int(item.get("arg1_u16", 0)))
            bridge.ack_mailbox(bit, mb)
            return

        # 0x7E: SetLineColor(index)
        if op == 0x7E:
            ctrl = self.controls.get(handle)
            if ctrl is not None and hasattr(ctrl, "set_line_color"):
                idx = int(item.get("arg1_u16", 0))
                ctrl.set_line_color(DOULOI_DRAW_COLORS.get(idx, "#000000"))
            bridge.ack_mailbox(bit, mb)
            return

        # 0x82: SetBodyColor(index)
        if op == 0x82:
            ctrl = self.controls.get(handle)
            if ctrl is not None and hasattr(ctrl, "set_body_color"):
                idx = int(item.get("arg1_u16", 8))
                ctrl.set_body_color(DOULOI_DRAW_COLORS.get(idx, ""))
            bridge.ack_mailbox(bit, mb)
            return

        # 0x83: SetBodyColorRGB(r, g, b)
        if op == 0x83:
            ctrl = self.controls.get(handle)
            if ctrl is not None and hasattr(ctrl, "set_body_color"):
                ctrl.set_body_color(
                    clamp_rgb_hex(int(item.get("r", 0)), int(item.get("g", 0)), int(item.get("b", 0)))
                )
                bridge.ack_mailbox(bit, mb, err_word=ERR_OK)
            else:
                bridge.ack_mailbox(bit, mb, err_word=ERR_INVALID_HANDLE)
            return

        # 0x84: SetLineColorRGB(r, g, b)
        if op == 0x84:
            ctrl = self.controls.get(handle)
            if ctrl is not None and hasattr(ctrl, "set_line_color"):
                ctrl.set_line_color(
                    clamp_rgb_hex(int(item.get("r", 0)), int(item.get("g", 0)), int(item.get("b", 0)))
                )
                bridge.ack_mailbox(bit, mb, err_word=ERR_OK)
            else:
                bridge.ack_mailbox(bit, mb, err_word=ERR_INVALID_HANDLE)
            return

        # 0x1E..0x22: DrawLine, DrawDiamond, DrawRectangle, DrawEllipse, DrawRoundedRectangle
        if op in (0x1E, 0x1F, 0x20, 0x21, 0x22):
            ctrl = self.controls.get(handle)
            method_name = {
                0x1E: "draw_line",
                0x1F: "draw_diamond",
                0x20: "draw_rectangle",
                0x21: "draw_ellipse",
                0x22: "draw_rounded_rectangle",
            }[op]
            if ctrl is not None and hasattr(ctrl, method_name):
                getattr(ctrl, method_name)(
                    float(item.get("x1", 0.0)),
                    float(item.get("y1", 0.0)),
                    float(item.get("x2", 0.0)),
                    float(item.get("y2", 0.0)),
                )
                bridge.ack_mailbox(bit, mb, err_word=ERR_OK)
            else:
                bridge.ack_mailbox(bit, mb, err_word=ERR_INVALID_HANDLE)
            return

        # 0x24: DrawBitMap / 0x25: PaintBitMap
        if op in (0x24, 0x25):
            ctrl = self.controls.get(handle)
            if ctrl is not None and hasattr(ctrl, "draw_bitmap"):
                img_path = self._resolve_file_path(str(item.get("str_val", "")))
                ctrl.draw_bitmap(
                    float(item.get("x1", 0.0)),
                    float(item.get("y1", 0.0)),
                    float(item.get("x2", 0.0)),
                    float(item.get("y2", 0.0)),
                    img_path,
                    paint=(op == 0x25),
                )
                bridge.ack_mailbox(bit, mb, err_word=ERR_OK)
            else:
                bridge.ack_mailbox(bit, mb, err_word=ERR_INVALID_HANDLE)
            return

        # 0x26: DrawText(x, y, text)
        if op == 0x26:
            ctrl = self.controls.get(handle)
            if ctrl is not None and hasattr(ctrl, "draw_text"):
                ctrl.draw_text(
                    float(item.get("x1", 0.0)),
                    float(item.get("y1", 0.0)),
                    str(item.get("str_val", "")),
                )
                bridge.ack_mailbox(bit, mb, err_word=ERR_OK)
            else:
                bridge.ack_mailbox(bit, mb, err_word=ERR_INVALID_HANDLE)
            return

        # 0x27: SetTextHeight(height)
        if op == 0x27:
            ctrl = self.controls.get(handle)
            if ctrl is not None and hasattr(ctrl, "set_text_height"):
                ctrl.set_text_height(float(item.get("height", 12.0)))
                bridge.ack_mailbox(bit, mb, err_word=ERR_OK)
            else:
                bridge.ack_mailbox(bit, mb, err_word=ERR_INVALID_HANDLE)
            return

        # 0x81: TPlate.Update
        if op == 0x81:
            ctrl = self.controls.get(handle)
            if ctrl is not None and hasattr(ctrl, "update_plate"):
                ctrl.update_plate()
            bridge.ack_mailbox(bit, mb)
            return

        # 0x85: TPlate.ClearLast
        if op == 0x85:
            ctrl = self.controls.get(handle)
            if ctrl is not None and hasattr(ctrl, "clear_last"):
                ctrl.clear_last()
            bridge.ack_mailbox(bit, mb)
            return

        # Any other unrecognized opcodes -> acknowledge cleanly
        self._log(f"Ack unhandled mailbox opcode 0x{op:02X} (handle={handle})")
        bridge.ack_mailbox(bit, mb)

    def _format_write_payload(self, item: dict[str, Any], width: int, decimals: int) -> str:
        flags = int(item.get("flags", 0))
        tcode = flags & TYPE_MASK
        if tcode == TYPE_LONGINT:
            return format_numeric(int(item.get("val_i32", 0)), width, decimals, is_float=False)
        if tcode == TYPE_SMALLINT:
            return format_numeric(int(item.get("val_i16", 0)), width, decimals, is_float=False)
        if tcode == TYPE_BOOLEAN:
            return "True" if int(item.get("val_u16", 0)) != 0 else "False"
        if tcode == TYPE_STRING:
            return str(item.get("str_val", ""))
        if tcode == TYPE_SINGLE:
            return format_numeric(float(item.get("val_f32", 0.0)), width, decimals, is_float=True)
        if tcode == TYPE_DOUBLE:
            return format_numeric(float(item.get("val_f64", 0.0)), width, decimals, is_float=True)
        return ""

    def _handle_write(self, bridge: Any, bit: int, mb: int, handle: int, item: dict[str, Any]) -> None:
        if handle == -1:
            bridge.ack_mailbox(bit, mb, err_word=ERR_INVALID_HANDLE)
            return
        flags = int(item.get("flags", 0))
        newline = (flags & FLAG_NEWLINE) != 0

        if (flags & FLAG_IS_FILE) != 0:
            fh = self.files.get(handle)
            if fh is None:
                bridge.ack_mailbox(bit, mb, err_word=ERR_INVALID_HANDLE)
                return
            text = self._format_write_payload(item, fh.width, fh.decimals)
            err = fh.write(text, newline=newline)
            bridge.ack_mailbox(bit, mb, err_word=err)
            return

        ctrl = self.controls.get(handle)
        if ctrl is None:
            # Fallback to Prompter if unlinked handle writes text
            if self.prompter is not None and handle == 0:
                text = self._format_write_payload(item, 0, 4)
                self.prompter.write_text(text, newline=newline)
                bridge.ack_mailbox(bit, mb, err_word=ERR_OK)
                return
            bridge.ack_mailbox(bit, mb, err_word=ERR_INVALID_HANDLE)
            return

        width, decimals = ctrl.get_decimal_place()
        text = self._format_write_payload(item, width, decimals)
        ctrl.write_text(text, newline=newline)
        bridge.ack_mailbox(bit, mb, err_word=ERR_OK)

    def _handle_read(self, bridge: Any, bit: int, mb: int, handle: int, item: dict[str, Any]) -> None:
        if handle == -1:
            bridge.ack_mailbox(bit, mb, err_word=ERR_INVALID_HANDLE)
            return
        flags = int(item.get("flags", 0))
        newline = (flags & FLAG_NEWLINE) != 0
        tcode = flags & TYPE_MASK
        dst_ptr = int(item.get("dst_ptr", 0))

        if (flags & FLAG_IS_FILE) != 0:
            fh = self.files.get(handle)
            if fh is None:
                bridge.ack_mailbox(bit, mb, err_word=ERR_INVALID_HANDLE)
                return
            val, dtype, err = fh.read_typed(tcode, consume_newline=newline)
            if err == ERR_OK:
                bridge.ack_mailbox(bit, mb, err_word=ERR_OK, dst_ptr=dst_ptr, dst_type=dtype, dst_val=val)
            else:
                bridge.ack_mailbox(bit, mb, err_word=err)
            return

        ctrl = self.controls.get(handle)
        if ctrl is None:
            bridge.ack_mailbox(bit, mb, err_word=ERR_INVALID_HANDLE)
            return

        raw_text, err = ctrl.read_line(consume_newline=newline)
        if err != ERR_OK:
            bridge.ack_mailbox(bit, mb, err_word=err)
            return

        if tcode == TYPE_STRING:
            bridge.ack_mailbox(bit, mb, err_word=ERR_OK, dst_ptr=dst_ptr, dst_type="string", dst_val=raw_text)
            return

        tok = raw_text.strip().split()[0] if raw_text.strip() else ""
        if not tok:
            bridge.ack_mailbox(bit, mb, err_word=ERR_PARSE_NUMBER)
            return

        try:
            if tcode == TYPE_LONGINT:
                bridge.ack_mailbox(bit, mb, err_word=ERR_OK, dst_ptr=dst_ptr, dst_type="longint", dst_val=int(float(tok)))
            elif tcode == TYPE_SMALLINT:
                bridge.ack_mailbox(bit, mb, err_word=ERR_OK, dst_ptr=dst_ptr, dst_type="smallint", dst_val=int(float(tok)))
            elif tcode == TYPE_BOOLEAN:
                bval = 1 if tok.lower() in ("true", "1", "yes", "on") else 0
                bridge.ack_mailbox(bit, mb, err_word=ERR_OK, dst_ptr=dst_ptr, dst_type="boolean", dst_val=bval)
            elif tcode == TYPE_SINGLE:
                bridge.ack_mailbox(bit, mb, err_word=ERR_OK, dst_ptr=dst_ptr, dst_type="single", dst_val=float(tok))
            elif tcode == TYPE_DOUBLE:
                bridge.ack_mailbox(bit, mb, err_word=ERR_OK, dst_ptr=dst_ptr, dst_type="double", dst_val=float(tok))
            else:
                bridge.ack_mailbox(bit, mb, err_word=ERR_INVALID_HANDLE)
        except ValueError:
            bridge.ack_mailbox(bit, mb, err_word=ERR_PARSE_NUMBER)
