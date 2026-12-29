#!/usr/bin/env python3
"""Standalone CLI frontend for compiling Snap2Motion projects or Douloi Pascal to ARM Thumb-2."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from douloi_compiler import TARGET_PROFILES
from snap2motion.cli import compile_cli_input


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compile Snap2Motion (.py/.DSM/.json/workspace) or Douloi Pascal (.pas/.inc/.enc) to ARM Thumb-2"
    )
    parser.add_argument("input", help="Input .py / module:attr, .dsm, .json, workspace dir, .pas, .inc, .aut, or .enc")
    parser.add_argument("--target", choices=sorted(TARGET_PROFILES), default="cub",
                        help="Controller target profile (default: cub)")
    parser.add_argument("--snap-dir", type=Path, default=Path(r"C:\Program Files (x86)\Snap2Motion"),
                        help="Snap2Motion installation directory containing For_* folders")
    parser.add_argument("--flash", action="store_true", help="Enable CompileToFlash mode")
    parser.add_argument("--no-standard", action="store_true", help="Skip compiling standard.inc before input")
    parser.add_argument("--out-dir", type=Path, default=None,
                        help="Directory to write assembly.lst, symbols.txt, code.bin, and generated .aut files")
    parser.add_argument("--decrypt-enc", type=Path, default=None,
                        help="Decrypt an .enc file to plain Douloi Pascal and exit")
    args = parser.parse_args(argv)

    return compile_cli_input(
        args.input,
        target=args.target,
        snap_dir=args.snap_dir,
        flash=args.flash,
        no_standard=args.no_standard,
        out_dir=args.out_dir,
        decrypt_enc=args.decrypt_enc,
    )


if __name__ == "__main__":
    raise SystemExit(main())
