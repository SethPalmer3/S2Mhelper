"""Compatibility re-export module backed by `snap2motion.hardware.dll_client`."""
from __future__ import annotations

from snap2motion.hardware.dll_client import (
    BRIDGE_CS,
    BRIDGE_EXE,
    DEFAULT_SNAP_DIR,
    MotionBridgeClient,
    MotionBridgeError,
    MockMotionBridge,
    ensure_bridge_exe,
    find_motion_dll,
)

__all__ = [
    "BRIDGE_CS",
    "BRIDGE_EXE",
    "DEFAULT_SNAP_DIR",
    "MotionBridgeClient",
    "MotionBridgeError",
    "MockMotionBridge",
    "ensure_bridge_exe",
    "find_motion_dll",
]
