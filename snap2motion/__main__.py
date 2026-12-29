"""Entrypoint for `python3 -m snap2motion` delegating to `snap2motion.cli` (zero Layer-4 imports)."""
from __future__ import annotations

import sys

from . import cli


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    if raw:
        if raw[0] == "validate":
            raw[0] = "check"
        elif raw[0] == "export-dsm":
            raw = ["convert", *raw[1:], "--format", "dsm"]
    return cli.main(raw)


if __name__ == "__main__":
    raise SystemExit(main())
