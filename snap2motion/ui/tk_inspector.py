"""Non-destructive live Tasks, Axes, Named I/O & Variables Inspector for Tkinter.

Uses stable item IDs (`iid`) and in-place row diffing (`sync_treeview_rows`) so
vertical/horizontal scroll positions and row selection survive continuous refreshes.
"""
from __future__ import annotations

try:
    import tkinter as tk
    from tkinter import ttk
except Exception:  # pragma: no cover - headless environments without Tk
    tk = None  # type: ignore[assignment]
    ttk = None  # type: ignore[assignment]
from typing import Any, Callable


InspectorRow = tuple[str, tuple[str, ...]]


# ---------------------------------------------------------------------------
# Pure-Python Row Builders (unit-testable without Tk display)
# ---------------------------------------------------------------------------

def build_axes_rows(runtime: Any) -> list[InspectorRow]:
    rows: list[InspectorRow] = []
    for axis in runtime.hardware.axes.values():
        node_label = f"Resp {axis.node}" if axis.node else "Master"
        rows.append((
            axis.name,
            (
                axis.name,
                node_label,
                f"{axis.position:.3f}",
                f"{axis.target:.3f}",
                f"{axis.speed:.1f}",
                "ON" if axis.motor_on else "off",
                "YES" if axis.moving else "no",
            ),
        ))
    return rows


def build_io_rows(runtime: Any) -> list[InspectorRow]:
    rows: list[InspectorRow] = []
    hw = runtime.hardware
    for name, di in hw.digital_inputs.items():
        rows.append((
            f"DI:{name}",
            ("DI", name, f"N{di.node}:Ch{di.channel}", "ON" if di.is_on else "off", "OVERRIDDEN" if di.override is not None else ""),
        ))
    for name, do in hw.digital_outputs.items():
        rows.append((
            f"DO:{name}",
            ("DO", name, f"N{do.node}:Ch{do.channel}", "ON" if do.is_on else "off", ""),
        ))
    for name, ai in hw.analog_inputs.items():
        rows.append((
            f"AI:{name}",
            ("AI", name, f"N{ai.node}:Ch{ai.channel}", f"{ai.voltage:.3f} V", ""),
        ))
    for name, ao in hw.analog_outputs.items():
        rows.append((
            f"AO:{name}",
            ("AO", name, f"N{ao.node}:Ch{ao.channel}", f"{ao.voltage:.3f} V", ""),
        ))
    return rows


def build_tasks_rows(runtime: Any) -> list[InspectorRow]:
    sim_time = float(runtime.scheduler.sim_time_ms)
    slots = sorted(runtime.scheduler.active_slots(), key=lambda s: s.slot_index)
    rows: list[InspectorRow] = []
    for slot in slots:
        wait_ms = max(0.0, float(slot.wake_time_ms) - sim_time)
        rows.append((
            f"{slot.slot_index}:{slot.target_path}",
            (f"{slot.slot_index:02d}", slot.state, slot.target_path, f"{wait_ms:.0f} ms"),
        ))
    return rows


def build_variables_rows(runtime: Any, filter_text: str = "") -> list[InspectorRow]:
    needle = filter_text.strip().lower()
    rows: list[InspectorRow] = []
    for key, value in sorted(runtime.variables.items()):
        if needle and needle not in key.lower():
            continue
        rows.append((key, (key, repr(value))))
    return rows


# ---------------------------------------------------------------------------
# Non-Destructive Treeview Diff Engine
# ---------------------------------------------------------------------------

def sync_treeview_rows(
    tree: Any,
    rows: list[InspectorRow],
    cache: dict[str, tuple[str, ...]],
    *,
    match_task_suffix: bool = False,
) -> tuple[int, int, int]:
    """Update a `ttk.Treeview` in place without resetting scroll or selection.

    Returns `(inserted_count, deleted_count, updated_count)`.
    """
    existing_children = list(tree.get_children(""))
    desired_iids = [iid for iid, _ in rows]

    if existing_children == desired_iids:
        updated = 0
        for iid, values in rows:
            if cache.get(iid) != values:
                tree.item(iid, values=values)
                cache[iid] = values
                updated += 1
        return 0, 0, updated

    prev_top = tree.yview()[0]
    prev_selection = list(tree.selection())

    desired_set = set(desired_iids)
    deleted = 0
    for old_iid in existing_children:
        if old_iid not in desired_set:
            tree.delete(old_iid)
            cache.pop(old_iid, None)
            deleted += 1

    inserted = 0
    updated = 0
    for idx, (iid, values) in enumerate(rows):
        if not tree.exists(iid):
            tree.insert("", idx, iid=iid, values=values)
            cache[iid] = values
            inserted += 1
        else:
            current_children = tree.get_children("")
            if idx >= len(current_children) or current_children[idx] != iid:
                tree.move(iid, "", idx)
            if cache.get(iid) != values:
                tree.item(iid, values=values)
                cache[iid] = values
                updated += 1

    restored: list[str] = []
    for old_iid in prev_selection:
        if old_iid in desired_set:
            restored.append(old_iid)
        elif match_task_suffix and ":" in old_iid:
            suffix = old_iid.split(":", 1)[1]
            for cand in desired_iids:
                if cand.endswith(":" + suffix):
                    restored.append(cand)
                    break
    if restored and restored != list(tree.selection()):
        tree.selection_set(restored)

    tree.yview_moveto(prev_top)
    return inserted, deleted, updated


# ---------------------------------------------------------------------------
# Runtime Action Helpers (unit-testable without Tk display)
# ---------------------------------------------------------------------------

def toggle_io_by_iid(runtime: Any, iid: str) -> bool:
    if runtime is None or ":" not in iid:
        return False
    kind, name = iid.split(":", 1)
    if kind == "DI" and name in runtime.hardware.digital_inputs:
        di = runtime.hardware.digital_inputs[name]
        di.override = not di.is_on
        return True
    if kind == "DO" and name in runtime.hardware.digital_outputs:
        do = runtime.hardware.digital_outputs[name]
        do.turn(not do.is_on)
        return True
    return False


def clear_io_override_by_iid(runtime: Any, iid: str) -> bool:
    if runtime is None or not iid.startswith("DI:"):
        return False
    name = iid[3:]
    if name in runtime.hardware.digital_inputs:
        runtime.hardware.digital_inputs[name].override = None
        return True
    return False


def clear_all_io_overrides(runtime: Any) -> int:
    if runtime is None:
        return 0
    cleared = 0
    for di in runtime.hardware.digital_inputs.values():
        if di.override is not None:
            di.override = None
            cleared += 1
    return cleared


def abort_task_by_iid(runtime: Any, iid: str) -> int:
    if runtime is None or ":" not in iid:
        return 0
    target_path = iid.split(":", 1)[1]
    return int(runtime.abort_task(target_path))


# ---------------------------------------------------------------------------
# Scroll & Mouse-Wheel Binding Helpers
# ---------------------------------------------------------------------------

def _bind_mousewheel(widget: Any, target: Any) -> None:
    def _on_wheel(event: Any) -> str:
        delta = getattr(event, "delta", 0)
        if delta:
            target.yview_scroll(int(-1 * (delta / 120)) or (-1 if delta > 0 else 1), "units")
        return "break"

    def _on_linux_up(_event: Any) -> str:
        target.yview_scroll(-3, "units")
        return "break"

    def _on_linux_down(_event: Any) -> str:
        target.yview_scroll(3, "units")
        return "break"

    widget.bind("<MouseWheel>", _on_wheel)
    widget.bind("<Button-4>", _on_linux_up)
    widget.bind("<Button-5>", _on_linux_down)


# ---------------------------------------------------------------------------
# Non-Modal Tkinter Inspector Window
# ---------------------------------------------------------------------------

class TkRuntimeInspector:
    """Non-modal live inspector with stable scrolling & selection preservation."""

    REFRESH_INTERVAL_MS = 250

    def __init__(
        self,
        parent: Any,
        get_runtime: Callable[[], Any],
        *,
        title: str = "Snap2Motion — Live Tasks, Axes, I/O & Variables",
    ) -> None:
        self._get_runtime = get_runtime
        self.window = tk.Toplevel(parent)
        self.window.title(title)
        self.window.geometry("860x540")
        self._job: str | None = None

        self._var_summary = tk.StringVar(value="Sim Time: 0 ms | Active Tasks: 0 | Variables: 0")
        self._var_paused = tk.BooleanVar(value=False)
        self._var_filter = tk.StringVar(value="")

        self._axes_cache: dict[str, tuple[str, ...]] = {}
        self._io_cache: dict[str, tuple[str, ...]] = {}
        self._tasks_cache: dict[str, tuple[str, ...]] = {}
        self._vars_cache: dict[str, tuple[str, ...]] = {}

        top_bar = ttk.Frame(self.window, padding=(8, 4))
        top_bar.pack(side=tk.TOP, fill=tk.X)
        ttk.Label(top_bar, textvariable=self._var_summary, font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT)
        ttk.Checkbutton(top_bar, text="Pause Refresh", variable=self._var_paused).pack(side=tk.RIGHT)

        nb = ttk.Notebook(self.window)
        nb.pack(fill=tk.BOTH, expand=True, padx=6, pady=(0, 6))

        # --- Axes tab ---
        axes_frame = ttk.Frame(nb)
        nb.add(axes_frame, text="Axes")
        self.axes_tree = self._build_scrolled_tree(
            axes_frame,
            columns=("name", "node", "pos", "target", "speed", "motor", "moving"),
            headings=(
                ("name", "Axis", 170), ("node", "Node", 80), ("pos", "Position", 100),
                ("target", "Target", 100), ("speed", "Speed", 90), ("motor", "Motor", 70), ("moving", "Moving", 70),
            ),
        )

        # --- Named I/O tab ---
        io_frame = ttk.Frame(nb)
        nb.add(io_frame, text="Named I/O")
        io_table = ttk.Frame(io_frame)
        io_table.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.io_tree = self._build_scrolled_tree(
            io_table,
            columns=("kind", "name", "addr", "state", "override"),
            headings=(
                ("kind", "Type", 55), ("name", "Name", 240), ("addr", "Address", 90),
                ("state", "State", 90), ("override", "Override", 100),
            ),
        )
        self.io_tree.bind("<Double-1>", lambda _e: self._toggle_selected_io())
        io_btns = ttk.Frame(io_frame, padding=6)
        io_btns.pack(side=tk.RIGHT, fill=tk.Y)
        ttk.Button(io_btns, text="Toggle Selected DI/DO", command=self._toggle_selected_io).pack(fill=tk.X, pady=2)
        ttk.Button(io_btns, text="Clear DI Override", command=self._clear_selected_io).pack(fill=tk.X, pady=2)
        ttk.Button(io_btns, text="Clear All Overrides", command=self._clear_all_io).pack(fill=tk.X, pady=2)

        # --- Tasks tab ---
        tasks_frame = ttk.Frame(nb)
        nb.add(tasks_frame, text="Tasks")
        tasks_table = ttk.Frame(tasks_frame)
        tasks_table.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.tasks_tree = self._build_scrolled_tree(
            tasks_table,
            columns=("slot", "state", "path", "wait"),
            headings=(
                ("slot", "Slot", 60), ("state", "State", 90), ("path", "Task Path", 380), ("wait", "Wait", 90),
            ),
        )
        task_btns = ttk.Frame(tasks_frame, padding=6)
        task_btns.pack(side=tk.RIGHT, fill=tk.Y)
        ttk.Button(task_btns, text="Abort Selected", command=self._abort_selected_task).pack(fill=tk.X, pady=2)
        ttk.Button(task_btns, text="Shutdown All", command=self._shutdown_tasks).pack(fill=tk.X, pady=2)

        # --- Variables tab ---
        vars_frame = ttk.Frame(nb)
        nb.add(vars_frame, text="Variables")
        filter_bar = ttk.Frame(vars_frame, padding=(4, 4))
        filter_bar.pack(side=tk.TOP, fill=tk.X)
        ttk.Label(filter_bar, text="Filter:").pack(side=tk.LEFT)
        filter_entry = ttk.Entry(filter_bar, textvariable=self._var_filter)
        filter_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=4)
        ttk.Button(filter_bar, text="Clear", width=7, command=lambda: self._var_filter.set("")).pack(side=tk.LEFT)
        self._var_filter.trace_add("write", lambda *_a: self._refresh_variables_only())

        vars_table = ttk.Frame(vars_frame)
        vars_table.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        self.vars_tree = self._build_scrolled_tree(
            vars_table,
            columns=("name", "value"),
            headings=(("name", "Variable", 340), ("value", "Value", 460)),
        )

        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self._refresh()

    def _build_scrolled_tree(
        self,
        parent: Any,
        columns: tuple[str, ...],
        headings: tuple[tuple[str, str, int], ...],
    ) -> Any:
        parent.rowconfigure(0, weight=1)
        parent.columnconfigure(0, weight=1)
        tree = ttk.Treeview(parent, columns=columns, show="headings", selectmode="browse")
        for col, title, width in headings:
            tree.heading(col, text=title, anchor="w")
            tree.column(col, width=width, anchor="w", stretch=(col == headings[-1][0]))
        vbar = ttk.Scrollbar(parent, orient=tk.VERTICAL, command=tree.yview)
        hbar = ttk.Scrollbar(parent, orient=tk.HORIZONTAL, command=tree.xview)
        tree.configure(yscrollcommand=vbar.set, xscrollcommand=hbar.set)
        tree.grid(row=0, column=0, sticky="nsew")
        vbar.grid(row=0, column=1, sticky="ns")
        hbar.grid(row=1, column=0, sticky="ew")
        _bind_mousewheel(tree, tree)
        return tree

    def _toggle_selected_io(self) -> None:
        rt = self._get_runtime()
        sel = self.io_tree.selection()
        if rt is not None and sel and toggle_io_by_iid(rt, sel[0]):
            sync_treeview_rows(self.io_tree, build_io_rows(rt), self._io_cache)

    def _clear_selected_io(self) -> None:
        rt = self._get_runtime()
        sel = self.io_tree.selection()
        if rt is not None and sel and clear_io_override_by_iid(rt, sel[0]):
            sync_treeview_rows(self.io_tree, build_io_rows(rt), self._io_cache)

    def _clear_all_io(self) -> None:
        rt = self._get_runtime()
        if rt is not None and clear_all_io_overrides(rt):
            sync_treeview_rows(self.io_tree, build_io_rows(rt), self._io_cache)

    def _abort_selected_task(self) -> None:
        rt = self._get_runtime()
        sel = self.tasks_tree.selection()
        if rt is not None and sel:
            abort_task_by_iid(rt, sel[0])
            sync_treeview_rows(self.tasks_tree, build_tasks_rows(rt), self._tasks_cache, match_task_suffix=True)

    def _shutdown_tasks(self) -> None:
        rt = self._get_runtime()
        if rt is not None:
            rt.stop_all_tasks()
            sync_treeview_rows(self.tasks_tree, build_tasks_rows(rt), self._tasks_cache)

    def _refresh_variables_only(self) -> None:
        rt = self._get_runtime()
        if rt is None:
            return
        sync_treeview_rows(self.vars_tree, build_variables_rows(rt, self._var_filter.get()), self._vars_cache)

    def _refresh(self) -> None:
        rt = self._get_runtime()
        if rt is not None and not self._var_paused.get():
            tasks_rows = build_tasks_rows(rt)
            vars_rows = build_variables_rows(rt, self._var_filter.get())
            sync_treeview_rows(self.axes_tree, build_axes_rows(rt), self._axes_cache)
            sync_treeview_rows(self.io_tree, build_io_rows(rt), self._io_cache)
            sync_treeview_rows(self.tasks_tree, tasks_rows, self._tasks_cache, match_task_suffix=True)
            sync_treeview_rows(self.vars_tree, vars_rows, self._vars_cache)
            self._var_summary.set(
                f"Sim Time: {rt.scheduler.sim_time_ms:.0f} ms | "
                f"Active Tasks: {len(tasks_rows)} | "
                f"Variables: {len(vars_rows)} / {len(rt.variables)}"
            )
        self._job = self.window.after(self.REFRESH_INTERVAL_MS, self._refresh)

    def focus(self) -> None:
        self.window.deiconify()
        self.window.lift()

    def close(self) -> None:
        if self._job is not None:
            try:
                self.window.after_cancel(self._job)
            except Exception:
                pass
            self._job = None
        try:
            self.window.destroy()
        except Exception:
            pass
