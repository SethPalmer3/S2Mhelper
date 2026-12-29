"""Douloi Object-Based Pascal code generator backed by `douloi_compiler.project_codegen`.

Converts `snap2motion.Project` to `dsm_tools.DouloiProject` in memory and delegates all
`standard.aut` / `source.aut` emission to the single canonical generator in
`douloi_compiler.project_codegen`.
"""
from __future__ import annotations

from typing import Any

from douloi_compiler import TARGET_PROFILES
from douloi_compiler.project_codegen import (
    generate_source_aut as _generate_source_aut,
    generate_standard_aut as _generate_standard_aut,
)

from .dsm_codec import project_to_douloi_project
from .models import TargetProfile


def _collect_sdk_extras(project: Any) -> tuple[list[str], list[tuple[str, str]]]:
    init_statements: list[str] = []
    for full_path, plate in project.iter_plates():
        for plate_var in plate.variables:
            if not plate_var.is_array and plate_var.persistent_index == 0 and plate_var.initial_value is not None:
                val = plate_var.initial_value
                init_lit = (
                    "TRUE"
                    if val is True
                    else "FALSE"
                    if val is False
                    else f"'{val}'"
                    if isinstance(val, str)
                    else repr(val)
                )
                init_statements.append(f"  {full_path}.{plate_var.name}:={init_lit};")

    event_triggers: list[tuple[str, str]] = []
    for index, trigger in enumerate(getattr(project, "event_triggers", ()), start=1):
        action_name = f"OnEventActions_{index}"
        cond_pascal = trigger.condition_pascal or "false"
        if trigger.handler.spec.pascal_source or trigger.handler.spec.python_callable is not None:
            event_triggers.append((cond_pascal, trigger.handler.qualified_path or action_name))
    return init_statements, event_triggers


def generate_standard_aut(
    project: Any,
    *,
    target: str | TargetProfile | None = None,
    compile_to_flash: bool = True,
    standard_inc_name: str = "standard.inc",
    override_network_inc: str | None = None,
) -> str:
    """Generate `standard.aut` via canonical `douloi_compiler.project_codegen`."""
    target_key = target.name.lower() if isinstance(target, TargetProfile) else (target or project.target).lower()
    compiler_profile = TARGET_PROFILES[target_key]
    dp = project_to_douloi_project(project)
    return _generate_standard_aut(
        dp,
        compiler_profile,
        compile_to_flash=compile_to_flash,
        standard_inc_name=standard_inc_name,
        override_network_inc=override_network_inc,
    )


def generate_source_aut(project: Any, *, include_event_dispatcher: bool = True) -> str:
    """Generate `source.aut` via canonical `douloi_compiler.project_codegen`."""
    dp = project_to_douloi_project(project)
    extra_inits, extra_events = _collect_sdk_extras(project)
    return _generate_source_aut(
        dp,
        extra_init_statements=extra_inits,
        extra_event_triggers=extra_events,
        include_event_dispatcher=include_event_dispatcher,
        include_idle_event_dispatcher=False,
        use_builtin_event_recover=True,
    )


def generate_project_pascal(
    project: Any,
    *,
    target: str | TargetProfile | None = None,
    compile_to_flash: bool = True,
    standard_inc_name: str = "standard.inc",
    override_network_inc: str | None = None,
) -> tuple[str, str]:
    """Generate `(standard_aut, source_aut)` for a `snap2motion.Project`."""
    return (
        generate_standard_aut(
            project,
            target=target,
            compile_to_flash=compile_to_flash,
            standard_inc_name=standard_inc_name,
            override_network_inc=override_network_inc,
        ),
        generate_source_aut(project),
    )


__all__ = [
    "generate_project_pascal",
    "generate_source_aut",
    "generate_standard_aut",
]
