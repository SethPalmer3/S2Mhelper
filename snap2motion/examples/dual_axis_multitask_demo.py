#!/usr/bin/env python3
"""Complete dual-axis Snap2Motion project built 100% in Python.

Demonstrates:
  - Local axes (`XStage`, `YStage`), named DI/DO/AI, and persistent cycle counter
  - Nested popup diagnostics plate with 2D Cartesian vector drawing
  - Python procedures attached to Button, Editor, Dropdown, and Plate lifecycle hooks
  - Concurrent multi-tasking (`heartbeat_task`, `display_loop`, button motion tasks, rising-edge `@on_event`)
  - Offline headless run, `.DSM` export, native compile/write, Fast-Attach, or native Tkinter GUI

Usage:
    python3 snap2motion/examples/dual_axis_multitask_demo.py --headless-demo
    python3 snap2motion/examples/dual_axis_multitask_demo.py --export-dsm demo.dsm
    python3 snap2motion/examples/dual_axis_multitask_demo.py
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

import snap2motion as s2m


def build_dual_axis_project() -> s2m.Project:
    project = s2m.Project(
        "DualAxisDemo",
        target="oem-2t",
        sample_rate_hz=1000,
        title="Dual-Axis Motion Demo",
        bounds=(15, 15, 680, 440),
    )

    x_axis = project.add_axis("XStage", channel=1, speed=40.0, accel=200.0, decel=200.0, counts_per_unit=4000.0)
    y_axis = project.add_axis("YStage", channel=2, speed=40.0, accel=200.0, decel=200.0, counts_per_unit=4000.0)
    estop_in = project.add_digital_input("EStopInput", channel=1, node=16, inverted=True)
    ready_led = project.add_digital_output("ReadyLED", channel=1, node=16)
    total_cycles = project.add_persistent_var("TotalCycles", persistent_index=1, var_type="longint", initial_value=0)

    main = project.main_plate
    diag = project.add_plate("Diagnostics", "Diagnostics", bounds=(15, 15, 420, 320), bg_color="#F8FAFC")

    cycle_count = main.add_variable("CycleCount", "longint", initial_value=0)
    blink_ticks = main.add_variable("BlinkTicks", "longint", initial_value=0)
    alarm_count = main.add_variable("AlarmCount", "longint", initial_value=0)

    main.add_static("Header", "Dual-Axis Multi-Tasking Controller", bounds=(20, 14, 340, 26), font_size=12, bold=True)
    status_label = main.add_static("StatusLabel", "Standby", bounds=(20, 50, 260, 24), bg_color="#FFFFFF")
    pos_label = main.add_static("PositionLabel", "X=0.0 Y=0.0", bounds=(20, 82, 260, 24), bg_color="#FFFFFF")
    cycles_label = main.add_static("CyclesLabel", "Cycles: 0", bounds=(20, 114, 260, 24), bg_color="#FFFFFF")

    target_edit = main.add_editor("TargetEditor", "20.0", bounds=(20, 154, 120, 26), text_alignment=2)
    mode_dropdown = main.add_dropdown("ModeDropdown", bounds=(156, 154, 124, 26))
    move_btn = main.add_button("MoveButton", "Move XY", bounds=(20, 198, 120, 36), bg_color="#16A34A", font_color="#FFFFFF", bold=True)
    home_btn = main.add_button("HomeButton", "Home All", bounds=(156, 198, 124, 36))
    diag_btn = main.add_button("DiagButton", "Diagnostics...", bounds=(20, 248, 120, 34))
    stop_btn = main.add_button("StopButton", "Stop Tasks", bounds=(156, 248, 124, 34), bg_color="#DC2626", font_color="#FFFFFF", bold=True)

    diag.add_static("DiagTitle", "Live Trajectory Preview", bounds=(16, 12, 240, 24), bold=True)
    diag_note = diag.add_static("DiagNote", "Waiting for move...", bounds=(16, 276, 300, 24))
    close_diag_btn = diag.add_button("CloseDiagBtn", "Close", bounds=(320, 272, 80, 30))

    @main.procedure
    def clamp_target(value: s2m.Ref[float], limit: float) -> None:
        if value > limit:
            value = limit

    @main.procedure
    def heartbeat_task() -> None:
        while True:
            ready_led.turn(True)
            blink_ticks.value += 1
            s2m.delay(60)
            ready_led.turn(False)
            s2m.delay(60)

    @main.on_auto_update_display
    def display_loop() -> None:
        while True:
            pos_label.text = f"X={x_axis.actual_position:.1f} Y={y_axis.actual_position:.1f}"
            cycles_label.text = f"Cycles: {cycle_count.value}"
            s2m.delay(40)

    @main.on_setup
    def on_setup() -> None:
        mode_dropdown.clear()
        mode_dropdown.add_item("Fast")
        mode_dropdown.add_item("Precision")
        diag.set_coordinate_frame(0.0, 0.0, 100.0, 100.0)
        status_label.text = "Ready"

    @main.on_autostart
    def on_autostart() -> None:
        s2m.begin_task(heartbeat_task)
        project.prompter.writeln("DualAxisDemo autostarted with background heartbeat.")

    @project.on_event(lambda: estop_in.is_on, condition_pascal="EStopInput.IsOn")
    def on_estop_triggered() -> None:
        alarm_count.value += 1
        x_axis.abort()
        y_axis.abort()
        status_label.text = "ESTOP ACTIVE"
        project.prompter.writeln("E-Stop rising edge detected - axes aborted!")

    @move_btn.on_click
    def move_clicked() -> None:
        target = target_edit.read_float(20.0)
        status_label.text = f"Moving to {target:.1f}..."
        x_axis.begin_move_to(target)
        y_axis.begin_move_to(target * 0.5)
        x_axis.wait_until_move_is_finished()
        y_axis.wait_until_move_is_finished()
        cycle_count.value += 1
        total_cycles.increment_by(1)
        diag.set_line_color(1)
        diag.draw_rectangle(10.0, 10.0, 10.0 + target, 10.0 + target * 0.5)
        diag_note.text = f"Last move: ({target:.1f}, {target * 0.5:.1f})"
        status_label.text = f"Done #{cycle_count.value}"

    @home_btn.on_click
    def home_clicked() -> None:
        status_label.text = "Homing..."
        x_axis.move_to(0.0)
        y_axis.move_to(0.0)
        status_label.text = "Homed"

    @diag_btn.on_click
    def open_diag() -> None:
        diag.popup()

    @close_diag_btn.on_click
    def close_diag() -> None:
        diag.close()

    @stop_btn.on_click
    def stop_clicked() -> None:
        x_axis.abort()
        y_axis.abort()
        s2m.abort_task(heartbeat_task)
        status_label.text = "Stopped"

    # Register Attach-Without-Compile hydration hook
    project.register_ram_hydration("Main.CycleCount", "Main.CyclesLabel", var_type="longint", formatter=lambda v: f"Cycles: {v}")
    return project


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Dual-axis Snap2Motion Python SDK demo")
    parser.add_argument("--headless-demo", action="store_true", help="Run offline multi-tasking demo without Tk")
    parser.add_argument("--export-dsm", type=Path, default=None, help="Export project to a .DSM file")
    args = parser.parse_args(argv)

    project = build_dual_axis_project()

    if args.export_dsm is not None:
        saved = project.save_dsm(args.export_dsm)
        print(f"Exported {saved}")
        return 0

    if args.headless_demo:
        runtime = project.create_runtime(speed_scale=10.0)
        runtime.start(run_startup=True)
        runtime.trigger_ui_event("Main.MoveButton", "Click")
        runtime.run_ticks(30)
        assert runtime.get_variable("Main.CycleCount") == 1, runtime.get_variable("Main.CycleCount")
        assert runtime.get_variable("Main.BlinkTicks") >= 2, runtime.get_variable("Main.BlinkTicks")
        assert abs(runtime.hardware.axes["XStage"].position - 20.0) < 0.01
        assert abs(runtime.hardware.axes["YStage"].position - 10.0) < 0.01
        runtime.hardware.digital_inputs["EStopInput"].state = True
        runtime.run_ticks(4)
        assert runtime.get_variable("Main.AlarmCount") == 1
        runtime.stop_all_tasks()
        print(
            f"[DEMO OK] X={runtime.hardware.axes['XStage'].position:.1f} "
            f"Y={runtime.hardware.axes['YStage'].position:.1f} "
            f"Cycles={runtime.get_variable('Main.CycleCount')} "
            f"BlinkTicks={runtime.get_variable('Main.BlinkTicks')} "
            f"Alarms={runtime.get_variable('Main.AlarmCount')}"
        )
        return 0

    return project.launch_tk()


if __name__ == "__main__":
    raise SystemExit(main())
