"""Cooperative multi-tasking runtime & virtual hardware simulation package."""

from .engine import ProjectRuntime
from .pascal_interp import PascalInterpreter, PascalRuntimeError
from .scheduler import (
    MAX_TASK_SLOTS,
    TaskContext,
    TaskScheduler,
    TaskSlot,
    abort_task,
    begin_task,
    current_task_context,
    delay,
    escape,
    escape_code,
    shutdown_tasks,
    task_present,
    wait_for_task,
    wait_until,
    yield_task,
)
from .virtual_hw import (
    VirtualAnalogInput,
    VirtualAnalogOutput,
    VirtualAxis,
    VirtualDigitalInput,
    VirtualDigitalOutput,
    VirtualHardwareState,
    VirtualPersistentVar,
)

__all__ = [
    "MAX_TASK_SLOTS",
    "PascalInterpreter",
    "PascalRuntimeError",
    "ProjectRuntime",
    "TaskContext",
    "TaskScheduler",
    "TaskSlot",
    "VirtualAnalogInput",
    "VirtualAnalogOutput",
    "VirtualAxis",
    "VirtualDigitalInput",
    "VirtualDigitalOutput",
    "VirtualHardwareState",
    "VirtualPersistentVar",
    "abort_task",
    "begin_task",
    "current_task_context",
    "delay",
    "escape",
    "escape_code",
    "shutdown_tasks",
    "task_present",
    "wait_for_task",
    "wait_until",
    "yield_task",
]
