#!/usr/bin/env python3
"""Example showing `CustomWidgetBinder` and duck-typed `QtWidgetBinder` integration."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

import snap2motion as s2m


class _MockSignal:
    def __init__(self) -> None:
        self._slots: list = []

    def connect(self, slot) -> None:
        self._slots.append(slot)

    def emit(self, *args) -> None:
        for slot in self._slots:
            slot(*args)


class _FakeQPushButton:
    def __init__(self, text: str) -> None:
        self._text = text
        self.clicked = _MockSignal()

    def setText(self, text: str) -> None:
        self._text = text


class _FakeQLabel:
    def __init__(self, text: str = "") -> None:
        self._text = text

    def setText(self, text: str) -> None:
        self._text = text

    def text(self) -> str:
        return self._text

    def clear(self) -> None:
        self._text = ""


class _FakeQLineEdit(_FakeQLabel):
    def __init__(self, text: str = "") -> None:
        super().__init__(text)
        self.returnPressed = _MockSignal()


def run_demo() -> int:
    project = s2m.Project("CustomUIDemo", target="cub")
    axis = project.add_axis("FeedAxis", channel=1, speed=50.0, accel=200.0, decel=200.0)
    main = project.main_plate
    status_ctrl = main.add_static("StatusLabel", "Idle", bounds=(20, 20, 200, 24))
    step_edit = main.add_editor("StepEditor", "12.5", bounds=(20, 52, 100, 26))
    step_btn = main.add_button("StepButton", "Step", bounds=(130, 52, 80, 26))

    @step_btn.on_click
    def do_step() -> None:
        delta = step_edit.read_float(5.0)
        axis.move_by(delta)
        step_btn.set_caption(f"Stepped {delta:.1f}")
        status_ctrl.text = f"Pos={axis.actual_position:.1f}"

    q_status = _FakeQLabel("Idle")
    q_edit = _FakeQLineEdit("12.5")
    q_btn = _FakeQPushButton("Step")

    binder = s2m.QtWidgetBinder(project)
    binder.bind_label(status_ctrl, q_status)
    binder.bind_line_edit(step_edit, q_edit)
    binder.bind_button(step_btn, q_btn)
    dispatcher = binder.finalize_missing_with_headless()

    runtime = project.create_runtime(dispatcher=dispatcher, speed_scale=10.0)
    binder.attach_backend(runtime)
    runtime.start()

    q_btn.clicked.emit()
    runtime.run_ticks(20)
    assert q_status.text() == "Pos=12.5", q_status.text()
    assert q_btn._text == "Stepped 12.5", q_btn._text
    runtime.stop_all_tasks()
    print(f"[UI BINDER DEMO OK] label={q_status.text()!r}, button={q_btn._text!r}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Custom & Qt-compatible UI binder demo")
    parser.add_argument("--headless", action="store_true", help="Run headless verification")
    parser.parse_args(argv)
    return run_demo()


if __name__ == "__main__":
    raise SystemExit(main())
