"""Shared-memory mailbox protocol dispatcher & Host TFile service for `snap2motion`."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Protocol

from ..models import DOULOI_DRAW_COLORS_HEX, clamp_rgb_hex, delphi_color_to_hex

# Backwards-compatible alias matching `ui_host.mailbox_service`
DOULOI_DRAW_COLORS = DOULOI_DRAW_COLORS_HEX


# ---------------------------------------------------------------------------
# Mailbox Struct Offsets & Opcodes (single source of truth)
# ---------------------------------------------------------------------------

MB_OFFSET_OPCODE = 0x00
MB_OFFSET_HANDLE = 0x04
MB_OFFSET_ERR_WORD = 0x08
MB_OFFSET_ARG1 = 0x0A
MB_OFFSET_ARG2 = 0x0C
MB_OFFSET_ARG3 = 0x0E
MB_OFFSET_VALUE_32_64 = 0x1C
MB_OFFSET_FLOAT_X1 = 0x1C
MB_OFFSET_FLOAT_Y1 = 0x20
MB_OFFSET_FLOAT_X2 = 0x24
MB_OFFSET_FLOAT_Y2 = 0x28
MB_OFFSET_BITMAP_PATH_PTR = 0x2C
MB_OFFSET_IO_FLAGS = 0x30
TASK_OFFSET_PROC_ADDR = 0x10

OPCODE_IDLE = 0x00
OPCODE_SHOW_ESCAPE = 0x01
OPCODE_SET_DECIMAL_PLACE = 0x02
OPCODE_PLATE_POPUP = 0x05
OPCODE_PLATE_CLOSE = 0x07
OPCODE_UNHANDLED_ESCAPE = 0x09
OPCODE_CONTROL_CLEAR = 0x0A
OPCODE_CONTROL_RESET = 0x0C
OPCODE_WRITE = 0x0D
OPCODE_READ = 0x0E
OPCODE_DRAW_LINE = 0x1E
OPCODE_DRAW_DIAMOND = 0x1F
OPCODE_DRAW_RECTANGLE = 0x20
OPCODE_DRAW_ELLIPSE = 0x21
OPCODE_DRAW_ROUNDED_RECTANGLE = 0x22
OPCODE_DRAW_BITMAP = 0x24
OPCODE_PAINT_BITMAP = 0x25
OPCODE_DRAW_TEXT = 0x26
OPCODE_SET_TEXT_HEIGHT = 0x27
OPCODE_SAVE_DIALOG = 0x75
OPCODE_OPEN_DIALOG = 0x76
OPCODE_FILE_ASSIGN = 0x77
OPCODE_FILE_CLOSE = 0x78
OPCODE_FILE_RESET = 0x79
OPCODE_FILE_REWRITE = 0x7A
OPCODE_FILE_EOF = 0x7B
OPCODE_SET_LINE_STYLE = 0x7D
OPCODE_SET_LINE_COLOR_INDEX = 0x7E
OPCODE_SET_COORDINATE_FRAME = 0x80
OPCODE_UPDATE_PLATE = 0x81
OPCODE_SET_BODY_COLOR_INDEX = 0x82
OPCODE_SET_BODY_COLOR_RGB = 0x83
OPCODE_SET_LINE_COLOR_RGB = 0x84
OPCODE_CLEAR_LAST_DRAWING = 0x85
OPCODE_SET_SELECTION_INDEX = 0xB4
OPCODE_GET_SELECTION_INDEX = 0xB5
OPCODE_NOOP = 0xC8
OPCODE_STACK_OVERFLOW_WARNING = 0xCB
OPCODE_GET_VARIABLE_ADDR = 0xE6
OPCODE_GET_TASK_ADDR = 0xE7
OPCODE_SET_CAPTION = 0xE9

OPCODES_IDLE_OR_NOOP: frozenset[int] = frozenset({OPCODE_IDLE, OPCODE_NOOP})
OPCODES_SINGLE_U16_ARG: frozenset[int] = frozenset({
    OPCODE_SHOW_ESCAPE,
    OPCODE_UNHANDLED_ESCAPE,
    OPCODE_SET_LINE_STYLE,
    OPCODE_SET_LINE_COLOR_INDEX,
    OPCODE_SET_BODY_COLOR_INDEX,
    OPCODE_SET_SELECTION_INDEX,
})
OPCODES_STRING_ARG: frozenset[int] = frozenset({
    OPCODE_SAVE_DIALOG,
    OPCODE_OPEN_DIALOG,
    OPCODE_FILE_ASSIGN,
    OPCODE_GET_VARIABLE_ADDR,
    OPCODE_GET_TASK_ADDR,
    OPCODE_SET_CAPTION,
})
OPCODES_RGB_ARGS: frozenset[int] = frozenset({
    OPCODE_SET_BODY_COLOR_RGB,
    OPCODE_SET_LINE_COLOR_RGB,
})
OPCODES_QUAD_FLOAT_ARGS: frozenset[int] = frozenset({
    OPCODE_DRAW_LINE,
    OPCODE_DRAW_DIAMOND,
    OPCODE_DRAW_RECTANGLE,
    OPCODE_DRAW_ELLIPSE,
    OPCODE_DRAW_ROUNDED_RECTANGLE,
    OPCODE_SET_COORDINATE_FRAME,
})
OPCODES_BITMAP_ARGS: frozenset[int] = frozenset({
    OPCODE_DRAW_BITMAP,
    OPCODE_PAINT_BITMAP,
})

PLATE_DRAW_METHOD_BY_OPCODE: dict[int, str] = {
    OPCODE_DRAW_LINE: "draw_line",
    OPCODE_DRAW_DIAMOND: "draw_diamond",
    OPCODE_DRAW_RECTANGLE: "draw_rectangle",
    OPCODE_DRAW_ELLIPSE: "draw_ellipse",
    OPCODE_DRAW_ROUNDED_RECTANGLE: "draw_rounded_rectangle",
}

FLAG_NEWLINE = 0x0002
FLAG_IS_FILE = 0x0004
TYPE_MASK = 0xFF00
TYPE_LONGINT = 0x0100
TYPE_SMALLINT = 0x0200
TYPE_BOOLEAN = 0x0300
TYPE_STRING = 0x0400
TYPE_SINGLE = 0x0500
TYPE_DOUBLE = 0x0600

ERR_OK = 0
ERR_FILE_NOT_FOUND = 2
ERR_INVALID_HANDLE = 0x1D
ERR_PARSE_NUMBER = 0x1A
ERR_EOF = 0x1B

FIRST_HOST_FILE_HANDLE = 50001


class UIControlAdapter(Protocol):
    handle: int
    path: str
    kind: str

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
    formatted = (f"{float(value):.{decimals}f}" if decimals >= 0 else f"{float(value):g}") if is_float else str(int(value))
    if width > 0 and len(formatted) < width:
        formatted = formatted.rjust(width)
    return formatted


def _parse_token_from_text(text: str, start_offset: int, consume_newline: bool) -> tuple[str, int]:
    length = len(text)
    cursor = start_offset
    while cursor < length and text[cursor] in " \t\r\n":
        cursor += 1
    token_start = cursor
    while cursor < length and text[cursor] not in " \t\r\n":
        cursor += 1
    token = text[token_start:cursor]
    if consume_newline:
        newline_index = text.find("\n", cursor)
        cursor = (newline_index + 1) if newline_index != -1 else length
    return token, cursor


def _parse_string_from_text(text: str, start_offset: int, consume_newline: bool) -> tuple[str, int]:
    length = len(text)
    if start_offset >= length:
        return "", length
    newline_index = text.find("\n", start_offset)
    if newline_index == -1:
        return text[start_offset:].rstrip("\r"), length
    line_text = text[start_offset:newline_index].rstrip("\r")
    return line_text, (newline_index + 1) if consume_newline else newline_index


@dataclass
class HostFileHandle:
    """Host PC implementation of Douloi Pascal `TFile` (`BlockFile1..5`)."""

    handle: int
    path: Path
    mode: str = ""
    _content: str = ""
    _read_offset: int = 0
    _write_chunks: list[str] | None = None
    width: int = 0
    decimals: int = 4

    def reset(self) -> int:
        if not self.path.is_file():
            return ERR_FILE_NOT_FOUND
        self._content = self.path.read_text(encoding="latin-1", errors="replace")
        self._read_offset = 0
        self.mode = "r"
        return ERR_OK

    def rewrite(self) -> int:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._write_chunks = []
            self.mode = "w"
            return ERR_OK
        except OSError:
            return ERR_FILE_NOT_FOUND

    def close(self) -> int:
        if self.mode == "w" and self._write_chunks is not None:
            try:
                self.path.write_text("".join(self._write_chunks), encoding="latin-1", errors="replace")
            except OSError:
                return ERR_FILE_NOT_FOUND
        self.mode = ""
        self._write_chunks = None
        return ERR_OK

    def is_eof(self) -> tuple[bool, int]:
        if self.mode != "r":
            return True, ERR_OK
        return self._read_offset >= len(self._content), ERR_OK

    def write(self, text: str, newline: bool = False) -> int:
        if self.mode != "w" or self._write_chunks is None:
            return ERR_INVALID_HANDLE
        self._write_chunks.append(text + ("\n" if newline else ""))
        return ERR_OK

    def read_typed(self, value_type_code: int, consume_newline: bool) -> tuple[Any, str, int]:
        if self.mode != "r":
            return 0, "smallint", ERR_INVALID_HANDLE
        if self._read_offset >= len(self._content):
            return ("", "string", ERR_OK) if value_type_code == TYPE_STRING else (0, "longint", ERR_EOF)
        if value_type_code == TYPE_STRING:
            parsed_line, self._read_offset = _parse_string_from_text(self._content, self._read_offset, consume_newline)
            return parsed_line, "string", ERR_OK
        raw_token, self._read_offset = _parse_token_from_text(self._content, self._read_offset, consume_newline)
        if not raw_token:
            return 0, "longint", ERR_EOF
        try:
            if value_type_code == TYPE_LONGINT:
                return int(float(raw_token)), "longint", ERR_OK
            if value_type_code == TYPE_SMALLINT:
                return int(float(raw_token)), "smallint", ERR_OK
            if value_type_code == TYPE_BOOLEAN:
                return (1 if raw_token.strip().lower() in ("true", "1", "yes", "on") else 0), "boolean", ERR_OK
            if value_type_code == TYPE_SINGLE:
                return float(raw_token), "single", ERR_OK
            if value_type_code == TYPE_DOUBLE:
                return float(raw_token), "double", ERR_OK
        except ValueError:
            return 0, "longint", ERR_PARSE_NUMBER
        return 0, "longint", ERR_INVALID_HANDLE


@dataclass
class PendingPromptAck:
    bit: int
    mb_base: int
    message: str


class MailboxDispatcher:
    """Services controller shared-memory mailbox requests for any `snap2motion.Project`."""

    def __init__(
        self,
        *,
        working_dir: str | Path = ".",
        symbol_cache: Any = None,
        confirm_prompts: bool = False,
        on_log: Callable[[str], None] | None = None,
        on_escape: Callable[[int, str], None] | None = None,
        on_open_dialog: Callable[[str], str | None] | None = None,
        on_save_dialog: Callable[[str], str | None] | None = None,
        on_prompt_pending: Callable[[PendingPromptAck], None] | None = None,
    ) -> None:
        self.working_dir = Path(working_dir)
        self.symbol_cache = symbol_cache
        self.confirm_prompts = confirm_prompts
        self.on_log = on_log
        self.on_escape = on_escape
        self.on_open_dialog = on_open_dialog
        self.on_save_dialog = on_save_dialog
        self.on_prompt_pending = on_prompt_pending

        self.controls: dict[int, UIControlAdapter] = {}
        self.controls_by_path: dict[str, UIControlAdapter] = {}
        self.prompter: UIControlAdapter | None = None
        self.files: dict[int, HostFileHandle] = {}
        self._next_file_handle = FIRST_HOST_FILE_HANDLE
        self.dispatched_count = 0
        self.pending_prompt_acks: dict[int, PendingPromptAck] = {}

    def register_control(self, adapter: UIControlAdapter) -> None:
        self.controls[adapter.handle] = adapter
        self.controls_by_path[adapter.path.upper()] = adapter
        if adapter.kind == "prompter":
            self.prompter = adapter

    def confirm_pending_prompts(self, dll_client: Any) -> int:
        confirmed_count = 0
        for bit_index, pending_ack in list(self.pending_prompt_acks.items()):
            dll_client.ack_mailbox(pending_ack.bit, pending_ack.mb_base, err_word=ERR_OK)
            self.pending_prompt_acks.pop(bit_index, None)
            confirmed_count += 1
        return confirmed_count

    def _log(self, message: str) -> None:
        if self.on_log:
            self.on_log(message)

    def _resolve_file_path(self, filename: str) -> Path:
        candidate = Path(filename.strip())
        return candidate if candidate.is_absolute() else self.working_dir / candidate

    def poll_and_dispatch(self, dll_client: Any) -> int:
        entries = dll_client.poll_mailboxes()
        for entry in entries:
            bit_index = int(entry["bit"])
            if bit_index in self.pending_prompt_acks:
                continue
            self._dispatch_entry(dll_client, entry)
            self.dispatched_count += 1
        return len(entries)

    def _dispatch_entry(self, dll_client: Any, item: dict[str, Any]) -> None:
        bit_index = int(item["bit"])
        mailbox_base = int(item["mb_base"])
        opcode = int(item["opcode"])
        control_handle = int(item.get("handle", 0))
        control = self.controls.get(control_handle)
        ack_payload: dict[str, Any] = {}

        if opcode in OPCODES_IDLE_OR_NOOP:
            dll_client.ack_mailbox(bit_index, mailbox_base)
            return

        if opcode == OPCODE_WRITE:
            if self._handle_write(control, control_handle, item, ack_payload, bit_index):
                return
            dll_client.ack_mailbox(bit_index, mailbox_base, **ack_payload)
            return

        if opcode == OPCODE_READ:
            self._handle_read(control, control_handle, item, ack_payload)
            dll_client.ack_mailbox(bit_index, mailbox_base, **ack_payload)
            return

        for handler in (
            lambda: self._handle_escape_or_dialog(item, ack_payload),
            lambda: self._handle_control_state(control, control_handle, item, ack_payload),
            lambda: self._handle_file(control_handle, item, ack_payload),
            lambda: self._handle_symbol_query(dll_client, item, ack_payload),
            lambda: self._handle_plate_drawing(control, item, ack_payload),
        ):
            if handler():
                dll_client.ack_mailbox(bit_index, mailbox_base, **ack_payload)
                return

        self._log(f"Ack unhandled mailbox opcode 0x{opcode:02X} (handle={control_handle})")
        dll_client.ack_mailbox(bit_index, mailbox_base)

    def _handle_escape_or_dialog(self, item: dict[str, Any], ack_payload: dict[str, Any]) -> bool:
        opcode = int(item["opcode"])
        if opcode == OPCODE_SHOW_ESCAPE:
            code = int(item.get("arg1_u16", 0))
            message = f"Controller message / escape code: {code}"
            self._log(message)
            if self.on_escape:
                self.on_escape(code, message)
            return True
        if opcode == OPCODE_UNHANDLED_ESCAPE:
            code = int(item.get("arg1_u16", 0))
            task_addr = int(item.get("task_proc_addr", 0))
            message = f"Unhandled controller escape {code} in task @ 0x{task_addr:08X}"
            self._log(message)
            if self.prompter is not None:
                self.prompter.write_text(message, newline=True)
            if self.on_escape:
                self.on_escape(code, message)
            return True
        if opcode == OPCODE_STACK_OVERFLOW_WARNING:
            message = "Controller warning: Task stack overflow (0xCB)"
            self._log(message)
            if self.prompter is not None:
                self.prompter.write_text(message, newline=True)
            return True
        if opcode in (OPCODE_SAVE_DIALOG, OPCODE_OPEN_DIALOG):
            initial = str(item.get("str_val", ""))
            str_ptr = int(item.get("str_ptr", 0))
            callback = self.on_save_dialog if opcode == OPCODE_SAVE_DIALOG else self.on_open_dialog
            chosen = callback(initial) if callback else None
            if chosen:
                ack_payload.update(arg1_word=1, dst_ptr=str_ptr, dst_type="string", dst_val=chosen)
            else:
                ack_payload["arg1_word"] = 0
            return True
        return False

    def _handle_control_state(
        self, control: UIControlAdapter | None, control_handle: int, item: dict[str, Any], ack_payload: dict[str, Any]
    ) -> bool:
        opcode = int(item["opcode"])
        if opcode == OPCODE_SET_DECIMAL_PLACE:
            decimals = int(item.get("arg1_u16", 0))
            width = int(item.get("arg2_u16", 0))
            if control is not None:
                control.set_decimal_place(width, decimals)
            elif control_handle in self.files:
                self.files[control_handle].width = width
                self.files[control_handle].decimals = decimals
            return True
        if opcode == OPCODE_PLATE_POPUP:
            if control is not None:
                control.popup()
            return True
        if opcode == OPCODE_PLATE_CLOSE:
            if control is not None:
                control.close_plate()
            return True
        if opcode == OPCODE_CONTROL_CLEAR:
            if control is not None:
                control.clear()
            return True
        if opcode == OPCODE_CONTROL_RESET:
            if control is not None:
                control.reset_cursor()
            return True
        if opcode == OPCODE_SET_SELECTION_INDEX:
            idx = int(item.get("arg1_u16", 0))
            ack_payload["err_word"] = control.set_selection_index(idx) if control else ERR_INVALID_HANDLE
            return True
        if opcode == OPCODE_GET_SELECTION_INDEX:
            ack_payload["arg1_word"] = control.get_selection_index() if control else 0
            return True
        if opcode == OPCODE_SET_CAPTION:
            if control is not None:
                control.set_caption(str(item.get("str_val", "")))
                ack_payload["err_word"] = ERR_OK
            else:
                ack_payload["err_word"] = ERR_INVALID_HANDLE
            return True
        return False

    def _handle_file(self, control_handle: int, item: dict[str, Any], ack_payload: dict[str, Any]) -> bool:
        opcode = int(item["opcode"])
        if opcode == OPCODE_FILE_ASSIGN:
            filename = str(item.get("str_val", ""))
            file_handle_id = self._next_file_handle
            self._next_file_handle += 1
            resolved_path = self._resolve_file_path(filename)
            self.files[file_handle_id] = HostFileHandle(handle=file_handle_id, path=resolved_path)
            self._log(f"TFile.Assign({filename!r}) -> handle {file_handle_id} ({resolved_path})")
            ack_payload.update(err_word=ERR_OK, val_longint=file_handle_id)
            return True
        if opcode == OPCODE_FILE_CLOSE:
            host_file = self.files.pop(control_handle, None)
            if host_file is not None:
                host_file.close()
            return True
        if opcode == OPCODE_FILE_RESET:
            host_file = self.files.get(control_handle)
            ack_payload["err_word"] = host_file.reset() if host_file else ERR_INVALID_HANDLE
            return True
        if opcode == OPCODE_FILE_REWRITE:
            host_file = self.files.get(control_handle)
            ack_payload["err_word"] = host_file.rewrite() if host_file else ERR_INVALID_HANDLE
            return True
        if opcode == OPCODE_FILE_EOF:
            host_file = self.files.get(control_handle)
            if host_file is None:
                ack_payload.update(err_word=ERR_INVALID_HANDLE, arg1_word=1)
            else:
                is_eof, err_code = host_file.is_eof()
                ack_payload.update(err_word=err_code, arg1_word=(1 if is_eof else 0))
            return True
        return False

    def _handle_symbol_query(self, dll_client: Any, item: dict[str, Any], ack_payload: dict[str, Any]) -> bool:
        opcode = int(item["opcode"])
        if opcode not in (OPCODE_GET_VARIABLE_ADDR, OPCODE_GET_TASK_ADDR):
            return False
        symbol_name = str(item.get("str_val", ""))
        if opcode == OPCODE_GET_VARIABLE_ADDR:
            addr = (self.symbol_cache.get_variable_address(symbol_name) if self.symbol_cache else None) or 0
            if addr == 0:
                try:
                    addr = dll_client.get_variable_address(symbol_name)
                except Exception:
                    addr = 0
        else:
            addr = (self.symbol_cache.get_task_address(symbol_name) if self.symbol_cache else None) or 0
            if addr == 0:
                try:
                    addr = dll_client.get_task_address(symbol_name)
                except Exception:
                    addr = 0
        ack_payload["val_longint"] = addr
        return True

    def _handle_plate_drawing(
        self, control: UIControlAdapter | None, item: dict[str, Any], ack_payload: dict[str, Any]
    ) -> bool:
        opcode = int(item["opcode"])
        if opcode == OPCODE_SET_COORDINATE_FRAME:
            if control is not None and hasattr(control, "set_coordinate_frame"):
                control.set_coordinate_frame(
                    float(item.get("x1", 0.0)), float(item.get("y1", 0.0)),
                    float(item.get("x2", 100.0)), float(item.get("y2", 100.0)),
                )
            return True
        if opcode == OPCODE_SET_LINE_STYLE:
            if control is not None and hasattr(control, "set_line_style"):
                control.set_line_style(int(item.get("arg1_u16", 0)))
            return True
        if opcode == OPCODE_SET_LINE_COLOR_INDEX:
            if control is not None and hasattr(control, "set_line_color"):
                control.set_line_color(DOULOI_DRAW_COLORS_HEX.get(int(item.get("arg1_u16", 0)), "#000000"))
            return True
        if opcode == OPCODE_SET_BODY_COLOR_INDEX:
            if control is not None and hasattr(control, "set_body_color"):
                control.set_body_color(DOULOI_DRAW_COLORS_HEX.get(int(item.get("arg1_u16", 8)), ""))
            return True
        if opcode == OPCODE_SET_BODY_COLOR_RGB:
            if control is not None and hasattr(control, "set_body_color"):
                control.set_body_color(clamp_rgb_hex(item.get("r", 0), item.get("g", 0), item.get("b", 0)))
                ack_payload["err_word"] = ERR_OK
            else:
                ack_payload["err_word"] = ERR_INVALID_HANDLE
            return True
        if opcode == OPCODE_SET_LINE_COLOR_RGB:
            if control is not None and hasattr(control, "set_line_color"):
                control.set_line_color(clamp_rgb_hex(item.get("r", 0), item.get("g", 0), item.get("b", 0)))
                ack_payload["err_word"] = ERR_OK
            else:
                ack_payload["err_word"] = ERR_INVALID_HANDLE
            return True
        if opcode in PLATE_DRAW_METHOD_BY_OPCODE:
            method_name = PLATE_DRAW_METHOD_BY_OPCODE[opcode]
            if control is not None and hasattr(control, method_name):
                getattr(control, method_name)(
                    float(item.get("x1", 0.0)), float(item.get("y1", 0.0)),
                    float(item.get("x2", 0.0)), float(item.get("y2", 0.0)),
                )
                ack_payload["err_word"] = ERR_OK
            else:
                ack_payload["err_word"] = ERR_INVALID_HANDLE
            return True
        if opcode in OPCODES_BITMAP_ARGS:
            if control is not None and hasattr(control, "draw_bitmap"):
                control.draw_bitmap(
                    float(item.get("x1", 0.0)), float(item.get("y1", 0.0)),
                    float(item.get("x2", 0.0)), float(item.get("y2", 0.0)),
                    self._resolve_file_path(str(item.get("str_val", ""))),
                    paint=(opcode == OPCODE_PAINT_BITMAP),
                )
                ack_payload["err_word"] = ERR_OK
            else:
                ack_payload["err_word"] = ERR_INVALID_HANDLE
            return True
        if opcode == OPCODE_DRAW_TEXT:
            if control is not None and hasattr(control, "draw_text"):
                control.draw_text(float(item.get("x1", 0.0)), float(item.get("y1", 0.0)), str(item.get("str_val", "")))
                ack_payload["err_word"] = ERR_OK
            else:
                ack_payload["err_word"] = ERR_INVALID_HANDLE
            return True
        if opcode == OPCODE_SET_TEXT_HEIGHT:
            if control is not None and hasattr(control, "set_text_height"):
                control.set_text_height(float(item.get("height", 12.0)))
                ack_payload["err_word"] = ERR_OK
            else:
                ack_payload["err_word"] = ERR_INVALID_HANDLE
            return True
        if opcode == OPCODE_UPDATE_PLATE:
            if control is not None and hasattr(control, "update_plate"):
                control.update_plate()
            return True
        if opcode == OPCODE_CLEAR_LAST_DRAWING:
            if control is not None and hasattr(control, "clear_last"):
                control.clear_last()
            return True
        return False

    def _format_write_payload(self, item: dict[str, Any], width: int, decimals: int) -> str:
        type_code = int(item.get("flags", 0)) & TYPE_MASK
        if type_code == TYPE_LONGINT:
            return format_numeric(int(item.get("val_i32", 0)), width, decimals, is_float=False)
        if type_code == TYPE_SMALLINT:
            return format_numeric(int(item.get("val_i16", 0)), width, decimals, is_float=False)
        if type_code == TYPE_BOOLEAN:
            return "True" if int(item.get("val_u16", 0)) != 0 else "False"
        if type_code == TYPE_STRING:
            return str(item.get("str_val", ""))
        if type_code == TYPE_SINGLE:
            return format_numeric(float(item.get("val_f32", 0.0)), width, decimals, is_float=True)
        if type_code == TYPE_DOUBLE:
            return format_numeric(float(item.get("val_f64", 0.0)), width, decimals, is_float=True)
        return ""

    def _handle_write(
        self,
        control: UIControlAdapter | None,
        control_handle: int,
        item: dict[str, Any],
        ack_payload: dict[str, Any],
        bit_index: int,
    ) -> bool:
        if control_handle == -1:
            ack_payload["err_word"] = ERR_INVALID_HANDLE
            return False
        io_flags = int(item.get("flags", 0))
        append_newline = (io_flags & FLAG_NEWLINE) != 0

        if io_flags & FLAG_IS_FILE:
            host_file = self.files.get(control_handle)
            if host_file is None:
                ack_payload["err_word"] = ERR_INVALID_HANDLE
                return False
            ack_payload["err_word"] = host_file.write(
                self._format_write_payload(item, host_file.width, host_file.decimals), newline=append_newline
            )
            return False

        if control is None:
            if self.prompter is not None and control_handle == 0:
                text = self._format_write_payload(item, 0, 4)
                self.prompter.write_text(text, newline=append_newline)
                if self.confirm_prompts and append_newline:
                    pending = PendingPromptAck(bit=bit_index, mb_base=int(item["mb_base"]), message=text)
                    self.pending_prompt_acks[bit_index] = pending
                    if self.on_prompt_pending:
                        self.on_prompt_pending(pending)
                    return True
                ack_payload["err_word"] = ERR_OK
                return False
            ack_payload["err_word"] = ERR_INVALID_HANDLE
            return False

        width, decimals = control.get_decimal_place()
        text = self._format_write_payload(item, width, decimals)
        control.write_text(text, newline=append_newline)
        if self.confirm_prompts and append_newline and control.kind == "prompter":
            pending = PendingPromptAck(bit=bit_index, mb_base=int(item["mb_base"]), message=text)
            self.pending_prompt_acks[bit_index] = pending
            if self.on_prompt_pending:
                self.on_prompt_pending(pending)
            return True
        ack_payload["err_word"] = ERR_OK
        return False

    def _handle_read(
        self,
        control: UIControlAdapter | None,
        control_handle: int,
        item: dict[str, Any],
        ack_payload: dict[str, Any],
    ) -> None:
        if control_handle == -1:
            ack_payload["err_word"] = ERR_INVALID_HANDLE
            return
        io_flags = int(item.get("flags", 0))
        consume_newline = (io_flags & FLAG_NEWLINE) != 0
        type_code = io_flags & TYPE_MASK
        dst_ptr = int(item.get("dst_ptr", 0))

        if io_flags & FLAG_IS_FILE:
            host_file = self.files.get(control_handle)
            if host_file is None:
                ack_payload["err_word"] = ERR_INVALID_HANDLE
                return
            val, dtype, err_code = host_file.read_typed(type_code, consume_newline=consume_newline)
            if err_code == ERR_OK:
                ack_payload.update(err_word=ERR_OK, dst_ptr=dst_ptr, dst_type=dtype, dst_val=val)
            else:
                ack_payload["err_word"] = err_code
            return

        if control is None:
            ack_payload["err_word"] = ERR_INVALID_HANDLE
            return
        raw_text, err_code = control.read_line(consume_newline=consume_newline)
        if err_code != ERR_OK:
            ack_payload["err_word"] = err_code
            return
        if type_code == TYPE_STRING:
            ack_payload.update(err_word=ERR_OK, dst_ptr=dst_ptr, dst_type="string", dst_val=raw_text)
            return
        token = raw_text.strip().split()[0] if raw_text.strip() else ""
        if not token:
            ack_payload["err_word"] = ERR_PARSE_NUMBER
            return
        try:
            if type_code == TYPE_LONGINT:
                ack_payload.update(err_word=ERR_OK, dst_ptr=dst_ptr, dst_type="longint", dst_val=int(float(token)))
            elif type_code == TYPE_SMALLINT:
                ack_payload.update(err_word=ERR_OK, dst_ptr=dst_ptr, dst_type="smallint", dst_val=int(float(token)))
            elif type_code == TYPE_BOOLEAN:
                ack_payload.update(
                    err_word=ERR_OK, dst_ptr=dst_ptr, dst_type="boolean",
                    dst_val=(1 if token.lower() in ("true", "1", "yes", "on") else 0),
                )
            elif type_code == TYPE_SINGLE:
                ack_payload.update(err_word=ERR_OK, dst_ptr=dst_ptr, dst_type="single", dst_val=float(token))
            elif type_code == TYPE_DOUBLE:
                ack_payload.update(err_word=ERR_OK, dst_ptr=dst_ptr, dst_type="double", dst_val=float(token))
            else:
                ack_payload["err_word"] = ERR_INVALID_HANDLE
        except ValueError:
            ack_payload["err_word"] = ERR_PARSE_NUMBER
