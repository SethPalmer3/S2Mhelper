"""Compatibility re-export module backed by `snap2motion.ui.tk_widgets` and `snap2motion.models`."""
from __future__ import annotations

from snap2motion.models import delphi_color_to_hex
from snap2motion.ui.tk_widgets import (
    PlateCoordinateInfo,
    TkButtonAdapter,
    TkComboBoxAdapter,
    TkEditorAdapter,
    TkListBoxAdapter,
    TkPlateAdapter,
    TkPrompterAdapter,
    TkStaticAdapter,
    build_tkinter_font,
    compute_drag_box_coordinates,
    compute_plate_coordinates,
    format_plate_coordinates,
    make_tk_font,
)

__all__ = [
    "PlateCoordinateInfo",
    "TkButtonAdapter",
    "TkComboBoxAdapter",
    "TkEditorAdapter",
    "TkListBoxAdapter",
    "TkPlateAdapter",
    "TkPrompterAdapter",
    "TkStaticAdapter",
    "build_tkinter_font",
    "compute_drag_box_coordinates",
    "compute_plate_coordinates",
    "delphi_color_to_hex",
    "format_plate_coordinates",
    "make_tk_font",
]
