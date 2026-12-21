"""Modular tooling for Snap2Motion .DSM projects (validation, split/merge workspaces, & heuristic trimming)."""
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

__all__ = [
    "CompiledSizeSnapshot",
    "DSMValidationError",
    "TrimOptions",
    "TrimReport",
    "ValidationIssue",
    "ValidationReport",
    "export_workspace",
    "import_workspace",
    "measure_compiled_size",
    "trim_project",
    "validate_project",
]
