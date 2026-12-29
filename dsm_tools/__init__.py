"""Modular tooling for Snap2Motion .DSM projects (AST/codec, validation, workspaces, & trimming)."""
from __future__ import annotations

from .ast import (
    AxisGroup,
    BLOCK_CLASSES,
    BaseControl,
    BlockField,
    BlockGap,
    BlockNode,
    CONTROL_REGISTRY,
    ControlBitmapPart,
    ControlButton,
    ControlEditor,
    ControlListBox,
    ControlPlate,
    ControlStatic,
    DEFINED_DATA_REGISTRY,
    DefinedDataItem,
    DouloiProject,
    FIELD_CLASSES,
    LineReader,
    NamedIO,
    ProjectFooter,
    SIMPLE_LIST_FIELDS,
    UserCodeBlock,
    UserConstant,
    UserIncludeFile,
    UserVariable,
    format_bool,
    format_pascal_float,
    parse_bool,
    parse_control,
    parse_defined_data,
    parse_int_pair,
    parse_ref_line,
    strip_syntax_sugar,
)
from .trimmer import (
    CompiledSizeSnapshot,
    TrimOptions,
    TrimReport,
    measure_compiled_size,
    trim_project,
)
from .validator import (
    DSMValidationError,
    ValidationIssue,
    ValidationReport,
    validate_project,
)
from .workspace import (
    export_workspace,
    import_workspace,
)


def _raise_validation_error(report: ValidationReport) -> None:
    raise DSMValidationError(report)


def _make_roundtrip_error(exc_msg: str) -> DSMValidationError:
    report = ValidationReport(issues=[
        ValidationIssue(
            severity="error",
            code="ROUNDTRIP_PARSE_FAILED",
            location="<serialized .dsm>",
            message=f"Generated .DSM failed strict Snap2Motion re-parse: {exc_msg}",
            hint="Check plate child counts, block_stream terminators ('nil'), and diagnostic markers.",
        )
    ])
    return DSMValidationError(report)


# Wire Layer-1 hooks into Layer-0 `DouloiProject` without creating any circular import.
DouloiProject._validate_hook = staticmethod(validate_project)
DouloiProject._export_workspace_hook = staticmethod(export_workspace)
DouloiProject._import_workspace_hook = staticmethod(import_workspace)
DouloiProject._trim_hook = staticmethod(trim_project)
DouloiProject._raise_validation_error_hook = staticmethod(_raise_validation_error)
DouloiProject._make_roundtrip_error_hook = staticmethod(_make_roundtrip_error)


__all__ = [
    "AxisGroup",
    "BLOCK_CLASSES",
    "BaseControl",
    "BlockField",
    "BlockGap",
    "BlockNode",
    "CONTROL_REGISTRY",
    "CompiledSizeSnapshot",
    "ControlBitmapPart",
    "ControlButton",
    "ControlEditor",
    "ControlListBox",
    "ControlPlate",
    "ControlStatic",
    "DEFINED_DATA_REGISTRY",
    "DSMValidationError",
    "DefinedDataItem",
    "DouloiProject",
    "FIELD_CLASSES",
    "LineReader",
    "NamedIO",
    "ProjectFooter",
    "SIMPLE_LIST_FIELDS",
    "TrimOptions",
    "TrimReport",
    "UserCodeBlock",
    "UserConstant",
    "UserIncludeFile",
    "UserVariable",
    "ValidationIssue",
    "ValidationReport",
    "export_workspace",
    "format_bool",
    "format_pascal_float",
    "import_workspace",
    "measure_compiled_size",
    "parse_bool",
    "parse_control",
    "parse_defined_data",
    "parse_int_pair",
    "parse_ref_line",
    "strip_syntax_sugar",
    "trim_project",
    "validate_project",
]
