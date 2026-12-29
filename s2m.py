#!/usr/bin/env python3
"""Top-level unified CLI entrypoint for the Snap2Motion Toolkit (`s2m`).

Delegates command parsing & execution to `snap2motion.cli` while injecting
`ui_host.dsm_ui_app.main` for classic `.DSM` UI sessions (strict Layer 4 -> Layer 3/2).
"""
from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from snap2motion.cli import build_parser, main as _cli_main  # noqa: E402


def _run_classic_ui(argv: list[str]) -> int:
    from ui_host.dsm_ui_app import main as ui_main

    return int(ui_main(argv))


def main(argv: list[str] | None = None) -> int:
    return _cli_main(argv, classic_ui_runner=_run_classic_ui)


if __name__ == "__main__":
    raise SystemExit(main())
