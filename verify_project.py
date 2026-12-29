#!/usr/bin/env python3
"""One-command pre-flight verification & symbol-cache builder for Snap2Motion projects.

Runs all three verification stages in order:
  1. DSM format & Douloi Pascal validation + strict round-trip check (dsm_decompiler.py)
  2. Python Douloi Pascal compiler + Snap2Motion quirk check (dsm_compiler.py)
  3. Real vendor MotionLib32.dll compilation via MotionBridge32.exe + optional
     `<project>.<target>.symcache.json` refresh for Fast-Attach UI Host.

Supports `.dsm` files, `.json` exports, and `--split` workspace directories.
"""
from __future__ import annotations

import argparse
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent
UI_HOST_DIR = ROOT / "ui_host"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(UI_HOST_DIR) not in sys.path:
    sys.path.insert(0, str(UI_HOST_DIR))

import dsm_decompiler as dd
from douloi_compiler import (
    CompileError,
    DouloiCompiler,
    LexError,
    TARGET_PROFILES,
    generate_project_pascal,
)


DEFAULT_SNAP_DIR = Path(r"C:\Program Files (x86)\Snap2Motion")


@dataclass
class StageResult:
    name: str
    status: str  # "PASS" | "FAIL" | "SKIP"
    elapsed_s: float
    detail: str
    messages: list[str]


def _load_any_project(input_path: Path | str) -> tuple[dd.DouloiProject, Path, Any | None]:
    from snap2motion.loader import load_douloi_project

    dp, base_dir, _kind, sdk_proj = load_douloi_project(input_path, strict=True)
    return dp, base_dir, sdk_proj


def verify_project(
    input_path: Path | str,
    *,
    target: str = "oem-2t",
    snap_dir: Path = DEFAULT_SNAP_DIR,
    strict: bool = False,
    auto_fix: bool = False,
    allow_quirks: bool = False,
    save_cache: bool = False,
    compile_to_flash: bool = False,
    skip_dll: bool = False,
) -> tuple[bool, list[StageResult]]:
    """Run all pre-flight checks and return `(overall_ok, stage_results)`."""
    results: list[StageResult] = []
    target_key = target.lower()
    if target_key not in TARGET_PROFILES:
        raise ValueError(f"Unsupported target {target!r}. Expected one of: {', '.join(sorted(TARGET_PROFILES))}")

    # ------------------------------------------------------------------
    # Stage 1: Python SDK (optional) + DSM Format & Pascal Validation
    # ------------------------------------------------------------------
    t0 = time.perf_counter()
    project: dd.DouloiProject | None = None
    base_dir = Path(input_path).resolve().parent if isinstance(input_path, Path) and input_path.is_file() else Path.cwd()
    sdk_proj: Any | None = None
    try:
        project, base_dir, sdk_proj = _load_any_project(input_path)
        if sdk_proj is not None:
            sdk_issues = sdk_proj.validate()
            sdk_errs = [i for i in sdk_issues if i.severity == "error"]
            sdk_warns = [i for i in sdk_issues if i.severity != "error"]
            results.append(StageResult(
                name="0. Python SDK Project Validation",
                status="FAIL" if sdk_errs else "PASS",
                elapsed_s=time.perf_counter() - t0,
                detail=f"{len(sdk_errs)} error(s), {len(sdk_warns)} warning(s)",
                messages=[str(i) for i in sdk_issues],
            ))
            if sdk_errs:
                return False, results
            t0 = time.perf_counter()

        report = project.validate(auto_fix=auto_fix, strict_refs=strict)
        msgs: list[str] = [iss.format() for iss in report.issues]
        if report.ok:
            # Verify strict serialization round-trip so Snap2Motion.exe will never choke
            project.dumps(validate=False, verify_roundtrip=True)
            results.append(StageResult(
                name="1. DSM Structure & Pascal Validation",
                status="PASS",
                elapsed_s=time.perf_counter() - t0,
                detail=f"0 errors, {len(report.fixed)} auto-fixed, {len(report.warnings)} warning(s); strict round-trip OK",
                messages=msgs,
            ))
        else:
            results.append(StageResult(
                name="1. DSM Structure & Pascal Validation",
                status="FAIL",
                elapsed_s=time.perf_counter() - t0,
                detail=f"{len(report.errors)} error(s), {len(report.warnings)} warning(s)",
                messages=msgs,
            ))
            return False, results
    except Exception as exc:
        results.append(StageResult(
            name="1. DSM Structure & Pascal Validation",
            status="FAIL",
            elapsed_s=time.perf_counter() - t0,
            detail=str(exc),
            messages=[],
        ))
        return False, results

    assert project is not None

    # ------------------------------------------------------------------
    # Stage 2: Python Compiler & Snap2Motion Quirk Analysis
    # ------------------------------------------------------------------
    t1 = time.perf_counter()
    profile = TARGET_PROFILES[target_key]
    std_dir = snap_dir / profile.standard_inc_dir
    try:
        search_dirs = [base_dir]
        if std_dir.is_dir():
            search_dirs.append(std_dir)
        has_standard_inc = any((d / "standard.inc").is_file() for d in search_dirs)
        extra_inc = getattr(getattr(project, "footer", None), "extra_text", "").strip()
        has_extra_inc = bool(extra_inc) and any((d / extra_inc).is_file() for d in search_dirs)
        gen = generate_project_pascal(
            project,
            target=profile,
            compile_to_flash=compile_to_flash,
            standard_inc_name="standard.inc" if has_standard_inc else "",
            include_extra_inc=has_extra_inc,
        )
        compiler = DouloiCompiler(target=profile, search_dirs=search_dirs)
        compiler.compile_source(gen.standard_aut, filename="standard.aut")
        compiler.compile_source(gen.source_aut, filename="source.aut")
        comp = compiler.finalize()
        quirks = [w for w in comp.warnings if "Snap2Motion quirk" in w]
        other_warns = [w for w in comp.warnings if "Snap2Motion quirk" not in w]
        if quirks and not allow_quirks:
            results.append(StageResult(
                name="2. Python Compiler & Quirk Check",
                status="FAIL",
                elapsed_s=time.perf_counter() - t1,
                detail=f"{len(quirks)} Snap2Motion quirk warning(s) (pass --allow-quirks to ignore)",
                messages=quirks,
            ))
            return False, results
        inc_note = "" if has_standard_inc else ", standalone builtins"
        detail = (
            f"Data={comp.data_used} B, SRAM={comp.sram_code_used} B, "
            f"Labels={len(comp.label_addresses)}, Quirks={len(quirks)}, OtherWarnings={len(other_warns)}{inc_note}"
        )
        results.append(StageResult(
            name="2. Python Compiler & Quirk Check",
            status="PASS",
            elapsed_s=time.perf_counter() - t1,
            detail=detail,
            messages=quirks,
        ))
    except (CompileError, LexError) as exc:
        results.append(StageResult(
            name="2. Python Compiler & Quirk Check",
            status="FAIL",
            elapsed_s=time.perf_counter() - t1,
            detail=str(exc),
            messages=[],
        ))
        return False, results
    except Exception as exc:
        results.append(StageResult(
            name="2. Python Compiler & Quirk Check",
            status="FAIL",
            elapsed_s=time.perf_counter() - t1,
            detail=f"Unexpected compiler failure: {exc}",
            messages=[],
        ))
        return False, results

    # ------------------------------------------------------------------
    # Stage 3: Real Vendor MotionLib32.dll Compile (+ optional symcache)
    # ------------------------------------------------------------------
    t2 = time.perf_counter()
    bridge_exe = UI_HOST_DIR / "MotionBridge32.exe"
    dll_path = std_dir / "MotionLib32.dll"

    if skip_dll:
        results.append(StageResult(
            name="3. Real MotionLib32.dll Compile",
            status="SKIP",
            elapsed_s=0.0,
            detail="Skipped (--skip-dll)",
            messages=[],
        ))
        return True, results

    if not bridge_exe.is_file() or not dll_path.is_file():
        missing = [str(p) for p in (bridge_exe, dll_path) if not p.is_file()]
        results.append(StageResult(
            name="3. Real MotionLib32.dll Compile",
            status="SKIP",
            elapsed_s=time.perf_counter() - t2,
            detail=f"Vendor DLL or bridge missing: {', '.join(missing)}",
            messages=[],
        ))
        return True, results

    try:
        from snap2motion.hardware.dll_client import MotionBridgeClient
        from snap2motion.hardware.symcache import compile_project_and_cache_symbols
        from snap2motion.loader import resolve_project_base_path

        resolved_base = resolve_project_base_path(input_path)
        cache_out: Path | None = None
        if save_cache:
            out_parent = resolved_base.parent if resolved_base.is_file() else resolved_base.parent
            stem = resolved_base.stem if resolved_base.is_file() else resolved_base.name
            cache_out = out_parent / f"{stem}.{target_key}.symcache.json"

        with tempfile.TemporaryDirectory(prefix="s2m_verify_") as td:
            dsm_for_hash = resolved_base
            if sdk_proj is not None or resolved_base.is_dir() or resolved_base.suffix.lower() != ".dsm":
                stem = resolved_base.stem if resolved_base.suffix else resolved_base.name
                dsm_for_hash = Path(td) / f"{stem}.dsm"
                project.dump(dsm_for_hash, validate=False, verify_roundtrip=False)

            with MotionBridgeClient(bridge_exe) as client:
                client.load_dll(dll_path)
                client.connect(port=0, simulation=True)
                cache = compile_project_and_cache_symbols(
                    project,
                    dsm_for_hash,
                    client,
                    target=target_key,
                    snap_dir=snap_dir,
                    compile_to_flash=compile_to_flash,
                    cache_path=cache_out,
                )

        cache_note = f"; saved {cache_out.name}" if cache_out is not None else ""
        results.append(StageResult(
            name="3. Real MotionLib32.dll Compile",
            status="PASS",
            elapsed_s=time.perf_counter() - t2,
            detail=f"{len(cache.variables)} vars, {len(cache.tasks)} tasks ({dll_path.parent.name}){cache_note}",
            messages=[],
        ))
    except Exception as exc:
        results.append(StageResult(
            name="3. Real MotionLib32.dll Compile",
            status="FAIL",
            elapsed_s=time.perf_counter() - t2,
            detail=str(exc),
            messages=[],
        ))
        return False, results

    return True, results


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
