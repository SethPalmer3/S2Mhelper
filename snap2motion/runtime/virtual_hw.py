"""Virtual hardware state for offline execution and physics simulation hooks."""
from __future__ import annotations

from dataclasses import dataclass
import json
import math
from pathlib import Path
from typing import Any, Callable

from ..models import (
    AxisGroup,
    NAMED_IO_TYPE_ANALOG_INPUT,
    NAMED_IO_TYPE_ANALOG_OUTPUT,
    NAMED_IO_TYPE_DIGITAL_INPUT,
    NAMED_IO_TYPE_DIGITAL_OUTPUT,
    NamedIO,
    PersistentVar,
)


@dataclass
class VirtualAxis:
    name: str
    node: int
    axis_index: int
    axis_count: int = 1
    counts_per_unit: float = 1000.0
    speed: float = 10.0
    accel: float = 50.0
    decel: float = 50.0
    microsteps: int = 0
    invert_coords: bool = False
    position: float = 0.0
    target: float = 0.0
    encoder_position: float = 0.0
    motor_on: bool = False
    servo_on: bool = False
    enable_on: bool = False
    moving: bool = False
    jog_velocity: float = 0.0
    positive_limit: float = 1e9
    negative_limit: float = -1e9
    gain: int = 0
    zero: int = 0
    integrator: int = 0
    torque_limit: int = 2039

    @property
    def move_is_finished(self) -> bool:
        return not self.moving

    def begin_move_to(self, goal: float | tuple[float, ...]) -> None:
        scalar_goal = float(goal[0]) if isinstance(goal, tuple) else float(goal)
        clamped = max(self.negative_limit, min(self.positive_limit, scalar_goal))
        self.target = clamped
        self.jog_velocity = 0.0
        self.motor_on = True
        self.moving = abs(self.target - self.position) > 1e-6

    def begin_move_by(self, delta: float | tuple[float, ...]) -> None:
        scalar_delta = float(delta[0]) if isinstance(delta, tuple) else float(delta)
        self.begin_move_to(self.position + scalar_delta)

    def jog(self, velocity: float) -> None:
        self.jog_velocity = float(velocity)
        self.motor_on = True
        self.moving = abs(self.jog_velocity) > 1e-9

    def begin_stop(self) -> None:
        self.jog_velocity = 0.0
        self.target = self.position
        self.moving = False

    def abort(self) -> None:
        self.begin_stop()

    def step(self, elapsed_seconds: float) -> None:
        if not self.moving:
            self.encoder_position = self.position
            return
        if self.jog_velocity != 0.0:
            next_pos = self.position + self.jog_velocity * elapsed_seconds
            if next_pos >= self.positive_limit:
                self.position = self.positive_limit
                self.begin_stop()
            elif next_pos <= self.negative_limit:
                self.position = self.negative_limit
                self.begin_stop()
            else:
                self.position = next_pos
            self.encoder_position = self.position
            return
        remaining = self.target - self.position
        max_step = max(abs(self.speed), 1.0) * elapsed_seconds
        if abs(remaining) <= max_step:
            self.position = self.target
            self.moving = False
        else:
            self.position += math.copysign(max_step, remaining)
        self.encoder_position = self.position


@dataclass
class VirtualDigitalInput:
    name: str
    node: int
    channel: int
    inverted: bool = False
    state: bool = False
    override: bool | None = None

    @property
    def raw_state(self) -> bool:
        return self.override if self.override is not None else self.state

    @property
    def is_on(self) -> bool:
        return self.raw_state

    @property
    def is_off(self) -> bool:
        return not self.is_on


@dataclass
class VirtualDigitalOutput:
    name: str
    node: int
    channel: int
    inverted: bool = False
    state: bool = False

    def turn(self, enabled: bool) -> None:
        self.state = bool(enabled)

    @property
    def is_on(self) -> bool:
        return self.state

    @property
    def is_off(self) -> bool:
        return not self.state


@dataclass
class VirtualAnalogInput:
    name: str
    node: int
    channel: int
    voltage: float = 0.0


@dataclass
class VirtualAnalogOutput:
    name: str
    node: int
    channel: int
    voltage: float = 0.0


@dataclass
class VirtualPersistentVar:
    name: str
    persistent_index: int
    value: Any = 0.0

    def set_value(self, new_value: Any) -> None:
        self.value = new_value

    def increment_by(self, delta: int | float) -> None:
        self.value = self.value + delta


class VirtualHardwareState:
    """In-memory state of all axes, I/Os, persistent vars, and custom physics hooks."""

    def __init__(self, axis_groups: list[AxisGroup], named_ios: list[NamedIO]) -> None:
        self.axes: dict[str, VirtualAxis] = {}
        self.digital_inputs: dict[str, VirtualDigitalInput] = {}
        self.digital_outputs: dict[str, VirtualDigitalOutput] = {}
        self.analog_inputs: dict[str, VirtualAnalogInput] = {}
        self.analog_outputs: dict[str, VirtualAnalogOutput] = {}
        self.persistent_vars: dict[str, VirtualPersistentVar] = {}
        self.yellow_led_on: bool = False
        self.sample_rate_hz: int = 1000
        self._physics_hooks: list[Callable[[VirtualHardwareState, float], None]] = []

        for axis_group in axis_groups:
            self.axes[axis_group.name] = VirtualAxis(
                name=axis_group.name,
                node=axis_group.node,
                axis_index=axis_group.axis_index,
                axis_count=axis_group.axis_count,
                counts_per_unit=axis_group.counts_per_unit,
                speed=axis_group.speed,
                accel=axis_group.accel,
                decel=axis_group.decel,
                microsteps=axis_group.microsteps,
                invert_coords=axis_group.invert_coords,
            )

        for named_io in named_ios:
            if named_io.io_type == NAMED_IO_TYPE_DIGITAL_INPUT:
                self.digital_inputs[named_io.name] = VirtualDigitalInput(
                    name=named_io.name,
                    node=named_io.module_or_node,
                    channel=named_io.channel,
                    inverted=named_io.inverted,
                )
            elif named_io.io_type == NAMED_IO_TYPE_DIGITAL_OUTPUT:
                self.digital_outputs[named_io.name] = VirtualDigitalOutput(
                    name=named_io.name,
                    node=named_io.module_or_node,
                    channel=named_io.channel,
                    inverted=named_io.inverted,
                )
            elif named_io.io_type == NAMED_IO_TYPE_ANALOG_INPUT:
                self.analog_inputs[named_io.name] = VirtualAnalogInput(
                    name=named_io.name,
                    node=named_io.module_or_node,
                    channel=named_io.channel,
                )
            elif named_io.io_type == NAMED_IO_TYPE_ANALOG_OUTPUT:
                self.analog_outputs[named_io.name] = VirtualAnalogOutput(
                    name=named_io.name,
                    node=named_io.module_or_node,
                    channel=named_io.channel,
                )
            else:
                initial = named_io.initial_value if isinstance(named_io, PersistentVar) else 0.0
                self.persistent_vars[named_io.name] = VirtualPersistentVar(
                    name=named_io.name,
                    persistent_index=named_io.persistent_index,
                    value=initial,
                )

    def register_physics_hook(self, callback: Callable[[VirtualHardwareState, float], None]) -> None:
        self._physics_hooks.append(callback)

    def step(self, elapsed_seconds: float) -> None:
        for virtual_axis in self.axes.values():
            virtual_axis.step(elapsed_seconds)
        for hook in self._physics_hooks:
            hook(self, elapsed_seconds)

    def to_snapshot(self) -> dict[str, Any]:
        return {
            "yellow_led_on": self.yellow_led_on,
            "sample_rate_hz": self.sample_rate_hz,
            "axes": {
                name: {
                    "position": axis.position,
                    "target": axis.target,
                    "speed": axis.speed,
                    "accel": axis.accel,
                    "decel": axis.decel,
                    "motor_on": axis.motor_on,
                    "moving": axis.moving,
                }
                for name, axis in self.axes.items()
            },
            "digital_inputs": {
                name: {"state": di.state, "override": di.override}
                for name, di in self.digital_inputs.items()
            },
            "digital_outputs": {
                name: {"state": do.state}
                for name, do in self.digital_outputs.items()
            },
            "analog_inputs": {name: ai.voltage for name, ai in self.analog_inputs.items()},
            "analog_outputs": {name: ao.voltage for name, ao in self.analog_outputs.items()},
            "persistent_vars": {name: pv.value for name, pv in self.persistent_vars.items()},
        }

    def load_snapshot(self, data: dict[str, Any]) -> None:
        self.yellow_led_on = bool(data.get("yellow_led_on", self.yellow_led_on))
        self.sample_rate_hz = int(data.get("sample_rate_hz", self.sample_rate_hz))
        for name, vals in (data.get("axes") or {}).items():
            if name in self.axes:
                axis = self.axes[name]
                axis.position = float(vals.get("position", axis.position))
                axis.target = float(vals.get("target", axis.target))
                axis.speed = float(vals.get("speed", axis.speed))
                axis.accel = float(vals.get("accel", axis.accel))
                axis.decel = float(vals.get("decel", axis.decel))
                axis.motor_on = bool(vals.get("motor_on", axis.motor_on))
                axis.moving = bool(vals.get("moving", axis.moving))
        for name, vals in (data.get("digital_inputs") or {}).items():
            if name in self.digital_inputs:
                self.digital_inputs[name].state = bool(vals.get("state", False))
                self.digital_inputs[name].override = vals.get("override")
        for name, vals in (data.get("digital_outputs") or {}).items():
            if name in self.digital_outputs:
                self.digital_outputs[name].state = bool(vals.get("state", False))
        for name, voltage in (data.get("analog_inputs") or {}).items():
            if name in self.analog_inputs:
                self.analog_inputs[name].voltage = float(voltage)
        for name, voltage in (data.get("analog_outputs") or {}).items():
            if name in self.analog_outputs:
                self.analog_outputs[name].voltage = float(voltage)
        for name, val in (data.get("persistent_vars") or {}).items():
            if name in self.persistent_vars:
                self.persistent_vars[name].value = val

    def save_snapshot_file(self, path: str | Path) -> None:
        Path(path).write_text(json.dumps(self.to_snapshot(), indent=2), encoding="utf-8")

    def load_snapshot_file(self, path: str | Path) -> None:
        self.load_snapshot(json.loads(Path(path).read_text(encoding="utf-8")))
