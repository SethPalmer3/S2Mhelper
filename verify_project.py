#!/usr/bin/env python3
"""CLI entrypoint & compatibility wrapper for pre-flight verification (`snap2motion.verifier`)."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from douloi_compiler import TARGET_PROFILES
from snap2motion.verifier import DEFAULT_SNAP_DIR, StageResult, verify_project  # noqa: F401


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Pre-flight verifier & Fast-Attach symbol-cache builder for Snap2Motion projects"
    )
    parser.add_argument(
        "project",
        help="Path to .py / module:attr, .dsm file, .json export, or --split workspace directory",
    )
    parser.add_argument(
        "--target",
        default="oem-2t",
        choices=sorted(TARGET_PROFILES.keys()),
        help="Controller target profile (default: oem-2t)",
    )
    parser.add_argument(
        "--snap-dir",
        type=Path,
        default=DEFAULT_SNAP_DIR,
        help=f"Snap2Motion installation directory (default: {DEFAULT_SNAP_DIR})",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Treat dangling member references as hard errors",
    )
    parser.add_argument(
        "--auto-fix",
        action="store_true",
        help="Allow validator to auto-fix benign metadata mismatches in memory during verification",
    )
    parser.add_argument(
        "--allow-quirks",
        action="store_true",
        help="Do not fail Stage 2 when [Snap2Motion quirk] warnings are emitted",
    )
    parser.add_argument(
        "--save-cache",
        action="store_true",
        help="Write <project>.<target>.symcache.json next to the project after Stage 3 succeeds",
    )
    parser.add_argument(
        "--flash",
        action="store_true",
        help="Compile with CompileToFlash enabled",
    )
    parser.add_argument(
        "--skip-dll",
        action="store_true",
        help="Skip Stage 3 (real MotionLib32.dll compilation)",
    )
    args = parser.parse_args(argv)

    t_total = time.perf_counter()
    ok, results = verify_project(
        args.project,
        target=args.target,
        snap_dir=args.snap_dir,
        strict=args.strict,
        auto_fix=args.auto_fix,
        allow_quirks=args.allow_quirks,
        save_cache=args.save_cache,
        compile_to_flash=args.flash,
        skip_dll=args.skip_dll,
    )

    print(f"=== Snap2Motion Pre-Flight Verification: {args.project} (target={args.target}) ===")
    for r in results:
        print(f"  [{r.status}] {r.name} ({r.elapsed_s:.2f}s) — {r.detail}")
        for m in r.messages:
            for ln in m.splitlines():
                print(f"         {ln}")
    total_s = time.perf_counter() - t_total
    verdict = "ALL CHECKS PASSED" if ok else "VERIFICATION FAILED"
    print(f"=== {verdict} ({total_s:.2f}s) ===")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
