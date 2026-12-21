"""Non-modal live hardware, axis, variable, task, and snapshot inspector for the Offline Simulator."""
from __future__ import annotations

import json
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import Any

# ---------------------------------------------------------------------------
# Offline Simulator Live Hardware & Task Inspector Window
# ---------------------------------------------------------------------------

class SimInspectorWindow:
    """Non-modal live inspector for Offline Simulator virtual I/O, axes, and tasks."""

    REFRESH_MS = 120

    def __init__(
        self,
        parent: tk.Tk,
        get_sim: Any,
        on_reset: Any,
        on_stop_all: Any,
    ) -> None:
        self.parent = parent
        self.get_sim = get_sim
        self.on_reset = on_reset
        self.on_stop_all = on_stop_all
        self._refresh_job: str | None = None
        self._din_vars: dict[str, tk.BooleanVar] = {}
        self._dout_labels: dict[str, tk.Label] = {}
        self._aio_vars: dict[str, tk.DoubleVar] = {}
        self._var_cells: dict[str, Any] = {}
        self._last_var_filter: str = ""
        self._built_sim_id: int | None = None

        self.win = tk.Toplevel(parent)
        self.win.title("Offline Simulator — Virtual I/O, Axes, Variables & Tasks")
        self.win.geometry("820x560")
        self.win.minsize(600, 420)
        self.win.protocol("WM_DELETE_WINDOW", self.close)

        top_bar = ttk.Frame(self.win, padding=(8, 6))
        top_bar.pack(side=tk.TOP, fill=tk.X)
        self.var_summary = tk.StringVar(value="Simulator idle")
        ttk.Label(top_bar, textvariable=self.var_summary, font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT)
        ttk.Button(top_bar, text="Reset Sim", command=self._do_reset).pack(side=tk.RIGHT, padx=(6, 0))
        ttk.Button(top_bar, text="Stop All Tasks", command=self.on_stop_all).pack(side=tk.RIGHT)
        # Second bar: Auto-Sim options and Save/Load Snapshots
        action_bar = ttk.Frame(self.win, padding=(8, 2))
        action_bar.pack(side=tk.TOP, fill=tk.X)
        self.var_auto_limits = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            action_bar,
            text="Auto-Sim Limit Switches",
            variable=self.var_auto_limits,
            command=self._toggle_auto_limits,
        ).pack(side=tk.LEFT, padx=(0, 10))
        ttk.Button(action_bar, text="Load Snapshot...", command=self._load_snapshot_dialog).pack(side=tk.RIGHT, padx=(4, 0))
        ttk.Button(action_bar, text="Save Snapshot...", command=self._save_snapshot_dialog).pack(side=tk.RIGHT)

        self.nb = ttk.Notebook(self.win)
        self.nb.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=6, pady=(0, 6))

        # Tab 1: Digital & Analog I/O
        self.tab_io = ttk.Frame(self.nb, padding=6)
        self.nb.add(self.tab_io, text="Digital & Analog I/O")

        # Tab 2: Motion Axes
        self.tab_axes = ttk.Frame(self.nb, padding=6)
        self.nb.add(self.tab_axes, text="Motion Axes")
        cols = ("axis", "pos", "target", "speed", "motor", "status")
        self.axes_tree = ttk.Treeview(self.tab_axes, columns=cols, show="headings", height=16)
        for c, heading, width in (
            ("axis", "Axis", 190),
            ("pos", "Position", 100),
            ("target", "Target", 100),
            ("speed", "Speed", 85),
            ("motor", "Motor", 70),
            ("status", "Status", 95),
        ):
            self.axes_tree.heading(c, text=heading)
            self.axes_tree.column(c, width=width, anchor=tk.W if c == "axis" else tk.E)
        axes_sb = ttk.Scrollbar(self.tab_axes, orient=tk.VERTICAL, command=self.axes_tree.yview)
        self.axes_tree.configure(yscrollcommand=axes_sb.set)
        self.axes_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        axes_sb.pack(side=tk.RIGHT, fill=tk.Y)

        # Tab 3: Variables (live watch & edit)
        self.tab_vars = ttk.Frame(self.nb, padding=6)
        self.nb.add(self.tab_vars, text="Variables")
        v_top = ttk.Frame(self.tab_vars)
        v_top.pack(side=tk.TOP, fill=tk.X, pady=(0, 4))
        ttk.Label(v_top, text="Filter:").pack(side=tk.LEFT)
        self.var_filter = tk.StringVar(value="")
        filt_ent = ttk.Entry(v_top, textvariable=self.var_filter, width=28)
        filt_ent.pack(side=tk.LEFT, padx=(4, 8))
        ttk.Button(v_top, text="Toggle / Edit Selected", command=self._edit_selected_vars).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Label(v_top, text="(Double-click any row to toggle bool or edit value)", foreground="#555555").pack(side=tk.LEFT)

        v_frame = ttk.Frame(self.tab_vars)
        v_frame.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        self.vars_tree = ttk.Treeview(
            v_frame,
            columns=("path", "type", "value"),
            show="headings",
            selectmode="extended",
            height=16,
        )
        self.vars_tree.heading("path", text="Variable Path")
        self.vars_tree.heading("type", text="Type")
        self.vars_tree.heading("value", text="Value")
        self.vars_tree.column("path", width=440, anchor=tk.W)
        self.vars_tree.column("type", width=90, anchor=tk.W)
        self.vars_tree.column("value", width=160, anchor=tk.W)
        v_sb = ttk.Scrollbar(v_frame, orient=tk.VERTICAL, command=self.vars_tree.yview)
        self.vars_tree.configure(yscrollcommand=v_sb.set)
        self.vars_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        v_sb.pack(side=tk.RIGHT, fill=tk.Y)
        self.vars_tree.bind("<Double-1>", lambda _e: self._edit_selected_vars())

        # Tab 4: Active RTOS Tasks
        self.tab_tasks = ttk.Frame(self.nb, padding=6)
        self.nb.add(self.tab_tasks, text="Active Tasks")
        t_btns = ttk.Frame(self.tab_tasks)
        t_btns.pack(side=tk.TOP, fill=tk.X, pady=(0, 4))
        ttk.Button(t_btns, text="Abort Selected Task", command=self._abort_selected_task).pack(side=tk.LEFT)
        self.tasks_list = tk.Listbox(self.tab_tasks, font=("Consolas", 9), exportselection=False)
        self.tasks_list.pack(side=tk.TOP, fill=tk.BOTH, expand=True)

        self._rebuild_io_tab()
        self._schedule_refresh()

    def focus(self) -> None:
        try:
            self.win.deiconify()
            self.win.lift()
            self.win.focus_force()
        except tk.TclError:
            pass

    def close(self) -> None:
        if self._refresh_job is not None:
            try:
                self.win.after_cancel(self._refresh_job)
            except Exception:
                pass
            self._refresh_job = None
        try:
            self.win.destroy()
        except tk.TclError:
            pass

    def _toggle_auto_limits(self) -> None:
        sim = self.get_sim()
        if sim is not None:
            sim.auto_sim_limits = bool(self.var_auto_limits.get())

    def _save_snapshot_dialog(self) -> None:
        sim = self.get_sim()
        if sim is None:
            return
        path = filedialog.asksaveasfilename(
            parent=self.win,
            title="Save Simulator Snapshot",
            defaultextension=".json",
            filetypes=[("Simulator Snapshot JSON", "*.json"), ("All Files", "*.*")],
        )
        if not path:
            return
        try:
            data = sim.export_snapshot()
            Path(path).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
            sim._log(f"[Offline Sim] Saved snapshot -> {path}")
        except Exception as exc:
            messagebox.showerror("Save Snapshot Failed", str(exc), parent=self.win)

    def _load_snapshot_dialog(self) -> None:
        import json

        sim = self.get_sim()
        if sim is None:
            return
        path = filedialog.askopenfilename(
            parent=self.win,
            title="Load Simulator Snapshot",
            filetypes=[("Simulator Snapshot JSON", "*.json"), ("All Files", "*.*")],
        )
        if not path:
            return
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            sim.load_snapshot(data)
            self._refresh_vars_tab(force_rebuild=True)
            self._refresh()
            sim._log(f"[Offline Sim] Loaded snapshot <- {path}")
        except Exception as exc:
            messagebox.showerror("Load Snapshot Failed", str(exc), parent=self.win)

    def _edit_selected_vars(self) -> None:
        from tkinter import simpledialog

        sel = self.vars_tree.selection()
        if not sel:
            return
        # If all selected rows are booleans, toggle every selected boolean at once
        cells = [(iid, self._var_cells.get(iid)) for iid in sel]
        cells = [(iid, c) for iid, c in cells if c is not None]
        if not cells:
            return
        if all(isinstance(c.value, bool) for _, c in cells):
            for _iid, c in cells:
                c.value = not c.value
            self._refresh_vars_tab(force_rebuild=False)
            return
        # Otherwise prompt for the first selected scalar value
        iid, cell = cells[0]
        cur = cell.value
        ans = simpledialog.askstring(
            "Edit Variable",
            f"New value for {iid} (current: {cur!r}):",
            initialvalue=str(cur),
            parent=self.win,
        )
        if ans is None:
            return
        try:
            if isinstance(cur, bool):
                cell.value = ans.strip().lower() in ("true", "1", "yes", "on")
            elif isinstance(cur, float):
                cell.value = float(ans.strip())
            elif isinstance(cur, int):
                cell.value = int(float(ans.strip()))
            else:
                cell.value = ans
        except ValueError:
            pass
        self._refresh_vars_tab(force_rebuild=False)

    def _refresh_vars_tab(self, *, force_rebuild: bool = False) -> None:
        sim = self.get_sim()
        if sim is None:
            return
        filt = self.var_filter.get().strip().lower()
        need_rebuild = force_rebuild or (filt != self._last_var_filter) or not self._var_cells
        if need_rebuild:
            self._last_var_filter = filt
            self._var_cells.clear()
            for item in self.vars_tree.get_children():
                self.vars_tree.delete(item)
            for path, cell in sim.iter_inspectable_vars():
                if filt and filt not in path.lower():
                    continue
                self._var_cells[path] = cell
                v = cell.value
                tname = "Boolean" if isinstance(v, bool) else ("Double" if isinstance(v, float) else ("Longint" if isinstance(v, int) else "String"))
                self.vars_tree.insert("", tk.END, iid=path, values=(path, tname, repr(v) if isinstance(v, str) else str(v)))
        else:
            for path, cell in self._var_cells.items():
                v = cell.value
                tname = "Boolean" if isinstance(v, bool) else ("Double" if isinstance(v, float) else ("Longint" if isinstance(v, int) else "String"))
                self.vars_tree.item(path, values=(path, tname, repr(v) if isinstance(v, str) else str(v)))

    def _do_reset(self) -> None:
        self.on_reset()
        self._built_sim_id = None
        self._rebuild_io_tab()
        self._refresh_vars_tab(force_rebuild=True)

    def _abort_selected_task(self) -> None:
        sim = self.get_sim()
        if sim is None:
            return
        sel = self.tasks_list.curselection()
        if not sel:
            return
        line = str(self.tasks_list.get(sel[0]))
        task_name = line.split(" ", 1)[0].strip()
        if task_name:
            sim.abort_task(task_name)

    def _rebuild_io_tab(self) -> None:
        for ch in list(self.tab_io.winfo_children()):
            ch.destroy()
        self._din_vars.clear()
        self._dout_labels.clear()
        self._aio_vars.clear()

        sim = self.get_sim()
        if sim is None:
            ttk.Label(self.tab_io, text="Offline Simulator is not active.").pack(pady=16)
            return

        self._built_sim_id = id(sim)
        paned = ttk.PanedWindow(self.tab_io, orient=tk.HORIZONTAL)
        paned.pack(fill=tk.BOTH, expand=True)

        # Left pane: Digital Inputs (toggleable checkboxes)
        left_lf = ttk.LabelFrame(paned, text=f"Digital Inputs ({len(sim.digital_inputs)}) — Click to toggle", padding=4)
        paned.add(left_lf, weight=3)
        l_canvas = tk.Canvas(left_lf, highlightthickness=0)
        l_sb = ttk.Scrollbar(left_lf, orient=tk.VERTICAL, command=l_canvas.yview)
        l_inner = ttk.Frame(l_canvas)
        l_inner.bind("<Configure>", lambda _e: l_canvas.configure(scrollregion=l_canvas.bbox("all")))
        l_canvas.create_window((0, 0), window=l_inner, anchor="nw")
        l_canvas.configure(yscrollcommand=l_sb.set)
        l_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        l_sb.pack(side=tk.RIGHT, fill=tk.Y)

        if not sim.digital_inputs:
            ttk.Label(l_inner, text="(No digital inputs declared)").pack(anchor="w", padx=4, pady=4)
        else:
            for name, dio in sim.digital_inputs.items():
                var = tk.BooleanVar(value=bool(dio.state))
                self._din_vars[name] = var

                def _toggle(d=dio, v=var) -> None:
                    d.state = bool(v.get())

                ttk.Checkbutton(l_inner, text=name, variable=var, command=_toggle).pack(anchor="w", padx=4, pady=1)

        # Right pane: Digital Outputs + Analog I/O
        right_box = ttk.Frame(paned)
        paned.add(right_box, weight=2)

        out_lf = ttk.LabelFrame(right_box, text=f"Digital Outputs ({len(sim.digital_outputs)})", padding=4)
        out_lf.pack(side=tk.TOP, fill=tk.BOTH, expand=True, pady=(0, 6))
        if not sim.digital_outputs:
            ttk.Label(out_lf, text="(No digital outputs declared)").pack(anchor="w", padx=4, pady=4)
        else:
            for name, dio in sim.digital_outputs.items():
                row = ttk.Frame(out_lf)
                row.pack(fill=tk.X, padx=2, pady=2)
                pill = tk.Label(row, text="OFF", width=5, bg="#9CA3AF", fg="#FFFFFF", font=("Segoe UI", 8, "bold"))
                pill.pack(side=tk.LEFT, padx=(0, 6))
                ttk.Label(row, text=name).pack(side=tk.LEFT)
                self._dout_labels[name] = pill

        aio_lf = ttk.LabelFrame(right_box, text=f"Analog I/O ({len(sim.analog_ios)})", padding=4)
        aio_lf.pack(side=tk.TOP, fill=tk.X)
        if not sim.analog_ios:
            ttk.Label(aio_lf, text="(No analog I/O declared)").pack(anchor="w", padx=4, pady=4)
        else:
            for name, aio in sim.analog_ios.items():
                row = ttk.Frame(aio_lf)
                row.pack(fill=tk.X, padx=2, pady=2)
                ttk.Label(row, text=f"{name} (V):", width=24).pack(side=tk.LEFT)
                v = tk.DoubleVar(value=float(aio.voltage))
                self._aio_vars[name] = v

                def _set_v(val: str, a=aio) -> None:
                    try:
                        a.voltage = float(val)
                    except ValueError:
                        pass

                sc = tk.Scale(
                    row,
                    from_=0.0,
                    to=10.0,
                    resolution=0.1,
                    orient=tk.HORIZONTAL,
                    variable=v,
                    length=150,
                    command=_set_v,
                )
                sc.pack(side=tk.RIGHT, fill=tk.X, expand=True)

    def _schedule_refresh(self) -> None:
        if not self.win.winfo_exists():
            return
        self._refresh()
        self._refresh_job = self.win.after(self.REFRESH_MS, self._schedule_refresh)

    def _refresh(self) -> None:
        sim = self.get_sim()
        if sim is None:
            self.var_summary.set("Offline Simulator inactive (connected or disabled)")
            return
        if id(sim) != self._built_sim_id:
            self._rebuild_io_tab()
            self._refresh_vars_tab(force_rebuild=True)

        if bool(self.var_auto_limits.get()) != bool(sim.auto_sim_limits):
            self.var_auto_limits.set(bool(sim.auto_sim_limits))

        self.var_summary.set(
            f"Active Tasks: {len(sim.tasks)}  |  Axes: {len(sim.axes)}  |  "
            f"Inputs: {len(sim.digital_inputs)}  |  Outputs: {len(sim.digital_outputs)}"
        )

        # Sync digital input states (in case reset changed them)
        for name, var in self._din_vars.items():
            dio = sim.digital_inputs.get(name)
            if dio is not None and bool(var.get()) != bool(dio.state):
                var.set(bool(dio.state))

        # Update digital output indicator pills
        for name, pill in self._dout_labels.items():
            dio = sim.digital_outputs.get(name)
            if dio is not None:
                if dio.state:
                    pill.configure(text="ON", bg="#16A34A")
                else:
                    pill.configure(text="OFF", bg="#9CA3AF")

        # Update Motion Axes table
        existing = set(self.axes_tree.get_children())
        for name, ax in sim.axes.items():
            ax.update()
            if ax.jogging:
                st = f"JOG ({ax.jog_velocity:+.1f})"
            elif ax.moving:
                st = "MOVING"
            else:
                st = "Idle"
            vals = (
                name,
                f"{ax.position:.3f}",
                f"{ax.target:.3f}",
                f"{ax.speed:.2f}",
                "ON" if ax.motor_on else "OFF",
                st,
            )
            if name in existing:
                self.axes_tree.item(name, values=vals)
            else:
                self.axes_tree.insert("", tk.END, iid=name, values=vals)

        # Refresh Variables tab when visible or filter changed
        try:
            if self.nb.select() == str(self.tab_vars) or self.var_filter.get().strip().lower() != self._last_var_filter:
                self._refresh_vars_tab(force_rebuild=False)
        except tk.TclError:
            pass

        # Update Active Tasks list
        task_lines = []
        for k, t in list(sim.tasks.items()):
            state = "waiting" if t.wait_task_key else ("sleeping" if t.sleep_until > 0 else "running")
            task_lines.append(f"{t.display_name}  [{state}]")
        cur_lines = list(self.tasks_list.get(0, tk.END))
        if cur_lines != task_lines:
            self.tasks_list.delete(0, tk.END)
            for ln in task_lines:
                self.tasks_list.insert(tk.END, ln)


