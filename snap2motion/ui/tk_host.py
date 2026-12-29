"""Embeddable `TkProjectFrame`, live `TkRuntimeInspector`, and full `TkSnap2MotionApp` desktop host."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
import queue
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import Any, Callable

from ..controls import BitmapPart, Button, Editor, ListBox, Plate, StaticText
from ..hardware.dll_client import DEFAULT_SNAP_DIR, MotionDllError
from ..hardware.mailbox import MailboxDispatcher, PendingPromptAck
from ..hardware.session import HardwareSession
from ..hardware.symcache import SymbolCache, compute_text_sha256
from ..models import TARGET_PROFILES, delphi_color_to_hex
from .tk_inspector import TkRuntimeInspector
from .tk_thread_bridge import TkMainThreadBridge, wrap_dispatcher_for_tk_threads
from .tk_widgets import (
    PlateCoordinateInfo,
    TkButtonAdapter,
    TkComboBoxAdapter,
    TkEditorAdapter,
    TkListBoxAdapter,
    TkPlateAdapter,
    TkPrompterAdapter,
    TkStaticAdapter,
    build_tkinter_font,
    compute_plate_coordinates,
    format_plate_coordinates,
)


COLOR_ATTACH_BG = "#1F7A3E"
COLOR_ATTACH_ACTIVE_BG = "#196332"
COLOR_STOP_BG = "#B91C1C"
COLOR_STOP_ACTIVE_BG = "#991B1B"
COLOR_BANNER_BG = "#FEF3C7"
COLOR_BANNER_FG = "#92400E"
COLOR_BANNER_BTN = "#D97706"
COLOR_VIEWPORT_BG = "#E5E7EB"
COLOR_LOG_BG = "#111827"
COLOR_LOG_FG = "#E5E7EB"
COLOR_BORDER = "#9CA3AF"
COLOR_WHITE = "#FFFFFF"
FIRST_CONTROL_HANDLE = 1001


class TkProjectFrame(ttk.Frame):
    """Embeddable Tkinter frame rendering all visible plates of any `snap2motion.Project`."""

    def __init__(
        self,
        master: tk.Misc,
        project: Any,
        *,
        on_event: Callable[[str, str], None] | None = None,
        prompter_widget: tk.Text | None = None,
        working_dir: str | Path = ".",
        confirm_prompts: bool = False,
        on_log: Callable[[str], None] | None = None,
        on_prompt_pending: Callable[[PendingPromptAck], None] | None = None,
        on_append_log_file: Callable[[str], None] | None = None,
        show_coords: bool = False,
        on_coords_changed: Callable[[PlateCoordinateInfo | None], None] | None = None,
    ) -> None:
        super().__init__(master)
        self.project = project
        self._on_event = on_event
        self._on_log = on_log
        self._on_coords_changed = on_coords_changed
        self._show_coords = bool(show_coords)
        self._last_coord_info: PlateCoordinateInfo | None = None
        self._plate_surfaces: dict[str, dict[str, Any]] = {}
        self._next_handle = FIRST_CONTROL_HANDLE
        self.plate_tabs: dict[str, tk.Frame] = {}

        self.coord_bar = tk.Frame(
            self,
            bg="#EFF6FF",
            padx=8,
            pady=3,
            highlightthickness=1,
            highlightbackground="#BFDBFE",
        )
        self.var_coords = tk.StringVar(value=format_plate_coordinates(None))
        tk.Label(
            self.coord_bar,
            textvariable=self.var_coords,
            bg="#EFF6FF",
            fg="#1E3A8A",
            font=("Consolas", 9),
            anchor="w",
        ).pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Button(self.coord_bar, text="Copy Coords", command=self.copy_last_coordinates).pack(
            side=tk.RIGHT, padx=(6, 0)
        )
        if self._show_coords:
            self.coord_bar.pack(side=tk.TOP, fill=tk.X)

        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill=tk.BOTH, expand=True)

        self.dispatcher = MailboxDispatcher(
            working_dir=working_dir,
            confirm_prompts=confirm_prompts,
            on_log=on_log,
            on_escape=lambda code, msg: on_log(f"[ESCAPE {code}] {msg}") if on_log else None,
            on_open_dialog=lambda init: filedialog.askopenfilename(initialfile=init) or None,
            on_save_dialog=lambda init: filedialog.asksaveasfilename(initialfile=init) or None,
            on_prompt_pending=on_prompt_pending,
        )

        if prompter_widget is not None:
            self.dispatcher.register_control(
                TkPrompterAdapter(
                    self._alloc_handle(),
                    prompter_widget,
                    on_prompt_input=lambda: simpledialog.askstring("Controller Prompt", "Input:", parent=self) or "",
                    on_line=on_append_log_file,
                )
            )

        self._plate_models: dict[str, tuple[Plate, list[Any]]] = {}
        all_plates: list[tuple[str, Plate]] = list(project.iter_plates())
        for full_path, plate in all_plates:
            ui_children = [child for child in plate.children if not isinstance(child, Plate)]
            self._plate_models[full_path.upper()] = (plate, ui_children)
            handle = self._alloc_handle()
            canvas = None
            cw, ch = max(200, plate.width), max(120, plate.height)
            offset = (0, 0)
            if ui_children or plate.parent is None:
                tab_frame, canvas, cw, ch, offset = self._build_plate_tab(plate, full_path, ui_children)
                self.plate_tabs[full_path.upper()] = tab_frame
                self.notebook.add(tab_frame, text=(plate.title or plate.name))
            self.dispatcher.register_control(
                TkPlateAdapter(
                    handle,
                    full_path,
                    on_popup=self.select_plate,
                    on_close=self._close_plate,
                    canvas=canvas,
                    canvas_w=cw,
                    canvas_h=ch,
                    origin_offset=offset,
                    on_materialize=self._materialize_plate_tab,
                )
            )

        # Auto-select the primary operator plate when a child plate hosts the main UI (>15 controls)
        if len(all_plates) >= 2:
            visible_plates = [(fp, p) for fp, p in all_plates if fp.upper() in self.plate_tabs]
            best_idx = 0
            best_cnt = -1
            for idx, (_fp, plate) in enumerate(visible_plates):
                cnt = sum(1 for child in plate.children if not isinstance(child, Plate))
                if cnt > best_cnt:
                    best_cnt = cnt
                    best_idx = idx
            if best_cnt > 15:
                self.notebook.select(best_idx)

    def _materialize_plate_tab(self, path: str) -> tuple[tk.Canvas, int, int, tuple[int, int]] | None:
        key = path.upper()
        if key in self.plate_tabs:
            return None
        info = self._plate_models.get(key)
        if info is None:
            return None
        plate, ui_children = info
        tab_frame, canvas, cw, ch, offset = self._build_plate_tab(plate, path, ui_children)
        self.plate_tabs[key] = tab_frame
        self.notebook.add(tab_frame, text=(plate.title or plate.name))
        return canvas, cw, ch, offset

    def _alloc_handle(self) -> int:
        handle = self._next_handle
        self._next_handle += 1
        return handle

    def select_plate(self, path: str) -> None:
        tab = self.plate_tabs.get(path.upper())
        if tab is not None:
            self.notebook.select(tab)

    def _close_plate(self, _path: str) -> None:
        if self.notebook.tabs():
            self.notebook.select(0)

    def _build_plate_tab(
        self, plate: Plate, plate_path: str, ui_children: list[Any]
    ) -> tuple[tk.Frame, tk.Canvas, int, int, tuple[int, int]]:
        outer = tk.Frame(self.notebook)
        px1, py1 = plate.top_left
        pw, ph = max(200, plate.width), max(120, plate.height)
        min_x, min_y, max_x, max_y = 0, 0, pw, ph
        for child in ui_children:
            cx1, cy1 = child.top_left
            cx2, cy2 = child.bottom_right
            min_x = min(min_x, cx1 - px1)
            min_y = min(min_y, cy1 - py1)
            max_x = max(max_x, cx2 - px1 + 16)
            max_y = max(max_y, cy2 - py1 + 16)
        ox = -min_x if min_x < 0 else 0
        oy = -min_y if min_y < 0 else 0
        cw, ch = max_x + ox, max_y + oy
        bg_hex = delphi_color_to_hex(plate.bg_color, default=COLOR_WHITE)

        viewport = tk.Canvas(outer, bg=COLOR_VIEWPORT_BG, highlightthickness=0)
        vbar = ttk.Scrollbar(outer, orient=tk.VERTICAL, command=viewport.yview)
        hbar = ttk.Scrollbar(outer, orient=tk.HORIZONTAL, command=viewport.xview)
        viewport.configure(yscrollcommand=vbar.set, xscrollcommand=hbar.set)
        vbar.pack(side=tk.RIGHT, fill=tk.Y)
        hbar.pack(side=tk.BOTTOM, fill=tk.X)
        viewport.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        surface = tk.Canvas(
            viewport, width=cw, height=ch, bg=bg_hex, highlightthickness=1, highlightbackground=COLOR_BORDER
        )
        viewport.create_window((12, 12), window=surface, anchor="nw")
        viewport.configure(scrollregion=(0, 0, cw + 24, ch + 24))

        bitmaps = [c for c in ui_children if isinstance(c, BitmapPart)]
        self._plate_surfaces[plate_path.upper()] = {
            "surface": surface,
            "plate": plate,
            "plate_path": plate_path,
            "cw": cw,
            "ch": ch,
            "offset": (ox, oy),
            "bitmaps": bitmaps,
            "drag_start": None,
            "drag_active": False,
        }
        self._bind_coord_events(surface, plate_path.upper(), hovered_control=None)
        surface.bind(
            "<Leave>",
            lambda e, key=plate_path.upper(): self._on_surface_leave(e, key),
            add="+",
        )

        for child in ui_children:
            self._place_child_widget(surface, plate_path, child, px1 - ox, py1 - oy, bg_hex)
        return outer, surface, pw, ph, (ox, oy)

    def _place_child_widget(
        self, canvas: tk.Canvas, plate_path: str, ctrl: Any, ox: int, oy: int, plate_bg: str
    ) -> None:
        x1, y1 = ctrl.top_left
        x2, y2 = ctrl.bottom_right
        if isinstance(ctrl, BitmapPart):
            canvas.create_rectangle(x1 - ox, y1 - oy, x2 - ox, y2 - oy, outline=COLOR_BORDER, dash=(2, 2))
            return

        ctrl_path = f"{plate_path}.{ctrl.name}"
        handle = self._alloc_handle()
        wx, wy = x1 - ox, y1 - oy
        ww, wh = max(12, x2 - x1), max(12, y2 - y1)
        font = build_tkinter_font(ctrl.font_name, ctrl.font_size, ctrl.font_flag)
        fg = delphi_color_to_hex(ctrl.font_color, default="#000000")
        widget: tk.Misc | None = None

        if isinstance(ctrl, Button):
            bg = delphi_color_to_hex(ctrl.bg_color, default=COLOR_VIEWPORT_BG)
            btn = tk.Button(
                canvas, text=ctrl.caption or ctrl.name, font=font, bg=bg, fg=fg,
                relief=tk.RAISED, borderwidth=1,
                command=lambda p=ctrl_path: self._fire(p, "Click"),
            )
            btn.bind("<ButtonPress-1>", lambda _e, p=ctrl_path: self._fire(p, "MouseDown"))
            btn.bind("<ButtonRelease-1>", lambda _e, p=ctrl_path: self._fire(p, "MouseUp"))
            btn.place(x=wx, y=wy, width=ww, height=wh)
            self.dispatcher.register_control(TkButtonAdapter(handle, ctrl_path, btn))
            widget = btn
        elif isinstance(ctrl, StaticText):
            bg = delphi_color_to_hex(ctrl.bg_color, default=plate_bg)
            lbl = tk.Label(
                canvas, text=ctrl._text_value, font=font, bg=bg, fg=fg, anchor="w", justify=tk.LEFT,
                relief=(tk.GROOVE if not ctrl._text_value else tk.FLAT), borderwidth=(1 if not ctrl._text_value else 0),
            )
            lbl.place(x=wx, y=wy, width=ww, height=wh)
            self.dispatcher.register_control(TkStaticAdapter(handle, ctrl_path, lbl, ctrl._text_value))
            widget = lbl
        elif isinstance(ctrl, Editor):
            bg = delphi_color_to_hex(ctrl.bg_color, default=COLOR_WHITE)
            var = tk.StringVar(value=ctrl.default_value)
            justify = {0: "left", 1: "center", 2: "right"}.get(ctrl.text_alignment, "left")
            ent = tk.Entry(canvas, textvariable=var, font=font, bg=bg, fg=fg, justify=justify, relief=tk.SUNKEN, borderwidth=1)
            ent.place(x=wx, y=wy, width=ww, height=wh)
            ent.bind("<Return>", lambda _e, p=ctrl_path: self._fire(p, "EnterKeyPressed"))
            self.dispatcher.register_control(TkEditorAdapter(handle, ctrl_path, ent, var))
            widget = ent
        elif isinstance(ctrl, ListBox):
            if ctrl.list_style == 2:
                var = tk.StringVar(value="")
                cb = ttk.Combobox(canvas, textvariable=var, font=font, state="readonly")
                cb.place(x=wx, y=wy, width=ww, height=max(20, min(wh, 28)))
                self.dispatcher.register_control(TkComboBoxAdapter(handle, ctrl_path, cb, var))
                widget = cb
            else:
                lb = tk.Listbox(canvas, font=font, bg=COLOR_WHITE, fg=fg, exportselection=False)
                lb.place(x=wx, y=wy, width=ww, height=wh)
                lb.bind("<<ListboxSelect>>", lambda _e, p=ctrl_path: self._fire(p, "Click"))
                lb.bind("<Double-Button-1>", lambda _e, p=ctrl_path: self._fire(p, "DoubleClick"))
                self.dispatcher.register_control(TkListBoxAdapter(handle, ctrl_path, lb))
                widget = lb

        if widget is not None:
            self._bind_coord_events(widget, plate_path.upper(), hovered_control=ctrl)

    @property
    def show_coords(self) -> bool:
        return self._show_coords

    def set_show_coords(self, enabled: bool) -> None:
        self._show_coords = bool(enabled)
        if self._show_coords:
            self.coord_bar.pack(side=tk.TOP, fill=tk.X, before=self.notebook)
            self.var_coords.set(format_plate_coordinates(self._last_coord_info))
        else:
            self.coord_bar.pack_forget()
            for state in self._plate_surfaces.values():
                surface = state["surface"]
                surface.delete("s2m_coord_crosshair")
                surface.delete("s2m_coord_dragbox")
                state["drag_start"] = None
                state["drag_active"] = False

    def copy_last_coordinates(self) -> str:
        snippet = self._last_coord_info.to_python_snippet() if self._last_coord_info is not None else ""
        if snippet:
            try:
                self.clipboard_clear()
                self.clipboard_append(snippet)
            except tk.TclError:
                pass
        return snippet

    def _bind_coord_events(self, widget: tk.Misc, plate_key: str, *, hovered_control: Any | None) -> None:
        widget.bind(
            "<Motion>",
            lambda e, k=plate_key, c=hovered_control: self._on_coord_motion(e, k, c),
            add="+",
        )
        widget.bind(
            "<ButtonPress-3>",
            lambda e, k=plate_key, c=hovered_control: self._on_coord_drag_start(e, k, c),
            add="+",
        )
        widget.bind(
            "<B3-Motion>",
            lambda e, k=plate_key, c=hovered_control: self._on_coord_drag_move(e, k, c),
            add="+",
        )
        widget.bind(
            "<ButtonRelease-3>",
            lambda e, k=plate_key, c=hovered_control: self._on_coord_drag_end(e, k, c),
            add="+",
        )

    def _surface_xy(self, event: tk.Event, surface: tk.Canvas) -> tuple[int, int]:
        return int(event.x_root - surface.winfo_rootx()), int(event.y_root - surface.winfo_rooty())

    def _resolve_hovered_bitmap(self, state: dict[str, Any], abs_x: int, abs_y: int) -> Any | None:
        for bmp in state["bitmaps"]:
            if bmp.top_left[0] <= abs_x <= bmp.bottom_right[0] and bmp.top_left[1] <= abs_y <= bmp.bottom_right[1]:
                return bmp
        return None

    def _draw_coord_crosshair(self, state: dict[str, Any], sx: int, sy: int) -> None:
        surface: tk.Canvas = state["surface"]
        surface.delete("s2m_coord_crosshair")
        cw = int(state["cw"])
        ch = int(state["ch"])
        surface.create_line(sx, 0, sx, ch, fill="#3B82F6", dash=(3, 3), tags=("s2m_coord_crosshair",))
        surface.create_line(0, sy, cw, sy, fill="#3B82F6", dash=(3, 3), tags=("s2m_coord_crosshair",))

    def _update_coord_info(
        self,
        state: dict[str, Any],
        sx: int,
        sy: int,
        hovered_control: Any | None,
        *,
        drag_start: tuple[int, int] | None = None,
    ) -> PlateCoordinateInfo:
        plate = state["plate"]
        info = compute_plate_coordinates(
            state["plate_path"],
            sx,
            sy,
            plate.top_left,
            state["offset"],
            hovered_control=hovered_control,
            drag_start_surface_xy=drag_start,
        )
        if hovered_control is None:
            bmp = self._resolve_hovered_bitmap(state, info.absolute_xy[0], info.absolute_xy[1])
            if bmp is not None:
                info = compute_plate_coordinates(
                    state["plate_path"],
                    sx,
                    sy,
                    plate.top_left,
                    state["offset"],
                    hovered_control=bmp,
                    drag_start_surface_xy=drag_start,
                )
        self._last_coord_info = info
        self.var_coords.set(format_plate_coordinates(info))
        if self._on_coords_changed is not None:
            self._on_coords_changed(info)
        return info

    def _on_coord_motion(self, event: tk.Event, plate_key: str, hovered_control: Any | None) -> None:
        if not self._show_coords:
            return
        state = self._plate_surfaces.get(plate_key)
        if state is None:
            return
        sx, sy = self._surface_xy(event, state["surface"])
        self._draw_coord_crosshair(state, sx, sy)
        self._update_coord_info(state, sx, sy, hovered_control, drag_start=None)

    def _on_coord_drag_start(self, event: tk.Event, plate_key: str, hovered_control: Any | None) -> None:
        if not self._show_coords:
            return
        state = self._plate_surfaces.get(plate_key)
        if state is None:
            return
        sx, sy = self._surface_xy(event, state["surface"])
        state["drag_start"] = (sx, sy)
        state["drag_active"] = True
        state["surface"].delete("s2m_coord_dragbox")
        self._draw_coord_crosshair(state, sx, sy)
        self._update_coord_info(state, sx, sy, hovered_control, drag_start=None)

    def _on_coord_drag_move(self, event: tk.Event, plate_key: str, hovered_control: Any | None) -> None:
        if not self._show_coords:
            return
        state = self._plate_surfaces.get(plate_key)
        if state is None or not state["drag_active"] or state["drag_start"] is None:
            return
        surface: tk.Canvas = state["surface"]
        sx, sy = self._surface_xy(event, surface)
        dsx, dsy = state["drag_start"]
        surface.delete("s2m_coord_dragbox")
        if abs(sx - dsx) >= 3 or abs(sy - dsy) >= 3:
            surface.create_rectangle(
                min(dsx, sx), min(dsy, sy), max(dsx, sx), max(dsy, sy),
                outline="#2563EB", width=1, dash=(4, 2), tags=("s2m_coord_dragbox",),
            )
        self._draw_coord_crosshair(state, sx, sy)
        self._update_coord_info(state, sx, sy, hovered_control, drag_start=(dsx, dsy))

    def _on_coord_drag_end(self, event: tk.Event, plate_key: str, hovered_control: Any | None) -> None:
        if not self._show_coords:
            return
        state = self._plate_surfaces.get(plate_key)
        if state is None or not state["drag_active"]:
            return
        surface: tk.Canvas = state["surface"]
        sx, sy = self._surface_xy(event, surface)
        dsx, dsy = state["drag_start"] or (sx, sy)
        state["drag_active"] = False
        state["drag_start"] = None
        if abs(sx - dsx) < 3 and abs(sy - dsy) < 3:
            surface.delete("s2m_coord_dragbox")
            self._update_coord_info(state, sx, sy, hovered_control, drag_start=None)
        else:
            self._update_coord_info(state, sx, sy, hovered_control, drag_start=(dsx, dsy))

    def _on_surface_leave(self, event: tk.Event, plate_key: str) -> None:
        if not self._show_coords:
            return
        state = self._plate_surfaces.get(plate_key)
        if state is None:
            return
        sx, sy = self._surface_xy(event, state["surface"])
        if sx < 0 or sy < 0 or sx > state["cw"] or sy > state["ch"]:
            state["surface"].delete("s2m_coord_crosshair")

    def _fire(self, control_path: str, event_name: str) -> None:
        if self._on_event:
            self._on_event(control_path, event_name)


class TkSnap2MotionApp:
    """Full native Tkinter desktop host for any `snap2motion.Project`."""

    POLL_INTERVAL_MS = 10
    SIM_TICK_MS = 20
    UI_DRAIN_INTERVAL_MS = 16

    def __init__(
        self,
        root: tk.Tk,
        *,
        project: Any | None = None,
        port: int = 0,
        snap_dir: str | Path = DEFAULT_SNAP_DIR,
        explicit_dll: str | Path | None = None,
        auto_attach: bool = False,
        keep_running: bool = True,
        offline_sim: bool = True,
        cache_path: str | Path | None = None,
        working_dir: str | Path | None = None,
        enable_log_file: bool = True,
        show_coords: bool = False,
        attach_only: bool = False,
    ) -> None:
        self.root = root
        self.attach_only = bool(attach_only)
        self.root.title(
            "Snap2Motion — Hardware Attach"
            if self.attach_only
            else "Snap2Motion Python SDK — Native Tkinter Host"
        )
        self.root.geometry("980x780")
        self.root.minsize(720, 520)

        self.project = project
        self.snap_dir = Path(snap_dir)
        self.explicit_dll = str(explicit_dll) if explicit_dll else ""
        self.working_dir = Path(working_dir) if working_dir else Path.cwd()
        self.explicit_cache_path = Path(cache_path) if cache_path else None
        self.enable_log_file = enable_log_file

        self.runtime: Any = None
        self.hw_session: HardwareSession | None = None
        self.symbol_cache: SymbolCache | None = None
        self._project_frame: TkProjectFrame | None = None
        self._inspector: TkRuntimeInspector | None = None
        self._tk_bridge = TkMainThreadBridge()
        self._log_queue: queue.SimpleQueue[str] = queue.SimpleQueue()
        self._drain_job: str | None = None

        self._poll_job: str | None = None
        self._sim_job: str | None = None
        self._ui_queue: queue.Queue[Any] = queue.Queue()
        self._is_compiling = False
        self._poll_ticks = 0
        self._poll_msgs_total = 0
        self._poll_t0 = 0.0
        self._conn_mode = ""
        self._conn_linked = 0

        default_target = project.target if project is not None else "oem-2t"
        self.var_target = tk.StringVar(value=default_target)
        self.var_port = tk.StringVar(value=str(port))
        self.var_flash = tk.BooleanVar(value=True)
        self.var_confirm_prompts = tk.BooleanVar(value=False)
        self.var_show_coords = tk.BooleanVar(value=bool(show_coords) and not self.attach_only)
        self.var_status = tk.StringVar(value="Ready")
        self.var_cache_status = tk.StringVar(value="Cache: none")
        self.var_prompt_banner = tk.StringVar(value="")

        self._build_chrome()
        self._drain_job = self.root.after(self.UI_DRAIN_INTERVAL_MS, self._drain_tk_bridge_loop)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        if self.project is not None:
            effective_sim = bool(offline_sim) and not auto_attach and not self.attach_only
            self.load_project(self.project, start_sim=effective_sim)
            if auto_attach:
                self.root.after(200, lambda: self.attach(keep_running=keep_running))

    def _build_chrome(self) -> None:
        toolbar = ttk.Frame(self.root, padding=(6, 4))
        toolbar.pack(side=tk.TOP, fill=tk.X)

        if self.attach_only:
            self.btn_attach = tk.Button(
                toolbar, text="Attach", bg=COLOR_ATTACH_BG, fg=COLOR_WHITE,
                activebackground=COLOR_ATTACH_ACTIVE_BG, activeforeground=COLOR_WHITE, padx=10,
                command=lambda: self.attach(keep_running=True),
            )
            self.btn_attach.pack(side=tk.LEFT, padx=(0, 6))
            self.btn_compile = ttk.Button(toolbar, text="Compile & Write", command=self.compile_and_write)
            ttk.Label(toolbar, text="Port:").pack(side=tk.LEFT)
            ttk.Combobox(
                toolbar, textvariable=self.var_port,
                values=["0"] + [str(i) for i in range(1, 26)], width=4, state="readonly",
            ).pack(side=tk.LEFT, padx=(2, 6))
            ttk.Button(toolbar, text="Disconnect", command=lambda: self.disconnect(restart_sim=False)).pack(
                side=tk.RIGHT
            )
            self.prompt_banner = tk.Frame(self.root, bg=COLOR_BANNER_BG, padx=8, pady=4)
            ttk.Separator(self.root, orient=tk.HORIZONTAL).pack(side=tk.TOP, fill=tk.X)
        else:
            self.btn_attach = tk.Button(
                toolbar, text="Attach Without Compile", bg=COLOR_ATTACH_BG, fg=COLOR_WHITE,
                activebackground=COLOR_ATTACH_ACTIVE_BG, activeforeground=COLOR_WHITE, padx=8,
                command=lambda: self.attach(keep_running=True),
            )
            self.btn_attach.pack(side=tk.LEFT, padx=(0, 4))

            ttk.Button(toolbar, text="Attach & Run Setup", command=lambda: self.attach(keep_running=False)).pack(side=tk.LEFT, padx=(0, 4))
            self.btn_compile = ttk.Button(toolbar, text="Compile & Write", command=self.compile_and_write)
            self.btn_compile.pack(side=tk.LEFT, padx=(0, 4))
            ttk.Button(toolbar, text="Import SymbolTree...", command=self._import_symbol_tree).pack(side=tk.LEFT, padx=(0, 4))
            ttk.Button(toolbar, text="Export .DSM...", command=self._export_dsm).pack(side=tk.LEFT, padx=(0, 6))

            ttk.Label(toolbar, text="Target:").pack(side=tk.LEFT)
            tcb = ttk.Combobox(toolbar, textvariable=self.var_target, values=sorted(TARGET_PROFILES.keys()), width=11, state="readonly")
            tcb.pack(side=tk.LEFT, padx=(2, 6))
            tcb.bind("<<ComboboxSelected>>", lambda _e: self._refresh_cache_status())

            ttk.Label(toolbar, text="Port:").pack(side=tk.LEFT)
            ttk.Combobox(toolbar, textvariable=self.var_port, values=["0"] + [str(i) for i in range(1, 26)], width=4, state="readonly").pack(side=tk.LEFT, padx=(2, 6))

            tk.Button(
                toolbar, text="STOP TASKS", bg=COLOR_STOP_BG, fg=COLOR_WHITE,
                activebackground=COLOR_STOP_ACTIVE_BG, activeforeground=COLOR_WHITE, padx=8,
                command=self.stop_all_tasks,
            ).pack(side=tk.RIGHT, padx=(4, 0))
            ttk.Button(toolbar, text="Disconnect", command=lambda: self.disconnect(restart_sim=True)).pack(side=tk.RIGHT)

            status_bar = ttk.Frame(self.root, padding=(6, 2))
            status_bar.pack(side=tk.TOP, fill=tk.X)
            ttk.Label(status_bar, textvariable=self.var_status, font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT)
            ttk.Button(status_bar, text="Tasks & I/O Inspector...", command=self.open_inspector).pack(side=tk.RIGHT, padx=(4, 0))
            ttk.Checkbutton(status_bar, text="Show Coords", variable=self.var_show_coords, command=self._toggle_show_coords).pack(side=tk.RIGHT, padx=(6, 4))
            ttk.Checkbutton(status_bar, text="Confirm Prompts", variable=self.var_confirm_prompts, command=self._toggle_confirm_prompts).pack(side=tk.RIGHT, padx=(6, 4))
            ttk.Checkbutton(status_bar, text="Flash", variable=self.var_flash).pack(side=tk.RIGHT, padx=(4, 2))
            ttk.Label(status_bar, textvariable=self.var_cache_status, foreground="#555555").pack(side=tk.RIGHT, padx=(0, 8))

            self.prompt_banner = tk.Frame(self.root, bg=COLOR_BANNER_BG, padx=8, pady=4)
            tk.Label(self.prompt_banner, textvariable=self.var_prompt_banner, bg=COLOR_BANNER_BG, fg=COLOR_BANNER_FG, font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT)
            tk.Button(self.prompt_banner, text="OK — Continue Task", bg=COLOR_BANNER_BTN, fg=COLOR_WHITE, padx=10, command=self._confirm_prompts).pack(side=tk.RIGHT)

            ttk.Separator(self.root, orient=tk.HORIZONTAL).pack(side=tk.TOP, fill=tk.X)

        self.paned = ttk.PanedWindow(self.root, orient=tk.VERTICAL)
        self.paned.pack(side=tk.TOP, fill=tk.BOTH, expand=True)

        self.plate_container = ttk.Frame(self.paned)
        self.paned.add(self.plate_container, weight=5)

        log_frame = ttk.LabelFrame(self.paned, text="Prompter & Controller Log", padding=4)
        self.paned.add(log_frame, weight=1)
        log_top = ttk.Frame(log_frame)
        log_top.pack(side=tk.TOP, fill=tk.X)
        ttk.Button(log_top, text="Clear Log", command=self._clear_log).pack(side=tk.RIGHT)
        log_wrap = ttk.Frame(log_frame)
        log_wrap.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        self.prompter_text = tk.Text(log_wrap, height=7, bg=COLOR_LOG_BG, fg=COLOR_LOG_FG, font=("Consolas", 9), state=tk.DISABLED, wrap=tk.WORD)
        sb = ttk.Scrollbar(log_wrap, orient=tk.VERTICAL, command=self.prompter_text.yview)
        self.prompter_text.configure(yscrollcommand=sb.set)
        self.prompter_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)

    def _cache_file_path(self) -> Path:
        if self.explicit_cache_path is not None:
            return self.explicit_cache_path
        stem = self.project.name if self.project is not None else "project"
        return self.working_dir / f"{stem}.{self.var_target.get()}.symcache.json"

    def _project_source_hash(self) -> str:
        if self.project is None:
            return ""
        std, src = self.project.generate_pascal(target=self.var_target.get(), compile_to_flash=bool(self.var_flash.get()))
        return compute_text_sha256(std + "\n---\n" + src)

    def _append_log_file(self, line: str) -> None:
        if not self.enable_log_file:
            return
        try:
            log_dir = self.working_dir / "logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            with (log_dir / f"snap2motion_{datetime.now().strftime('%Y-%m-%d')}.log").open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except OSError:
            pass

    def _write_log_line(self, line: str) -> None:
        try:
            self.prompter_text.configure(state=tk.NORMAL)
            self.prompter_text.insert(tk.END, line + "\n")
            self.prompter_text.see(tk.END)
            self.prompter_text.configure(state=tk.DISABLED)
        except tk.TclError:
            pass
        self._append_log_file(line)

    def _drain_tk_bridge_loop(self) -> None:
        self._drain_job = None
        while True:
            try:
                queued_line = self._log_queue.get_nowait()
            except queue.Empty:
                break
            self._write_log_line(queued_line)
        self._tk_bridge.drain()
        self._drain_job = self.root.after(self.UI_DRAIN_INTERVAL_MS, self._drain_tk_bridge_loop)

    def log(self, message: str) -> None:
        line = f"[{datetime.now().strftime('%H:%M:%S')}] {message}"
        if not self._tk_bridge.is_main_thread():
            self._log_queue.put(line)
            return
        self._write_log_line(line)

    def _clear_log(self) -> None:
        self.prompter_text.configure(state=tk.NORMAL)
        self.prompter_text.delete("1.0", tk.END)
        self.prompter_text.configure(state=tk.DISABLED)

    def _toggle_confirm_prompts(self) -> None:
        if self._project_frame is not None:
            self._project_frame.dispatcher.confirm_prompts = bool(self.var_confirm_prompts.get())

    def _toggle_show_coords(self) -> None:
        if self._project_frame is not None:
            self._project_frame.set_show_coords(bool(self.var_show_coords.get()))

    def _on_prompt_pending(self, pending: PendingPromptAck) -> None:
        self.var_prompt_banner.set(f"Controller waiting on task bit {pending.bit}: {pending.message}")
        self.prompt_banner.pack(side=tk.TOP, fill=tk.X, before=self.paned)

    def _confirm_prompts(self) -> None:
        if self.hw_session is not None:
            self.hw_session.confirm_pending_prompts()
        self.prompt_banner.pack_forget()

    def load_project(self, project: Any, *, start_sim: bool = True) -> None:
        self._stop_sim()
        self.disconnect(restart_sim=False)
        self.project = project
        self.var_target.set(project.target)
        for child in self.plate_container.winfo_children():
            child.destroy()
        self._project_frame = TkProjectFrame(
            self.plate_container,
            project,
            on_event=self._handle_ui_event,
            prompter_widget=self.prompter_text,
            working_dir=self.working_dir,
            confirm_prompts=bool(self.var_confirm_prompts.get()),
            on_log=self.log,
            on_prompt_pending=self._on_prompt_pending,
            on_append_log_file=self._append_log_file,
            show_coords=bool(self.var_show_coords.get()),
        )
        self._project_frame.pack(fill=tk.BOTH, expand=True)
        wrap_dispatcher_for_tk_threads(self._project_frame.dispatcher, self._tk_bridge)
        self._refresh_cache_status()
        if not self.attach_only:
            self.log(f"Loaded project {project.name!r} ({len(self._project_frame.dispatcher.controls)} controls)")
        if start_sim:
            # Defer startup until Tkinter enters mainloop so worker threads never race widget creation
            self.root.after(10, self._start_sim)

    def _refresh_cache_status(self) -> None:
        path = self._cache_file_path()
        if path.is_file():
            try:
                cache = SymbolCache.load(path)
                self.symbol_cache = cache
                tag = "MATCH" if cache.matches_hash(self._project_source_hash()) else "STALE"
                self.var_cache_status.set(f"Cache: {path.name} [{tag}]")
                return
            except Exception as exc:
                self.var_cache_status.set(f"Cache error: {exc}")
                return
        self.symbol_cache = None
        self.var_cache_status.set(f"Cache: none ({path.name})")

    def _handle_ui_event(self, control_path: str, event_name: str) -> None:
        if self.hw_session is not None and self.hw_session.connected:
            try:
                esc = self.hw_session.trigger_ui_event(control_path, event_name)
                self.log(f"BeginTask({control_path}.{event_name}) -> escape={esc}")
            except Exception as exc:
                self.log(f"[ERROR] {control_path}.{event_name}: {exc}")
            return
        if self.runtime is not None:
            self.runtime.trigger_ui_event(control_path, event_name)

    def _start_sim(self) -> None:
        self._stop_sim()
        if self.project is None or self._project_frame is None:
            return
        self.runtime = self.project.create_runtime(
            dispatcher=self._project_frame.dispatcher,
            working_dir=self.working_dir,
            speed_scale=1.0,
            tick_ms=self.SIM_TICK_MS,
            on_log=self.log,
        )
        self.runtime.start(run_startup=True)
        self.var_status.set(f"Offline Simulation — {self.project.name}")
        self._sim_job = self.root.after(self.SIM_TICK_MS, self._sim_tick)

    def _stop_sim(self) -> None:
        if self._sim_job is not None:
            try:
                self.root.after_cancel(self._sim_job)
            except Exception:
                pass
            self._sim_job = None
        if self.runtime is not None:
            self.runtime.stop_all_tasks()
            self.runtime = None

    def _sim_tick(self) -> None:
        self._sim_job = None
        if self.runtime is None:
            return
        self.runtime.step()
        self._sim_job = self.root.after(self.SIM_TICK_MS, self._sim_tick)

    def attach(self, *, keep_running: bool = True) -> None:
        if self.project is None or self._project_frame is None or self._is_compiling:
            return
        cache_path = self._cache_file_path()
        if not cache_path.is_file():
            if messagebox.askyesno("No Symbol Cache", f"Symbol cache not found at:\n{cache_path}\n\nImport SymbolTree.lst now?"):
                self._import_symbol_tree()
            return
        cache = SymbolCache.load(cache_path)
        self._stop_sim()
        self.disconnect(restart_sim=False)
        try:
            session, summary = self.project.attach_without_compile(
                cache,
                target=self.var_target.get(),
                port=int(self.var_port.get()),
                keep_running=keep_running,
                snap_dir=self.snap_dir,
                explicit_dll=self.explicit_dll or None,
                dispatcher=self._project_frame.dispatcher,
                on_log=self.log,
            )
            self.hw_session = session
            self._conn_mode = "SIM" if summary.simulation else f"ID=0x{summary.identity:04X}"
            self._conn_linked = summary.controls_linked + summary.aliases_linked
            self._start_poll()
            mode = "Attached (Keep Running)" if keep_running else "Attached (Setup Restarted)"
            self.var_status.set(f"{mode} [{self._conn_mode}] — {self._conn_linked} handles")
        except Exception as exc:
            self.disconnect(restart_sim=False)
            self.var_status.set(f"Attach failed: {exc}")
            self.log(f"[ERROR] Attach failed: {exc}")
            messagebox.showerror("Attach Failed", str(exc))

    def compile_and_write(self) -> None:
        if self.project is None or self._project_frame is None or self._is_compiling:
            return
        target = self.var_target.get()
        port = int(self.var_port.get())
        flash = bool(self.var_flash.get())
        cache_path = self._cache_file_path()

        self._stop_sim()
        self.disconnect(restart_sim=False)
        self._is_compiling = True
        self.btn_attach.configure(state=tk.DISABLED)
        self.btn_compile.configure(state=tk.DISABLED)

        def worker() -> None:
            try:
                session, cache = self.project.compile_and_write(
                    target=target,
                    port=port,
                    snap_dir=self.snap_dir,
                    explicit_dll=self.explicit_dll or None,
                    compile_to_flash=flash,
                    cache_path=cache_path,
                    dispatcher=self._project_frame.dispatcher,
                    on_status=lambda msg: self._ui_queue.put(("status", msg)),
                )
                self._ui_queue.put(("done", session, cache))
            except Exception as exc:
                self._ui_queue.put(("err", str(exc)))

        threading.Thread(target=worker, daemon=True).start()
        self.root.after(100, self._drain_compile_queue)

    def _drain_compile_queue(self) -> None:
        while True:
            try:
                event = self._ui_queue.get_nowait()
            except queue.Empty:
                break
            if event[0] == "status":
                self.var_status.set(event[1])
                self.log(event[1])
            elif event[0] == "done":
                _, session, cache = event
                self._is_compiling = False
                self.btn_attach.configure(state=tk.NORMAL)
                self.btn_compile.configure(state=tk.NORMAL)
                self.hw_session = session
                self.symbol_cache = cache
                self._refresh_cache_status()
                _, summary = self.project.attach_without_compile(
                    cache,
                    dll_client=session.dll_client,
                    dispatcher=self._project_frame.dispatcher,
                    keep_running=False,
                    connect_first=False,
                    on_log=self.log,
                )
                self._conn_mode = "SIM" if summary.simulation else f"ID=0x{summary.identity:04X}"
                self._conn_linked = summary.controls_linked + summary.aliases_linked
                self._start_poll()
                self.var_status.set(f"Compiled & Attached [{self._conn_mode}] — {self._conn_linked} handles")
                return
            elif event[0] == "err":
                self._is_compiling = False
                self.btn_attach.configure(state=tk.NORMAL)
                self.btn_compile.configure(state=tk.NORMAL)
                self.log(f"[COMPILE ERROR] {event[1]}")
                messagebox.showerror("Compile Error", event[1])
                return
        if self._is_compiling:
            self.root.after(100, self._drain_compile_queue)

    def _import_symbol_tree(self) -> None:
        if self.project is None:
            return
        selected = filedialog.askopenfilename(title="Import SymbolTree.lst", filetypes=[("Symbol Tree", "*.lst;*.txt"), ("All", "*.*")])
        if not selected:
            return
        cache = SymbolCache.from_symbol_tree_file(
            selected,
            project_name=self.project.name,
            source_sha256=self._project_source_hash(),
            target=self.var_target.get(),
            compile_to_flash=bool(self.var_flash.get()),
        )
        out = self._cache_file_path()
        cache.save(out)
        self._refresh_cache_status()
        self.log(f"Imported {selected} -> {out.name} ({len(cache.variables)} vars, {len(cache.tasks)} tasks)")

    def _export_dsm(self) -> None:
        if self.project is None:
            return
        target = filedialog.asksaveasfilename(defaultextension=".dsm", filetypes=[("Snap2Motion Project", "*.dsm")])
        if not target:
            return
        saved = self.project.save_dsm(target)
        self.log(f"Exported project to {saved}")

    def _start_poll(self) -> None:
        self._stop_poll()
        self._poll_ticks = 0
        self._poll_msgs_total = 0
        self._poll_t0 = time.monotonic()
        self._poll_job = self.root.after(self.POLL_INTERVAL_MS, self._poll_step)

    def _stop_poll(self) -> None:
        if self._poll_job is not None:
            try:
                self.root.after_cancel(self._poll_job)
            except Exception:
                pass
            self._poll_job = None

    def _poll_step(self) -> None:
        self._poll_job = None
        if self.hw_session is None or not self.hw_session.connected:
            return
        try:
            count = self.hw_session.poll()
            self._poll_ticks += 1
            self._poll_msgs_total += count
            now = time.monotonic()
            dt = now - self._poll_t0
            if dt >= 1.0:
                hz = self._poll_ticks / dt
                self._poll_ticks = 0
                self._poll_t0 = now
                self.var_status.set(f"Connected [{self._conn_mode}] — {self._conn_linked} handles | {hz:.0f} Hz | {self._poll_msgs_total} msgs")
        except MotionDllError as exc:
            self.log(f"[ERROR] Mailbox poll error: {exc}")
            self.disconnect(restart_sim=False)
            return
        self._poll_job = self.root.after(self.POLL_INTERVAL_MS, self._poll_step)

    def open_inspector(self) -> None:
        if self._inspector is not None:
            try:
                if self._inspector.window.winfo_exists():
                    self._inspector.focus()
                    return
            except Exception:
                pass
        self._inspector = TkRuntimeInspector(self.root, get_runtime=lambda: self.runtime)

    def stop_all_tasks(self) -> None:
        if self.hw_session is not None and self.hw_session.connected:
            self.hw_session.shutdown_tasks()
            self.log("ShutdownTasks() sent to controller.")
        elif self.runtime is not None:
            self.runtime.stop_all_tasks()
            self.log("All simulated tasks stopped.")

    def disconnect(self, *, restart_sim: bool = False) -> None:
        self._stop_poll()
        self.prompt_banner.pack_forget()
        was_connected = self.hw_session is not None
        if self.hw_session is not None:
            self.hw_session.close()
            self.hw_session = None
            self.var_status.set("Disconnected")
            self.log("Disconnected from controller.")
        if restart_sim and was_connected and self.project is not None:
            self._start_sim()

    def _on_close(self) -> None:
        if self._drain_job is not None:
            try:
                self.root.after_cancel(self._drain_job)
            except Exception:
                pass
            self._drain_job = None
        self._stop_sim()
        self._tk_bridge.clear()
        if self._inspector is not None:
            self._inspector.close()
            self._inspector = None
        self.disconnect(restart_sim=False)
        self.root.destroy()
