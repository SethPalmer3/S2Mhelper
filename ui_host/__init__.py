"""Custom Fast-Attach PC UI Host & Offline Simulator for Snap2Motion .DSM projects."""
from .bridge_client import MockMotionBridge, MotionBridgeClient, MotionBridgeError
from .mailbox_service import HostFileHandle, MailboxDispatcher, UIControlAdapter
from .offline_sim import OfflineSimulator, VirtualAnalogIO, VirtualAxis, VirtualDigitalIO
from .sim_inspector import SimInspectorWindow
from .symbol_cache import SymbolCache, collect_project_symbol_paths, parse_symbol_tree_text
from .tk_adapters import delphi_color_to_hex, make_tk_font

__all__ = [
    "HostFileHandle",
    "MailboxDispatcher",
    "MockMotionBridge",
    "MotionBridgeClient",
    "MotionBridgeError",
    "OfflineSimulator",
    "SimInspectorWindow",
    "SymbolCache",
    "UIControlAdapter",
    "VirtualAnalogIO",
    "VirtualAxis",
    "VirtualDigitalIO",
    "collect_project_symbol_paths",
    "delphi_color_to_hex",
    "make_tk_font",
    "parse_symbol_tree_text",
]
