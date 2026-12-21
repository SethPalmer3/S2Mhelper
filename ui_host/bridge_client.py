"""Subprocess JSON-RPC client for 32-bit MotionBridge32.exe + MockMotionBridge for offline/tests."""
from __future__ import annotations

import json
import subprocess
import threading
from pathlib import Path
from typing import Any


class MotionBridgeError(RuntimeError):
    """Raised when MotionBridge32.exe reports an error or terminates unexpectedly."""


class MotionBridgeClient:
    """Thread-safe IPC client speaking newline-delimited JSON to MotionBridge32.exe (x86)."""

    def __init__(self, bridge_exe: str | Path | None = None) -> None:
        if bridge_exe is None:
            bridge_exe = Path(__file__).resolve().parent / "MotionBridge32.exe"
        self.bridge_exe = Path(bridge_exe)
        self._proc: subprocess.Popen[str] | None = None
        self._lock = threading.Lock()
        self.connected = False
        self.simulation = False
        self.dll_path: str = ""
        self.layout: dict[str, int] = {}

    @property
    def is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def start(self) -> None:
        if self.is_running:
            return
        if not self.bridge_exe.is_file():
            raise FileNotFoundError(
                f"MotionBridge32.exe not found at {self.bridge_exe}. "
                f"Run build_bridge.ps1 to compile it."
            )
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self._proc = subprocess.Popen(
            [str(self.bridge_exe)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            bufsize=1,
            creationflags=creationflags,
        )

    def close(self) -> None:
        with self._lock:
            if self._proc is not None:
                if self._proc.poll() is None:
                    try:
                        self._send_unlocked({"cmd": "disconnect"})
                    except Exception:
                        pass
                    try:
                        self._send_unlocked({"cmd": "quit"})
                    except Exception:
                        pass
                    try:
                        self._proc.wait(timeout=2.0)
                    except Exception:
                        self._proc.kill()
                self._proc = None
            self.connected = False
            self.simulation = False

    def __enter__(self) -> MotionBridgeClient:
        self.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def _send_unlocked(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not self.is_running or self._proc is None or self._proc.stdin is None or self._proc.stdout is None:
            raise MotionBridgeError("MotionBridge32.exe is not running")
        line = json.dumps(payload, ensure_ascii=False)
        try:
            self._proc.stdin.write(line + "\n")
            self._proc.stdin.flush()
            resp_line = self._proc.stdout.readline()
        except OSError as exc:
            raise MotionBridgeError(f"IPC error communicating with MotionBridge32.exe: {exc}") from exc
        if not resp_line:
            stderr_text = ""
            if self._proc.stderr is not None:
                try:
                    stderr_text = self._proc.stderr.read()
                except Exception:
                    pass
            raise MotionBridgeError(
                f"MotionBridge32.exe exited unexpectedly (code={self._proc.poll()}). {stderr_text}".strip()
            )
        resp = json.loads(resp_line)
        if not resp.get("ok"):
            raise MotionBridgeError(resp.get("error", "Unknown MotionBridge32 error"))
        return resp

    def call(self, cmd: str, **kwargs: Any) -> dict[str, Any]:
        with self._lock:
            if not self.is_running:
                self.start()
            payload = {"cmd": cmd, **kwargs}
            return self._send_unlocked(payload)

    # --- High-level API ---

    def ping(self) -> dict[str, Any]:
        return self.call("ping")

    def load_dll(self, dll_path: str | Path) -> dict[str, Any]:
        res = self.call("load_dll", dll_path=str(dll_path))
        self.dll_path = str(dll_path)
        return res

    def connect(self, port: int = 0, simulation: bool = False) -> dict[str, Any]:
        res = self.call("connect", port=int(port), simulation=bool(simulation))
        self.connected = True
        self.simulation = bool(res.get("simulation", simulation))
        self.layout = {
            "task1": int(res.get("task1", 0)),
            "task_stride": int(res.get("task_stride", 0)),
            "mb_status1": int(res.get("mb_status1", 0)),
            "mb_status2": int(res.get("mb_status2", 0)),
            "mb_reset1": int(res.get("mb_reset1", 0)),
            "mb_reset2": int(res.get("mb_reset2", 0)),
            "mb_offset": int(res.get("mb_offset", 0x934)),
        }
        return res

    def disconnect(self) -> None:
        if self.is_running:
            self.call("disconnect")
        self.connected = False
        self.simulation = False

    def initialize_compiler(self) -> None:
        self.call("initialize_compiler")

    def compile(self, source_path: str | Path, working_dir: str | Path | None = None) -> dict[str, Any]:
        return self.call(
            "compile",
            source_path=str(source_path),
            working_dir=str(working_dir) if working_dir else "",
        )

    def make_symtab_mark(self, mark: int = 2) -> None:
        self.call("make_symtab_mark", mark=int(mark))

    def release_symtab_mark(self, mark: int = 2) -> None:
        self.call("release_symtab_mark", mark=int(mark))

    def write_symbol_tree(self, out_path: str | Path) -> None:
        self.call("write_symbol_tree", path=str(out_path))

    def variable_addr(self, name: str) -> int:
        return int(self.call("variable_addr", name=name)["addr"])

    def task_addr(self, name: str) -> int:
        return int(self.call("task_addr", name=name)["addr"])

    def batch_query_symbols(
        self, variables: list[str], tasks: list[str]
    ) -> tuple[dict[str, int], dict[str, int]]:
        res = self.call("batch_query_symbols", variables=variables, tasks=tasks)
        vmap = {k: int(v) for k, v in (res.get("variables") or {}).items()}
        tmap = {k: int(v) for k, v in (res.get("tasks") or {}).items()}
        return vmap, tmap

    def link_control_name(self, name: str, handle: int) -> None:
        self.call("link_control_name", name=name, handle=int(handle))

    def inform_host_present(self) -> None:
        self.call("inform_host_present")

    def begin_task(self, addr: int) -> int:
        return int(self.call("begin_task", addr=int(addr))["escape_code"])

    def execute_task(self, addr: int, timeout: int = 0) -> int:
        return int(self.call("execute_task", addr=int(addr), timeout=int(timeout))["escape_code"])

    def abort_task(self, addr: int) -> int:
        return int(self.call("abort_task", addr=int(addr))["escape_code"])

    def task_present(self, addr: int) -> tuple[bool, int]:
        res = self.call("task_present", addr=int(addr))
        return bool(res["present"]), int(res["escape_code"])

    def shutdown_tasks(self) -> None:
        self.call("shutdown_tasks")

    def peek_byte(self, addr: int) -> int:
        return int(self.call("peek_byte", addr=int(addr))["value"])

    def peek_word(self, addr: int) -> int:
        return int(self.call("peek_word", addr=int(addr))["value"])

    def peek_smallint(self, addr: int) -> int:
        return int(self.call("peek_smallint", addr=int(addr))["value"])

    def peek_longint(self, addr: int) -> int:
        return int(self.call("peek_longint", addr=int(addr))["value"])

    def peek_single(self, addr: int) -> float:
        return float(self.call("peek_single", addr=int(addr))["value"])

    def peek_double(self, addr: int) -> float:
        return float(self.call("peek_double", addr=int(addr))["value"])

    def get_string(self, addr: int) -> str:
        return str(self.call("get_string", addr=int(addr))["value"])

    def poke_byte(self, addr: int, value: int) -> None:
        self.call("poke_byte", addr=int(addr), value=int(value))

    def poke_word(self, addr: int, value: int) -> None:
        self.call("poke_word", addr=int(addr), value=int(value))

    def poke_smallint(self, addr: int, value: int) -> None:
        self.call("poke_smallint", addr=int(addr), value=int(value))

    def poke_longint(self, addr: int, value: int) -> None:
        self.call("poke_longint", addr=int(addr), value=int(value))

    def poke_single(self, addr: int, value: float) -> None:
        self.call("poke_single", addr=int(addr), value=float(value))

    def poke_double(self, addr: int, value: float) -> None:
        self.call("poke_double", addr=int(addr), value=float(value))

    def set_string(self, addr: int, value: str) -> None:
        self.call("set_string", addr=int(addr), value=str(value))

    def batch_poke_longint(self, items: list[tuple[int, int]]) -> int:
        payload = [{"addr": int(a), "value": int(v)} for a, v in items]
        return int(self.call("batch_poke_longint", items=payload)["count"])

    def poll_mailboxes(self) -> list[dict[str, Any]]:
        res = self.call("poll_mailboxes")
        return list(res.get("items") or [])

    def ack_mailbox(
        self,
        bit: int,
        mb_base: int,
        *,
        err_word: int | None = None,
        arg1_word: int | None = None,
        val_longint: int | None = None,
        dst_ptr: int | None = None,
        dst_type: str | None = None,
        dst_val: Any = None,
    ) -> None:
        kwargs: dict[str, Any] = {"bit": int(bit), "mb_base": int(mb_base)}
        if err_word is not None:
            kwargs["err_word"] = int(err_word)
        if arg1_word is not None:
            kwargs["arg1_word"] = int(arg1_word)
        if val_longint is not None:
            kwargs["val_longint"] = int(val_longint)
        if dst_ptr is not None and dst_type is not None:
            kwargs["dst_ptr"] = int(dst_ptr)
            kwargs["dst_type"] = dst_type
            kwargs["dst_val"] = dst_val
        self.call("ack_mailbox", **kwargs)


class MockMotionBridge:
    """In-memory mock matching MotionBridgeClient's interface for Offline Mode & tests."""

    def __init__(self) -> None:
        self.connected = False
        self.simulation = True
        self.dll_path = "<mock>"
        self.host_present = False
        self.memory_longint: dict[int, int] = {}
        self.memory_values: dict[int, Any] = {}
        self.strings: dict[int, str] = {}
        self.started_tasks: list[int] = []
        self.aborted_tasks: list[int] = []
        self.pending_mailboxes: list[dict[str, Any]] = []
        self.acked_mailboxes: list[dict[str, Any]] = []
        self.variables: dict[str, int] = {}
        self.tasks: dict[str, int] = {}

    def start(self) -> None:
        pass

    def close(self) -> None:
        self.connected = False

    def load_dll(self, dll_path: str | Path) -> dict[str, Any]:
        self.dll_path = str(dll_path)
        return {"ok": True, "dll_path": self.dll_path, "exports_bound": 36}

    def connect(self, port: int = 0, simulation: bool = True) -> dict[str, Any]:
        self.connected = True
        self.simulation = True
        return {"ok": True, "err": 0, "identity": 0, "simulation": True}

    def disconnect(self) -> None:
        self.connected = False

    def inform_host_present(self) -> None:
        self.host_present = True

    def variable_addr(self, name: str) -> int:
        return self.variables.get(name.upper(), 0)

    def task_addr(self, name: str) -> int:
        return self.tasks.get(name.upper(), 0)

    def batch_query_symbols(
        self, variables: list[str], tasks: list[str]
    ) -> tuple[dict[str, int], dict[str, int]]:
        return (
            {v: self.variable_addr(v) for v in variables},
            {t: self.task_addr(t) for t in tasks},
        )

    def link_control_name(self, name: str, handle: int) -> None:
        addr = self.variable_addr(name)
        if addr:
            self.memory_longint[addr] = handle

    def begin_task(self, addr: int) -> int:
        self.started_tasks.append(int(addr))
        return 0

    def execute_task(self, addr: int, timeout: int = 0) -> int:
        self.started_tasks.append(int(addr))
        return 0

    def abort_task(self, addr: int) -> int:
        self.aborted_tasks.append(int(addr))
        return 0

    def task_present(self, addr: int) -> tuple[bool, int]:
        return (int(addr) in self.started_tasks and int(addr) not in self.aborted_tasks), 0

    def shutdown_tasks(self) -> None:
        self.aborted_tasks.extend(self.started_tasks)

    def poke_longint(self, addr: int, value: int) -> None:
        self.memory_longint[int(addr)] = int(value)
        self.memory_values[int(addr)] = int(value)

    def peek_longint(self, addr: int) -> int:
        return int(self.memory_longint.get(int(addr), 0))

    def batch_poke_longint(self, items: list[tuple[int, int]]) -> int:
        for addr, val in items:
            self.poke_longint(addr, val)
        return len(items)

    def get_string(self, addr: int) -> str:
        return self.strings.get(int(addr), "")

    def set_string(self, addr: int, value: str) -> None:
        self.strings[int(addr)] = str(value)

    def enqueue_mailbox(self, item: dict[str, Any]) -> None:
        self.pending_mailboxes.append(item)

    def poll_mailboxes(self) -> list[dict[str, Any]]:
        items = list(self.pending_mailboxes)
        self.pending_mailboxes.clear()
        return items

    def ack_mailbox(
        self,
        bit: int,
        mb_base: int,
        *,
        err_word: int | None = None,
        arg1_word: int | None = None,
        val_longint: int | None = None,
        dst_ptr: int | None = None,
        dst_type: str | None = None,
        dst_val: Any = None,
    ) -> None:
        rec: dict[str, Any] = {"bit": bit, "mb_base": mb_base}
        if err_word is not None:
            rec["err_word"] = err_word
        if arg1_word is not None:
            rec["arg1_word"] = arg1_word
        if val_longint is not None:
            rec["val_longint"] = val_longint
        if dst_ptr is not None and dst_type is not None:
            rec["dst_ptr"] = dst_ptr
            rec["dst_type"] = dst_type
            rec["dst_val"] = dst_val
            if dst_type == "string":
                self.strings[dst_ptr] = str(dst_val)
            else:
                self.memory_values[dst_ptr] = dst_val
        self.acked_mailboxes.append(rec)
