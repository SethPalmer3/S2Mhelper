"""UI adapters, custom/Qt/Tk widget binders, and native Tkinter host."""

from .base import HeadlessControlAdapter, HeadlessUIHost
from .integrations import CallbackControlAdapter, CustomWidgetBinder, QtWidgetBinder
from .tk_inspector import TkRuntimeInspector, sync_treeview_rows
from .tk_thread_bridge import (
    ThreadSafeTkAdapterProxy,
    TkMainThreadBridge,
    wrap_dispatcher_for_tk_threads,
)
from .tk_widgets import (
    PlateCoordinateInfo,
    TkButtonAdapter,
    TkComboBoxAdapter,
    TkEditorAdapter,
    TkListBoxAdapter,
    TkPlateAdapter,
    TkPrompterAdapter,
    TkStaticAdapter,
    TkWidgetBinder,
    build_tkinter_font,
    compute_drag_box_coordinates,
    compute_plate_coordinates,
    format_plate_coordinates,
)

__all__ = [
    "CallbackControlAdapter",
    "CustomWidgetBinder",
    "HeadlessControlAdapter",
    "HeadlessUIHost",
    "PlateCoordinateInfo",
    "QtWidgetBinder",
    "ThreadSafeTkAdapterProxy",
    "TkButtonAdapter",
    "TkComboBoxAdapter",
    "TkEditorAdapter",
    "TkListBoxAdapter",
    "TkMainThreadBridge",
    "TkPlateAdapter",
    "TkPrompterAdapter",
    "TkRuntimeInspector",
    "TkStaticAdapter",
    "TkWidgetBinder",
    "build_tkinter_font",
    "compute_drag_box_coordinates",
    "compute_plate_coordinates",
    "format_plate_coordinates",
    "sync_treeview_rows",
    "wrap_dispatcher_for_tk_threads",
]
