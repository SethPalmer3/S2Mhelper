"""Custom Fast-Attach PC UI Host for Snap2Motion .DSM projects (Tkinter + MotionBridge32).

Renders any Snap2Motion .DSM project's UI (plates, buttons, statics, editors, listboxes,
Prompter, and host TFile I/O) and talks to MotionLib32.dll via 32-bit MotionBridge32.exe.

Key modes:
  1. Fast-Attach Mode (~1-2s startup): Loads cached symbol addresses (<project>.<target>.symcache.json),
     connects to the already-flashed controller, pokes all UI control handles, sets HostPresent=1,
     and starts servicing the shared-memory mailbox loop — NO recompilation!
  2. Compile-Once & Cache Mode: Runs MotionLib32.dll Compile() once (with CompileToFlash),
     saves exact controller symbol addresses to .symcache.json, and attaches immediately.
  3. Offline Preview Mode: Opens and renders any .DSM project immediately with no hardware attached.

Usage:
    python -m ui_host.dsm_ui_app [path/to/project.dsm] [--target oem-2t] [--port 0] [--auto-attach]
"""
from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Any

# Ensure parent snap2motion_compiler directory is importable when run as a script
_THIS_DIR = Path(__file__).resolve().parent
_ROOT_DIR = _THIS_DIR.parent
if str(_ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(_ROOT_DIR))

from douloi_compiler import TARGET_PROFILES
from ui_host.bridge_client import MockMotionBridge, MotionBridgeClient, MotionBridgeError
from ui_host.mailbox_service import ERR_OK, MailboxDispatcher
from ui_host.offline_sim import OfflineSimulator
from ui_host.symbol_cache import SymbolCache, compile_project_and_cache_symbols

from ui_host.sim_inspector import SimInspectorWindow
from ui_host.tk_adapters import (
    TkButtonAdapter,
    TkComboBoxAdapter,
    TkEditorAdapter,
    TkListBoxAdapter,
    TkPlateAdapter,
    TkPrompterAdapter,
    TkStaticAdapter,
    delphi_color_to_hex,
    make_tk_font,
)

def load_dsm_project(dsm_path: str | Path, snap_dir: str | Path = r"C:\Program Files (x86)\Snap2Motion") -> Any:
    """Load a .DSM, .json, or --split workspace directory via dsm_decompiler."""
    for candidate in (_ROOT_DIR, Path(snap_dir)):
        if (candidate / "dsm_decompiler.py").is_file():
            if str(candidate) not in sys.path:
                sys.path.insert(0, str(candidate))
            break
    import dsm_decompiler

    p = Path(dsm_path)
    if p.is_dir():
        return dsm_decompiler.DouloiProject.load_workspace(p)
    if p.suffix.lower() == ".json":
        return dsm_decompiler.DouloiProject.load_json(p)
    return dsm_decompiler.DouloiProject.loads(p.read_text(encoding="latin-1", errors="replace"))


# ---------------------------------------------------------------------------
# Main Custom UI Application
# ---------------------------------------------------------------------------

class Snap2MotionUIApp:
    """Standalone custom UI host for Snap2Motion .DSM projects."""

    POLL_INTERVAL_MS = 10
    SIM_TICK_MS = 20

    def __init__(
        self,
        root: tk.Tk,
        *,
        dsm_path: str | Path | None = None,
        target: str = "oem-2t",
        port: int = 0,
        snap_dir: str | Path = r"C:\Program Files (x86)\Snap2Motion",
        auto_attach: bool = False,
        offline_sim: bool = True,
        enable_log_file: bool = True,
        attach_only: bool = False,
    ) -> None:
        self.root = root
        self.attach_only = bool(attach_only)
        self.root.title("Snap2Motion — Hardware Attach" if self.attach_only else "Snap2Motion Fast-Attach UI Host")
        self.root.geometry("960x960")
        self.root.minsize(720, 600)

        self.snap_dir = Path(snap_dir)
        self.dsm_path: Path | None = Path(dsm_path) if dsm_path else None
        self.project: Any = None
        self.symbol_cache: SymbolCache | None = None
        self.bridge: MotionBridgeClient | MockMotionBridge | None = None
        self.dispatcher: MailboxDispatcher | None = None
        self.offline_sim: OfflineSimulator | None = None
        self._sim_inspector: SimInspectorWindow | None = None

        self._poll_job: str | None = None
        self._sim_job: str | None = None
        self._ui_queue: queue.Queue[Any] = queue.Queue()
        self._plate_tabs: dict[str, tk.Frame] = {}
        self._next_handle = 1001
        self._is_compiling = False

        # Automatic session log file + hardware heartbeat counters
        self.enable_log_file = enable_log_file
        self.log_file_path: Path | None = None
        self._log_dir_ready: Path | None = None
        self._poll_ticks = 0
        self._poll_msgs_total = 0
        self._poll_window_t0 = 0.0
        self._last_poll_hz = 0.0
        self._conn_mode_str = ""
        self._conn_linked = 0

        # Toolbar variables
        self.var_target = tk.StringVar(value=target)
        self.var_port = tk.StringVar(value=str(port))
        self.var_flash = tk.BooleanVar(value=True)
        self.var_run_setup = tk.BooleanVar(value=True)
        self.var_offline_sim = tk.BooleanVar(value=bool(offline_sim) and not self.attach_only)
        self.var_status = tk.StringVar(value="Offline Mode — Ready")
        self.var_cache_status = tk.StringVar(value="Cache: none")

        self._build_chrome()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        if self.dsm_path and self.dsm_path.exists():
            self.load_project(self.dsm_path, start_sim=(not auto_attach and not self.attach_only))
            if auto_attach:
                self.root.after(200, self.fast_attach)

    # --- Window Chrome ---

    def _build_chrome(self) -> None:
        # Top Toolbar
        bar = ttk.Frame(self.root, padding=(6, 4))
        bar.pack(side=tk.TOP, fill=tk.X)

        if self.attach_only:
            self.btn_attach = tk.Button(
                bar, text="Attach", bg="#1F7A3E", fg="#FFFFFF",
                activebackground="#196332", activeforeground="#FFFFFF",
                relief=tk.RAISED, padx=10, command=self.fast_attach,
            )
            self.btn_attach.pack(side=tk.LEFT, padx=(0, 6))
            self.btn_reattach = tk.Button(bar, text="Re-Attach")
            self.btn_compile = ttk.Button(bar, text="Compile")
            self.btn_stop = tk.Button(bar, text="STOP TASKS")
            ttk.Label(bar, text="Port:").pack(side=tk.LEFT)
            ttk.Combobox(
                bar, textvariable=self.var_port,
                values=["0"] + [str(i) for i in range(1, 26)], width=4, state="readonly",
            ).pack(side=tk.LEFT, padx=(2, 8))
            self.btn_disconnect = ttk.Button(bar, text="Disconnect", command=lambda: self.disconnect(restart_sim=False))
            self.btn_disconnect.pack(side=tk.RIGHT)
            ttk.Separator(self.root, orient=tk.HORIZONTAL).pack(side=tk.TOP, fill=tk.X)
            paned = ttk.PanedWindow(self.root, orient=tk.VERTICAL)
            paned.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
            self.notebook = ttk.Notebook(paned)
            paned.add(self.notebook, weight=5)
            log_frame = ttk.LabelFrame(paned, text="Prompter", padding=4)
            paned.add(log_frame, weight=1)
            log_top = ttk.Frame(log_frame)
            log_top.pack(side=tk.TOP, fill=tk.X)
            ttk.Button(log_top, text="Clear Log", command=self._clear_prompter).pack(side=tk.RIGHT)
            text_wrap = ttk.Frame(log_frame)
            text_wrap.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
            self.prompter_text = tk.Text(
                text_wrap, height=8, bg="#111827", fg="#E5E7EB",
                font=("Consolas", 9), state=tk.DISABLED, wrap=tk.WORD,
            )
            sb = ttk.Scrollbar(text_wrap, orient=tk.VERTICAL, command=self.prompter_text.yview)
            self.prompter_text.configure(yscrollcommand=sb.set)
            self.prompter_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
            sb.pack(side=tk.RIGHT, fill=tk.Y)
            return

        ttk.Button(bar, text="Open .DSM...", command=self._choose_dsm).pack(side=tk.LEFT, padx=(0, 6))

        ttk.Label(bar, text="Target:").pack(side=tk.LEFT)
        target_cb = ttk.Combobox(
            bar,
            textvariable=self.var_target,
            values=sorted(TARGET_PROFILES.keys()),
            width=11,
            state="readonly",
        )
        target_cb.pack(side=tk.LEFT, padx=(2, 8))
        target_cb.bind("<<ComboboxSelected>>", lambda _e: self._refresh_cache_indicator())

        ttk.Label(bar, text="Port:").pack(side=tk.LEFT)
        port_cb = ttk.Combobox(
            bar,
            textvariable=self.var_port,
            values=["0"] + [str(i) for i in range(1, 17)],
            width=4,
            state="readonly",
        )
        port_cb.pack(side=tk.LEFT, padx=(2, 8))

        ttk.Checkbutton(bar, text="Flash", variable=self.var_flash).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Checkbutton(bar, text="Run Setup", variable=self.var_run_setup).pack(side=tk.LEFT, padx=(0, 10))

        self.btn_attach = tk.Button(
            bar,
            text="Fast Attach (No Compile)",
            bg="#1F7A3E",
            fg="#FFFFFF",
            activebackground="#196332",
            activeforeground="#FFFFFF",
            relief=tk.RAISED,
            padx=8,
            command=self.fast_attach,
        )
        self.btn_attach.pack(side=tk.LEFT, padx=(0, 6))

        self.btn_reattach = tk.Button(
            bar,
            text="Re-Attach (Keep Running)",
            bg="#1D4ED8",
            fg="#FFFFFF",
            activebackground="#1E40AF",
            activeforeground="#FFFFFF",
            relief=tk.RAISED,
            padx=8,
            command=self.reattach_keep_running,
        )
        self.btn_reattach.pack(side=tk.LEFT, padx=(0, 6))

        self.btn_compile = ttk.Button(bar, text="Compile Once & Cache", command=self.compile_once_and_cache)
        self.btn_compile.pack(side=tk.LEFT, padx=(0, 6))

        ttk.Button(bar, text="Import SymbolTree...", command=self._import_symbol_tree).pack(side=tk.LEFT, padx=(0, 6))

        self.btn_stop = tk.Button(
            bar,
            text="STOP TASKS",
            bg="#B91C1C",
            fg="#FFFFFF",
            activebackground="#991B1B",
            activeforeground="#FFFFFF",
            padx=8,
            command=self.stop_all_tasks,
        )
        self.btn_stop.pack(side=tk.RIGHT, padx=(6, 0))

        self.btn_disconnect = ttk.Button(bar, text="Disconnect", command=lambda: self.disconnect(restart_sim=True))
        self.btn_disconnect.pack(side=tk.RIGHT)

        # Second info & offline simulator strip
        info_bar = ttk.Frame(self.root, padding=(6, 2))
        info_bar.pack(side=tk.TOP, fill=tk.X)
        ttk.Label(info_bar, textvariable=self.var_status, font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT)

        ttk.Button(info_bar, text="Sim I/O & Axes...", command=self.open_sim_inspector).pack(side=tk.RIGHT, padx=(6, 0))
        ttk.Button(info_bar, text="Reset Sim", command=self.reset_offline_sim).pack(side=tk.RIGHT, padx=(4, 0))
        ttk.Checkbutton(
            info_bar,
            text="Offline Sim",
            variable=self.var_offline_sim,
            command=self._on_toggle_offline_sim,
        ).pack(side=tk.RIGHT, padx=(8, 4))
        ttk.Label(info_bar, textvariable=self.var_cache_status, foreground="#555555").pack(side=tk.RIGHT)

        ttk.Separator(self.root, orient=tk.HORIZONTAL).pack(side=tk.TOP, fill=tk.X)

        # Main vertical paned area: Top = Plate Notebook, Bottom = Prompter / Log
        paned = ttk.PanedWindow(self.root, orient=tk.VERTICAL)
        paned.pack(side=tk.TOP, fill=tk.BOTH, expand=True)

        self.notebook = ttk.Notebook(paned)
        paned.add(self.notebook, weight=5)

        # Bottom Prompter & Controller Log Panel
        log_frame = ttk.LabelFrame(paned, text="Prompter & Controller Log", padding=4)
        paned.add(log_frame, weight=1)

        log_top = ttk.Frame(log_frame)
        log_top.pack(side=tk.TOP, fill=tk.X)
        ttk.Button(log_top, text="Clear Log", command=self._clear_prompter).pack(side=tk.RIGHT)

        text_wrap = ttk.Frame(log_frame)
        text_wrap.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        self.prompter_text = tk.Text(
            text_wrap,
            height=8,
            bg="#111827",
            fg="#E5E7EB",
            font=("Consolas", 9),
            state=tk.DISABLED,
            wrap=tk.WORD,
        )
        sb = ttk.Scrollbar(text_wrap, orient=tk.VERTICAL, command=self.prompter_text.yview)
        self.prompter_text.configure(yscrollcommand=sb.set)
        self.prompter_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)

    # --- Logging ---

    def _append_session_log(self, line: str) -> None:
        if not self.enable_log_file:
            return
        try:
            base_dir = self.dsm_path.parent if self.dsm_path is not None else Path.cwd()
            log_dir = base_dir / "logs"
            if self._log_dir_ready != log_dir:
                log_dir.mkdir(parents=True, exist_ok=True)
                self._log_dir_ready = log_dir
            log_path = log_dir / f"ui_host_{datetime.now().strftime('%Y-%m-%d')}.log"
            self.log_file_path = log_path
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except OSError:
            pass

    def log(self, msg: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        formatted = f"[{ts}] {msg}"
        self.prompter_text.configure(state=tk.NORMAL)
        self.prompter_text.insert(tk.END, formatted + "\n")
        self.prompter_text.see(tk.END)
        self.prompter_text.configure(state=tk.DISABLED)
        self._append_session_log(formatted)

    def _clear_prompter(self) -> None:
        self.prompter_text.configure(state=tk.NORMAL)
        self.prompter_text.delete("1.0", tk.END)
        self.prompter_text.configure(state=tk.DISABLED)

    # --- Project Loading & UI Rendering ---

    def _choose_dsm(self) -> None:
        path = filedialog.askopenfilename(
            title="Open Snap2Motion Project",
            filetypes=[("Snap2Motion Projects", "*.dsm;*.DSM;*.json"), ("All Files", "*.*")],
        )
        if path:
            self.load_project(Path(path))

    def load_project(self, dsm_path: str | Path, *, start_sim: bool = True) -> None:
        self._stop_offline_sim()
        self.disconnect(restart_sim=False)
        p = Path(dsm_path)
        self.project = load_dsm_project(p, snap_dir=self.snap_dir)
        self.dsm_path = p
        self.root.title(f"Snap2Motion Fast-Attach UI — {p.name}")

        self._rebuild_ui_from_project()
        self._refresh_cache_indicator()
        self.log(f"Loaded project {p} ({len(self.dispatcher.controls)} UI controls registered)")

        if start_sim and self.var_offline_sim.get():
            self._start_offline_sim()
        else:
            self.var_status.set(f"Offline Preview — Loaded {p.name} ({len(self.dispatcher.controls)} controls)")

    def _refresh_cache_indicator(self) -> None:
        if self.dsm_path is None:
            self.var_cache_status.set("Cache: none")
            return
        cache_file = SymbolCache.default_cache_path(self.dsm_path, self.var_target.get())
        if cache_file.is_file():
            try:
                c = SymbolCache.load(cache_file)
                self.symbol_cache = c
                if self.dispatcher is not None:
                    self.dispatcher.symbol_cache = c
                match = c.matches_dsm(self.dsm_path)
                tag = "MATCH" if match else "STALE (.dsm modified)"
                self.var_cache_status.set(
                    f"Cache: {cache_file.name} [{tag}, {len(c.variables)} vars / {len(c.tasks)} tasks]"
                )
                return
            except Exception as exc:
                self.var_cache_status.set(f"Cache error: {exc}")
                return
        self.symbol_cache = None
        self.var_cache_status.set(f"Cache: not built yet ({cache_file.name})")

    def _rebuild_ui_from_project(self) -> None:
        # Clear existing tabs
        for tab_id in list(self.notebook.tabs()):
            self.notebook.forget(tab_id)
        self._plate_tabs.clear()
        self._next_handle = 1001

        work_dir = self.dsm_path.parent if self.dsm_path else Path(".")
        self.dispatcher = MailboxDispatcher(
            working_dir=work_dir,
            symbol_cache=self.symbol_cache,
            on_log=self.log,
            on_escape=lambda code, msg: self.log(f"[ESCAPE {code}] {msg}"),
            on_open_dialog=self._handle_open_file_dialog,
            on_save_dialog=self._handle_save_file_dialog,
        )

        # Register global Prompter
        prompter_hdl = self._alloc_handle()
        prompter_adapter = TkPrompterAdapter(
            prompter_hdl,
            self.prompter_text,
            on_prompt_input=self._prompt_user_line,
            on_line=self._append_session_log,
        )
        self.dispatcher.register_control(prompter_adapter)

        # Collect all plates recursively; render every plate that has visible non-plate controls (plus root)
        all_plates: list[tuple[Any, str]] = []

        def collect_plates(ctrl: Any, prefix: str) -> None:
            full = f"{prefix}.{ctrl.name}" if prefix else ctrl.name
            if getattr(ctrl, "class_name", "") == "TControlPlate":
                all_plates.append((ctrl, full))
                for child in getattr(ctrl, "children", ()):
                    collect_plates(child, full)

        for root_ctrl in getattr(self.project, "controls", ()):
            collect_plates(root_ctrl, "")

        # Order tabs so primary UI plates with the most controls are easy to access, with Main first
        self._plate_models: dict[str, tuple[Any, list[Any]]] = {}
        for plate, full_path in all_plates:
            ui_children = [
                ch for ch in getattr(plate, "children", ())
                if getattr(ch, "class_name", "") != "TControlPlate"
            ]
            self._plate_models[full_path.upper()] = (plate, ui_children)
            plate_hdl = self._alloc_handle()

            canvas_surface: tk.Canvas | None = None
            cw = max(200, plate.bottom_right[0] - plate.top_left[0])
            ch_h = max(120, plate.bottom_right[1] - plate.top_left[1])
            origin_off = (0, 0)

            if ui_children or "." not in full_path:
                tab_frame, canvas_surface, cw, ch_h, origin_off = self._build_plate_tab(
                    plate, full_path, ui_children
                )
                self._plate_tabs[full_path.upper()] = tab_frame
                tab_label = (getattr(plate, "title", "") or plate.name).strip() or plate.name
                self.notebook.add(tab_frame, text=tab_label)

            self.dispatcher.register_control(
                TkPlateAdapter(
                    plate_hdl,
                    full_path,
                    on_popup=self._select_plate_tab,
                    on_close=self._close_plate_tab,
                    canvas=canvas_surface,
                    canvas_w=cw,
                    canvas_h=ch_h,
                    origin_offset=origin_off,
                    on_materialize=self._materialize_plate_tab,
                )
            )

        # If a child plate has the main operator UI (>15 controls), select its tab by default
        if len(all_plates) >= 2:
            best_idx = 0
            best_cnt = -1
            for idx, (plate, full_path) in enumerate(
                [(p, fp) for p, fp in all_plates if fp.upper() in self._plate_tabs]
            ):
                cnt = sum(1 for ch in getattr(plate, "children", ()) if ch.class_name != "TControlPlate")
                if cnt > best_cnt:
                    best_cnt = cnt
                    best_idx = idx
            if best_cnt > 15:
                self.notebook.select(best_idx)

    def _alloc_handle(self) -> int:
        h = self._next_handle
        self._next_handle += 1
        return h

    def _select_plate_tab(self, path: str) -> None:
        tab = self._plate_tabs.get(path.upper())
        if tab is not None:
            try:
                self.notebook.select(tab)
            except tk.TclError:
                pass

    def _close_plate_tab(self, path: str) -> None:
        # Switch back to tab 0 (Main) if current tab is closed
        if self.notebook.tabs():
            self.notebook.select(0)

    def _materialize_plate_tab(self, path: str):
        """Lazily create a tab + drawing canvas for an initially-empty plate when PopUp or Draw* is called."""
        key = path.upper()
        if key in self._plate_tabs:
            return None
        info = self._plate_models.get(key)
        if info is None:
            return None
        plate, ui_children = info
        tab_frame, surface, cw, ch_h, origin_off = self._build_plate_tab(plate, path, ui_children)
        self._plate_tabs[key] = tab_frame
        tab_label = (getattr(plate, "title", "") or plate.name).strip() or plate.name
        self.notebook.add(tab_frame, text=tab_label)
        return surface, cw, ch_h, origin_off

    def _build_plate_tab(
        self, plate: Any, plate_path: str, ui_children: list[Any]
    ) -> tuple[tk.Frame, tk.Canvas, int, int, tuple[int, int]]:
        outer = tk.Frame(self.notebook)
        px1, py1 = plate.top_left
        px2, py2 = plate.bottom_right
        plate_w = max(200, px2 - px1)
        plate_h = max(120, py2 - py1)

        # Ensure canvas covers any slightly-out-of-bounds controls
        min_x = 0
        min_y = 0
        max_x = plate_w
        max_y = plate_h
        for ch in ui_children:
            cx1, cy1 = ch.top_left
            cx2, cy2 = ch.bottom_right
            min_x = min(min_x, cx1 - px1)
            min_y = min(min_y, cy1 - py1)
            max_x = max(max_x, cx2 - px1 + 16)
            max_y = max(max_y, cy2 - py1 + 16)

        off_x = -min_x if min_x < 0 else 0
        off_y = -min_y if min_y < 0 else 0
        canvas_w = max_x + off_x
        canvas_h = max_y + off_y

        bg_hex = delphi_color_to_hex(plate.bg_color, default="#FFFFFF")

        # Scrollable viewport for plates larger than the host window
        viewport = tk.Canvas(outer, bg="#E5E7EB", highlightthickness=0)
        vbar = ttk.Scrollbar(outer, orient=tk.VERTICAL, command=viewport.yview)
        hbar = ttk.Scrollbar(outer, orient=tk.HORIZONTAL, command=viewport.xview)
        viewport.configure(yscrollcommand=vbar.set, xscrollcommand=hbar.set)

        vbar.pack(side=tk.RIGHT, fill=tk.Y)
        hbar.pack(side=tk.BOTTOM, fill=tk.X)
        viewport.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        # Plate surface is a tk.Canvas so TPlate.DrawLine/Rectangle/Ellipse/Text/BitMap paint directly behind controls
        surface = tk.Canvas(
            viewport,
            width=canvas_w,
            height=canvas_h,
            bg=bg_hex,
            highlightthickness=1,
            highlightbackground="#9CA3AF",
        )
        viewport.create_window((12, 12), window=surface, anchor="nw")
        viewport.configure(scrollregion=(0, 0, canvas_w + 24, canvas_h + 24))

        # Mouse wheel scrolling
        def _on_mousewheel(event):
            viewport.yview_scroll(int(-1 * (event.delta / 120)), "units")

        surface.bind("<MouseWheel>", _on_mousewheel)
        viewport.bind("<MouseWheel>", _on_mousewheel)

        # Render every child control at exact Snap2Motion coordinates
        for ch in ui_children:
            self._create_control_widget(surface, plate_path, ch, px1 - off_x, py1 - off_y, bg_hex)

        return outer, surface, plate_w, plate_h, (off_x, off_y)

    def _create_control_widget(
        self,
        parent: tk.Frame,
        plate_path: str,
        ctrl: Any,
        origin_x: int,
        origin_y: int,
        plate_bg: str,
    ) -> None:
        assert self.dispatcher is not None
        if ctrl.class_name == "TBitmapPart":
            # Visual-only bitmap part on a plate (no runtime variable or mailbox handle)
            x1, y1 = ctrl.top_left
            x2, y2 = ctrl.bottom_right
            x = x1 - origin_x
            y = y1 - origin_y
            parent.create_rectangle(x, y, x2 - origin_x, y2 - origin_y, outline="#9CA3AF", dash=(2, 2))
            return
        ctrl_path = f"{plate_path}.{ctrl.name}"
        hdl = self._alloc_handle()

        x1, y1 = ctrl.top_left
        x2, y2 = ctrl.bottom_right
        x = x1 - origin_x
        y = y1 - origin_y
        w = max(12, x2 - x1)
        h = max(12, y2 - y1)

        font = make_tk_font(ctrl.font_name, ctrl.font_size, ctrl.font_flag)
        fg = delphi_color_to_hex(ctrl.font_color, default="#000000")
        cls = ctrl.class_name

        if cls == "TControlButton":
            bg = delphi_color_to_hex(ctrl.bg_color, default="#E5E7EB")
            btn = tk.Button(
                parent,
                text=getattr(ctrl, "caption", ctrl.name),
                font=font,
                bg=bg,
                fg=fg,
                relief=tk.RAISED,
                borderwidth=1,
                command=lambda p=ctrl_path: self._fire_control_event(p, "Click"),
            )
            btn.place(x=x, y=y, width=w, height=h)
            proc_names = {pr.defined_name.upper() for pr in getattr(ctrl, "procedures", ())}
            if "MOUSEDOWN" in proc_names:
                btn.bind("<ButtonPress-1>", lambda _e, p=ctrl_path: self._fire_control_event(p, "MouseDown"), add="+")
            if "MOUSEUP" in proc_names:
                btn.bind("<ButtonRelease-1>", lambda _e, p=ctrl_path: self._fire_control_event(p, "MouseUp"), add="+")
            self.dispatcher.register_control(TkButtonAdapter(hdl, ctrl_path, btn))

        elif cls == "TControlStatic":
            bg = delphi_color_to_hex(ctrl.bg_color, default=plate_bg)
            init_txt = getattr(ctrl, "text", "")
            lbl = tk.Label(
                parent,
                text=init_txt,
                font=font,
                bg=bg,
                fg=fg,
                anchor="w",
                justify=tk.LEFT,
                relief=tk.GROOVE if h >= 15 and w >= 15 and not init_txt else tk.FLAT,
                borderwidth=1 if not init_txt else 0,
            )
            lbl.place(x=x, y=y, width=w, height=h)
            self.dispatcher.register_control(TkStaticAdapter(hdl, ctrl_path, lbl, init_txt))

        elif cls == "TControlEditor":
            bg = delphi_color_to_hex(ctrl.bg_color, default="#FFFFFF")
            var = tk.StringVar(value=getattr(ctrl, "default_value", ""))
            align_map = {0: "left", 1: "center", 2: "right"}
            justify = align_map.get(getattr(ctrl, "text_alignment", 0), "left")
            ent = tk.Entry(
                parent,
                textvariable=var,
                font=font,
                bg=bg,
                fg=fg,
                justify=justify,
                relief=tk.SUNKEN,
                borderwidth=1,
            )
            ent.place(x=x, y=y, width=w, height=h)
            ent.bind("<Return>", lambda _e, p=ctrl_path: self._fire_control_event(p, "EnterKeyPressed"))
            self.dispatcher.register_control(TkEditorAdapter(hdl, ctrl_path, ent, var))

        elif cls == "TControlListBox":
            list_style = int(getattr(ctrl, "list_style", 1))
            proc_names = {pr.defined_name.upper() for pr in getattr(ctrl, "procedures", ())}
            if list_style == 2:
                # Drop-down combobox style
                var = tk.StringVar(value="")
                cb = ttk.Combobox(
                    parent,
                    textvariable=var,
                    font=font,
                    state="readonly",
                )
                cb.place(x=x, y=y, width=w, height=max(20, min(h, 28)))
                if "CLICK" in proc_names:
                    cb.bind("<<ComboboxSelected>>", lambda _e, p=ctrl_path: self._fire_control_event(p, "Click"), add="+")
                self.dispatcher.register_control(TkComboBoxAdapter(hdl, ctrl_path, cb, var))
            else:
                bg = delphi_color_to_hex(ctrl.bg_color, default="#FFFFFF")
                lb = tk.Listbox(
                    parent,
                    font=font,
                    bg=bg,
                    fg=fg,
                    relief=tk.SUNKEN,
                    borderwidth=1,
                    exportselection=False,
                )
                lb.place(x=x, y=y, width=w, height=h)
                if "CLICK" in proc_names:
                    lb.bind("<ButtonRelease-1>", lambda _e, p=ctrl_path: self._fire_control_event(p, "Click"), add="+")
                if "DOUBLECLICK" in proc_names:
                    lb.bind("<Double-Button-1>", lambda _e, p=ctrl_path: self._fire_control_event(p, "DoubleClick"), add="+")
                self.dispatcher.register_control(TkListBoxAdapter(hdl, ctrl_path, lb))

    # --- Offline Douloi Pascal Simulator Lifecycle ---

    def _start_offline_sim(self) -> None:
        self._stop_offline_sim()
        if self.project is None or self.dispatcher is None:
            return
        if self.bridge is not None and self.bridge.connected:
            return

        work_dir = self.dsm_path.parent if self.dsm_path else Path(".")
        try:
            sim = OfflineSimulator(
                self.project,
                self.dispatcher,
                target=self.var_target.get(),
                working_dir=work_dir,
                on_log=self.log,
            )
        except Exception as exc:
            self.log(f"[Offline Sim] Initialization failed: {exc}")
            self.var_status.set(f"Offline Preview (sim init error)")
            return

        if sim.parse_error:
            self.log(f"[Offline Sim] Parse warning: {sim.parse_error}")

        self.offline_sim = sim
        if self.var_run_setup.get():
            sim.start_startup()
        self._schedule_sim_tick()

        pname = self.dsm_path.name if self.dsm_path else "project"
        self.var_status.set(
            f"Offline Sim Active — {pname} ({len(sim.procs)} procs, {len(sim.axes)} axes, "
            f"{len(sim.digital_inputs)} DI / {len(sim.digital_outputs)} DO)"
        )
        self.log(
            f"[Offline Sim] Ready ({len(sim.procs)} procedures, {len(sim.axes)} virtual axes, "
            f"{len(sim.digital_inputs)} digital inputs, {len(sim.digital_outputs)} digital outputs)"
        )

    def _stop_offline_sim(self) -> None:
        if self._sim_job is not None:
            try:
                self.root.after_cancel(self._sim_job)
            except Exception:
                pass
            self._sim_job = None
        if self.offline_sim is not None:
            try:
                self.offline_sim.stop_all_tasks()
            except Exception:
                pass
            self.offline_sim = None

    def _schedule_sim_tick(self) -> None:
        if self._sim_job is None and self.offline_sim is not None:
            self._sim_job = self.root.after(self.SIM_TICK_MS, self._sim_tick)

    def _sim_tick(self) -> None:
        self._sim_job = None
        if self.offline_sim is None:
            return
        if self.bridge is not None and self.bridge.connected:
            return
        try:
            self.offline_sim.step()
        except Exception as exc:
            self.log(f"[Offline Sim] Scheduler error: {exc}")
        if self.offline_sim is not None:
            self._sim_job = self.root.after(self.SIM_TICK_MS, self._sim_tick)

    def _on_toggle_offline_sim(self) -> None:
        if self.bridge is not None and self.bridge.connected:
            return
        if self.var_offline_sim.get():
            if self.project is not None:
                self._start_offline_sim()
        else:
            self._stop_offline_sim()
            pname = self.dsm_path.name if self.dsm_path else "Ready"
            self.var_status.set(f"Offline Preview (Sim Paused) — {pname}")
            self.log("[Offline Sim] Disabled (static preview mode)")

    def reset_offline_sim(self) -> None:
        if self.bridge is not None and self.bridge.connected:
            self.log("Cannot reset Offline Sim while connected to hardware.")
            return
        if self.project is None:
            return
        self.var_offline_sim.set(True)
        self.log("[Offline Sim] Resetting simulator state & restarting startup tasks...")
        self._start_offline_sim()

    def open_sim_inspector(self) -> None:
        if self._sim_inspector is not None:
            try:
                if self._sim_inspector.win.winfo_exists():
                    self._sim_inspector.focus()
                    return
            except tk.TclError:
                pass
            self._sim_inspector = None
        self._sim_inspector = SimInspectorWindow(
            self.root,
            get_sim=lambda: self.offline_sim,
            on_reset=self.reset_offline_sim,
            on_stop_all=self.stop_all_tasks,
        )

    # --- Control Event Dispatch (PC -> Controller BeginTask / Offline Sim) ---

    def _fire_control_event(self, control_path: str, event_name: str) -> None:
        task_path = f"{control_path}.{event_name}"
        if self.bridge is None or not self.bridge.connected:
            if self.offline_sim is not None and self.var_offline_sim.get():
                pd, _ = self.offline_sim.resolve_proc(task_path)
                if pd is None or pd.body is None:
                    self.log(f"[Offline Sim] No handler defined for {task_path}")
                    return
                if not pd.body.stmts:
                    # Empty stub (e.g., unused MouseDown/MouseUp) — ignore quietly
                    return
                self.log(f"[Offline Sim] Run {task_path}")
                self.offline_sim.start_task(task_path)
                self._schedule_sim_tick()
                return
            self.log(f"[Offline Preview] UI event: {task_path}")
            return

        addr = 0
        if self.symbol_cache is not None:
            addr = self.symbol_cache.get_task(task_path) or 0
        if addr == 0:
            try:
                addr = self.bridge.task_addr(task_path)
            except Exception:
                addr = 0

        if addr == 0:
            self.log(f"[Event ignored] No compiled task address for {task_path}")
            return

        try:
            esc = self.bridge.begin_task(addr)
            if esc == 20:
                self.log(f"[WARNING] BeginTask({task_path} @ 0x{addr:08X}) returned escape 20 (no free tasks)")
            elif esc != 0:
                self.log(f"[WARNING] BeginTask({task_path} @ 0x{addr:08X}) returned escape {esc}")
            else:
                self.log(f"BeginTask({task_path} @ 0x{addr:08X})")
        except Exception as exc:
            self.log(f"[ERROR] BeginTask({task_path}) failed: {exc}")

    # --- Fast-Attach & Compile-Once Workflows ---

    def _dll_path_for_target(self) -> Path:
        profile = TARGET_PROFILES[self.var_target.get()]
        return self.snap_dir / profile.standard_inc_dir / "MotionLib32.dll"

    def _link_all_controls(self, use_dll_symtab: bool = False) -> tuple[int, int]:
        """Link every UI control + Prompter handle into controller RAM."""
        assert self.bridge is not None and self.dispatcher is not None
        linked = 0
        missing = 0
        batch: list[tuple[int, int]] = []

        for hdl, adapter in self.dispatcher.controls.items():
            addr = 0
            if self.symbol_cache is not None:
                addr = self.symbol_cache.get_var(adapter.path) or 0
            if addr == 0 and use_dll_symtab:
                try:
                    addr = self.bridge.variable_addr(adapter.path)
                except Exception:
                    addr = 0
            if addr != 0:
                batch.append((addr, hdl))
                linked += 1
            else:
                missing += 1

        if batch:
            self.bridge.batch_poke_longint(batch)
        return linked, missing

    def _start_startup_tasks(self, *, run_setup_override: bool | None = None) -> None:
        assert self.bridge is not None
        should_run = self.var_run_setup.get() if run_setup_override is None else bool(run_setup_override)
        if not should_run:
            self.log("Skipping Main.Setup / AutostartAll (attach-only mode — controller tasks kept running)")
            return

        # Try AutostartAll first, then Main.Setup (matches Snap2Motion.exe launch behavior)
        started_any = False
        for candidate in ("AutostartAll", "Main.Setup"):
            addr = 0
            if self.symbol_cache is not None:
                addr = self.symbol_cache.get_task(candidate) or 0
            if addr == 0:
                try:
                    addr = self.bridge.task_addr(candidate)
                except Exception:
                    addr = 0
            if addr != 0:
                esc = self.bridge.begin_task(addr)
                self.log(f"Launched {candidate} @ 0x{addr:08X} (escape={esc})")
                started_any = True
        if not started_any:
            self.log("No AutostartAll or Main.Setup task address found in symbol cache.")

    def reattach_keep_running(self) -> None:
        """Reconnect (or re-poke UI handles if already connected) without restarting controller tasks."""
        if self.bridge is not None and self.bridge.connected and self.dispatcher is not None:
            try:
                linked, missing = self._link_all_controls(use_dll_symtab=False)
                self.bridge.inform_host_present()
                self._conn_linked = linked
                self._start_poll_loop()
                self.log(
                    f"Re-Attached (keep running): re-linked {linked} controls ({missing} unmapped), HostPresent=1"
                )
                return
            except Exception as exc:
                self.log(f"[WARNING] In-place re-link failed ({exc}); reconnecting...")
        self.fast_attach(run_setup_override=False)

    def fast_attach(self, *, run_setup_override: bool | None = None) -> None:
        if self.project is None or self.dsm_path is None:
            messagebox.showwarning("No Project", "Please open a .DSM project first.")
            return
        if self._is_compiling:
            return

        target = self.var_target.get()
        cache_path = SymbolCache.default_cache_path(self.dsm_path, target)
        if not cache_path.is_file():
            ans = messagebox.askyesno(
                "Symbol Cache Not Found",
                f"No symbol cache found at:\n{cache_path}\n\n"
                "Run 'Compile Once & Cache' now to flash the controller and build the cache?\n"
                "(All future startups will attach in ~1-2 seconds without compiling.)",
            )
            if ans:
                self.compile_once_and_cache()
            return

        try:
            cache = SymbolCache.load(cache_path)
        except Exception as exc:
            messagebox.showerror("Cache Error", f"Failed to load symbol cache:\n{exc}")
            return

        if not cache.matches_dsm(self.dsm_path):
            ans = messagebox.askyesno(
                "Project Changed",
                "The .DSM file has changed since the symbol cache was created.\n"
                "Proceed with Fast-Attach anyway? (Choose 'No' to run Compile Once & Cache.)",
            )
            if not ans:
                self.compile_once_and_cache()
                return

        self.symbol_cache = cache
        assert self.dispatcher is not None
        self.dispatcher.symbol_cache = cache

        dll_path = self._dll_path_for_target()
        port = int(self.var_port.get())
        self._stop_offline_sim()
        self.disconnect(restart_sim=False)

        try:
            self.var_status.set(f"Fast-Attaching to {target} (port {port})...")
            self.root.update_idletasks()
            bridge = MotionBridgeClient()
            bridge.start()
            bridge.load_dll(dll_path)
            conn = bridge.connect(port=port, simulation=False)
            self.bridge = bridge

            linked, missing = self._link_all_controls(use_dll_symtab=False)
            bridge.inform_host_present()
            self._start_startup_tasks(run_setup_override=run_setup_override)
            mode_str = "SIMULATION" if conn.get("simulation") else f"CONNECTED (id={conn.get('identity')})"
            self._conn_mode_str = mode_str
            self._conn_linked = linked
            self._start_poll_loop()

            tag = "Re-Attached" if run_setup_override is False else "Fast-Attached"
            self.var_status.set(f"{tag} [{mode_str}] — {linked} controls linked")
            self.log(
                f"{tag} complete in {target} ({mode_str}): linked {linked} controls "
                f"({missing} unmapped), HostPresent=1"
            )
        except Exception as exc:
            self.disconnect()
            self.var_status.set(f"Attach failed: {exc}")
            self.log(f"[ERROR] Fast-Attach failed: {exc}")
            messagebox.showerror("Fast-Attach Failed", str(exc))

    def compile_once_and_cache(self) -> None:
        if self.project is None or self.dsm_path is None:
            messagebox.showwarning("No Project", "Please open a .DSM project first.")
            return
        if self._is_compiling:
            return

        target = self.var_target.get()
        port = int(self.var_port.get())
        flash = bool(self.var_flash.get())
        dll_path = self._dll_path_for_target()
        cache_path = SymbolCache.default_cache_path(self.dsm_path, target)

        self._stop_offline_sim()
        self.disconnect(restart_sim=False)
        self._is_compiling = True
        self.btn_attach.configure(state=tk.DISABLED)
        self.btn_compile.configure(state=tk.DISABLED)
        self.var_status.set(f"Compiling & flashing {self.dsm_path.name} ({target})...")
        self.log(f"Starting Compile-Once & Cache ({target}, port={port}, flash={flash})...")

        def worker() -> None:
            bridge: MotionBridgeClient | None = None
            try:
                bridge = MotionBridgeClient()
                bridge.start()
                bridge.load_dll(dll_path)
                conn = bridge.connect(port=port, simulation=False)
                cache = compile_project_and_cache_symbols(
                    self.project,
                    self.dsm_path,
                    bridge,
                    target=target,
                    snap_dir=self.snap_dir,
                    compile_to_flash=flash,
                    cache_path=cache_path,
                    status_cb=lambda m: self._ui_queue.put(("status", m)),
                )
                self._ui_queue.put(("compile_done", bridge, cache, conn))
            except Exception as exc:
                if bridge is not None:
                    bridge.close()
                self._ui_queue.put(("compile_error", str(exc)))

        threading.Thread(target=worker, daemon=True).start()
        self.root.after(100, self._drain_worker_queue)

    def _drain_worker_queue(self) -> None:
        still_running = self._is_compiling
        while True:
            try:
                ev = self._ui_queue.get_nowait()
            except queue.Empty:
                break

            kind = ev[0]
            if kind == "status":
                self.var_status.set(ev[1])
                self.log(ev[1])
            elif kind == "compile_done":
                _, bridge, cache, conn = ev
                self._is_compiling = False
                still_running = False
                self.btn_attach.configure(state=tk.NORMAL)
                self.btn_compile.configure(state=tk.NORMAL)

                self.bridge = bridge
                self.symbol_cache = cache
                assert self.dispatcher is not None
                self.dispatcher.symbol_cache = cache
                self._refresh_cache_indicator()

                linked, missing = self._link_all_controls(use_dll_symtab=True)
                bridge.inform_host_present()
                self._start_startup_tasks()
                mode_str = "SIMULATION" if conn.get("simulation") else f"CONNECTED (id={conn.get('identity')})"
                self._conn_mode_str = mode_str
                self._conn_linked = linked
                self._start_poll_loop()

                self.var_status.set(f"Compiled & Attached [{mode_str}] — {linked} controls linked")
                self.log(f"Compile-Once complete! Next restart can use 'Fast Attach (No Compile)' (~1-2s).")
            elif kind == "compile_error":
                _, err_msg = ev
                self._is_compiling = False
                still_running = False
                self.btn_attach.configure(state=tk.NORMAL)
                self.btn_compile.configure(state=tk.NORMAL)
                self.var_status.set(f"Compile failed")
                self.log(f"[COMPILE ERROR] {err_msg}")
                messagebox.showerror("Compilation Failed", err_msg)

        if still_running:
            self.root.after(100, self._drain_worker_queue)

    def _import_symbol_tree(self) -> None:
        if self.dsm_path is None:
            messagebox.showwarning("No Project", "Please open a .DSM project first.")
            return
        path = filedialog.askopenfilename(
            title="Import MotionLib32 SymbolTree.lst",
            filetypes=[("Symbol Tree Listing", "*.lst;*.txt"), ("All Files", "*.*")],
        )
        if not path:
            return
        try:
            target = self.var_target.get()
            cache = SymbolCache.from_symbol_tree_file(
                path,
                dsm_path=self.dsm_path,
                target=target,
                compile_to_flash=bool(self.var_flash.get()),
            )
            out_path = SymbolCache.default_cache_path(self.dsm_path, target)
            cache.save(out_path)
            self._refresh_cache_indicator()
            self.log(
                f"Imported {path} -> {out_path.name} ({len(cache.variables)} vars, {len(cache.tasks)} tasks)"
            )
        except Exception as exc:
            messagebox.showerror("Import Failed", str(exc))

    # --- Mailbox Polling & Shutdown ---

    def _start_poll_loop(self) -> None:
        self._stop_poll_loop()
        self._poll_ticks = 0
        self._poll_msgs_total = 0
        self._poll_window_t0 = time.monotonic()
        self._last_poll_hz = 0.0
        self._poll_job = self.root.after(self.POLL_INTERVAL_MS, self._poll_step)

    def _stop_poll_loop(self) -> None:
        if self._poll_job is not None:
            try:
                self.root.after_cancel(self._poll_job)
            except Exception:
                pass
            self._poll_job = None

    def _poll_step(self) -> None:
        self._poll_job = None
        if self.bridge is None or not self.bridge.connected or self.dispatcher is None:
            return
        try:
            dispatched = self.dispatcher.poll_and_dispatch(self.bridge)
            self._poll_ticks += 1
            self._poll_msgs_total += int(dispatched or 0)
            now = time.monotonic()
            dt = now - self._poll_window_t0
            if dt >= 1.0:
                self._last_poll_hz = self._poll_ticks / dt
                self._poll_ticks = 0
                self._poll_window_t0 = now
                mode = self._conn_mode_str or "CONNECTED"
                self.var_status.set(
                    f"Connected [{mode}] — {self._conn_linked} controls | "
                    f"{self._last_poll_hz:.0f} Hz | {self._poll_msgs_total} msgs"
                )
        except MotionBridgeError as exc:
            self.log(f"[ERROR] Mailbox poll error: {exc}")
            self.var_status.set(f"Connection lost: {exc}")
            self.disconnect()
            return
        except Exception as exc:
            self.log(f"[ERROR] Mailbox dispatch exception: {exc}")
        self._poll_job = self.root.after(self.POLL_INTERVAL_MS, self._poll_step)

    def stop_all_tasks(self) -> None:
        if self.bridge is None or not self.bridge.connected:
            if self.offline_sim is not None:
                self.offline_sim.stop_all_tasks()
                self.log("[Offline Sim] All simulated tasks stopped.")
                return
            self.log("[Offline] Stop Tasks pressed (not connected)")
            return
        try:
            self.bridge.shutdown_tasks()
            self.log("ShutdownTasks() sent to controller — all tasks stopped.")
        except Exception as exc:
            self.log(f"[ERROR] ShutdownTasks failed: {exc}")

    def disconnect(self, *, restart_sim: bool = False) -> None:
        self._stop_poll_loop()
        was_connected = self.bridge is not None
        if self.bridge is not None:
            try:
                self.bridge.close()
            except Exception:
                pass
            self.bridge = None
            self.var_status.set("Disconnected (Offline Mode)")
            self.log("Disconnected from controller.")
        if restart_sim and was_connected and self.project is not None and self.var_offline_sim.get():
            self._start_offline_sim()

    def _handle_open_file_dialog(self, initial: str) -> str | None:
        return filedialog.askopenfilename(title="Open File", initialfile=initial) or None

    def _handle_save_file_dialog(self, initial: str) -> str | None:
        return filedialog.asksaveasfilename(title="Save File", initialfile=initial) or None

    def _prompt_user_line(self) -> str:
        from tkinter import simpledialog

        res = simpledialog.askstring("Controller Prompt", "Enter response for controller:", parent=self.root)
        return res or ""

    def _on_close(self) -> None:
        self._stop_offline_sim()
        if self._sim_inspector is not None:
            self._sim_inspector.close()
            self._sim_inspector = None
        self.disconnect(restart_sim=False)
        self.root.destroy()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Snap2Motion Fast-Attach Custom UI Host")
    parser.add_argument("project", nargs="?", help="Path to .DSM (or .json) project file")
    parser.add_argument("--target", choices=sorted(TARGET_PROFILES.keys()), default="oem-2t")
    parser.add_argument("--port", type=int, default=0, help="Serial/USB port number (0 = auto-detect)")
    parser.add_argument(
        "--snap-dir",
        default=r"C:\Program Files (x86)\Snap2Motion",
        help="Snap2Motion installation directory containing For_* folders",
    )
    parser.add_argument("--auto-attach", action="store_true", help="Automatically Fast-Attach on startup")
    parser.add_argument("--attach-only", action="store_true", help="Minimal UI showing only Attach/Disconnect, Port, Plates, and Prompter")
    parser.add_argument("--no-sim", action="store_true", help="Disable Offline Douloi Pascal Simulator (static preview)")
    parser.add_argument("--no-log-file", action="store_true", help="Disable automatic session log file under logs/")
    args = parser.parse_args(argv)

    root = tk.Tk()
    Snap2MotionUIApp(
        root,
        dsm_path=args.project,
        target=args.target,
        port=args.port,
        snap_dir=args.snap_dir,
        auto_attach=args.auto_attach,
        offline_sim=(not args.no_sim),
        enable_log_file=(not args.no_log_file),
        attach_only=args.attach_only,
    )
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
