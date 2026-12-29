"""Deterministic cooperative multi-tasking RTOS scheduler mirroring Douloi Pascal.

Supports up to 64 concurrent task slots (`BeginTask`, `AbortTask`, `TaskPresent`,
`WaitForTaskToFinish`, `ShutdownTasks`, `Delay`, `Yield`, `Escape`, `EscapeCode`).
Tasks can be:
  - Plain synchronous Python functions (`def my_task(): ...`) — driven cleanly one step
    at a time using deterministic turn-baton `threading.Event` handoff.
  - Python generators yielding delay durations in milliseconds.
  - `async def` coroutines.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import inspect
import threading
from typing import Any, Callable, Generator

from ..models import EscapeError, set_active_runtime_provider


MAX_TASK_SLOTS = 64

_THREAD_LOCAL = threading.local()


class _TaskAbortedSignal(BaseException):
    """Internal control-flow signal raised inside a worker thread on AbortTask/ShutdownTasks."""


@dataclass
class TaskContext:
    """Execution context attached to the currently running cooperative task."""

    scheduler: TaskScheduler
    runtime: Any
    slot: TaskSlot
    last_escape_code: int = 0


def current_task_context() -> TaskContext | None:
    return getattr(_THREAD_LOCAL, "task_context", None)


def _get_active_runtime_for_thread() -> Any:
    ctx = current_task_context()
    return ctx.runtime if ctx is not None else None


# Ensure `models.get_active_runtime()` always resolves the current thread's runtime!
set_active_runtime_provider(_get_active_runtime_for_thread)


@dataclass
class TaskSlot:
    """One slot inside the 64-task cooperative RTOS scheduler."""

    slot_index: int
    name: str
    target_path: str
    wake_time_ms: float = 0.0
    state: str = "running"  # "running", "finished", "aborted", "error"
    last_escape_code: int = 0
    error_message: str = ""
    abort_requested: bool = False
    _thread: threading.Thread | None = field(default=None, repr=False)
    _run_event: threading.Event = field(default_factory=threading.Event, repr=False)
    _yield_event: threading.Event = field(default_factory=threading.Event, repr=False)
    _started: bool = field(default=False, repr=False)

    def pause_and_hand_back(self, delay_ms: float = 0.0) -> None:
        """Yield execution back to the scheduler tick loop."""
        ctx = current_task_context()
        if ctx is not None and delay_ms > 0.0:
            self.wake_time_ms = ctx.scheduler.sim_time_ms + float(delay_ms)
        self._run_event.clear()
        self._yield_event.set()
        self._run_event.wait()
        if self.abort_requested:
            raise _TaskAbortedSignal()


def _normalize_task_name(target: Any) -> str:
    if isinstance(target, str):
        return target
    if hasattr(target, "qualified_path"):
        return str(target.qualified_path)
    if callable(target):
        return str(getattr(target, "__qualname__", getattr(target, "__name__", "Task")))
    return str(target)


class TaskScheduler:
    """Deterministic single-tick cooperative RTOS scheduler (64 concurrent slots)."""

    def __init__(
        self,
        runtime: Any,
        *,
        max_slots: int = MAX_TASK_SLOTS,
        on_log: Callable[[str], None] | None = None,
    ) -> None:
        self.runtime = runtime
        self.max_slots = int(max_slots)
        self.on_log = on_log
        self.sim_time_ms: float = 0.0
        self.tick_count: int = 0
        self.slots: dict[int, TaskSlot] = {}

    def _log(self, message: str) -> None:
        if self.on_log:
            self.on_log(message)

    def _allocate_slot_index(self) -> int:
        for slot_index in range(self.max_slots):
            existing = self.slots.get(slot_index)
            if existing is None or existing.state != "running":
                return slot_index
        raise RuntimeError(f"All {self.max_slots} cooperative task slots are currently active")

    def spawn(
        self,
        target: Callable[..., Any] | Generator[float, None, None] | Any,
        *,
        name: str | None = None,
        args: tuple[Any, ...] = (),
        kwargs: dict[str, Any] | None = None,
    ) -> TaskSlot:
        """Launch a Python callable, generator, or coroutine as a concurrent RTOS task."""
        target_path = name or _normalize_task_name(target)
        slot_index = self._allocate_slot_index()
        slot = TaskSlot(
            slot_index=slot_index,
            name=target_path.rsplit(".", 1)[-1],
            target_path=target_path,
            wake_time_ms=self.sim_time_ms,
        )
        call_kwargs = dict(kwargs or {})

        def worker_main() -> None:
            ctx = TaskContext(scheduler=self, runtime=self.runtime, slot=slot)
            _THREAD_LOCAL.task_context = ctx
            try:
                slot._run_event.wait()
                if slot.abort_requested:
                    raise _TaskAbortedSignal()

                if inspect.isgenerator(target):
                    for wait_ms in target:
                        slot.pause_and_hand_back(float(wait_ms or 0.0))
                elif inspect.iscoroutinefunction(target):
                    self._drive_coroutine(target(*args, **call_kwargs), slot)
                elif inspect.iscoroutine(target):
                    self._drive_coroutine(target, slot)
                else:
                    result = target(*args, **call_kwargs)
                    if inspect.isgenerator(result):
                        for wait_ms in result:
                            slot.pause_and_hand_back(float(wait_ms or 0.0))
                    elif inspect.iscoroutine(result):
                        self._drive_coroutine(result, slot)
                slot.state = "finished"
            except _TaskAbortedSignal:
                slot.state = "aborted"
            except EscapeError as exc:
                slot.last_escape_code = exc.code
                slot.error_message = str(exc)
                slot.state = "error"
                self._log(f"Unhandled Escape({exc.code}) in task {slot.target_path}")
            except Exception as exc:
                slot.error_message = f"{type(exc).__name__}: {exc}"
                slot.state = "error"
                self._log(f"[Task ERROR] {slot.target_path}: {slot.error_message}")
            finally:
                _THREAD_LOCAL.task_context = None
                slot._run_event.clear()
                slot._yield_event.set()

        thread = threading.Thread(target=worker_main, name=f"s2m-task-{slot_index}-{slot.name}", daemon=True)
        slot._thread = thread
        self.slots[slot_index] = slot
        slot._started = True
        thread.start()
        return slot

    def _drive_coroutine(self, coro: Any, slot: TaskSlot) -> None:
        try:
            while True:
                yielded = coro.send(None)
                wait_ms = float(yielded) if isinstance(yielded, (int, float)) else 0.0
                slot.pause_and_hand_back(wait_ms)
        except StopIteration:
            return
        finally:
            try:
                coro.close()
            except Exception:
                pass

    def active_slots(self) -> list[TaskSlot]:
        return [slot for slot in self.slots.values() if slot.state == "running"]

    def is_present(self, target: Any) -> bool:
        target_upper = _normalize_task_name(target).upper()
        for slot in self.slots.values():
            if slot.state == "running" and (
                slot.target_path.upper() == target_upper or slot.name.upper() == target_upper
            ):
                return True
        return False

    def abort(self, target: Any) -> int:
        target_upper = _normalize_task_name(target).upper()
        aborted_count = 0
        for slot in list(self.slots.values()):
            if slot.state == "running" and (
                slot.target_path.upper() == target_upper or slot.name.upper() == target_upper
            ):
                self._abort_slot(slot)
                aborted_count += 1
        return aborted_count

    def _abort_slot(self, slot: TaskSlot) -> None:
        slot.abort_requested = True
        thread = slot._thread
        if thread is None or not thread.is_alive():
            slot.state = "aborted"
            return
        current_thread = threading.current_thread()
        if thread is current_thread:
            raise _TaskAbortedSignal()
        slot._yield_event.clear()
        slot._run_event.set()
        thread.join(timeout=1.0)
        slot.state = "aborted"

    def shutdown_all(self) -> int:
        aborted_count = 0
        current_thread = threading.current_thread()
        for slot in list(self.slots.values()):
            if slot.state == "running" and slot._thread is not current_thread:
                self._abort_slot(slot)
                aborted_count += 1
        self.slots.clear()
        return aborted_count

    def step(self, dt_ms: float = 20.0) -> int:
        """Advance simulation clock by `dt_ms` and resume every task due on this tick."""
        self.tick_count += 1
        self.sim_time_ms += float(dt_ms)
        resumed_count = 0

        for slot_index in list(self.slots.keys()):
            slot = self.slots.get(slot_index)
            if slot is None:
                continue
            if slot.state != "running":
                self.slots.pop(slot_index, None)
                continue
            if self.sim_time_ms + 1e-6 < slot.wake_time_ms:
                continue
            thread = slot._thread
            if thread is None or not thread.is_alive():
                self.slots.pop(slot_index, None)
                continue
            slot._yield_event.clear()
            slot._run_event.set()
            slot._yield_event.wait(timeout=2.0)
            resumed_count += 1
            if slot.state != "running":
                thread.join(timeout=0.5)
                self.slots.pop(slot_index, None)

        return resumed_count


# ---------------------------------------------------------------------------
# Public Top-Level RTOS Task API (usable inside Python procedures & transpiler)
# ---------------------------------------------------------------------------

def yield_task() -> None:
    """Yield execution of the current task until the next scheduler tick."""
    ctx = current_task_context()
    if ctx is None:
        return
    ctx.slot.pause_and_hand_back(0.0)


def delay(milliseconds: float) -> None:
    """Pause the current task for `milliseconds` (scaled by runtime speed_scale)."""
    ctx = current_task_context()
    if ctx is None:
        return
    ctx.slot.pause_and_hand_back(max(0.0, float(milliseconds)))


def begin_task(target: Any, *args: Any, **kwargs: Any) -> TaskSlot | None:
    """Start a procedure handle or callable concurrently as an RTOS task."""
    ctx = current_task_context()
    if ctx is None:
        raise RuntimeError("begin_task() requires an active ProjectRuntime task context")
    return ctx.runtime.begin_task(target, *args, **kwargs)


def abort_task(target: Any) -> int:
    """Stop all running task instances matching `target`."""
    ctx = current_task_context()
    if ctx is None:
        raise RuntimeError("abort_task() requires an active ProjectRuntime task context")
    return ctx.runtime.abort_task(target)


def task_present(target: Any) -> bool:
    """Return True if a task matching `target` is currently running."""
    ctx = current_task_context()
    if ctx is None:
        return False
    return ctx.runtime.task_present(target)


def wait_for_task(target: Any) -> None:
    """Yield until `target` finishes running."""
    while task_present(target):
        yield_task()


def wait_until(condition: Callable[[], bool]) -> None:
    """Yield until `condition()` returns True."""
    while not condition():
        yield_task()


def shutdown_tasks() -> int:
    """Abort every active task on the current runtime."""
    ctx = current_task_context()
    if ctx is None:
        return 0
    return ctx.scheduler.shutdown_all()


def escape(code: int, message: str = "") -> None:
    """Raise a Douloi Pascal `Escape(code)` fault catchable by `except EscapeError`."""
    ctx = current_task_context()
    if ctx is not None:
        ctx.last_escape_code = int(code)
        ctx.slot.last_escape_code = int(code)
    raise EscapeError(int(code), message)


def escape_code() -> int:
    """Return the most recent `Escape` fault code for the current task."""
    ctx = current_task_context()
    if ctx is None:
        return 0
    return ctx.last_escape_code
