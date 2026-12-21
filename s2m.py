#!/usr/bin/env python3
"""Unified, user-friendly CLI for the Snap2Motion Toolkit (`s2m`).

Quick examples:
    python s2m.py                            # Launch the UI Host & Offline Simulator
    python s2m.py ui project.dsm             # Open project.dsm in the UI Host
    python s2m.py verify project.dsm         # Validate, compile, check quirks & MotionLib32.dll
    python s2m.py compile project.dsm        # Compile .DSM / .pas / .inc / .enc to ARM Thumb-2
    python s2m.py convert project.dsm        # Convert .DSM <-> .json (validated)
    python s2m.py split project.dsm ws_dir   # Export Git-friendly project.json + code/*.pas
    python s2m.py merge ws_dir out.dsm       # Merge edited workspace back into a validated .DSM
    python s2m.py check project.dsm          # Validate .DSM / .json / workspace without writing
    python s2m.py trim project.dsm           # Heuristically slim dead code, vars & empty stubs
    python s2m.py decrypt lib.enc lib.pas    # Decrypt an encrypted Douloi .enc library
    python s2m.py test                       # Run the full automated test suite
"""
from __future__ import annotations

import argparse
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from douloi_compiler import TARGET_PROFILES

DEFAULT_SNAP_DIR = r"C:\Program Files (x86)\Snap2Motion"


def _cmd_ui(args: argparse.Namespace) -> int:
    from ui_host.dsm_ui_app import main as ui_main

    argv: list[str] = []
    if args.project:
        argv.append(str(args.project))
    argv.extend(["--target", args.target, "--port", str(args.port), "--snap-dir", str(args.snap_dir)])
    if args.auto_attach:
        argv.append("--auto-attach")
    if args.no_sim:
        argv.append("--no-sim")
    if args.no_log_file:
        argv.append("--no-log-file")
    return ui_main(argv)


def _cmd_compile(args: argparse.Namespace) -> int:
    import dsm_compiler

    argv = [str(args.input), "--target", args.target, "--snap-dir", str(args.snap_dir)]
    if args.flash:
        argv.append("--flash")
    if args.no_standard:
        argv.append("--no-standard")
    if args.out_dir:
        argv.extend(["--out-dir", str(args.out_dir)])
    prev = sys.argv
    try:
        sys.argv = ["dsm_compiler.py", *argv]
        return dsm_compiler.main()
    finally:
        sys.argv = prev


def _cmd_decrypt(args: argparse.Namespace) -> int:
    from douloi_compiler import decrypt_enc_source

    in_path = Path(args.input)
    out_path = Path(args.output) if args.output else in_path.with_suffix(".pas")
    raw = in_path.read_text(encoding="latin-1")
    dec = decrypt_enc_source(raw)
    out_path.write_text(dec, encoding="latin-1")
    print(f"Decrypted {in_path} -> {out_path} ({len(dec)} chars)")
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    import verify_project

    argv = [str(args.project), "--target", args.target, "--snap-dir", str(args.snap_dir)]
    if args.strict:
        argv.append("--strict")
    if args.auto_fix:
        argv.append("--auto-fix")
    if args.allow_quirks:
        argv.append("--allow-quirks")
    if args.save_cache:
        argv.append("--save-cache")
    if args.flash:
        argv.append("--flash")
    if args.skip_dll:
        argv.append("--skip-dll")
    return verify_project.main(argv)


def _cmd_convert(args: argparse.Namespace) -> int:
    import dsm_decompiler

    argv = [str(args.input)]
    if args.output:
        argv.append(str(args.output))
    if args.format:
        argv.extend(["--format", args.format])
    if args.strict:
        argv.append("--strict")
    if args.no_fix:
        argv.append("--no-fix")
    if args.no_validate:
        argv.append("--no-validate")
    if args.in_place:
        argv.append("--in-place")
    return dsm_decompiler.main(argv)


def _cmd_split(args: argparse.Namespace) -> int:
    import dsm_decompiler

    argv = [str(args.input)]
    if args.out_dir:
        argv.append(str(args.out_dir))
    argv.append("--split")
    if args.strict:
        argv.append("--strict")
    if args.no_fix:
        argv.append("--no-fix")
    return dsm_decompiler.main(argv)


def _cmd_merge(args: argparse.Namespace) -> int:
    import dsm_decompiler

    argv = [str(args.workspace)]
    if args.output:
        argv.append(str(args.output))
    argv.append("--merge")
    if args.strict:
        argv.append("--strict")
    if args.no_fix:
        argv.append("--no-fix")
    return dsm_decompiler.main(argv)


def _cmd_check(args: argparse.Namespace) -> int:
    import dsm_decompiler

    argv = [str(args.input), "--check"]
    if args.strict:
        argv.append("--strict")
    if args.no_fix:
        argv.append("--no-fix")
    return dsm_decompiler.main(argv)


def _cmd_trim(args: argparse.Namespace) -> int:
    import dsm_decompiler

    argv = [str(args.input)]
    if args.output:
        argv.append(str(args.output))
    argv.append("--trim")
    if args.target:
        argv.extend(["--target", args.target])
    if args.flash:
        argv.append("--flash")
    if args.aggressive:
        argv.append("--aggressive")
    if args.strip_comments:
        argv.append("--strip-comments")
    if args.dry_run:
        argv.append("--dry-run")
    if args.verbose:
        argv.append("--verbose")
    if args.in_place:
        argv.append("--in-place")
    if args.strict:
        argv.append("--strict")
    if args.no_validate:
        argv.append("--no-validate")
    for sym in args.keep or ():
        argv.extend(["--keep", sym])
    return dsm_decompiler.main(argv)


def _cmd_test(_args: argparse.Namespace) -> int:
    suites = [
        ROOT / "tests" / "test_compiler.py",
        ROOT / "tests" / "test_ui_host.py",
    ]
    for suite in suites:
        print(f"\n=== Running {suite.relative_to(ROOT)} ===")
        rc = subprocess.run([sys.executable, "-u", str(suite)], cwd=str(ROOT)).returncode
        if rc != 0:
            return rc
    print("\n=== ALL TEST SUITES PASSED ===")
    return 0


def build_parser() -> argparse.ArgumentParser:
    targets = sorted(TARGET_PROFILES.keys())
    parser = argparse.ArgumentParser(
        prog="s2m",
        description="Snap2Motion Toolkit — Compiler, Decompiler, Verifier, Offline Simulator & Fast-Attach UI Host",
    )
    sub = parser.add_subparsers(dest="command", metavar="<command>")

    # ui
    p_ui = sub.add_parser("ui", help="Launch the Fast-Attach UI Host & Offline Simulator")
    p_ui.add_argument("project", nargs="?", help="Optional .DSM, .json, or split workspace directory to open")
    p_ui.add_argument("--target", choices=targets, default="oem-2t", help="Controller target (default: oem-2t)")
    p_ui.add_argument("--port", type=int, default=0, help="Serial/USB COM port (0 = auto-detect)")
    p_ui.add_argument("--snap-dir", default=DEFAULT_SNAP_DIR, help="Snap2Motion installation directory")
    p_ui.add_argument("--auto-attach", action="store_true", help="Automatically Fast-Attach on startup")
    p_ui.add_argument("--no-sim", action="store_true", help="Disable Offline Simulator (static layout preview)")
    p_ui.add_argument("--no-log-file", action="store_true", help="Disable automatic session log file")
    p_ui.set_defaults(func=_cmd_ui)

    # verify
    p_ver = sub.add_parser("verify", help="Run 3-stage pre-flight check (DSM format + compiler/quirks + MotionLib32.dll)")
    p_ver.add_argument("project", help=".DSM file, .json file, or split workspace directory")
    p_ver.add_argument("--target", choices=targets, default="oem-2t", help="Controller target (default: oem-2t)")
    p_ver.add_argument("--snap-dir", default=DEFAULT_SNAP_DIR, help="Snap2Motion installation directory")
    p_ver.add_argument("--strict", action="store_true", help="Treat dangling member references as hard errors")
    p_ver.add_argument("--auto-fix", action="store_true", help="Auto-fix safe metadata mismatches during check")
    p_ver.add_argument("--allow-quirks", action="store_true", help="Do not fail on [Snap2Motion quirk] warnings")
    p_ver.add_argument("--save-cache", action="store_true", help="Write <project>.<target>.symcache.json for Fast-Attach")
    p_ver.add_argument("--flash", action="store_true", help="Compile with CompileToFlash enabled")
    p_ver.add_argument("--skip-dll", action="store_true", help="Skip Stage 3 (real MotionLib32.dll compile)")
    p_ver.set_defaults(func=_cmd_verify)

    # compile
    p_cmp = sub.add_parser("compile", help="Compile a .DSM, .json, .pas, .inc, or .enc file to ARM Thumb-2")
    p_cmp.add_argument("input", help="Input .dsm, .json, .pas, .inc, .aut, or .enc file")
    p_cmp.add_argument("--target", choices=targets, default="cub", help="Controller target (default: cub)")
    p_cmp.add_argument("--snap-dir", default=DEFAULT_SNAP_DIR, help="Snap2Motion installation directory")
    p_cmp.add_argument("--flash", action="store_true", help="Enable CompileToFlash mode")
    p_cmp.add_argument("--no-standard", action="store_true", help="Skip preloading standard.inc")
    p_cmp.add_argument("--out-dir", help="Directory to write assembly.lst, symbols.txt, sram_code.bin, and .aut files")
    p_cmp.set_defaults(func=_cmd_compile)

    # convert
    p_cvt = sub.add_parser("convert", help="Convert between .DSM and JSON with validation & auto-repair")
    p_cvt.add_argument("input", help="Input .dsm or .json file")
    p_cvt.add_argument("output", nargs="?", help="Optional output file path")
    p_cvt.add_argument("--format", choices=("dsm", "json"), help="Explicit output format")
    p_cvt.add_argument("--strict", action="store_true", help="Treat dangling member references as hard errors")
    p_cvt.add_argument("--no-fix", action="store_true", help="Report auto-fixable issues as errors")
    p_cvt.add_argument("--no-validate", action="store_true", help="Skip validation and round-trip checks")
    p_cvt.add_argument("--in-place", action="store_true", help="Allow repairing the input file in place")
    p_cvt.set_defaults(func=_cmd_convert)

    # split
    p_spl = sub.add_parser("split", help="Split a .DSM project into Git-friendly project.json + code/*.pas")
    p_spl.add_argument("input", help="Input .dsm or .json file")
    p_spl.add_argument("out_dir", nargs="?", help="Output workspace directory (default: <input_stem>/)")
    p_spl.add_argument("--strict", action="store_true", help="Treat dangling member references as hard errors")
    p_spl.add_argument("--no-fix", action="store_true", help="Report auto-fixable issues as errors")
    p_spl.set_defaults(func=_cmd_split)

    # merge
    p_mrg = sub.add_parser("merge", help="Merge a split workspace folder back into a validated .DSM file")
    p_mrg.add_argument("workspace", help="Split workspace directory containing project.json + code/*.pas")
    p_mrg.add_argument("output", nargs="?", help="Output .dsm (or .json) file")
    p_mrg.add_argument("--strict", action="store_true", help="Treat dangling member references as hard errors")
    p_mrg.add_argument("--no-fix", action="store_true", help="Report auto-fixable issues as errors")
    p_mrg.set_defaults(func=_cmd_merge)

    # check
    p_chk = sub.add_parser("check", help="Validate a .DSM, .json, or split workspace without writing output")
    p_chk.add_argument("input", help="Input .dsm file, .json file, or split workspace directory")
    p_chk.add_argument("--strict", action="store_true", help="Treat dangling member references as hard errors")
    p_chk.add_argument("--no-fix", action="store_true", help="Report auto-fixable issues as errors")
    p_chk.set_defaults(func=_cmd_check)

    # trim
    p_trm = sub.add_parser("trim", help="Heuristically slim a .DSM project (dead code, unused vars, empty stubs, call pairs)")
    p_trm.add_argument("input", help="Input .dsm file, .json file, or split workspace directory")
    p_trm.add_argument("output", nargs="?", help="Output .dsm/.json path (default: <input_stem>_trimmed.dsm)")
    p_trm.add_argument("--target", choices=targets, help="Measure before/after compiled Flash/SRAM/Data size for target")
    p_trm.add_argument("--flash", action="store_true", help="Measure with CompileToFlash enabled")
    p_trm.add_argument("--aggressive", action="store_true", help="Also prune unused constants, strip comments, and strip all unreferenced empty stubs")
    p_trm.add_argument("--strip-comments", action="store_true", help="Strip non-directive Pascal comments and blank lines")
    p_trm.add_argument("--keep", action="append", default=[], help="Symbol name to always preserve (repeatable)")
    p_trm.add_argument("--dry-run", action="store_true", help="Report savings without writing an output file")
    p_trm.add_argument("--verbose", action="store_true", help="Print every removed symbol and factored helper")
    p_trm.add_argument("--in-place", action="store_true", help="Overwrite input file with trimmed output")
    p_trm.add_argument("--strict", action="store_true", help="Treat dangling member references as hard errors")
    p_trm.add_argument("--no-validate", action="store_true", help="Skip post-trim validation and round-trip checks")
    p_trm.set_defaults(func=_cmd_trim)

    # decrypt
    p_dec = sub.add_parser("decrypt", help="Decrypt a Douloi .enc library into plain Douloi Pascal")
    p_dec.add_argument("input", help="Encrypted .enc file")
    p_dec.add_argument("output", nargs="?", help="Output .pas file (default: <input_stem>.pas)")
    p_dec.set_defaults(func=_cmd_decrypt)

    # test
    p_tst = sub.add_parser("test", help="Run all automated compiler, decompiler, and UI host test suites")
    p_tst.set_defaults(func=_cmd_test)

    return parser


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    # Running `python s2m.py` with no arguments opens the UI Host directly for convenience
    if not raw_argv:
        raw_argv = ["ui"]
    parser = build_parser()
    args = parser.parse_args(raw_argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
