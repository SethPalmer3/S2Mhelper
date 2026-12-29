"""Core data models, target profiles, color/font helpers, and hardware/declaration proxies.

Every hardware object (`Axis`, `AxisGroup`, `DigitalInput`, `DigitalOutput`, `AnalogInput`,
`AnalogOutput`, `PersistentVar`) and plate declaration (`PlateVariable`, `PlateConstant`)
serves two roles simultaneously:
  1. **Authoring / Codegen**: holds exact Snap2Motion `.DSM` v1.41 metadata and Douloi Pascal
     type/path information for `.DSM` export and `standard.aut` / `source.aut` generation.
  2. **Live Python Execution**: exposes clean Python methods and properties that delegate to
     the active runtime context (`ProjectRuntime` offline simulator or `HardwareSession`) when
     called inside an attached Python procedure.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Generic, TypeVar

_T = TypeVar("_T")


# ---------------------------------------------------------------------------
# Target Controller Profiles
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class TargetProfile:
    """Hardware profile for a Snap2Motion controller family."""

    name: str
    controller_const: str
    controller_const_val: int
    folder_name: str
    arch: str
    mailbox_offset: int
    sram_code_limit_bytes: int
    flash_code_limit_bytes: int
    default_sample_rate_hz: int = 1000


TARGET_PROFILES: dict[str, TargetProfile] = {
    "oem-2t": TargetProfile(
        name="oem-2t",
        controller_const="ct_OEM_2T",
        controller_const_val=1,
        folder_name="For_OEM-2T",
        arch="arm-cortex-m4",
        mailbox_offset=0x934,
        sram_code_limit_bytes=16_384,
        flash_code_limit_bytes=253_952,
    ),
    "oem-2t-512": TargetProfile(
        name="oem-2t-512",
        controller_const="ct_OEM_2T",
        controller_const_val=2,
        folder_name="For_OEM-2T",
        arch="arm-cortex-m4",
        mailbox_offset=0x934,
        sram_code_limit_bytes=12_500,
        flash_code_limit_bytes=106_496,
    ),
    "cub": TargetProfile(
        name="cub",
        controller_const="ct_Cub",
        controller_const_val=1,
        folder_name="For_Cub",
        arch="arm-cortex-m4",
        mailbox_offset=0x934,
        sram_code_limit_bytes=16_384,
        flash_code_limit_bytes=253_952,
    ),
    "mmc": TargetProfile(
        name="mmc",
        controller_const="ct_MMC_T",
        controller_const_val=1,
        folder_name="For_MMC",
        arch="arm-cortex-m4",
        mailbox_offset=0x934,
        sram_code_limit_bytes=16_384,
        flash_code_limit_bytes=253_952,
    ),
    "imc": TargetProfile(
        name="imc",
        controller_const="ct_IMC",
        controller_const_val=1,
        folder_name="For_IMC",
        arch="arm-cortex-m4",
        mailbox_offset=0x930,
        sram_code_limit_bytes=16_384,
        flash_code_limit_bytes=253_952,
    ),
    "mac": TargetProfile(
        name="mac",
        controller_const="ct_MAC",
        controller_const_val=1,
        folder_name="For_MAC",
        arch="x86",
        mailbox_offset=0x930,
        sram_code_limit_bytes=65_536,
        flash_code_limit_bytes=262_144,
    ),
    "offline": TargetProfile(
        name="offline",
        controller_const="ct_Cub",
        controller_const_val=1,
        folder_name="For_Cub",
        arch="arm-cortex-m4",
        mailbox_offset=0x934,
        sram_code_limit_bytes=500_000,
        flash_code_limit_bytes=500_000,
    ),
}


def resolve_target_profile(target: str | TargetProfile) -> TargetProfile:
    if isinstance(target, TargetProfile):
        return target
    key = target.strip().lower()
    if key not in TARGET_PROFILES:
        supported = ", ".join(sorted(TARGET_PROFILES))
        raise ValueError(f"Unknown target profile {target!r}. Supported: {supported}")
    return TARGET_PROFILES[key]


# ---------------------------------------------------------------------------
# Color, Font & Drawing Constants (Delphi TColor / Snap2Motion conventions)
# ---------------------------------------------------------------------------

CL_NONE = 0x1FFFFFFF
CL_DEFAULT = 0x20000000
CL_WINDOW = -16777211
CL_WINDOW_TEXT = -16777208
CL_BTN_FACE = -16777201

FONT_FLAG_REGULAR = 1
FONT_FLAG_BOLD = 2
FONT_FLAG_ITALIC = 4

MASTER_CONTROLLER_NODE = 0
MAX_RESPONDER_NODE = 15
LOCAL_MASTER_MODULE_CODE = 16

NAMED_IO_TYPE_DIGITAL_INPUT = 1
NAMED_IO_TYPE_DIGITAL_OUTPUT = 2
NAMED_IO_TYPE_ANALOG_INPUT = 3
NAMED_IO_TYPE_ANALOG_OUTPUT = 4
NAMED_IO_TYPE_PERSISTENT_BOOLEAN = 5
NAMED_IO_TYPE_PERSISTENT_INTEGER = 6
NAMED_IO_TYPE_PERSISTENT_LONGINT = 7
NAMED_IO_TYPE_PERSISTENT_SINGLE = 8
NAMED_IO_TYPE_PERSISTENT_DOUBLE = 9

LOCAL_IO_TYPE_NAMES: dict[int, str] = {
    1: "TDigitalInput",
    2: "TDigitalOutput",
    3: "TAnalogInput",
    4: "TAnalogOutput",
    5: "TPersistentBoolean",
    6: "TPersistentInteger",
    7: "TPersistentLongint",
    8: "TPersistentSingle",
    9: "TPersistentDouble",
}

DISTRIBUTED_IO_TYPE_NAMES: dict[int, str] = {
    1: "TDistributedDigitalInput",
    2: "TDistributedDigitalOutput",
    3: "TDistributedAnalogInput",
    4: "TDistributedAnalogOutput",
}

PERSISTENT_PASCAL_TYPE_MAP: dict[str, str] = {
    "NUMBER": "TPersistentDouble",
    "DOUBLE": "TPersistentDouble",
    "SINGLE": "TPersistentSingle",
    "LONGINT": "TPersistentLongint",
    "INTEGER": "TPersistentInteger",
    "SMALLINT": "TPersistentInteger",
    "BOOLEAN": "TPersistentBoolean",
}

DOULOI_DRAW_COLORS_HEX: dict[int, str] = {
    0: "#000000",
    1: "#FF0000",
    2: "#008000",
    3: "#0000FF",
    4: "#FFFF00",
    5: "#FF00FF",
    6: "#00FFFF",
    7: "#FFFFFF",
    8: "",
}

DOULOI_DRAW_COLOR_CONSTANTS: dict[str, int] = {
    "BLACK": 0,
    "RED": 1,
    "GREEN": 2,
    "BLUE": 3,
    "YELLOW": 4,
    "MAGENTA": 5,
    "CYAN": 6,
    "WHITE": 7,
    "INVISIBLE": 8,
}

LINE_STYLE_CONSTANTS: dict[str, int] = {
    "SOLID": 0,
    "DASH": 1,
    "DOT": 2,
    "DASHDOT": 3,
    "DASHDOTDOT": 4,
}

_DELPHI_SYS_COLORS: dict[int, str] = {
    0: "#D4D0C8", 1: "#3A6EA5", 2: "#0A246A", 3: "#808080", 4: "#F0F0F0",
    5: "#FFFFFF", 6: "#000000", 7: "#000000", 8: "#000000", 9: "#FFFFFF",
    10: "#D4D0C8", 11: "#D4D0C8", 12: "#808080", 13: "#0A246A", 14: "#FFFFFF",
    15: "#F0F0F0", 16: "#A0A0A0", 17: "#808080", 18: "#000000", 19: "#D4D0C8",
    20: "#FFFFFF", 21: "#696969", 22: "#E3E3E3", 23: "#000000", 24: "#FFFFE1",
}

_NAMED_CSS_COLORS: dict[str, str] = {
    "black": "#000000",
    "white": "#FFFFFF",
    "red": "#DC2626",
    "green": "#16A34A",
    "blue": "#2563EB",
    "yellow": "#FACC15",
    "cyan": "#06B6D4",
    "magenta": "#D946EF",
    "gray": "#808080",
    "grey": "#808080",
    "lightgray": "#E5E7EB",
    "lightgrey": "#E5E7EB",
    "darkgray": "#4B5563",
    "darkgrey": "#4B5563",
    "orange": "#F97316",
    "navy": "#1E3A8A",
    "teal": "#0D9488",
}


def delphi_color_to_hex(color: int, default: str = "#F0F0F0") -> str:
    """Convert a Delphi TColor integer (24-bit BGR or Win32 sys color) to `#RRGGBB`."""
    if color in (CL_NONE, CL_DEFAULT):
        return default
    if color < 0:
        return _DELPHI_SYS_COLORS.get(color & 0xFF, default)
    red = color & 0xFF
    green = (color >> 8) & 0xFF
    blue = (color >> 16) & 0xFF
    return f"#{red:02X}{green:02X}{blue:02X}"


def hex_to_delphi_color(color_spec: str | int, default: int = CL_NONE) -> int:
    """Convert a `#RRGGBB` string, basic color name, or integer to a Delphi TColor integer."""
    if isinstance(color_spec, int):
        return color_spec
    cleaned = color_spec.strip().lower()
    if not cleaned or cleaned in ("none", "transparent", "default"):
        return default
    if cleaned in _NAMED_CSS_COLORS:
        cleaned = _NAMED_CSS_COLORS[cleaned]
    if cleaned.startswith("#"):
        hex_digits = cleaned[1:]
        if len(hex_digits) == 3:
            hex_digits = "".join(ch * 2 for ch in hex_digits)
        if len(hex_digits) == 6:
            red = int(hex_digits[0:2], 16)
            green = int(hex_digits[2:4], 16)
            blue = int(hex_digits[4:6], 16)
            return (blue << 16) | (green << 8) | red
    raise ValueError(f"Unsupported color specification: {color_spec!r}")


def encode_font_flags(bold: bool = False, italic: bool = False) -> int:
    """Encode bold/italic flags into Snap2Motion's `.DSM` font bitmask."""
    flags = FONT_FLAG_REGULAR
    if bold:
        flags |= FONT_FLAG_BOLD
    if italic:
        flags |= FONT_FLAG_ITALIC
    return flags


def decode_font_flags(font_flag: int) -> tuple[bool, bool]:
    """Decode Snap2Motion's `.DSM` font bitmask into `(is_bold, is_italic)`."""
    return bool(font_flag & FONT_FLAG_BOLD), bool(font_flag & FONT_FLAG_ITALIC)


def clamp_rgb_hex(red: int, green: int, blue: int) -> str:
    def clamp_channel(value: int) -> int:
        return max(0, min(255, int(value)))

    return f"#{clamp_channel(red):02X}{clamp_channel(green):02X}{clamp_channel(blue):02X}"


# ---------------------------------------------------------------------------
# Python Language Markers & Escape Exception (used by transpiler & runtime)
# ---------------------------------------------------------------------------

class Ref(Generic[_T]):
    """Type annotation marker for Douloi Pascal `var` pass-by-reference parameters.

    Example:
        @main.procedure
        def clamp(target: Ref[float], limit: float) -> None:
            if target > limit:
                target = limit
    """


class RefBox(Generic[_T]):
    """Mutable box for calling a `Ref[T]` procedure directly from Python."""

    def __init__(self, value: _T) -> None:
        self.value: _T = value

    def __repr__(self) -> str:
        return f"RefBox({self.value!r})"


class Static(Generic[_T]):
    """Type annotation marker for Douloi Pascal `static var` local variables."""


def loop(count: int) -> range:
    """Counted loop helper matching Douloi Pascal `loop N do`.

    Executes `range(max(0, int(count)))` in Python and transpiles directly to `loop N do`.
    """
    return range(max(0, int(count)))


class EscapeError(RuntimeError):
    """Exception matching Douloi Pascal `Escape(code)` / `try ... recover`."""

    def __init__(self, code: int, message: str = "") -> None:
        self.code = int(code)
        super().__init__(message or f"Controller Escape({self.code})")


# ---------------------------------------------------------------------------
# Active Runtime Context Lookup (populated by ProjectRuntime / TaskScheduler)
# ---------------------------------------------------------------------------

_ACTIVE_RUNTIME_PROVIDER: Callable[[], Any] | None = None


def set_active_runtime_provider(provider: Callable[[], Any] | None) -> None:
    """Internal hook used by `TaskScheduler` to bind the currently executing runtime."""
    global _ACTIVE_RUNTIME_PROVIDER
    _ACTIVE_RUNTIME_PROVIDER = provider


def get_active_runtime() -> Any:
    """Return the active `ProjectRuntime` for the currently executing task, or None."""
    if _ACTIVE_RUNTIME_PROVIDER is None:
        return None
    return _ACTIVE_RUNTIME_PROVIDER()


def _require_runtime(symbol_name: str) -> Any:
    runtime = get_active_runtime()
    if runtime is None:
        raise RuntimeError(
            f"Cannot access {symbol_name!r} outside an active ProjectRuntime task. "
            "Start a runtime via `project.create_runtime()` and execute inside a task or event."
        )
    return runtime


# ---------------------------------------------------------------------------
# Validation & Footer Specs
# ---------------------------------------------------------------------------

@dataclass
class ValidationIssue:
    severity: str  # "error" or "warning"
    code: str
    message: str
    location: str = ""

    def __str__(self) -> str:
        loc = f" [{self.location}]" if self.location else ""
        return f"[{self.severity.upper()}] {self.code}{loc}: {self.message}"


@dataclass
class DefineConstantSpec:
    description: str
    definition: str
    enabled: bool = True


@dataclass
class ProjectFooterSpec:
    startup_screen: int = 2  # 0 = blocks, 1 = setup, 2 = console
    sample_rate: int = 1000
    auto_launch_flag: bool = False
    define_constants: list[DefineConstantSpec] = field(default_factory=list)
    network_type_code: int = 1
    extra_text: str = ""
    custom_colors: list[str] = field(default_factory=list)
    trailing_lines: list[str] = field(default_factory=list)
    has_custom_colors: bool = True


# ---------------------------------------------------------------------------
# Hardware Proxies (TAxisGroup, TNamedIO)
# ---------------------------------------------------------------------------

@dataclass
class AxisGroup:
    """Logical single-axis (`T1Axis`) or multi-axis (`T2Axis`..`T6Axis`) group."""

    name: str
    axis_count: int = 1
    node: int = MASTER_CONTROLLER_NODE
    channels: tuple[int, ...] = (1,)
    speed: float = 10.0
    accel: float = 50.0
    decel: float = 50.0
    invert_coords: bool = False
    counts_per_unit: float = 1000.0
    microsteps: int = 0
    secondary_group_flag: bool = False
    reference: int = 0
    reference_suffix: str = " {reference}"

    @property
    def int_params(self) -> list[int]:
        padded_channels = list(self.channels[:6]) + [0] * max(0, 6 - len(self.channels))
        return [int(self.axis_count), int(self.node), *padded_channels]

    @property
    def axis_index(self) -> int:
        return self.channels[0] if self.channels else 1

    @property
    def is_distributed(self) -> bool:
        return 1 <= self.node <= MAX_RESPONDER_NODE

    @property
    def pascal_path(self) -> str:
        return self.name

    @property
    def pascal_type(self) -> str:
        prefix = "TDistributed" if self.is_distributed else ""
        return f"{prefix}T{max(1, min(6, self.axis_count))}Axis"

    # --- Runtime proxy methods (delegate to active ProjectRuntime) ---

    def _hw_axis(self) -> Any:
        return _require_runtime(self.name).hardware.axes[self.name]

    def move_to(self, *positions: float) -> None:
        runtime = _require_runtime(self.name)
        runtime.hardware.axes[self.name].begin_move_to(positions[0] if len(positions) == 1 else positions)
        while not runtime.hardware.axes[self.name].move_is_finished:
            runtime.yield_current_task()

    def move_by(self, *deltas: float) -> None:
        runtime = _require_runtime(self.name)
        runtime.hardware.axes[self.name].begin_move_by(deltas[0] if len(deltas) == 1 else deltas)
        while not runtime.hardware.axes[self.name].move_is_finished:
            runtime.yield_current_task()

    def begin_move_to(self, *positions: float) -> None:
        self._hw_axis().begin_move_to(positions[0] if len(positions) == 1 else positions)

    def begin_move_by(self, *deltas: float) -> None:
        self._hw_axis().begin_move_by(deltas[0] if len(deltas) == 1 else deltas)

    def jog(self, velocity: float) -> None:
        self._hw_axis().jog(velocity)

    def stop(self) -> None:
        runtime = _require_runtime(self.name)
        runtime.hardware.axes[self.name].begin_stop()
        while not runtime.hardware.axes[self.name].move_is_finished:
            runtime.yield_current_task()

    def begin_stop(self) -> None:
        self._hw_axis().begin_stop()

    def abort(self) -> None:
        self._hw_axis().abort()

    def wait_until_move_is_finished(self) -> None:
        runtime = _require_runtime(self.name)
        while not runtime.hardware.axes[self.name].move_is_finished:
            runtime.yield_current_task()

    def set_speed(self, speed: float) -> None:
        self._hw_axis().speed = float(speed)

    def set_accel(self, accel: float) -> None:
        self._hw_axis().accel = float(accel)

    def set_decel(self, decel: float) -> None:
        self._hw_axis().decel = float(decel)

    def set_motor(self, enabled: bool) -> None:
        self._hw_axis().motor_on = bool(enabled)

    def set_servo(self, enabled: bool) -> None:
        self._hw_axis().servo_on = bool(enabled)

    def set_enable(self, enabled: bool) -> None:
        self._hw_axis().enable_on = bool(enabled)

    def set_counts_per_user_unit(self, counts: float) -> None:
        self._hw_axis().counts_per_unit = float(counts)

    def set_microsteps_per_step(self, microsteps: int) -> None:
        self._hw_axis().microsteps = int(microsteps)

    def set_coordinate_inversion(self, inverted: bool) -> None:
        self._hw_axis().invert_coords = bool(inverted)

    def set_actual_position(self, position: float) -> None:
        self._hw_axis().position = float(position)

    def set_commanded_position(self, position: float) -> None:
        self._hw_axis().target = float(position)

    def set_encoder_position(self, position: float) -> None:
        self._hw_axis().encoder_position = float(position)

    def set_positive_limit(self, limit: float) -> None:
        self._hw_axis().positive_limit = float(limit)

    def set_negative_limit(self, limit: float) -> None:
        self._hw_axis().negative_limit = float(limit)

    def set_gain(self, gain: int) -> None:
        self._hw_axis().gain = int(gain)

    def set_zero(self, zero: int) -> None:
        self._hw_axis().zero = int(zero)

    def set_integrator(self, integrator: int) -> None:
        self._hw_axis().integrator = int(integrator)

    def set_torque_limit(self, limit: int) -> None:
        self._hw_axis().torque_limit = int(limit)

    @property
    def actual_position(self) -> float:
        return float(self._hw_axis().position)

    @property
    def commanded_position(self) -> float:
        return float(self._hw_axis().target)

    @property
    def encoder_position(self) -> float:
        return float(self._hw_axis().encoder_position)

    @property
    def error_position(self) -> float:
        axis_state = self._hw_axis()
        return float(axis_state.target - axis_state.position)

    @property
    def destination_position(self) -> float:
        return float(self._hw_axis().target)

    @property
    def move_is_finished(self) -> bool:
        return bool(self._hw_axis().move_is_finished)

    @property
    def motor_is_on(self) -> bool:
        return bool(self._hw_axis().motor_on)

    @property
    def servo_is_on(self) -> bool:
        return bool(self._hw_axis().servo_on)


class Axis(AxisGroup):
    """Convenience single-axis (`T1Axis` / `TDistributedT1Axis`) specification."""

    def __init__(
        self,
        name: str,
        channel: int = 1,
        *,
        node: int = MASTER_CONTROLLER_NODE,
        speed: float = 10.0,
        accel: float = 50.0,
        decel: float = 50.0,
        invert_coords: bool = False,
        counts_per_unit: float = 1000.0,
        microsteps: int = 0,
        secondary_group_flag: bool = False,
        reference: int = 0,
    ) -> None:
        super().__init__(
            name=name,
            axis_count=1,
            node=node,
            channels=(int(channel),),
            speed=float(speed),
            accel=float(accel),
            decel=float(decel),
            invert_coords=bool(invert_coords),
            counts_per_unit=float(counts_per_unit),
            microsteps=int(microsteps),
            secondary_group_flag=bool(secondary_group_flag),
            reference=reference,
        )


@dataclass
class NamedIO:
    """Base model for Snap2Motion `TNamedIO` declarations."""

    name: str
    module_or_node: int = LOCAL_MASTER_MODULE_CODE
    io_type: int = NAMED_IO_TYPE_DIGITAL_INPUT
    channel: int = 1
    inverted: bool = False
    persistent_index: int = 0
    reference: int = 0
    reference_suffix: str = " {reference}"
    persistent_suffix: str = "   {persistent index}"

    @property
    def is_distributed(self) -> bool:
        return 1 <= self.module_or_node <= MAX_RESPONDER_NODE

    @property
    def pascal_path(self) -> str:
        return self.name

    @property
    def type_name(self) -> str:
        if self.is_distributed and self.io_type in DISTRIBUTED_IO_TYPE_NAMES:
            return DISTRIBUTED_IO_TYPE_NAMES[self.io_type]
        return LOCAL_IO_TYPE_NAMES.get(self.io_type, f"IOType{self.io_type}")


class DigitalInput(NamedIO):
    """Named digital input (`TDigitalInput` / `TDistributedDigitalInput`)."""

    def __init__(
        self,
        name: str,
        channel: int = 1,
        *,
        node: int = LOCAL_MASTER_MODULE_CODE,
        inverted: bool = False,
        reference: int = 0,
    ) -> None:
        super().__init__(
            name=name,
            module_or_node=int(node),
            io_type=NAMED_IO_TYPE_DIGITAL_INPUT,
            channel=int(channel),
            inverted=bool(inverted),
            reference=reference,
        )

    @property
    def is_on(self) -> bool:
        return bool(_require_runtime(self.name).hardware.digital_inputs[self.name].is_on)

    @property
    def is_off(self) -> bool:
        return not self.is_on

    @property
    def direct_value(self) -> bool:
        return bool(_require_runtime(self.name).hardware.digital_inputs[self.name].raw_state)

    def turn(self, state: bool) -> None:
        _require_runtime(self.name).hardware.digital_inputs[self.name].state = bool(state)


class DigitalOutput(NamedIO):
    """Named digital output (`TDigitalOutput` / `TDistributedDigitalOutput`)."""

    def __init__(
        self,
        name: str,
        channel: int = 1,
        *,
        node: int = LOCAL_MASTER_MODULE_CODE,
        inverted: bool = False,
        reference: int = 0,
    ) -> None:
        super().__init__(
            name=name,
            module_or_node=int(node),
            io_type=NAMED_IO_TYPE_DIGITAL_OUTPUT,
            channel=int(channel),
            inverted=bool(inverted),
            reference=reference,
        )

    def turn(self, state: bool) -> None:
        _require_runtime(self.name).hardware.digital_outputs[self.name].turn(bool(state))

    @property
    def is_on(self) -> bool:
        return bool(_require_runtime(self.name).hardware.digital_outputs[self.name].is_on)

    @property
    def is_off(self) -> bool:
        return not self.is_on


class AnalogInput(NamedIO):
    """Named analog input (`TAnalogInput` / `TDistributedAnalogInput`)."""

    def __init__(
        self,
        name: str,
        channel: int = 1,
        *,
        node: int = LOCAL_MASTER_MODULE_CODE,
        reference: int = 0,
    ) -> None:
        super().__init__(
            name=name,
            module_or_node=int(node),
            io_type=NAMED_IO_TYPE_ANALOG_INPUT,
            channel=int(channel),
            reference=reference,
        )

    @property
    def voltage(self) -> float:
        return float(_require_runtime(self.name).hardware.analog_inputs[self.name].voltage)


class AnalogOutput(NamedIO):
    """Named analog output (`TAnalogOutput` / `TDistributedAnalogOutput`)."""

    def __init__(
        self,
        name: str,
        channel: int = 1,
        *,
        node: int = LOCAL_MASTER_MODULE_CODE,
        reference: int = 0,
    ) -> None:
        super().__init__(
            name=name,
            module_or_node=int(node),
            io_type=NAMED_IO_TYPE_ANALOG_OUTPUT,
            channel=int(channel),
            reference=reference,
        )

    def set_voltage(self, voltage: float) -> None:
        _require_runtime(self.name).hardware.analog_outputs[self.name].voltage = float(voltage)

    @property
    def voltage(self) -> float:
        return float(_require_runtime(self.name).hardware.analog_outputs[self.name].voltage)


_PERSISTENT_IO_TYPE_BY_PYTHON_NAME: dict[str, int] = {
    "bool": NAMED_IO_TYPE_PERSISTENT_BOOLEAN,
    "boolean": NAMED_IO_TYPE_PERSISTENT_BOOLEAN,
    "int": NAMED_IO_TYPE_PERSISTENT_LONGINT,
    "integer": NAMED_IO_TYPE_PERSISTENT_INTEGER,
    "smallint": NAMED_IO_TYPE_PERSISTENT_INTEGER,
    "longint": NAMED_IO_TYPE_PERSISTENT_LONGINT,
    "single": NAMED_IO_TYPE_PERSISTENT_SINGLE,
    "float": NAMED_IO_TYPE_PERSISTENT_DOUBLE,
    "double": NAMED_IO_TYPE_PERSISTENT_DOUBLE,
    "number": NAMED_IO_TYPE_PERSISTENT_DOUBLE,
}


class PersistentVar(NamedIO):
    """Flash-backed persistent variable (`TPersistent*`)."""

    def __init__(
        self,
        name: str,
        persistent_index: int,
        var_type: str = "double",
        *,
        initial_value: Any = None,
        reference: int = 0,
    ) -> None:
        io_type = _PERSISTENT_IO_TYPE_BY_PYTHON_NAME.get(var_type.strip().lower())
        if io_type is None:
            raise ValueError(f"Unsupported persistent var_type {var_type!r}")
        super().__init__(
            name=name,
            module_or_node=0,
            io_type=io_type,
            channel=0,
            inverted=False,
            persistent_index=int(persistent_index),
            reference=reference,
        )
        self.var_type = var_type
        if initial_value is None:
            initial_value = False if io_type == NAMED_IO_TYPE_PERSISTENT_BOOLEAN else (
                0 if io_type in (NAMED_IO_TYPE_PERSISTENT_INTEGER, NAMED_IO_TYPE_PERSISTENT_LONGINT) else 0.0
            )
        self.initial_value = initial_value

    @property
    def value(self) -> Any:
        return _require_runtime(self.name).hardware.persistent_vars[self.name].value

    @value.setter
    def value(self, new_value: Any) -> None:
        _require_runtime(self.name).hardware.persistent_vars[self.name].set_value(new_value)

    def set_value(self, new_value: Any) -> None:
        self.value = new_value

    def increment_by(self, delta: int | float) -> None:
        _require_runtime(self.name).hardware.persistent_vars[self.name].increment_by(delta)


# ---------------------------------------------------------------------------
# Plate-Scoped Declarations (`defined_data`)
# ---------------------------------------------------------------------------

@dataclass
class PlateVariable:
    """Plate-scoped Douloi Pascal variable (`TUserVariable`)."""

    name: str
    var_type: str = "double"
    is_array: bool = False
    lower_bound: int = 0
    upper_bound: str = "10"
    persistent_index: int = 0
    initial_value: Any = None
    is_public: bool = True
    reference: int = 0
    reference_suffix: str = " {reference}"
    owner_path: str = ""

    @property
    def pascal_path(self) -> str:
        return f"{self.owner_path}.{self.name}" if self.owner_path else self.name

    @property
    def pascal_type(self) -> str:
        base = self.var_type.strip()
        upper_base = base.upper()
        if self.persistent_index > 0:
            return PERSISTENT_PASCAL_TYPE_MAP.get(upper_base, base)
        if upper_base == "NUMBER":
            return "double"
        if upper_base == "STRING":
            return "string[100]"
        return base

    def make_default_python_value(self) -> Any:
        upper_base = self.var_type.strip().upper()
        if upper_base == "BOOLEAN":
            scalar_default: Any = False
        elif upper_base in ("BYTE", "SHORTINT", "SMALLINT", "INTEGER", "WORD", "LONGINT", "QUADINT"):
            scalar_default = 0
        elif upper_base.startswith("STRING"):
            scalar_default = ""
        else:
            scalar_default = 0.0
        if self.is_array:
            if isinstance(self.initial_value, list):
                return list(self.initial_value)
            try:
                high = int(self.upper_bound)
                size = max(0, high - self.lower_bound + 1)
                return [scalar_default for _ in range(size)]
            except ValueError:
                return []
        return scalar_default if self.initial_value is None else self.initial_value

    @property
    def value(self) -> Any:
        runtime = _require_runtime(self.pascal_path)
        return runtime.get_variable(self.pascal_path)

    @value.setter
    def value(self, new_value: Any) -> None:
        runtime = _require_runtime(self.pascal_path)
        runtime.set_variable(self.pascal_path, new_value)

    def __getitem__(self, index: int) -> Any:
        runtime = _require_runtime(self.pascal_path)
        arr = runtime.get_variable(self.pascal_path)
        return arr[int(index) - self.lower_bound]

    def __setitem__(self, index: int, new_value: Any) -> None:
        runtime = _require_runtime(self.pascal_path)
        arr = runtime.get_variable(self.pascal_path)
        arr[int(index) - self.lower_bound] = new_value


@dataclass
class PlateConstant:
    """Plate-scoped Douloi Pascal constant (`TUserConstant`)."""

    name: str
    value: Any
    is_public: bool = True
    reference: int = 0
    reference_suffix: str = " {reference}"
    owner_path: str = ""

    @property
    def pascal_path(self) -> str:
        return f"{self.owner_path}.{self.name}" if self.owner_path else self.name

    @property
    def pascal_literal(self) -> str:
        if isinstance(self.value, bool):
            return "TRUE" if self.value else "FALSE"
        if isinstance(self.value, str):
            return self.value
        return str(self.value)


@dataclass
class PlateType:
    """Plate-scoped Douloi Pascal custom type (`TUserType`)."""

    name: str
    source_code: str
    is_public: bool = True
    enabled: bool = True
    reference: int = 0
    reference_suffix: str = " {reference}"
    owner_path: str = ""


@dataclass
class PlateInclude:
    """Plate-scoped Pascal include file (`TUserIncludeFile`)."""

    filename: str
    path: str = ""
    display_name: str = ""
    is_public: bool = True
    reference: int = 0
    reference_suffix: str = " {reference}"
    owner_path: str = ""


@dataclass
class ProcedureSpec:
    """Procedure or function attached to a plate or UI control."""

    name: str
    class_name: str = "TUserProcedure"  # "TUserProcedure" or "TUserFunction"
    pascal_source: str = ""
    python_callable: Callable[..., Any] | None = None
    return_type: str | None = None
    is_public: bool = True
    enabled: bool = True
    reference: int = 0
    reference_suffix: str = " {reference}"
    owner_path: str = ""
    owner_control: Any = None
    event_name: str | None = None
    transpiled: bool = False

    @property
    def qualified_path(self) -> str:
        return f"{self.owner_path}.{self.name}" if self.owner_path else self.name

    @property
    def defined_name(self) -> str:
        return self.name
