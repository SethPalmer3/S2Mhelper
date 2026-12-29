#!/usr/bin/env python3
"""Unified CLI for the Snap2Motion Toolkit (`s2m`).

Supports BOTH `.DSM` / `.json` / `--split` workspaces AND pure-Python
`snap2motion.Project` modules/files (`my_app.py`, `app.py:build_project`, `pkg.mod:PROJECT`).

Quick examples:
    python s2m.py                               # Launch the UI Host & Offline Simulator
    python s2m.py ui project.py --show-coords   # Open a Python SDK project with coordinate HUD
    python s2m.py ui project.dsm --attach-only  # Minimal operator attach UI (no debug clutter)
    python s2m.py attach project.py             # Fast-Attach without compile (or --headless)
    python s2m.py flash project.py --target oem-2t  # Compile via MotionLib32 & write to device
    python s2m.py compile project.py            # Pure-Python ARM Thumb-2 compile
    python s2m.py verify project.py             # SDK + DSM + compiler/quirks + MotionLib32 check
    python s2m.py check project.py              # Validate .py / .dsm / .json / workspace
    python s2m.py export-pascal project.py out/ # Generate standard.aut & source.aut
    python s2m.py convert project.py out.dsm    # Convert .py -> .dsm/.json or .dsm <-> .json
    python s2m.py split project.py ws_dir       # Export Git-friendly project.json + code/*.pas
    python s2m.py merge ws_dir out.dsm          # Merge workspace back into validated .DSM
    python s2m.py trim project.dsm              # Heuristically slim dead code, vars & stubs
    python s2m.py import-symtree SymbolTree.lst --out app.oem-2t.symcache.json
    python s2m.py decrypt lib.enc lib.pas       # Decrypt an encrypted Douloi .enc library
    python s2m.py info project.py               # Summarize axes, I/O, plates, controls & hooks
    python s2m.py test                          # Run compiler, UI host & Python SDK test suites
"""
from __future__ import annotations

import argparse
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from douloi_compiler import TARGET_PROFILES

DEFAULT_SNAP_DIR = r"C:\Program Files (x86)\Snap2Motion"


def _cmd_ui(args: argparse.Namespace) -> int:
    from snap2motion.loader import is_python_project_spec, load_sdk_project, resolve_project_base_path

    use_sdk_host = bool(args.project) and (
        is_python_project_spec(args.project)
        or args.show_coords
        or args.run_setup
        or args.cache is not None
    )
    if use_sdk_host:
        project, base_dir, _kind = load_sdk_project(args.project, target=args.target)
        return project.launch_tk(
            port=args.port,
            snap_dir=args.snap_dir,
            auto_attach=args.auto_attach,
            keep_running=(not args.run_setup),
            offline_sim=(not args.no_sim and not args.attach_only),
            cache_path=args.cache,
            working_dir=base_dir if base_dir.is_dir() else resolve_project_base_path(args.project).parent,
            enable_log_file=(not args.no_log_file),
            show_coords=args.show_coords,
            attach_only=args.attach_only,
        )

    from ui_host.dsm_ui_app import main as ui_main

    argv: list[str] = []
    if args.project:
        argv.append(str(args.project))
    argv.extend(["--target", args.target, "--port", str(args.port), "--snap-dir", str(args.snap_dir)])
    if args.auto_attach:
        argv.append("--auto-attach")
    if args.attach_only:
        argv.append("--attach-only")
    if args.no_sim:
        argv.append("--no-sim")
    if args.no_log_file:
        argv.append("--no-log-file")
    return ui_main(argv)


def _cmd_attach(args: argparse.Namespace) -> int:
    from snap2motion.hardware.symcache import SymbolCache
    from snap2motion.loader import load_sdk_project, resolve_project_base_path

    project, base_dir, _kind = load_sdk_project(args.project, target=args.target)
    base_path = resolve_project_base_path(args.project)
    cache_path = Path(args.cache) if args.cache else SymbolCache.default_cache_path(base_path, args.target)

    if args.headless:
        session, summary = project.attach_without_compile(
            cache_path,
            target=args.target,
            port=args.port,
            snap_dir=args.snap_dir,
            keep_running=(not args.run_setup),
            on_log=print,
        )
        print(summary)
        session.close()
        return 0

    return project.launch_tk(
        port=args.port,
        snap_dir=args.snap_dir,
        auto_attach=True,
        keep_running=(not args.run_setup),
        offline_sim=False,
        cache_path=cache_path,
        working_dir=base_dir,
        enable_log_file=(not args.no_log_file),
        show_coords=args.show_coords,
        attach_only=args.attach_only,
    )


def _cmd_flash(args: argparse.Namespace) -> int:
    from snap2motion.hardware.symcache import SymbolCache
    from snap2motion.loader import load_sdk_project, resolve_project_base_path

    project, _base_dir, _kind = load_sdk_project(args.project, target=args.target)
    base_path = resolve_project_base_path(args.project)
    cache_path = Path(args.cache) if args.cache else SymbolCache.default_cache_path(base_path, args.target)
    session, cache = project.compile_and_write(
        target=args.target,
        port=args.port,
        snap_dir=args.snap_dir,
        compile_to_flash=(not args.ram),
        cache_path=cache_path,
        output_dir=Path(args.out_dir) if args.out_dir else None,
        on_status=print,
    )
    print(f"Flashed {project.name!r} and saved {cache_path} ({len(cache.variables)} vars, {len(cache.tasks)} tasks)")
    session.close()
    return 0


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


def _cmd_check(args: argparse.Namespace) -> int:
    import dsm_decompiler
    from snap2motion.loader import is_python_project_spec, load_python_project

    if is_python_project_spec(args.input):
        sdk_proj, _base_dir = load_python_project(args.input)
        issues = sdk_proj.validate()
        for issue in issues:
            print(issue)
        sdk_errors = sum(1 for i in issues if i.severity == "error")
        if sdk_errors:
            print(f"SDK Validation FAILED: {sdk_errors} error(s), {len(issues) - sdk_errors} warning(s)")
            return 1
        dp = sdk_proj.to_douloi_project()
        report = dp.validate(auto_fix=(not args.no_fix), strict_refs=args.strict)
        for iss in report.issues:
            print(iss.format())
        if not report.ok:
            print(f"DSM Validation FAILED: {len(report.errors)} error(s), {len(report.warnings)} warning(s)")
            return 1
        dp.dumps(validate=False, verify_roundtrip=True)
        print(
            f"Validated {args.input}: 0 errors, {len(issues) - sdk_errors} SDK warning(s), "
            f"{len(report.warnings)} DSM warning(s); strict round-trip OK"
        )
        return 0

    argv = [str(args.input), "--check"]
    if args.strict:
        argv.append("--strict")
    if args.no_fix:
        argv.append("--no-fix")
    return dsm_decompiler.main(argv)


def _cmd_export_pascal(args: argparse.Namespace) -> int:
    from douloi_compiler import TARGET_PROFILES as COMP_TARGETS, generate_project_pascal
    from snap2motion.loader import load_douloi_project

    dp, _base_dir, kind, sdk_proj = load_douloi_project(args.project, strict=False)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    if sdk_proj is not None and kind == "python":
        std_aut, src_aut = sdk_proj.generate_pascal(target=args.target, compile_to_flash=(not args.no_flash))
    else:
        gen = generate_project_pascal(dp, target=COMP_TARGETS[args.target], compile_to_flash=(not args.no_flash))
        std_aut, src_aut = gen.standard_aut, gen.source_aut
    (out_dir / "standard.aut").write_text(std_aut, encoding="latin-1", errors="replace")
    (out_dir / "source.aut").write_text(src_aut, encoding="latin-1", errors="replace")
    print(f"Wrote standard.aut ({len(std_aut)} chars) and source.aut ({len(src_aut)} chars) to {out_dir}")
    return 0


def _cmd_convert(args: argparse.Namespace) -> int:
    import dsm_decompiler
    from snap2motion.loader import is_python_project_spec, load_python_project, resolve_project_base_path

    if is_python_project_spec(args.input):
        sdk_proj, _base_dir = load_python_project(args.input)
        base_path = resolve_project_base_path(args.input)
        fmt = args.format
        if args.output:
            out_path = Path(args.output)
            if fmt is None:
                fmt = "json" if out_path.suffix.lower() == ".json" else "dsm"
        else:
            fmt = fmt or "dsm"
            out_path = base_path.with_suffix(f".{fmt}")

        if fmt == "json":
            sdk_proj.save_json(out_path, validate=(not args.no_validate))
        else:
            dp = sdk_proj.to_douloi_project()
            if not args.no_validate:
                report = dp.validate(auto_fix=(not args.no_fix), strict_refs=args.strict)
                if not report.ok:
                    for iss in report.issues:
                        print(iss.format())
                    return 1
            dp.dump(out_path, validate=(not args.no_validate), verify_roundtrip=(not args.no_validate))
        print(f"Converted {args.input} -> {out_path} ({fmt})")
        return 0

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
    from snap2motion.loader import is_python_project_spec, load_python_project, resolve_project_base_path

    if is_python_project_spec(args.input):
        sdk_proj, _base_dir = load_python_project(args.input)
        base_path = resolve_project_base_path(args.input)
        out_dir = Path(args.out_dir) if args.out_dir else base_path.with_suffix("")
        sdk_proj.export_workspace(out_dir, validate=(not args.no_fix))
        print(f"Exported split workspace {args.input} -> {out_dir}")
        return 0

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


def _cmd_trim(args: argparse.Namespace) -> int:
    import dsm_decompiler
    from snap2motion.loader import is_python_project_spec, load_python_project, resolve_project_base_path

    def _run_trim_argv(input_arg: str, default_out: str | None = None) -> int:
        argv = [input_arg]
        if args.output:
            argv.append(str(args.output))
        elif default_out:
            argv.append(default_out)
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

    if is_python_project_spec(args.input):
        sdk_proj, _base_dir = load_python_project(args.input)
        base_path = resolve_project_base_path(args.input)
        with tempfile.TemporaryDirectory(prefix="s2m_trim_") as td:
            tmp_dsm = Path(td) / f"{base_path.stem}.dsm"
            sdk_proj.save_dsm(tmp_dsm)
            return _run_trim_argv(str(tmp_dsm), str(base_path.with_name(f"{base_path.stem}_trimmed.dsm")))
    return _run_trim_argv(str(args.input))


def _cmd_import_symtree(args: argparse.Namespace) -> int:
    from snap2motion.hardware.symcache import SymbolCache, compute_file_sha256, compute_text_sha256
    from snap2motion.loader import load_sdk_project, resolve_project_base_path

    source_hash = ""
    project_name = ""
    dsm_path = ""
    if args.project:
        sdk_proj, _base_dir, kind = load_sdk_project(args.project, target=args.target)
        project_name = sdk_proj.name
        if kind == "dsm":
            p = resolve_project_base_path(args.project)
            dsm_path = str(p)
            source_hash = compute_file_sha256(p)
        else:
            std_aut, src_aut = sdk_proj.generate_pascal(target=args.target)
            source_hash = compute_text_sha256(std_aut + "\n---\n" + src_aut)

    cache = SymbolCache.from_symbol_tree_file(
        args.symtree,
        project_name=project_name,
        source_sha256=source_hash,
        dsm_path=dsm_path,
        target=args.target,
        compile_to_flash=(not args.ram),
    )
    out = cache.save(args.out)
    print(f"Saved {out} ({len(cache.variables)} vars, {len(cache.tasks)} tasks)")
    return 0


def _cmd_decrypt(args: argparse.Namespace) -> int:
    from douloi_compiler import decrypt_enc_source

    in_path = Path(args.input)
    out_path = Path(args.output) if args.output else in_path.with_suffix(".pas")
    raw = in_path.read_text(encoding="latin-1")
    dec = decrypt_enc_source(raw)
    out_path.write_text(dec, encoding="latin-1")
    print(f"Decrypted {in_path} -> {out_path} ({len(dec)} chars)")
    return 0


def _cmd_info(args: argparse.Namespace) -> int:
    from snap2motion.loader import load_douloi_project

    dp, base_dir, kind, sdk_proj = load_douloi_project(args.project, strict=False)
    print(f"Project   : {args.project} ({kind})")
    print(f"Base Dir  : {base_dir}")
    print(f"Axes      : {len(dp.axis_groups)} ({', '.join(a.name for a in dp.axis_groups[:8])}{'...' if len(dp.axis_groups) > 8 else ''})")
    print(f"Named I/O : {len(dp.named_ios)}")

    plate_count = 0
    control_count = 0
    proc_count = 0

    def walk(ctrl) -> None:
        nonlocal plate_count, control_count, proc_count
        if ctrl.class_name == "TControlPlate":
            plate_count += 1
            proc_count += len(getattr(ctrl, "procedures", ()))
            for item in getattr(ctrl, "defined_data", ()):
                if getattr(item, "class_name", "") in ("TUserProcedure", "TUserFunction"):
                    proc_count += 1
            for child in getattr(ctrl, "children", ()):
                walk(child)
        else:
            control_count += 1
            proc_count += len(getattr(ctrl, "procedures", ()))

    for root_ctrl in dp.controls:
        walk(root_ctrl)

    print(f"Plates    : {plate_count}")
    print(f"Controls  : {control_count}")
    print(f"Procedures: {proc_count}")
    if sdk_proj is not None:
        print(f"Target    : {sdk_proj.target}")
        print(
            f"FastAttach: {len(sdk_proj.control_aliases)} alias(es), "
            f"{len(sdk_proj.ram_hydration_rules)} hydration rule(s), "
            f"{len(sdk_proj.dirty_flag_resets)} dirty-flag reset(s)"
        )
        print(f"Events    : {len(sdk_proj.event_triggers)} trigger(s)")
    return 0


def _cmd_test(_args: argparse.Namespace) -> int:
    suites = [
        ROOT / "tests" / "test_compiler.py",
        ROOT / "tests" / "test_ui_host.py",
        ROOT / "snap2motion" / "tests" / "test_snap2motion_sdk.py",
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
        description="Snap2Motion Toolkit — Python SDK, Compiler, Decompiler, Verifier, Simulator & Fast-Attach UI Host",
    )
    sub = parser.add_subparsers(dest="command", metavar="<command>")

    # ui
    p_ui = sub.add_parser("ui", help="Launch the UI Host & Offline Simulator (.py, .dsm, .json, or workspace)")
    p_ui.add_argument("project", nargs="?", help="Optional .py / module:attr, .DSM, .json, or split workspace directory")
    p_ui.add_argument("--target", choices=targets, default="oem-2t", help="Controller target (default: oem-2t)")
    p_ui.add_argument("--port", type=int, default=0, help="Serial/USB COM port (0 = auto-detect)")
    p_ui.add_argument("--snap-dir", default=DEFAULT_SNAP_DIR, help="Snap2Motion installation directory")
    p_ui.add_argument("--auto-attach", "--attach", dest="auto_attach", action="store_true", help="Automatically Fast-Attach on startup")
    p_ui.add_argument("--attach-only", action="store_true", help="Minimal UI showing only Attach/Disconnect, Port, Plates & Prompter")
    p_ui.add_argument("--run-setup", action="store_true", help="Restart Setup/AutostartAll when attaching")
    p_ui.add_argument("--show-coords", action="store_true", help="Show live mouse & widget placement coordinates HUD")
    p_ui.add_argument("--cache", default=None, help="Explicit path to .symcache.json")
    p_ui.add_argument("--no-sim", action="store_true", help="Disable Offline Simulator (static layout preview)")
    p_ui.add_argument("--no-log-file", action="store_true", help="Disable automatic session log file")
    p_ui.set_defaults(func=_cmd_ui)

    # attach
    p_att = sub.add_parser("attach", help="Zero-compile Fast-Attach using a saved .symcache.json")
    p_att.add_argument("project", help=".py / module:attr, .DSM, .json, or split workspace directory")
    p_att.add_argument("--cache", default=None, help="Path to .symcache.json (default: <project>.<target>.symcache.json)")
    p_att.add_argument("--target", choices=targets, default="oem-2t", help="Controller target (default: oem-2t)")
    p_att.add_argument("--port", type=int, default=0, help="Serial/USB COM port (0 = auto-detect)")
    p_att.add_argument("--snap-dir", default=DEFAULT_SNAP_DIR, help="Snap2Motion installation directory")
    p_att.add_argument("--run-setup", action="store_true", help="Restart Setup/AutostartAll on attach")
    p_att.add_argument("--attach-only", action="store_true", help="Minimal UI showing only Attach/Disconnect, Port, Plates & Prompter")
    p_att.add_argument("--show-coords", action="store_true", help="Show live mouse & widget placement coordinates HUD")
    p_att.add_argument("--headless", action="store_true", help="Attach without opening a Tkinter window and print summary")
    p_att.add_argument("--no-log-file", action="store_true", help="Disable automatic session log file")
    p_att.set_defaults(func=_cmd_attach)

    # flash
    p_fl = sub.add_parser("flash", help="Compile via MotionLib32, write to device, and save .symcache.json")
    p_fl.add_argument("project", help=".py / module:attr, .DSM, .json, or split workspace directory")
    p_fl.add_argument("--target", choices=targets, default="oem-2t", help="Controller target (default: oem-2t)")
    p_fl.add_argument("--port", type=int, default=0, help="Serial/USB COM port (0 = auto-detect)")
    p_fl.add_argument("--snap-dir", default=DEFAULT_SNAP_DIR, help="Snap2Motion installation directory")
    p_fl.add_argument("--ram", action="store_true", help="Download to SRAM instead of Flash")
    p_fl.add_argument("--cache", default=None, help="Output .symcache.json path")
    p_fl.add_argument("--out-dir", default=None, help="Optional directory for generated .aut / listings")
    p_fl.set_defaults(func=_cmd_flash)

    # verify
    p_ver = sub.add_parser("verify", help="Run pre-flight checks (SDK + DSM format + compiler/quirks + MotionLib32.dll)")
    p_ver.add_argument("project", help=".py / module:attr, .DSM file, .json file, or split workspace directory")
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
    p_cmp = sub.add_parser("compile", help="Compile a .py, .DSM, .json, workspace, .pas, .inc, or .enc to ARM Thumb-2")
    p_cmp.add_argument("input", help="Input .py / module:attr, .dsm, .json, workspace, .pas, .inc, .aut, or .enc")
    p_cmp.add_argument("--target", choices=targets, default="cub", help="Controller target (default: cub)")
    p_cmp.add_argument("--snap-dir", default=DEFAULT_SNAP_DIR, help="Snap2Motion installation directory")
    p_cmp.add_argument("--flash", action="store_true", help="Enable CompileToFlash mode")
    p_cmp.add_argument("--no-standard", action="store_true", help="Skip preloading standard.inc")
    p_cmp.add_argument("--out-dir", help="Directory to write assembly.lst, symbols.txt, sram_code.bin, and .aut files")
    p_cmp.set_defaults(func=_cmd_compile)

    # export-pascal
    p_ep = sub.add_parser("export-pascal", help="Export standard.aut and source.aut from any project")
    p_ep.add_argument("project", help=".py / module:attr, .DSM, .json, or split workspace directory")
    p_ep.add_argument("out_dir", help="Output directory")
    p_ep.add_argument("--target", choices=targets, default="oem-2t", help="Controller target (default: oem-2t)")
    p_ep.add_argument("--no-flash", action="store_true", help="Omit CompileToFlash variable")
    p_ep.set_defaults(func=_cmd_export_pascal)

    # convert
    p_cvt = sub.add_parser("convert", help="Convert between .py, .DSM, and JSON with validation & auto-repair")
    p_cvt.add_argument("input", help="Input .py / module:attr, .dsm, or .json")
    p_cvt.add_argument("output", nargs="?", help="Optional output file path")
    p_cvt.add_argument("--format", choices=("dsm", "json"), help="Explicit output format")
    p_cvt.add_argument("--strict", action="store_true", help="Treat dangling member references as hard errors")
    p_cvt.add_argument("--no-fix", action="store_true", help="Report auto-fixable issues as errors")
    p_cvt.add_argument("--no-validate", action="store_true", help="Skip validation and round-trip checks")
    p_cvt.add_argument("--in-place", action="store_true", help="Allow repairing the input file in place")
    p_cvt.set_defaults(func=_cmd_convert)

    # split
    p_spl = sub.add_parser("split", help="Split a .py, .DSM, or .json project into Git-friendly project.json + code/*.pas")
    p_spl.add_argument("input", help="Input .py / module:attr, .dsm, or .json")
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
    p_chk = sub.add_parser("check", help="Validate a .py, .DSM, .json, or split workspace without writing output")
    p_chk.add_argument("input", help="Input .py / module:attr, .dsm, .json, or split workspace directory")
    p_chk.add_argument("--strict", action="store_true", help="Treat dangling member references as hard errors")
    p_chk.add_argument("--no-fix", action="store_true", help="Report auto-fixable issues as errors")
    p_chk.set_defaults(func=_cmd_check)

    # trim
    p_trm = sub.add_parser("trim", help="Heuristically slim a .py or .DSM project (dead code, unused vars, empty stubs)")
    p_trm.add_argument("input", help="Input .py / module:attr, .dsm, .json, or split workspace directory")
    p_trm.add_argument("output", nargs="?", help="Output .dsm/.json path (default: <input_stem>_trimmed.dsm)")
    p_trm.add_argument("--target", choices=targets, help="Measure before/after compiled Flash/SRAM/Data size for target")
    p_trm.add_argument("--flash", action="store_true", help="Measure with CompileToFlash enabled")
    p_trm.add_argument("--aggressive", action="store_true", help="Also prune unused constants, strip comments, and strip unreferenced stubs")
    p_trm.add_argument("--strip-comments", action="store_true", help="Strip non-directive Pascal comments and blank lines")
    p_trm.add_argument("--keep", action="append", default=[], help="Symbol name to always preserve (repeatable)")
    p_trm.add_argument("--dry-run", action="store_true", help="Report savings without writing an output file")
    p_trm.add_argument("--verbose", action="store_true", help="Print every removed symbol and factored helper")
    p_trm.add_argument("--in-place", action="store_true", help="Overwrite input file with trimmed output")
    p_trm.add_argument("--strict", action="store_true", help="Treat dangling member references as hard errors")
    p_trm.add_argument("--no-validate", action="store_true", help="Skip post-trim validation and round-trip checks")
    p_trm.set_defaults(func=_cmd_trim)

    # import-symtree
    p_sym = sub.add_parser("import-symtree", help="Convert SymbolTree.lst into .symcache.json")
    p_sym.add_argument("symtree", help="Path to SymbolTree.lst")
    p_sym.add_argument("--project", "--dsm", dest="project", default=None, help="Optional .py / .dsm project to hash")
    p_sym.add_argument("--target", choices=targets, default="oem-2t", help="Controller target (default: oem-2t)")
    p_sym.add_argument("--ram", action="store_true", help="Mark cache as SRAM build rather than Flash")
    p_sym.add_argument("--out", required=True, help="Output .symcache.json path")
    p_sym.set_defaults(func=_cmd_import_symtree)

    # decrypt
    p_dec = sub.add_parser("decrypt", help="Decrypt a Douloi .enc library into plain Douloi Pascal")
    p_dec.add_argument("input", help="Encrypted .enc file")
    p_dec.add_argument("output", nargs="?", help="Output .pas file (default: <input_stem>.pas)")
    p_dec.set_defaults(func=_cmd_decrypt)

    # info
    p_info = sub.add_parser("info", help="Print summary of axes, I/O, plates, controls, procedures & Fast-Attach hooks")
    p_info.add_argument("project", help=".py / module:attr, .DSM, .json, or split workspace directory")
    p_info.set_defaults(func=_cmd_info)

    # test
    p_tst = sub.add_parser("test", help="Run all automated compiler, decompiler, UI host, and Python SDK test suites")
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
