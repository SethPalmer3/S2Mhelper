"""Multi-backend MotionLib32 driver supporting Windows 32/64-bit, POSIX `.so`, and in-memory mock:
  1. `DirectCtypesMotionDll`   — 32-bit Windows Python in-process `ctypes.WinDLL`.
  2. `Bridge32MotionDll`       — 64-bit Windows Python JSON-RPC client to `MotionBridge32.exe`.
  3. `PosixSharedLibMotionDll` — Linux/macOS `ctypes.CDLL` loader for reconstructed `libMotionLib32.so`.
  4. `MockMotionDll`           — In-memory byte-accurate RAM, task & mailbox mock for tests.
"""
from __future__ import annotations

import ctypes
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import threading
from typing import Any

from ..models import TARGET_PROFILES
from .mailbox import (
    MB_OFFSET_ARG1,
    MB_OFFSET_ARG2,
    MB_OFFSET_ARG3,
    MB_OFFSET_BITMAP_PATH_PTR,
    MB_OFFSET_ERR_WORD,
    MB_OFFSET_FLOAT_X1,
    MB_OFFSET_FLOAT_X2,
    MB_OFFSET_FLOAT_Y1,
    MB_OFFSET_FLOAT_Y2,
    MB_OFFSET_HANDLE,
    MB_OFFSET_IO_FLAGS,
    MB_OFFSET_VALUE_32_64,
    OPCODE_DRAW_TEXT,
    OPCODE_READ,
    OPCODE_SET_DECIMAL_PLACE,
    OPCODE_SET_TEXT_HEIGHT,
    OPCODE_UNHANDLED_ESCAPE,
    OPCODE_WRITE,
    OPCODES_BITMAP_ARGS,
    OPCODES_IDLE_OR_NOOP,
    OPCODES_QUAD_FLOAT_ARGS,
    OPCODES_RGB_ARGS,
    OPCODES_SINGLE_U16_ARG,
    OPCODES_STRING_ARG,
    TASK_OFFSET_PROC_ADDR,
    TYPE_BOOLEAN,
    TYPE_DOUBLE,
    TYPE_LONGINT,
    TYPE_MASK,
    TYPE_SINGLE,
    TYPE_SMALLINT,
    TYPE_STRING,
)


SERVO_INIT_OPEN_PORT = 0x55AA
SERVO_INIT_READ_VECTORS = 0x55AB
SERVO_INIT_SIMULATION = 0x55AC
SERVO_ERR_NO_HARDWARE = -200

IMC16_MAILBOX_OFFSET = 0x930
ARM32_MAILBOX_OFFSET = 0x934
MAILBOX_SLOT_COUNT = 64
STRING_BUFFER_CHARS = 1024
COMPILE_ERROR_BUFFER_CHARS = 512

DEFAULT_SNAP_DIR = Path(r"C:\Program Files (x86)\Snap2Motion")
BRIDGE_DIR = Path(__file__).resolve().parent / "bridge"
REPO_ROOT = Path(__file__).resolve().parent.parent.parent
WORKSPACE_ROOT = REPO_ROOT.parent
_UI_HOST_BRIDGE_EXE = REPO_ROOT / "ui_host" / "MotionBridge32.exe"
BRIDGE_EXE = _UI_HOST_BRIDGE_EXE if _UI_HOST_BRIDGE_EXE.is_file() else (BRIDGE_DIR / "MotionBridge32.exe")
BRIDGE_CS = BRIDGE_DIR / "MotionBridge32.cs"
LOCAL_POSIX_SO = (
    REPO_ROOT / "src" / "build" / "libMotionLib32.so"
    if (REPO_ROOT / "src" / "build" / "libMotionLib32.so").is_file()
    else WORKSPACE_ROOT / "src" / "build" / "libMotionLib32.so"
)


class MotionDllError(RuntimeError):
    """Raised when MotionLib32.dll, libMotionLib32.so, or MotionBridge32.exe fails."""


MotionBridgeError = MotionDllError


def resolve_motion_dll_path(
    target: str = "oem-2t",
    snap_dir: str | Path | None = None,
    explicit_dll: str | Path | None = None,
) -> Path:
    """Locate the matching `MotionLib32.dll` (Windows) or `libMotionLib32.so` (POSIX)."""
    candidates: list[Path] = []
    if explicit_dll:
        candidates.append(Path(explicit_dll))
    if sys.platform != "win32":
        candidates.append(REPO_ROOT / "src" / "build" / "libMotionLib32.so")
        candidates.append(WORKSPACE_ROOT / "src" / "build" / "libMotionLib32.so")
    profile = TARGET_PROFILES.get(target.lower())
    folder = profile.folder_name if profile else "For_OEM-2T"
    if snap_dir:
        candidates.append(Path(snap_dir) / folder / "MotionLib32.dll")
    candidates.append(DEFAULT_SNAP_DIR / folder / "MotionLib32.dll")
    candidates.append(REPO_ROOT / "MotionLib32.dll")
    candidates.append(WORKSPACE_ROOT / "MotionLib32.dll")

    for candidate in candidates:
        if candidate.is_file():
            resolved = candidate.resolve()
            if sys.platform == "win32":
                dll_dir = str(resolved.parent)
                parent_dir = str(resolved.parent.parent)
                path_env = os.environ.get("PATH", "")
                for search_dir in (dll_dir, parent_dir):
                    if search_dir.lower() not in path_env.lower():
                        os.environ["PATH"] = search_dir + os.pathsep + path_env
                        path_env = os.environ["PATH"]
            return resolved
    raise FileNotFoundError(
        "Could not locate MotionLib32 library. Checked: " + ", ".join(str(p) for p in candidates)
    )


def ensure_bridge_exe(bridge_exe: Path = BRIDGE_EXE) -> Path:
    """Build `MotionBridge32.exe` via Windows .NET 4.x `csc.exe` if absent."""
    if bridge_exe.is_file():
        return bridge_exe
    if sys.platform != "win32":
        raise FileNotFoundError(
            f"MotionBridge32.exe not found at {bridge_exe} (auto-build requires Windows csc.exe)."
        )
    csc = Path(r"C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe")
    if not csc.is_file():
        raise FileNotFoundError(f"Could not find .NET Framework 4.x csc.exe at {csc}")
    if not BRIDGE_CS.is_file():
        raise FileNotFoundError(f"MotionBridge32.cs not found at {BRIDGE_CS}")
    result = subprocess.run(
        [
            str(csc), "/nologo", "/platform:x86", "/optimize+",
            "/reference:System.Web.Extensions.dll", f"/out:{bridge_exe}", str(BRIDGE_CS),
        ],
        capture_output=True, text=True, check=False,
    )
    if result.returncode != 0 or not bridge_exe.is_file():
        raise MotionDllError(
            f"Failed to compile MotionBridge32.exe (rc={result.returncode}): {result.stdout} {result.stderr}".strip()
        )
    return bridge_exe


def create_motion_dll_client(
    *,
    force_mode: str = "auto",
    bridge_exe: Path | None = None,
) -> DirectCtypesMotionDll | Bridge32MotionDll | PosixSharedLibMotionDll:
    """Select the appropriate MotionLib32 client for the current OS & Python bitness."""
    if force_mode == "posix":
        return PosixSharedLibMotionDll()
    if force_mode == "ctypes":
        return DirectCtypesMotionDll()
    if force_mode == "bridge":
        return Bridge32MotionDll(bridge_exe=bridge_exe)
    if sys.platform != "win32":
        return PosixSharedLibMotionDll()
    if struct.calcsize("P") == 4:
        return DirectCtypesMotionDll()
    return Bridge32MotionDll(bridge_exe=bridge_exe)


# ---------------------------------------------------------------------------
# 1. POSIX Reconstructed `libMotionLib32.so` Driver (Linux / macOS)
# ---------------------------------------------------------------------------

class PosixSharedLibMotionDll:
    """Loads the reconstructed C++17 `libMotionLib32.so` via `ctypes.CDLL` (ANSI C exports)."""

    def __init__(self) -> None:
        self._lib: Any = None
        self.dll_path: str = ""
        self.connected = False
        self.simulation = True
        self.layout: dict[str, int] = {
            "task1": 0,
            "task_stride": 0,
            "mb_status1": 0,
            "mb_status2": 0,
            "mb_reset1": 0,
            "mb_reset2": 0,
            "mb_offset": ARM32_MAILBOX_OFFSET,
        }

    def start(self) -> None:
        pass

    def close(self) -> None:
        self.connected = False

    def __enter__(self) -> Any:
        self.start()
        return self

    def __exit__(self, _exc_type: Any, _exc: Any, _tb: Any) -> None:
        self.close()

    def load_dll(self, dll_path: str | Path) -> dict[str, Any]:
        resolved = Path(dll_path).resolve()
        if not resolved.is_file():
            raise FileNotFoundError(f"libMotionLib32.so not found: {resolved}")
        lib = ctypes.CDLL(str(resolved))
        lib.InitializeCompiler.argtypes = []
        lib.InitializeCompiler.restype = None
        lib.Compile.argtypes = [
            ctypes.c_char_p, ctypes.c_char_p,
            ctypes.POINTER(ctypes.c_int16), ctypes.POINTER(ctypes.c_int16), ctypes.POINTER(ctypes.c_int16),
            ctypes.c_char_p,
        ]
        lib.Compile.restype = ctypes.c_int16
        lib.WriteOutSymbolTreeToCStringFilename.argtypes = [ctypes.c_char_p]
        lib.WriteOutSymbolTreeToCStringFilename.restype = None
        lib.WriteOutAssemblyToCStringFilename.argtypes = [ctypes.c_char_p]
        lib.WriteOutAssemblyToCStringFilename.restype = None
        lib.WriteOutObjectCodeToCStringFilename.argtypes = [ctypes.c_char_p]
        lib.WriteOutObjectCodeToCStringFilename.restype = None
        lib.VariableAddr.argtypes = [ctypes.c_char_p]
        lib.VariableAddr.restype = ctypes.c_int32
        lib.TaskAddr.argtypes = [ctypes.c_char_p]
        lib.TaskAddr.restype = ctypes.c_int32
        lib.MakeSymbolTableMark.argtypes = [ctypes.c_int16]
        lib.MakeSymbolTableMark.restype = None
        lib.ReleaseSymbolTableToMark.argtypes = [ctypes.c_int16]
        lib.ReleaseSymbolTableToMark.restype = None
        lib.PeekByte.argtypes, lib.PeekByte.restype = [ctypes.c_int32], ctypes.c_ubyte
        lib.PeekWord.argtypes, lib.PeekWord.restype = [ctypes.c_int32], ctypes.c_uint16
        lib.PeekSmallInt.argtypes, lib.PeekSmallInt.restype = [ctypes.c_int32], ctypes.c_int16
        lib.PeekLongint.argtypes, lib.PeekLongint.restype = [ctypes.c_int32], ctypes.c_int32
        lib.PeekSingle.argtypes, lib.PeekSingle.restype = [ctypes.c_int32], ctypes.c_float
        lib.PeekDouble.argtypes, lib.PeekDouble.restype = [ctypes.c_int32], ctypes.c_double
        lib.PokeByte.argtypes, lib.PokeByte.restype = [ctypes.c_int32, ctypes.c_ubyte], None
        lib.PokeWord.argtypes, lib.PokeWord.restype = [ctypes.c_int32, ctypes.c_uint16], None
        lib.PokeSmallInt.argtypes, lib.PokeSmallInt.restype = [ctypes.c_int32, ctypes.c_int16], None
        lib.PokeLongint.argtypes, lib.PokeLongint.restype = [ctypes.c_int32, ctypes.c_int32], None
        lib.PokeSingle.argtypes, lib.PokeSingle.restype = [ctypes.c_int32, ctypes.c_float], None
        lib.PokeDouble.argtypes, lib.PokeDouble.restype = [ctypes.c_int32, ctypes.c_double], None
        lib.GetString.argtypes, lib.GetString.restype = [ctypes.c_int32, ctypes.c_char_p], None
        lib.SetString.argtypes, lib.SetString.restype = [ctypes.c_int32, ctypes.c_char_p], None
        self._lib = lib
        self.dll_path = str(resolved)
        return {"ok": True, "dll_path": str(resolved), "mode": "posix"}

    def connect(self, port: int = 0, simulation: bool = True) -> dict[str, Any]:
        self.connected = True
        self.simulation = True
        return {"ok": True, "err": 0, "identity": 0, "simulation": True, **self.layout}

    def disconnect(self) -> None:
        self.connected = False

    def initialize_compiler(self) -> None:
        self._lib.InitializeCompiler()

    def compile(self, source_path: str | Path, working_dir: str | Path | None = None) -> dict[str, Any]:
        prev_dir = os.getcwd()
        if working_dir and Path(working_dir).is_dir():
            os.chdir(working_dir)
        try:
            err_msg = ctypes.create_string_buffer(COMPILE_ERROR_BUFFER_CHARS)
            err_file = ctypes.create_string_buffer(COMPILE_ERROR_BUFFER_CHARS)
            err_row = ctypes.c_int16(0)
            err_col = ctypes.c_int16(0)
            err_tok = ctypes.c_int16(0)
            rc = int(
                self._lib.Compile(
                    str(source_path).encode("utf-8"),
                    err_msg,
                    ctypes.byref(err_row),
                    ctypes.byref(err_col),
                    ctypes.byref(err_tok),
                    err_file,
                )
            )
            return {
                "success": rc != 0,
                "ret": rc,
                "err_file": err_file.value.decode("utf-8", errors="replace"),
                "err_line": err_row.value,
                "err_col": err_col.value,
                "err_code": err_tok.value,
                "err_msg": err_msg.value.decode("utf-8", errors="replace"),
            }
        finally:
            os.chdir(prev_dir)

    def save_symbol_table_mark(self, mark: int = 2) -> None:
        self._lib.MakeSymbolTableMark(int(mark))

    def restore_symbol_table_mark(self, mark: int = 2) -> None:
        self._lib.ReleaseSymbolTableToMark(int(mark))

    def write_symbol_tree(self, out_path: str | Path) -> None:
        self._lib.WriteOutSymbolTreeToCStringFilename(str(out_path).encode("utf-8"))

    def write_assembly_listing(self, out_path: str | Path) -> None:
        self._lib.WriteOutAssemblyToCStringFilename(str(out_path).encode("utf-8"))

    def write_object_code(self, out_path: str | Path) -> None:
        self._lib.WriteOutObjectCodeToCStringFilename(str(out_path).encode("utf-8"))

    def get_variable_address(self, symbol_name: str) -> int:
        return int(self._lib.VariableAddr(symbol_name.encode("utf-8")))

    def get_task_address(self, symbol_name: str) -> int:
        return int(self._lib.TaskAddr(symbol_name.encode("utf-8")))

    # Backwards-compatible aliases matching MotionBridgeClient
    variable_addr = get_variable_address
    task_addr = get_task_address
    make_symtab_mark = save_symbol_table_mark
    release_symtab_mark = restore_symbol_table_mark
    write_assembly = write_assembly_listing

    def batch_query_symbols(self, variables: list[str], tasks: list[str]) -> tuple[dict[str, int], dict[str, int]]:
        return (
            {name: self.get_variable_address(name) for name in variables},
            {name: self.get_task_address(name) for name in tasks},
        )

    def link_control_name(self, name: str, handle: int) -> None:
        addr = self.get_variable_address(name)
        if addr:
            self.poke_longint(addr, handle)

    def inform_host_present(self) -> None:
        pass

    def begin_task(self, address: int) -> int:
        return 0

    def execute_task(self, address: int, timeout: int = 0) -> int:
        return 0

    def abort_task(self, address: int) -> int:
        return 0

    def task_present(self, address: int) -> tuple[bool, int]:
        return False, 0

    def shutdown_tasks(self) -> None:
        pass

    def peek_byte(self, address: int) -> int:
        return int(self._lib.PeekByte(int(address)))

    def peek_word(self, address: int) -> int:
        return int(self._lib.PeekWord(int(address)))

    def peek_smallint(self, address: int) -> int:
        return int(self._lib.PeekSmallInt(int(address)))

    def peek_longint(self, address: int) -> int:
        return int(self._lib.PeekLongint(int(address)))

    def peek_single(self, address: int) -> float:
        return float(self._lib.PeekSingle(int(address)))

    def peek_double(self, address: int) -> float:
        return float(self._lib.PeekDouble(int(address)))

    def get_string(self, address: int) -> str:
        buf = ctypes.create_string_buffer(STRING_BUFFER_CHARS)
        self._lib.GetString(int(address), buf)
        return buf.value.decode("utf-8", errors="replace")

    def batch_peek_words(self, addresses: list[int]) -> list[int]:
        return [self.peek_word(addr) for addr in addresses]

    def poke_byte(self, address: int, value: int) -> None:
        self._lib.PokeByte(int(address), int(value) & 0xFF)

    def poke_word(self, address: int, value: int) -> None:
        self._lib.PokeWord(int(address), int(value) & 0xFFFF)

    def poke_smallint(self, address: int, value: int) -> None:
        self._lib.PokeSmallInt(int(address), int(value))

    def poke_longint(self, address: int, value: int) -> None:
        self._lib.PokeLongint(int(address), int(value))

    def poke_single(self, address: int, value: float) -> None:
        self._lib.PokeSingle(int(address), float(value))

    def poke_double(self, address: int, value: float) -> None:
        self._lib.PokeDouble(int(address), float(value))

    def set_string(self, address: int, value: str) -> None:
        self._lib.SetString(int(address), str(value).encode("utf-8"))

    def batch_poke_longint(self, items: list[tuple[int, int]]) -> int:
        for addr, value in items:
            self.poke_longint(addr, value)
        return len(items)

    def poll_mailboxes(self) -> list[dict[str, Any]]:
        return []

    def ack_mailbox(self, bit: int, mb_base: int, **_kwargs: Any) -> None:
        pass


# ---------------------------------------------------------------------------
# 2. Direct In-Process 32-bit Windows ctypes Driver
# ---------------------------------------------------------------------------

class DirectCtypesMotionDll:
    """Loads 32-bit `MotionLib32.dll` directly in-process via `ctypes.WinDLL`."""

    def __init__(self) -> None:
        self._dll: Any = None
        self.dll_path: str = ""
        self.connected = False
        self.simulation = False
        self.layout: dict[str, int] = {}
        self._mailbox_offset = ARM32_MAILBOX_OFFSET

    def start(self) -> None:
        pass

    def close(self) -> None:
        if self.connected and self._dll is not None:
            try:
                self._dll.PortRelease()
            except Exception:
                pass
        self.connected = False
        self.simulation = False

    def __enter__(self) -> DirectCtypesMotionDll:
        self.start()
        return self

    def __exit__(self, _exc_type: Any, _exc: Any, _tb: Any) -> None:
        self.close()

    def load_dll(self, dll_path: str | Path) -> dict[str, Any]:
        resolved = Path(dll_path).resolve()
        if not resolved.is_file():
            raise FileNotFoundError(f"MotionLib32.dll not found: {resolved}")
        if hasattr(os, "add_dll_directory"):
            os.add_dll_directory(str(resolved.parent))
            if resolved.parent.parent.is_dir():
                os.add_dll_directory(str(resolved.parent.parent))
        dll = ctypes.WinDLL(str(resolved))

        dll.InitializeServoSystem.argtypes = [ctypes.c_int16, ctypes.c_int16, ctypes.POINTER(ctypes.c_int16)]
        dll.InitializeServoSystem.restype = None
        dll.ReportControllerIdentity.argtypes = []
        dll.ReportControllerIdentity.restype = ctypes.c_int32
        dll.PortRelease.argtypes = []
        dll.PortRelease.restype = None
        dll.InitializeCompiler.argtypes = []
        dll.InitializeCompiler.restype = None
        dll.Compile.argtypes = [
            ctypes.c_wchar_p, ctypes.c_wchar_p,
            ctypes.POINTER(ctypes.c_int16), ctypes.POINTER(ctypes.c_int16), ctypes.POINTER(ctypes.c_int16),
            ctypes.c_wchar_p,
        ]
        dll.Compile.restype = ctypes.c_int16
        dll.WriteOutSymbolTreeToCStringFilename.argtypes = [ctypes.c_wchar_p]
        dll.WriteOutSymbolTreeToCStringFilename.restype = None
        dll.VariableAddr.argtypes = [ctypes.c_wchar_p]
        dll.VariableAddr.restype = ctypes.c_int32
        dll.TaskAddr.argtypes = [ctypes.c_wchar_p]
        dll.TaskAddr.restype = ctypes.c_int32
        dll.LinkUpControlAtName.argtypes = [ctypes.c_wchar_p, ctypes.c_int32]
        dll.LinkUpControlAtName.restype = None
        dll.InformDLLThatHostIsPresent.argtypes = []
        dll.InformDLLThatHostIsPresent.restype = None
        dll.BeginTask.argtypes = [ctypes.c_int32, ctypes.POINTER(ctypes.c_int16)]
        dll.BeginTask.restype = None
        dll.ExecuteTask.argtypes = [ctypes.c_int32, ctypes.c_int32, ctypes.POINTER(ctypes.c_int16)]
        dll.ExecuteTask.restype = None
        dll.AbortTask.argtypes = [ctypes.c_int32, ctypes.POINTER(ctypes.c_int16)]
        dll.AbortTask.restype = None
        dll.TaskPresent.argtypes = [ctypes.c_int32, ctypes.POINTER(ctypes.c_int16)]
        dll.TaskPresent.restype = ctypes.c_ubyte
        dll.ShutdownTasks.argtypes = []
        dll.ShutdownTasks.restype = None
        for export_name in ("MailboxStatus1", "MailboxStatus2", "MailboxReset1", "MailboxReset2", "Task1", "Task2"):
            getattr(dll, export_name).argtypes = []
            getattr(dll, export_name).restype = ctypes.c_int32
        dll.PeekByte.argtypes, dll.PeekByte.restype = [ctypes.c_int32], ctypes.c_ubyte
        dll.PeekWord.argtypes, dll.PeekWord.restype = [ctypes.c_int32], ctypes.c_uint16
        dll.PeekSmallInt.argtypes, dll.PeekSmallInt.restype = [ctypes.c_int32], ctypes.c_int16
        dll.PeekLongint.argtypes, dll.PeekLongint.restype = [ctypes.c_int32], ctypes.c_int32
        dll.PeekSingle.argtypes, dll.PeekSingle.restype = [ctypes.c_int32], ctypes.c_float
        dll.PeekDouble.argtypes, dll.PeekDouble.restype = [ctypes.c_int32], ctypes.c_double
        dll.PokeByte.argtypes, dll.PokeByte.restype = [ctypes.c_int32, ctypes.c_ubyte], None
        dll.PokeWord.argtypes, dll.PokeWord.restype = [ctypes.c_int32, ctypes.c_uint16], None
        dll.PokeSmallInt.argtypes, dll.PokeSmallInt.restype = [ctypes.c_int32, ctypes.c_int16], None
        dll.PokeLongint.argtypes, dll.PokeLongint.restype = [ctypes.c_int32, ctypes.c_int32], None
        dll.PokeSingle.argtypes, dll.PokeSingle.restype = [ctypes.c_int32, ctypes.c_float], None
        dll.PokeDouble.argtypes, dll.PokeDouble.restype = [ctypes.c_int32, ctypes.c_double], None
        dll.GetString.argtypes, dll.GetString.restype = [ctypes.c_int32, ctypes.c_wchar_p], None
        dll.SetString.argtypes, dll.SetString.restype = [ctypes.c_int32, ctypes.c_wchar_p], None

        self._dll = dll
        self.dll_path = str(resolved)
        self._mailbox_offset = IMC16_MAILBOX_OFFSET if "for_imc" in str(resolved).lower() else ARM32_MAILBOX_OFFSET
        return {"ok": True, "dll_path": str(resolved), "mode": "ctypes", "mailbox_offset": self._mailbox_offset}

    def _refresh_layout(self) -> None:
        task1 = int(self._dll.Task1())
        task2 = int(self._dll.Task2())
        self.layout = {
            "task1": task1,
            "task_stride": task2 - task1,
            "mb_status1": int(self._dll.MailboxStatus1()),
            "mb_status2": int(self._dll.MailboxStatus2()),
            "mb_reset1": int(self._dll.MailboxReset1()),
            "mb_reset2": int(self._dll.MailboxReset2()),
            "mb_offset": self._mailbox_offset,
        }

    def connect(self, port: int = 0, simulation: bool = False) -> dict[str, Any]:
        err1 = ctypes.c_int16(0)
        identity = 0
        if simulation:
            self._dll.InitializeServoSystem(int(port), SERVO_INIT_SIMULATION, ctypes.byref(err1))
            self.simulation = True
            self.connected = True
        else:
            self._dll.InitializeServoSystem(int(port), SERVO_INIT_OPEN_PORT, ctypes.byref(err1))
            if err1.value == SERVO_ERR_NO_HARDWARE:
                self.simulation = True
                self.connected = True
            elif err1.value != 0:
                raise MotionDllError(f"InitializeServoSystem(0x55AA) failed with error {err1.value}")
            else:
                identity = int(self._dll.ReportControllerIdentity())
                err2 = ctypes.c_int16(0)
                self._dll.InitializeServoSystem(int(port), SERVO_INIT_READ_VECTORS, ctypes.byref(err2))
                if err2.value not in (0, SERVO_ERR_NO_HARDWARE):
                    raise MotionDllError(f"InitializeServoSystem(0x55AB) failed with error {err2.value}")
                self.simulation = err2.value == SERVO_ERR_NO_HARDWARE
                self.connected = True
        self._refresh_layout()
        return {"ok": True, "err": err1.value, "identity": identity, "simulation": self.simulation, **self.layout}

    def disconnect(self) -> None:
        self.close()

    def initialize_compiler(self) -> None:
        self._dll.InitializeCompiler()

    def compile(self, source_path: str | Path, working_dir: str | Path | None = None) -> dict[str, Any]:
        prev_dir = os.getcwd()
        if working_dir and Path(working_dir).is_dir():
            os.chdir(working_dir)
        try:
            err_file = ctypes.create_unicode_buffer(COMPILE_ERROR_BUFFER_CHARS)
            err_msg = ctypes.create_unicode_buffer(COMPILE_ERROR_BUFFER_CHARS)
            err_line, err_col, err_code = ctypes.c_int16(0), ctypes.c_int16(0), ctypes.c_int16(0)
            rc = int(self._dll.Compile(str(source_path), err_file, ctypes.byref(err_line), ctypes.byref(err_col), ctypes.byref(err_code), err_msg))
            return {
                "success": rc != 0, "ret": rc,
                "err_file": err_file.value, "err_line": err_line.value,
                "err_col": err_col.value, "err_code": err_code.value, "err_msg": err_msg.value,
            }
        finally:
            os.chdir(prev_dir)

    def save_symbol_table_mark(self, mark: int = 2) -> None:
        if hasattr(self._dll, "MakeSymbolTableMark"):
            self._dll.MakeSymbolTableMark(int(mark))

    def restore_symbol_table_mark(self, mark: int = 2) -> None:
        if hasattr(self._dll, "ReleaseSymbolTableToMark"):
            self._dll.ReleaseSymbolTableToMark(int(mark))

    def write_symbol_tree(self, out_path: str | Path) -> None:
        self._dll.WriteOutSymbolTreeToCStringFilename(str(out_path))

    def write_assembly_listing(self, out_path: str | Path) -> None:
        if hasattr(self._dll, "WriteOutAssemblyToCStringFilename"):
            self._dll.WriteOutAssemblyToCStringFilename(str(out_path))

    def write_object_code(self, out_path: str | Path) -> None:
        if hasattr(self._dll, "WriteOutObjectCodeToCStringFilename"):
            self._dll.WriteOutObjectCodeToCStringFilename(str(out_path))

    def get_variable_address(self, symbol_name: str) -> int:
        return int(self._dll.VariableAddr(symbol_name))

    def get_task_address(self, symbol_name: str) -> int:
        return int(self._dll.TaskAddr(symbol_name))

    # Backwards-compatible aliases matching MotionBridgeClient
    variable_addr = get_variable_address
    task_addr = get_task_address
    make_symtab_mark = save_symbol_table_mark
    release_symtab_mark = restore_symbol_table_mark
    write_assembly = write_assembly_listing

    def batch_query_symbols(self, variables: list[str], tasks: list[str]) -> tuple[dict[str, int], dict[str, int]]:
        return (
            {name: self.get_variable_address(name) for name in variables},
            {name: self.get_task_address(name) for name in tasks},
        )

    def link_control_name(self, name: str, handle: int) -> None:
        self._dll.LinkUpControlAtName(name, int(handle))

    def inform_host_present(self) -> None:
        self._dll.InformDLLThatHostIsPresent()

    def begin_task(self, address: int) -> int:
        esc = ctypes.c_int16(0)
        self._dll.BeginTask(int(address), ctypes.byref(esc))
        return int(esc.value)

    def execute_task(self, address: int, timeout: int = 0) -> int:
        esc = ctypes.c_int16(0)
        self._dll.ExecuteTask(int(address), int(timeout), ctypes.byref(esc))
        return int(esc.value)

    def abort_task(self, address: int) -> int:
        esc = ctypes.c_int16(0)
        self._dll.AbortTask(int(address), ctypes.byref(esc))
        return int(esc.value)

    def task_present(self, address: int) -> tuple[bool, int]:
        esc = ctypes.c_int16(0)
        return bool(self._dll.TaskPresent(int(address), ctypes.byref(esc))), int(esc.value)

    def shutdown_tasks(self) -> None:
        self._dll.ShutdownTasks()

    def peek_byte(self, address: int) -> int:
        return int(self._dll.PeekByte(int(address)))

    def peek_word(self, address: int) -> int:
        return int(self._dll.PeekWord(int(address)))

    def peek_smallint(self, address: int) -> int:
        return int(self._dll.PeekSmallInt(int(address)))

    def peek_longint(self, address: int) -> int:
        return int(self._dll.PeekLongint(int(address)))

    def peek_single(self, address: int) -> float:
        return float(self._dll.PeekSingle(int(address)))

    def peek_double(self, address: int) -> float:
        return float(self._dll.PeekDouble(int(address)))

    def get_string(self, address: int) -> str:
        buf = ctypes.create_unicode_buffer(STRING_BUFFER_CHARS)
        self._dll.GetString(int(address), buf)
        return buf.value

    def batch_peek_words(self, addresses: list[int]) -> list[int]:
        return [self.peek_word(addr) for addr in addresses]

    def poke_byte(self, address: int, value: int) -> None:
        self._dll.PokeByte(int(address), int(value) & 0xFF)

    def poke_word(self, address: int, value: int) -> None:
        self._dll.PokeWord(int(address), int(value) & 0xFFFF)

    def poke_smallint(self, address: int, value: int) -> None:
        self._dll.PokeSmallInt(int(address), int(value))

    def poke_longint(self, address: int, value: int) -> None:
        self._dll.PokeLongint(int(address), int(value))

    def poke_single(self, address: int, value: float) -> None:
        self._dll.PokeSingle(int(address), float(value))

    def poke_double(self, address: int, value: float) -> None:
        self._dll.PokeDouble(int(address), float(value))

    def set_string(self, address: int, value: str) -> None:
        self._dll.SetString(int(address), str(value))

    def batch_poke_longint(self, items: list[tuple[int, int]]) -> int:
        for addr, value in items:
            self.poke_longint(addr, value)
        return len(items)

    def _read_active_mailbox_entry(self, bit_index: int, task_base: int, mb_base: int) -> dict[str, Any]:
        opcode = self.peek_word(mb_base)
        entry: dict[str, Any] = {"bit": bit_index, "task_base": task_base, "mb_base": mb_base, "opcode": opcode}
        if opcode in OPCODES_IDLE_OR_NOOP:
            return entry
        entry["handle"] = self.peek_longint(mb_base + MB_OFFSET_HANDLE)
        if opcode in (OPCODE_WRITE, OPCODE_READ):
            io_flags = self.peek_word(mb_base + MB_OFFSET_IO_FLAGS)
            entry["flags"] = io_flags
            type_code = io_flags & TYPE_MASK
            if opcode == OPCODE_WRITE:
                if type_code == TYPE_LONGINT:
                    entry["val_i32"] = self.peek_longint(mb_base + MB_OFFSET_VALUE_32_64)
                elif type_code == TYPE_SMALLINT:
                    entry["val_i16"] = self.peek_smallint(mb_base + MB_OFFSET_ARG1)
                elif type_code == TYPE_BOOLEAN:
                    entry["val_u16"] = self.peek_word(mb_base + MB_OFFSET_ARG1)
                elif type_code == TYPE_STRING:
                    str_ptr = self.peek_longint(mb_base + MB_OFFSET_ARG1)
                    entry["str_ptr"] = str_ptr
                    entry["str_val"] = self.get_string(str_ptr)
                elif type_code == TYPE_SINGLE:
                    entry["val_f32"] = self.peek_single(mb_base + MB_OFFSET_VALUE_32_64)
                elif type_code == TYPE_DOUBLE:
                    entry["val_f64"] = self.peek_double(mb_base + MB_OFFSET_VALUE_32_64)
            else:
                entry["dst_ptr"] = self.peek_longint(mb_base + MB_OFFSET_ARG1)
        elif opcode == OPCODE_SET_DECIMAL_PLACE:
            entry["arg1_u16"] = self.peek_word(mb_base + MB_OFFSET_ARG1)
            entry["arg2_u16"] = self.peek_word(mb_base + MB_OFFSET_ARG2)
        elif opcode in OPCODES_SINGLE_U16_ARG:
            entry["arg1_u16"] = self.peek_word(mb_base + MB_OFFSET_ARG1)
            if opcode == OPCODE_UNHANDLED_ESCAPE:
                entry["task_proc_addr"] = self.peek_longint(task_base + TASK_OFFSET_PROC_ADDR)
        elif opcode in OPCODES_STRING_ARG:
            str_ptr = self.peek_longint(mb_base + MB_OFFSET_ARG1)
            entry["str_ptr"] = str_ptr
            entry["str_val"] = self.get_string(str_ptr)
        elif opcode in OPCODES_RGB_ARGS:
            entry["r"] = self.peek_word(mb_base + MB_OFFSET_ARG1)
            entry["g"] = self.peek_word(mb_base + MB_OFFSET_ARG2)
            entry["b"] = self.peek_word(mb_base + MB_OFFSET_ARG3)
        elif opcode in OPCODES_QUAD_FLOAT_ARGS:
            entry["x1"] = self.peek_single(mb_base + MB_OFFSET_FLOAT_X1)
            entry["y1"] = self.peek_single(mb_base + MB_OFFSET_FLOAT_Y1)
            entry["x2"] = self.peek_single(mb_base + MB_OFFSET_FLOAT_X2)
            entry["y2"] = self.peek_single(mb_base + MB_OFFSET_FLOAT_Y2)
        elif opcode in OPCODES_BITMAP_ARGS:
            entry["x1"] = self.peek_single(mb_base + MB_OFFSET_FLOAT_X1)
            entry["y1"] = self.peek_single(mb_base + MB_OFFSET_FLOAT_Y1)
            entry["x2"] = self.peek_single(mb_base + MB_OFFSET_FLOAT_X2)
            entry["y2"] = self.peek_single(mb_base + MB_OFFSET_FLOAT_Y2)
            str_ptr = self.peek_longint(mb_base + MB_OFFSET_BITMAP_PATH_PTR)
            entry["str_ptr"] = str_ptr
            entry["str_val"] = self.get_string(str_ptr)
        elif opcode == OPCODE_DRAW_TEXT:
            entry["x1"] = self.peek_single(mb_base + MB_OFFSET_FLOAT_X1)
            entry["y1"] = self.peek_single(mb_base + MB_OFFSET_FLOAT_Y1)
            str_ptr = self.peek_longint(mb_base + MB_OFFSET_ARG2)
            entry["str_ptr"] = str_ptr
            entry["str_val"] = self.get_string(str_ptr)
        elif opcode == OPCODE_SET_TEXT_HEIGHT:
            entry["height"] = self.peek_single(mb_base + MB_OFFSET_FLOAT_X1)
        return entry

    def poll_mailboxes(self) -> list[dict[str, Any]]:
        if not self.layout or self.layout.get("task_stride", 0) == 0:
            self._refresh_layout()
        mask1 = self.peek_longint(self.layout["mb_status1"]) & 0xFFFFFFFF
        mask2 = self.peek_longint(self.layout["mb_status2"]) & 0xFFFFFFFF
        if mask1 == 0 and mask2 == 0:
            return []
        task1 = self.layout["task1"]
        stride = self.layout["task_stride"]
        mb_offset = self.layout["mb_offset"]
        entries: list[dict[str, Any]] = []
        for bit_index in range(MAILBOX_SLOT_COUNT):
            active = bool(mask1 & (1 << bit_index)) if bit_index < 32 else bool(mask2 & (1 << (bit_index - 32)))
            if not active:
                continue
            task_base = task1 + bit_index * stride
            entries.append(self._read_active_mailbox_entry(bit_index, task_base, task_base + mb_offset))
        return entries

    def ack_mailbox(
        self, bit: int, mb_base: int, *,
        err_word: int | None = None, arg1_word: int | None = None, val_longint: int | None = None,
        dst_ptr: int | None = None, dst_type: str | None = None, dst_val: Any = None,
    ) -> None:
        if err_word is not None:
            self.poke_smallint(mb_base + MB_OFFSET_ERR_WORD, err_word)
        if arg1_word is not None:
            self.poke_word(mb_base + MB_OFFSET_ARG1, arg1_word)
        if val_longint is not None:
            self.poke_longint(mb_base + MB_OFFSET_VALUE_32_64, val_longint)
        if dst_ptr is not None and dst_type is not None:
            if dst_type == "longint":
                self.poke_longint(dst_ptr, int(dst_val))
            elif dst_type in ("smallint", "boolean"):
                self.poke_smallint(dst_ptr, int(dst_val))
            elif dst_type == "single":
                self.poke_single(dst_ptr, float(dst_val))
            elif dst_type == "double":
                self.poke_double(dst_ptr, float(dst_val))
            elif dst_type == "string":
                self.set_string(dst_ptr, str(dst_val))
        if bit < 32:
            self.poke_longint(self.layout["mb_reset1"], 1 << bit)
        else:
            self.poke_longint(self.layout["mb_reset2"], 1 << (bit - 32))


# ---------------------------------------------------------------------------
# 3. 64-bit Windows Python -> 32-bit MotionBridge32.exe JSON-RPC Client
# ---------------------------------------------------------------------------

class Bridge32MotionDll:
    """Thread-safe subprocess client speaking newline-delimited JSON to `MotionBridge32.exe`."""

    def __init__(self, bridge_exe: str | Path | None = None) -> None:
        self.bridge_exe = Path(bridge_exe) if bridge_exe else BRIDGE_EXE
        self._process: subprocess.Popen[str] | None = None
        self._lock = threading.Lock()
        self.connected = False
        self.simulation = False
        self.dll_path: str = ""
        self.layout: dict[str, int] = {}

    @property
    def is_running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def start(self) -> None:
        if self.is_running:
            return
        exe = ensure_bridge_exe(self.bridge_exe)
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self._process = subprocess.Popen(
            [str(exe)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", bufsize=1, creationflags=creation_flags,
        )

    def close(self) -> None:
        with self._lock:
            if self._process is not None:
                if self._process.poll() is None:
                    for cmd in ({"cmd": "disconnect"}, {"cmd": "quit"}):
                        try:
                            self._send_unlocked(cmd)
                        except Exception:
                            pass
                    try:
                        self._process.wait(timeout=2.0)
                    except Exception:
                        self._process.kill()
                self._process = None
            self.connected = False
            self.simulation = False

    def __enter__(self) -> Bridge32MotionDll:
        self.start()
        return self

    def __exit__(self, _exc_type: Any, _exc: Any, _tb: Any) -> None:
        self.close()

    def _send_unlocked(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not self.is_running or self._process is None or self._process.stdin is None or self._process.stdout is None:
            raise MotionDllError("MotionBridge32.exe is not running")
        self._process.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
        self._process.stdin.flush()
        line = self._process.stdout.readline()
        if not line:
            raise MotionDllError(f"MotionBridge32.exe exited unexpectedly (code={self._process.poll()})")
        response = json.loads(line)
        if not response.get("ok"):
            raise MotionDllError(response.get("error", "Unknown MotionBridge32 error"))
        return response

    def call(self, command: str, **params: Any) -> dict[str, Any]:
        with self._lock:
            if not self.is_running:
                self.start()
            return self._send_unlocked({"cmd": command, **params})

    def load_dll(self, dll_path: str | Path) -> dict[str, Any]:
        resp = self.call("load_dll", dll_path=str(dll_path))
        self.dll_path = str(dll_path)
        return resp

    def connect(self, port: int = 0, simulation: bool = False) -> dict[str, Any]:
        resp = self.call("connect", port=int(port), simulation=bool(simulation))
        self.connected = True
        self.simulation = bool(resp.get("simulation", simulation))
        self.layout = {
            k: int(resp.get(k, ARM32_MAILBOX_OFFSET if k == "mb_offset" else 0))
            for k in ("task1", "task_stride", "mb_status1", "mb_status2", "mb_reset1", "mb_reset2", "mb_offset")
        }
        return resp

    def disconnect(self) -> None:
        if self.is_running:
            self.call("disconnect")
        self.connected = False
        self.simulation = False

    def initialize_compiler(self) -> None:
        self.call("initialize_compiler")

    def compile(self, source_path: str | Path, working_dir: str | Path | None = None) -> dict[str, Any]:
        return self.call("compile", source_path=str(source_path), working_dir=str(working_dir) if working_dir else "")

    def save_symbol_table_mark(self, mark: int = 2) -> None:
        self.call("make_symtab_mark", mark=int(mark))

    def restore_symbol_table_mark(self, mark: int = 2) -> None:
        self.call("release_symtab_mark", mark=int(mark))

    def write_symbol_tree(self, out_path: str | Path) -> None:
        self.call("write_symbol_tree", path=str(out_path))

    def write_assembly_listing(self, out_path: str | Path) -> None:
        self.call("write_assembly", path=str(out_path))

    def write_object_code(self, out_path: str | Path) -> None:
        self.call("write_object_code", path=str(out_path))

    def get_variable_address(self, symbol_name: str) -> int:
        return int(self.call("variable_addr", name=symbol_name)["addr"])

    def get_task_address(self, symbol_name: str) -> int:
        return int(self.call("task_addr", name=symbol_name)["addr"])

    # Backwards-compatible aliases matching legacy MotionBridgeClient API
    variable_addr = get_variable_address
    task_addr = get_task_address
    make_symtab_mark = save_symbol_table_mark
    release_symtab_mark = restore_symbol_table_mark
    write_assembly = write_assembly_listing

    def batch_query_symbols(self, variables: list[str], tasks: list[str]) -> tuple[dict[str, int], dict[str, int]]:
        resp = self.call("batch_query_symbols", variables=variables, tasks=tasks)
        return (
            {k: int(v) for k, v in (resp.get("variables") or {}).items()},
            {k: int(v) for k, v in (resp.get("tasks") or {}).items()},
        )

    def link_control_name(self, name: str, handle: int) -> None:
        self.call("link_control_name", name=name, handle=int(handle))

    def inform_host_present(self) -> None:
        self.call("inform_host_present")

    def begin_task(self, address: int) -> int:
        return int(self.call("begin_task", addr=int(address))["escape_code"])

    def execute_task(self, address: int, timeout: int = 0) -> int:
        return int(self.call("execute_task", addr=int(address), timeout=int(timeout))["escape_code"])

    def abort_task(self, address: int) -> int:
        return int(self.call("abort_task", addr=int(address))["escape_code"])

    def task_present(self, address: int) -> tuple[bool, int]:
        resp = self.call("task_present", addr=int(address))
        return bool(resp["present"]), int(resp["escape_code"])

    def shutdown_tasks(self) -> None:
        self.call("shutdown_tasks")

    def peek_byte(self, address: int) -> int:
        return int(self.call("peek_byte", addr=int(address))["value"])

    def peek_word(self, address: int) -> int:
        return int(self.call("peek_word", addr=int(address))["value"])

    def peek_smallint(self, address: int) -> int:
        return int(self.call("peek_smallint", addr=int(address))["value"])

    def peek_longint(self, address: int) -> int:
        return int(self.call("peek_longint", addr=int(address))["value"])

    def peek_single(self, address: int) -> float:
        return float(self.call("peek_single", addr=int(address))["value"])

    def peek_double(self, address: int) -> float:
        return float(self.call("peek_double", addr=int(address))["value"])

    def get_string(self, address: int) -> str:
        return str(self.call("get_string", addr=int(address))["value"])

    def batch_peek_words(self, addresses: list[int]) -> list[int]:
        return [int(v) for v in self.call("batch_peek_words", addrs=[int(a) for a in addresses])["values"]]

    def poke_byte(self, address: int, value: int) -> None:
        self.call("poke_byte", addr=int(address), value=int(value))

    def poke_word(self, address: int, value: int) -> None:
        self.call("poke_word", addr=int(address), value=int(value))

    def poke_smallint(self, address: int, value: int) -> None:
        self.call("poke_smallint", addr=int(address), value=int(value))

    def poke_longint(self, address: int, value: int) -> None:
        self.call("poke_longint", addr=int(address), value=int(value))

    def poke_single(self, address: int, value: float) -> None:
        self.call("poke_single", addr=int(address), value=float(value))

    def poke_double(self, address: int, value: float) -> None:
        self.call("poke_double", addr=int(address), value=float(value))

    def set_string(self, address: int, value: str) -> None:
        self.call("set_string", addr=int(address), value=str(value))

    def batch_poke_longint(self, items: list[tuple[int, int]]) -> int:
        payload = [{"addr": int(a), "value": int(v)} for a, v in items]
        return int(self.call("batch_poke_longint", items=payload)["count"])

    def poll_mailboxes(self) -> list[dict[str, Any]]:
        return list(self.call("poll_mailboxes").get("items") or [])

    def ack_mailbox(
        self, bit: int, mb_base: int, *,
        err_word: int | None = None, arg1_word: int | None = None, val_longint: int | None = None,
        dst_ptr: int | None = None, dst_type: str | None = None, dst_val: Any = None,
    ) -> None:
        params: dict[str, Any] = {"bit": int(bit), "mb_base": int(mb_base)}
        if err_word is not None:
            params["err_word"] = int(err_word)
        if arg1_word is not None:
            params["arg1_word"] = int(arg1_word)
        if val_longint is not None:
            params["val_longint"] = int(val_longint)
        if dst_ptr is not None and dst_type is not None:
            params["dst_ptr"] = int(dst_ptr)
            params["dst_type"] = dst_type
            params["dst_val"] = dst_val
        self.call("ack_mailbox", **params)


# ---------------------------------------------------------------------------
# 4. In-Memory Mock Driver for Offline Hardware Tests
# ---------------------------------------------------------------------------

class MockMotionDll:
    """Byte-accurate in-memory controller RAM + task + mailbox mock."""

    def __init__(self, identity: int = 0x0230) -> None:
        self.identity = identity
        self.connected = False
        self.simulation = False
        self.dll_path = "<mock>"
        self.host_present = False
        self.init_compiler_call_count = 0
        self.compile_call_count = 0

        self._memory: dict[int, int] = {}
        self.memory_longint: dict[int, int] = {}
        self.memory_values: dict[int, Any] = {}
        self.strings: dict[int, str] = {}
        self.variables: dict[str, int] = {}
        self.tasks: dict[str, int] = {}
        self.running_tasks: set[int] = set()
        self.started_tasks: list[int] = []
        self.aborted_tasks: list[int] = []
        self.pending_mailboxes: list[dict[str, Any]] = []
        self.acked_mailboxes: list[dict[str, Any]] = []
        self.layout: dict[str, int] = {
            "task1": 0x20001000, "task_stride": 0x9E4,
            "mb_status1": 0x20000100, "mb_status2": 0x20000104,
            "mb_reset1": 0x20000108, "mb_reset2": 0x2000010C,
            "mb_offset": ARM32_MAILBOX_OFFSET,
        }

    def _write_bytes(self, address: int, raw: bytes) -> None:
        for offset, byte_val in enumerate(raw):
            self._memory[int(address) + offset] = byte_val

    def _read_bytes(self, address: int, count: int) -> bytes:
        return bytes(self._memory.get(int(address) + offset, 0) for offset in range(count))

    def start(self) -> None:
        pass

    def close(self) -> None:
        self.connected = False

    def __enter__(self) -> Any:
        self.start()
        return self

    def __exit__(self, _exc_type: Any, _exc: Any, _tb: Any) -> None:
        self.close()

    def load_dll(self, dll_path: str | Path) -> dict[str, Any]:
        self.dll_path = str(dll_path)
        return {"ok": True, "dll_path": self.dll_path}

    def connect(self, port: int = 0, simulation: bool = False) -> dict[str, Any]:
        self.connected = True
        self.simulation = bool(simulation)
        return {"ok": True, "err": 0, "identity": self.identity, "simulation": self.simulation, **self.layout}

    def disconnect(self) -> None:
        self.connected = False

    def initialize_compiler(self) -> None:
        self.init_compiler_call_count += 1

    def compile(self, source_path: str | Path, working_dir: str | Path | None = None) -> dict[str, Any]:
        self.compile_call_count += 1
        return {"success": True, "ret": -1, "err_file": "", "err_line": 0, "err_col": 0, "err_code": 0, "err_msg": ""}

    def save_symbol_table_mark(self, mark: int = 2) -> None:
        pass

    def restore_symbol_table_mark(self, mark: int = 2) -> None:
        pass

    def write_symbol_tree(self, out_path: str | Path) -> None:
        Path(out_path).write_text("Project Symbol Tree\n", encoding="utf-8")

    def write_assembly_listing(self, out_path: str | Path) -> None:
        Path(out_path).write_text("; Mock assembly listing\n", encoding="utf-8")

    def write_object_code(self, out_path: str | Path) -> None:
        Path(out_path).write_bytes(b"")

    def get_variable_address(self, symbol_name: str) -> int:
        return int(self.variables.get(symbol_name.upper(), 0))

    def get_task_address(self, symbol_name: str) -> int:
        return int(self.tasks.get(symbol_name.upper(), 0))

    # Backwards-compatible aliases matching MotionBridgeClient
    variable_addr = get_variable_address
    task_addr = get_task_address
    make_symtab_mark = save_symbol_table_mark
    release_symtab_mark = restore_symbol_table_mark
    write_assembly = write_assembly_listing

    def batch_query_symbols(self, variables: list[str], tasks: list[str]) -> tuple[dict[str, int], dict[str, int]]:
        return (
            {name: self.get_variable_address(name) for name in variables},
            {name: self.get_task_address(name) for name in tasks},
        )

    def link_control_name(self, name: str, handle: int) -> None:
        addr = self.get_variable_address(name)
        if addr:
            self.poke_longint(addr, handle)

    def inform_host_present(self) -> None:
        self.host_present = True

    def begin_task(self, address: int) -> int:
        task_addr = int(address)
        self.started_tasks.append(task_addr)
        self.running_tasks.add(task_addr)
        return 0

    def execute_task(self, address: int, timeout: int = 0) -> int:
        self.started_tasks.append(int(address))
        return 0

    def abort_task(self, address: int) -> int:
        task_addr = int(address)
        self.aborted_tasks.append(task_addr)
        self.running_tasks.discard(task_addr)
        return 0

    def task_present(self, address: int) -> tuple[bool, int]:
        return int(address) in self.running_tasks, 0

    def shutdown_tasks(self) -> None:
        self.aborted_tasks.extend(self.running_tasks)
        self.running_tasks.clear()

    def poke_byte(self, address: int, value: int) -> None:
        val = int(value) & 0xFF
        self._memory[int(address)] = val
        self.memory_values[int(address)] = val

    def peek_byte(self, address: int) -> int:
        return int(self._memory.get(int(address), 0))

    def poke_word(self, address: int, value: int) -> None:
        val = int(value) & 0xFFFF
        self._write_bytes(address, struct.pack("<H", val))
        self.memory_values[int(address)] = val

    def peek_word(self, address: int) -> int:
        return int(struct.unpack("<H", self._read_bytes(address, 2))[0])

    def poke_smallint(self, address: int, value: int) -> None:
        val = int(value)
        self._write_bytes(address, struct.pack("<h", val))
        self.memory_values[int(address)] = val

    def peek_smallint(self, address: int) -> int:
        return int(struct.unpack("<h", self._read_bytes(address, 2))[0])

    def poke_longint(self, address: int, value: int) -> None:
        val = int(value)
        self._write_bytes(address, struct.pack("<i", val))
        self.memory_longint[int(address)] = val
        self.memory_values[int(address)] = val

    def peek_longint(self, address: int) -> int:
        return int(struct.unpack("<i", self._read_bytes(address, 4))[0])

    def poke_single(self, address: int, value: float) -> None:
        val = float(value)
        self._write_bytes(address, struct.pack("<f", val))
        self.memory_values[int(address)] = val

    def peek_single(self, address: int) -> float:
        return float(struct.unpack("<f", self._read_bytes(address, 4))[0])

    def poke_double(self, address: int, value: float) -> None:
        val = float(value)
        self._write_bytes(address, struct.pack("<d", val))
        self.memory_values[int(address)] = val

    def peek_double(self, address: int) -> float:
        return float(struct.unpack("<d", self._read_bytes(address, 8))[0])

    def set_string(self, address: int, value: str) -> None:
        self.strings[int(address)] = str(value)

    def get_string(self, address: int) -> str:
        return self.strings.get(int(address), "")

    def batch_peek_words(self, addresses: list[int]) -> list[int]:
        return [self.peek_word(a) for a in addresses]

    def batch_poke_longint(self, items: list[tuple[int, int]]) -> int:
        for addr, val in items:
            self.poke_longint(addr, val)
        return len(items)

    def enqueue_mailbox(self, item: dict[str, Any]) -> None:
        self.pending_mailboxes.append(item)

    def poll_mailboxes(self) -> list[dict[str, Any]]:
        items = list(self.pending_mailboxes)
        self.pending_mailboxes.clear()
        return items

    def ack_mailbox(
        self, bit: int, mb_base: int, *,
        err_word: int | None = None, arg1_word: int | None = None, val_longint: int | None = None,
        dst_ptr: int | None = None, dst_type: str | None = None, dst_val: Any = None,
    ) -> None:
        record: dict[str, Any] = {"bit": bit, "mb_base": mb_base}
        if err_word is not None:
            record["err_word"] = err_word
        if arg1_word is not None:
            record["arg1_word"] = arg1_word
        if val_longint is not None:
            record["val_longint"] = val_longint
        if dst_ptr is not None and dst_type is not None:
            record.update(dst_ptr=dst_ptr, dst_type=dst_type, dst_val=dst_val)
            if dst_type == "string":
                self.set_string(dst_ptr, str(dst_val))
            elif dst_type == "longint":
                self.poke_longint(dst_ptr, int(dst_val))
            elif dst_type in ("smallint", "boolean"):
                self.poke_smallint(dst_ptr, int(dst_val))
            elif dst_type == "single":
                self.poke_single(dst_ptr, float(dst_val))
            elif dst_type == "double":
                self.poke_double(dst_ptr, float(dst_val))
        self.acked_mailboxes.append(record)


# Backwards-compatible aliases for `ui_host.bridge_client`
MotionBridgeClient = Bridge32MotionDll
MockMotionBridge = MockMotionDll
find_motion_dll = resolve_motion_dll_path
