"""Pre-flight verification & Fast-Attach symbol-cache builder (Layer 2, zero Layer-3/4 imports).

Runs up to four verification stages in order:
  0. Python SDK Project validation (`.py` / `module:attr` inputs only)
  1. DSM format & Douloi Pascal validation + strict round-trip check (`dsm_tools`)
  2. Python Douloi Pascal compiler + Snap2Motion quirk check (`douloi_compiler`)
  3. Real vendor MotionLib32.dll compilation via MotionBridge32.exe + optional `.symcache.json`
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
import struct
import sys
import tempfile
import time
from typing import Any

from douloi_compiler import (
    CompileError,
    DouloiCompiler,
    LexError,
    TARGET_PROFILES,
    generate_project_pascal,
    resolve_extra_include_path,
)
from dsm_tools import DouloiProject

from .hardware.dll_client import BRIDGE_EXE, DEFAULT_SNAP_DIR, DirectCtypesMotionDll, MotionBridgeClient
from .hardware.symcache import compile_project_and_cache_symbols

_LOAD_DOULOI_HOOK: Callable[[str | Path, bool], tuple[DouloiProject, Path, str, Any | None]] | None = None
_RESOLVE_BASE_HOOK: Callable[[str | Path], Path] | None = None


def register_project_loader(
    load_douloi_fn: Callable[..., tuple[DouloiProject, Path, str, Any | None]],
    resolve_base_fn: Callable[[str | Path], Path],
) -> None:
    """Register `snap2motion.loader` helpers without creating an import cycle."""
    global _LOAD_DOULOI_HOOK, _RESOLVE_BASE_HOOK
    _LOAD_DOULOI_HOOK = load_douloi_fn
    _RESOLVE_BASE_HOOK = resolve_base_fn


def _default_load_douloi(spec: str | Path, strict: bool = True) -> tuple[DouloiProject, Path, str, Any | None]:
    path = Path(spec)
    if path.is_dir():
        return DouloiProject.load_workspace(path), path.resolve(), "workspace", None
    if path.suffix.lower() == ".json":
        return DouloiProject.load_json(path), path.resolve().parent, "json", None
    return DouloiProject.load(path, strict=strict), path.resolve().parent, "dsm", None


@dataclass
class StageResult:
    name: str
    status: str  # "PASS" | "FAIL" | "SKIP"
    elapsed_s: float
    detail: str
    messages: list[str]


def verify_douloi_project(
    project: DouloiProject,
    *,
    source_path: Path | str | None = None,
    base_dir: Path | None = None,
    sdk_proj: Any | None = None,
    target: str = "oem-2t",
    snap_dir: Path | str = DEFAULT_SNAP_DIR,
    strict: bool = False,
    auto_fix: bool = False,
    allow_quirks: bool = False,
    save_cache: bool = False,
    compile_to_flash: bool = False,
    skip_dll: bool = False,
) -> tuple[bool, list[StageResult]]:
    """Run all pre-flight checks on an in-memory `DouloiProject` (plus optional `sdk_proj`)."""
    results: list[StageResult] = []
    target_key = target.lower()
    if target_key not in TARGET_PROFILES:
        raise ValueError(f"Unsupported target {target!r}. Expected one of: {', '.join(sorted(TARGET_PROFILES))}")

    snap_root = Path(snap_dir)
    resolved_base_dir = base_dir if base_dir is not None else Path.cwd()
    t0 = time.perf_counter()

    try:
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

    return _run_stage_2_and_3(
        project,
        results,
        source_path=source_path,
        base_dir=resolved_base_dir,
        sdk_proj=sdk_proj,
        target_key=target_key,
        snap_root=snap_root,
        allow_quirks=allow_quirks,
        save_cache=save_cache,
        compile_to_flash=compile_to_flash,
        skip_dll=skip_dll,
    )


def verify_project(
    input_path: Path | str,
    *,
    target: str = "oem-2t",
    snap_dir: Path | str = DEFAULT_SNAP_DIR,
    strict: bool = False,
    auto_fix: bool = False,
    allow_quirks: bool = False,
    save_cache: bool = False,
    compile_to_flash: bool = False,
    skip_dll: bool = False,
) -> tuple[bool, list[StageResult]]:
    """Run all pre-flight checks on a project file/spec and return `(overall_ok, stage_results)`."""
    target_key = target.lower()
    if target_key not in TARGET_PROFILES:
        raise ValueError(f"Unsupported target {target!r}. Expected one of: {', '.join(sorted(TARGET_PROFILES))}")

    t0 = time.perf_counter()
    try:
        if _LOAD_DOULOI_HOOK is not None:
            project, base_dir, _kind, sdk_proj = _LOAD_DOULOI_HOOK(input_path, strict=True)
        else:
            project, base_dir, _kind, sdk_proj = _default_load_douloi(input_path, strict=True)
    except Exception as exc:
        return False, [StageResult(
            name="1. DSM Structure & Pascal Validation",
            status="FAIL",
            elapsed_s=time.perf_counter() - t0,
            detail=str(exc),
            messages=[],
        )]

    return verify_douloi_project(
        project,
        source_path=input_path,
        base_dir=base_dir,
        sdk_proj=sdk_proj,
        target=target_key,
        snap_dir=snap_dir,
        strict=strict,
        auto_fix=auto_fix,
        allow_quirks=allow_quirks,
        save_cache=save_cache,
        compile_to_flash=compile_to_flash,
        skip_dll=skip_dll,
    )


def _run_stage_2_and_3(
    project: DouloiProject,
    results: list[StageResult],
    *,
    source_path: Path | str | None,
    base_dir: Path,
    sdk_proj: Any | None,
    target_key: str,
    snap_root: Path,
    allow_quirks: bool,
    save_cache: bool,
    compile_to_flash: bool,
    skip_dll: bool,
) -> tuple[bool, list[StageResult]]:

    # ------------------------------------------------------------------
    # Stage 2: Python Compiler & Snap2Motion Quirk Analysis
    # ------------------------------------------------------------------
    t1 = time.perf_counter()
    profile = TARGET_PROFILES[target_key]
    std_dir = snap_root / profile.standard_inc_dir
    try:
        search_dirs = [base_dir]
        if std_dir.is_dir():
            search_dirs.append(std_dir)
        has_standard_inc = any((d / "standard.inc").is_file() for d in search_dirs)
        extra_inc = getattr(getattr(project, "footer", None), "extra_text", "").strip()
        resolved_extra = resolve_extra_include_path(extra_inc, search_dirs, std_dir=std_dir)
        gen = generate_project_pascal(
            project,
            target=profile,
            compile_to_flash=compile_to_flash,
            standard_inc_name="standard.inc" if has_standard_inc else "",
            include_extra_inc=(resolved_extra is not None),
            override_network_inc=str(resolved_extra) if resolved_extra is not None else None,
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
    bridge_exe = BRIDGE_EXE
    dll_path = std_dir / "MotionLib32.dll"

    if skip_dll:
        if save_cache:
            results.append(StageResult(
                name="3. Real MotionLib32.dll Compile",
                status="FAIL",
                elapsed_s=0.0,
                detail="Cannot --save-cache when --skip-dll is set (MotionLib32.dll is required to build .symcache.json)",
                messages=[],
            ))
            return False, results
        results.append(StageResult(
            name="3. Real MotionLib32.dll Compile",
            status="SKIP",
            elapsed_s=0.0,
            detail="Skipped (--skip-dll)",
            messages=[],
        ))
        return True, results

    can_direct_ctypes = sys.platform == "win32" and struct.calcsize("P") * 8 == 32
    can_bridge = sys.platform == "win32" and bridge_exe.is_file()
    if sys.platform != "win32" or not dll_path.is_file() or (not can_direct_ctypes and not can_bridge):
        if sys.platform != "win32" or not dll_path.is_file():
            detail = f"Vendor {profile.standard_inc_dir}/MotionLib32.dll unavailable on {sys.platform} (checked {dll_path})"
        else:
            detail = f"MotionBridge32.exe missing and Python is not 32-bit Windows (checked {bridge_exe})"
        if save_cache:
            results.append(StageResult(
                name="3. Real MotionLib32.dll Compile",
                status="FAIL",
                elapsed_s=time.perf_counter() - t2,
                detail=detail,
                messages=[
                    "Building a hardware-accurate .symcache.json requires compiling with Windows "
                    "For_<Target>/MotionLib32.dll + standard.inc (run 's2m verify ... --save-cache' "
                    "on the Windows Snap2Motion PC, or import Snap2Motion.exe's SymbolTree.lst with "
                    "'s2m import-symtree')."
                ],
            ))
            return False, results
        results.append(StageResult(
            name="3. Real MotionLib32.dll Compile",
            status="SKIP",
            elapsed_s=time.perf_counter() - t2,
            detail=detail,
            messages=[],
        ))
        return True, results

    try:
        if source_path is not None:
            resolved_base = (
                _RESOLVE_BASE_HOOK(source_path) if _RESOLVE_BASE_HOOK is not None else Path(source_path).resolve()
            )
        else:
            resolved_base = base_dir / f"{project.controls[0].name if project.controls else 'project'}.dsm"
        cache_out: Path | None = None
        if save_cache:
            stem = resolved_base.stem if resolved_base.is_file() else resolved_base.name
            cache_out = resolved_base.parent / f"{stem}.{target_key}.symcache.json"

        with tempfile.TemporaryDirectory(prefix="s2m_verify_") as td:
            dsm_for_hash = resolved_base
            if (
                source_path is None
                or sdk_proj is not None
                or resolved_base.is_dir()
                or resolved_base.suffix.lower() != ".dsm"
            ):
                stem = resolved_base.stem if resolved_base.suffix else resolved_base.name
                dsm_for_hash = Path(td) / f"{stem}.dsm"
                project.dump(dsm_for_hash, validate=False, verify_roundtrip=False)

            client_cm = DirectCtypesMotionDll() if (can_direct_ctypes and not bridge_exe.is_file()) else MotionBridgeClient(bridge_exe)
            with client_cm as client:
                client.load_dll(dll_path)
                client.connect(port=0, simulation=True)
                cache = compile_project_and_cache_symbols(
                    project,
                    dsm_for_hash,
                    client,
                    target=target_key,
                    snap_dir=snap_root,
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


__all__ = [
    "DEFAULT_SNAP_DIR",
    "StageResult",
    "register_project_loader",
    "verify_douloi_project",
    "verify_project",
]
