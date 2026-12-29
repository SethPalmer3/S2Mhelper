#!/usr/bin/env python3
"""CLI frontend & backwards-compatible re-export module for Snap2Motion .DSM projects.

The canonical AST, parser, serializer, validator, workspace exporter, and trimmer
live in `dsm_tools/` (`dsm_tools/ast.py`, `validator.py`, `workspace.py`, `trimmer.py`).
"""
from __future__ import annotations

import argparse
from pathlib import Path

from dsm_tools import (  # noqa: F401
    AxisGroup,
    BLOCK_CLASSES,
    BaseControl,
    BlockField,
    BlockGap,
    BlockNode,
    CONTROL_REGISTRY,
    CompiledSizeSnapshot,
    ControlBitmapPart,
    ControlButton,
    ControlEditor,
    ControlListBox,
    ControlPlate,
    ControlStatic,
    DEFINED_DATA_REGISTRY,
    DSMValidationError,
    DefinedDataItem,
    DouloiProject,
    FIELD_CLASSES,
    LineReader,
    NamedIO,
    ProjectFooter,
    SIMPLE_LIST_FIELDS,
    TrimOptions,
    TrimReport,
    UserCodeBlock,
    UserConstant,
    UserIncludeFile,
    UserVariable,
    ValidationIssue,
    ValidationReport,
    export_workspace,
    format_bool,
    format_pascal_float,
    import_workspace,
    measure_compiled_size,
    parse_bool,
    parse_control,
    parse_defined_data,
    parse_int_pair,
    parse_ref_line,
    strip_syntax_sugar,
    trim_project,
    validate_project,
)
from dsm_tools.ast import (  # noqa: F401
    _extract_code_header,
    _restore,
    _restore_block,
    _restore_control,
    _restore_defined,
    _restore_field,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Convert, split/merge, trim, and validate Douloi Snap2Motion .DSM projects"
    )
    parser.add_argument("input", type=Path, help="Input .dsm file, .json file, or split workspace directory")
    parser.add_argument("output", nargs="?", type=Path, help="Output .json file, .dsm file, or split workspace directory")
    parser.add_argument("--format", choices=("dsm", "json"), help="Explicit output format")
    parser.add_argument("--split", action="store_true", help="Split project into a Git-friendly folder (project.json + code/*.pas)")
    parser.add_argument("--merge", action="store_true", help="Merge a split workspace folder back into a .dsm (or .json) file")
    parser.add_argument("--trim", action="store_true", help="Heuristically trim dead code, unused vars, empty stubs & repeated call pairs")
    parser.add_argument("--aggressive", action="store_true", help="With --trim: also strip comments, dead constants, and all unreferenced empty stubs")
    parser.add_argument("--strip-comments", action="store_true", help="With --trim: strip non-directive Pascal comments and blank lines")
    parser.add_argument("--dry-run", action="store_true", help="With --trim: report what would be trimmed without writing output")
    parser.add_argument("--keep", action="append", default=[], help="With --trim: symbol name to always keep (repeatable)")
    parser.add_argument("--target", help="With --trim: measure before/after compiled Flash/SRAM/Data size for target (e.g. oem-2t-512)")
    parser.add_argument("--flash", action="store_true", help="With --trim --target: measure with CompileToFlash enabled")
    parser.add_argument("--verbose", action="store_true", help="With --trim: list every removed symbol and factored helper")
    parser.add_argument("--check", action="store_true", help="Validate only without writing an output file")
    parser.add_argument("--no-fix", action="store_true", help="Report auto-fixable issues as errors instead of fixing them")
    parser.add_argument("--no-validate", action="store_true", help="Skip format and Douloi Pascal validation")
    parser.add_argument("--strict", action="store_true", help="Treat dangling member references as hard errors")
    parser.add_argument("--in-place", action="store_true", help="Allow writing repaired/trimmed output back to the input file")
    args = parser.parse_args(argv)

    if args.split and args.merge:
        parser.error("Cannot specify both --split and --merge")

    if args.input.is_dir() or args.merge:
        project = DouloiProject.load_workspace(args.input)
    elif args.input.suffix.lower() == ".json":
        project = DouloiProject.load_json(args.input)
    else:
        project = DouloiProject.load(args.input)

    auto_fix = not args.no_fix

    if args.trim:
        trim_opts = TrimOptions(
            strip_comments=args.strip_comments,
            aggressive=args.aggressive,
            keep_symbols=set(args.keep or ()),
        )
        trim_rep = project.trim(
            trim_opts,
            measure_target=args.target,
            compile_to_flash=args.flash,
        )
        print(trim_rep.format(verbose=args.verbose))
        if args.dry_run:
            return 0
        default_out = (
            args.input
            if args.in_place and not args.input.is_dir()
            else args.input.with_name(f"{args.input.stem}_trimmed.dsm")
        )
        out_path = args.output or default_out
        if not args.in_place and not args.input.is_dir() and out_path.resolve() == args.input.resolve():
            parser.error("Output must not overwrite the input (pass --in-place to overwrite)")
        try:
            if out_path.suffix.lower() == ".json" or args.format == "json":
                vrep = project.dump_json(
                    out_path,
                    validate=(not args.no_validate),
                    auto_fix=auto_fix,
                    strict_refs=args.strict,
                )
            else:
                vrep = project.dump(
                    out_path,
                    validate=(not args.no_validate),
                    auto_fix=auto_fix,
                    strict_refs=args.strict,
                    verify_roundtrip=(not args.no_validate),
                )
        except DSMValidationError as exc:
            print(str(exc))
            return 1
        if vrep is not None and vrep.issues:
            print(vrep.format())
        print(f"Wrote trimmed project -> {out_path}")
        return 0

    if args.check:
        report = project.validate(auto_fix=auto_fix, strict_refs=args.strict)
        print(report.format())
        return 0 if report.ok else 1

    if args.split:
        out_dir = args.output or args.input.with_suffix("")
        if out_dir.is_file():
            parser.error(f"--split output path must be a directory, got existing file: {out_dir}")
        try:
            report, pas_count = project.dump_workspace(
                out_dir,
                validate=(not args.no_validate),
                auto_fix=auto_fix,
                strict_refs=args.strict,
            )
        except DSMValidationError as exc:
            print(str(exc))
            return 1
        if report is not None and report.issues:
            print(report.format())
        print(f"Split {args.input} -> {out_dir} (project.json + {pas_count} .pas file(s), {project.version})")
        return 0

    default_fmt = "dsm" if (args.input.is_dir() or args.merge or args.input.suffix.lower() == ".json") else "json"
    fmt = args.format or (args.output.suffix.lower().lstrip(".") if args.output else default_fmt)
    if fmt not in ("json", "dsm"):
        parser.error("Output must end in .json or .dsm, or specify --format")
    if args.output:
        output = args.output
    elif args.input.is_dir():
        output = args.input.with_suffix("." + fmt)
    else:
        output = args.input if args.in_place else args.input.with_suffix("." + fmt)
    if not args.in_place and not args.input.is_dir() and output.resolve() == args.input.resolve():
        parser.error("Output must not overwrite the input (pass --in-place to overwrite)")

    try:
        if fmt == "json":
            report = project.dump_json(
                output,
                validate=(not args.no_validate),
                auto_fix=auto_fix,
                strict_refs=args.strict,
            )
        else:
            report = project.dump(
                output,
                validate=(not args.no_validate),
                auto_fix=auto_fix,
                strict_refs=args.strict,
                verify_roundtrip=(not args.no_validate),
            )
    except DSMValidationError as exc:
        print(str(exc))
        return 1

    if report is not None and report.issues:
        print(report.format())
    print(f"Converted {args.input} -> {output} ({project.version})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
