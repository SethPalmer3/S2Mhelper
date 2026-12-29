"""Delegates `python3 -m snap2motion` to the unified `s2m` CLI with legacy verb aliases."""
from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    import s2m

    raw = list(sys.argv[1:] if argv is None else argv)
    if raw:
        # Preserve backwards compatibility with earlier SDK CLI verbs
        if raw[0] == "validate":
            raw[0] = "check"
        elif raw[0] == "export-dsm":
            raw = ["convert", *raw[1:], "--format", "dsm"]
    return s2m.main(raw)


if __name__ == "__main__":
    raise SystemExit(main())
