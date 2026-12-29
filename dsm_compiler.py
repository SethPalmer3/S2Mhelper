"""CLI frontend for the Python Snap2Motion & Douloi Pascal Compiler.

Usage:
    python dsm_compiler.py <input.dsm | input.json | input.pas | input.inc | input.enc>
                           [--target cub|oem-2t|oem-2t-512|imc|mmc|offline]
                           [--snap-dir "C:\\Program Files (x86)\\Snap2Motion"]
                           [--flash]
                           [--out-dir <output_directory>]
                           [--decrypt-enc <out.pas>]
"""
from __future__ import annotations
import argparse
import sys
from pathlib import Path

from douloi_compiler import (
    CompileError,
    DouloiCompiler,
    LexError,
    TARGET_PROFILES,
    decrypt_enc_source,
    generate_project_pascal,
)


def _import_dsm_decompiler(snap_dir: Path):
    for candidate in (Path(__file__).resolve().parent, snap_dir):
        if (candidate / "dsm_decompiler.py").is_file():
            if str(candidate) not in sys.path:
                sys.path.insert(0, str(candidate))
            import dsm_decompiler
            return dsm_decompiler
    raise FileNotFoundError(
        f"Could not find dsm_decompiler.py in {snap_dir} or {Path(__file__).resolve().parent}"
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Compile Snap2Motion (.DSM/.json) projects or Douloi Pascal (.pas/.inc/.enc) to ARM Thumb-2"
    )
    parser.add_argument("input", help="Input .py / module:attr, .dsm, .json, workspace dir, .pas, .inc, .aut, or .enc")
    parser.add_argument("--target", choices=sorted(TARGET_PROFILES), default="cub",
                        help="Controller target profile (default: cub)")
    parser.add_argument("--snap-dir", type=Path, default=Path(r"C:\Program Files (x86)\Snap2Motion"),
                        help="Snap2Motion installation directory containing For_* folders and dsm_decompiler.py")
    parser.add_argument("--flash", action="store_true", help="Enable CompileToFlash mode")
    parser.add_argument("--no-standard", action="store_true", help="Skip compiling standard.inc before input")
    parser.add_argument("--out-dir", type=Path, default=None,
                        help="Directory to write assembly.lst, symbols.txt, code.bin, and generated .aut files")
    parser.add_argument("--decrypt-enc", type=Path, default=None,
                        help="Decrypt an .enc file to plain Douloi Pascal and exit")
    args = parser.parse_args()

    raw_input = args.input
    in_path = Path(raw_input)

    if args.decrypt_enc is not None:
        raw = in_path.read_text(encoding="latin-1")
        dec = decrypt_enc_source(raw)
        args.decrypt_enc.write_text(dec, encoding="latin-1")
        print(f"Decrypted {in_path} -> {args.decrypt_enc} ({len(dec)} chars)")
        return 0

    from snap2motion.loader import is_python_project_spec, load_douloi_project

    profile = TARGET_PROFILES[args.target]
    std_dir = args.snap_dir / profile.standard_inc_dir
    search_dirs: list[Path] = []
    if in_path.exists():
        search_dirs.append(in_path.resolve().parent if in_path.is_file() else in_path.resolve())
    if std_dir.is_dir():
        search_dirs.append(std_dir)

    out_dir = args.out_dir
    suffix = in_path.suffix.lower()
    is_project_input = is_python_project_spec(raw_input) or in_path.is_dir() or suffix in (".dsm", ".json")

    try:
        if is_project_input:
            project, proj_base_dir, _kind, _sdk_proj = load_douloi_project(raw_input, strict=False)
            if proj_base_dir not in search_dirs:
                search_dirs.insert(0, proj_base_dir)
            has_standard_inc = any((d / "standard.inc").is_file() for d in search_dirs)
            extra_inc = getattr(getattr(project, "footer", None), "extra_text", "").strip()
            has_extra_inc = bool(extra_inc) and any((d / extra_inc).is_file() for d in search_dirs)
            gen = generate_project_pascal(
                project,
                target=profile,
                compile_to_flash=args.flash,
                standard_inc_name="standard.inc" if has_standard_inc else "",
                include_extra_inc=has_extra_inc,
            )
            compiler = DouloiCompiler(target=profile, search_dirs=search_dirs)
            if out_dir is not None:
                out_dir.mkdir(parents=True, exist_ok=True)
                (out_dir / "standard.aut").write_text(gen.standard_aut, encoding="latin-1")
                (out_dir / "source.aut").write_text(gen.source_aut, encoding="latin-1")
            if not args.no_standard:
                compiler.compile_source(gen.standard_aut, filename="standard.aut")
            compiler.compile_source(gen.source_aut, filename="source.aut")
        else:
            compiler = DouloiCompiler(target=profile, search_dirs=search_dirs)
            if not args.no_standard and (std_dir / "standard.inc").is_file() and in_path.name.lower() != "standard.inc":
                preamble = f"const {profile.controller_const}={profile.controller_const_val};\n"
                if args.flash:
                    preamble = "var CompileToFlash:boolean;\n" + preamble
                compiler.compile_source(preamble, filename="<preamble>")
                compiler.compile_file(std_dir / "standard.inc")
            elif in_path.name.lower() == "standard.inc":
                preamble = f"const {profile.controller_const}={profile.controller_const_val};\n"
                if args.flash:
                    preamble = "var CompileToFlash:boolean;\n" + preamble
                compiler.compile_source(preamble, filename="<preamble>")
            compiler.compile_file(in_path)

        result = compiler.finalize()
    except (LexError, CompileError) as exc:
        print(f"COMPILE ERROR: {exc}", file=sys.stderr)
        return 1

    print(f"Compiled {raw_input} for target '{profile.name}' ({profile.arch}):")
    print(f"  Data Area Used       : {result.data_used} bytes")
    print(f"  SRAM Code Area Used  : {result.sram_code_used} bytes")
    if result.flash_code_used:
        print(f"  Flash Code Area Used : {result.flash_code_used} bytes")
    print(f"  Resolved Labels      : {len(result.label_addresses)}")
    if result.warnings:
        print(f"  Warnings ({len(result.warnings)}):")
        for w in result.warnings[:10]:
            print(f"    - {w}")

    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "assembly.lst").write_text(result.assembly_listing, encoding="utf-8")
        (out_dir / "symbols.txt").write_text(result.symbol_tree, encoding="utf-8")
        (out_dir / "sram_code.bin").write_bytes(result.sram_code)
        for sec_addr, sec_bytes in result.sections.items():
            if sec_addr != profile.code_base:
                (out_dir / f"section_{sec_addr:08x}.bin").write_bytes(sec_bytes)
        print(f"  Outputs written to   : {out_dir}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
