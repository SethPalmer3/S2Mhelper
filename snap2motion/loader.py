"""Universal project loader for Snap2Motion Toolkit (`s2m`).

Loads any supported project source cleanly:
  - Python SDK module/file: `my_app.py`, `path/to/app.py:build_project`, or `pkg.mod:PROJECT`
  - `.dsm` / `.DSM` Snap2Motion v1.41 binary/text project file
  - `.json` exported project JSON
  - Split workspace directory containing `project.json` + `code/*.pas`
"""
from __future__ import annotations

import importlib
import importlib.util
import inspect
from pathlib import Path
import sys
from typing import Any

from .project import Project
from .verifier import register_project_loader


_FACTORY_CANDIDATE_NAMES = ("build_project", "create_project", "make_project", "get_project")
_INSTANCE_CANDIDATE_NAMES = ("project", "PROJECT", "app_project", "bundle")


def _split_spec(spec: str | Path) -> tuple[str, str | None]:
    raw = str(spec)
    # Preserve Windows drive letters like C:\path\to\file.py:func
    if ":" in raw:
        head, tail = raw.rsplit(":", 1)
        if tail and "/" not in tail and "\\" not in tail and not (len(head) == 1 and head.isalpha()):
            return head, tail
    return raw, None


def is_python_project_spec(spec: str | Path) -> bool:
    """Return True if `spec` points to a Python file or `module:attr` project specification."""
    target, attr = _split_spec(spec)
    if target.lower().endswith(".py"):
        return True
    if attr is not None:
        return True
    path = Path(target)
    if not path.exists() and "." in target and "/" not in target and "\\" not in target:
        return not target.lower().endswith((".dsm", ".json", ".pas", ".inc", ".aut", ".enc"))
    return False


def _extract_project(obj: Any, source_label: str) -> Project:
    if isinstance(obj, Project):
        return obj
    nested = getattr(obj, "project", None)
    if isinstance(nested, Project):
        return nested
    if callable(obj):
        sig = inspect.signature(obj)
        required = [
            p for p in sig.parameters.values()
            if p.default is inspect.Parameter.empty
            and p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
        ]
        if not required:
            return _extract_project(obj(), source_label)
    raise TypeError(f"{source_label} did not resolve to a snap2motion.Project (got {type(obj).__name__})")


def _import_module_from_spec(target: str) -> tuple[Any, Path]:
    path = Path(target)
    if path.suffix.lower() == ".py" or path.is_file():
        resolved = path.resolve()
        if not resolved.is_file():
            raise FileNotFoundError(f"Python project file not found: {resolved}")
        parent_str = str(resolved.parent)
        if parent_str not in sys.path:
            sys.path.insert(0, parent_str)
        mod_name = f"_s2m_user_project_{abs(hash(str(resolved)))}"
        module_spec = importlib.util.spec_from_file_location(mod_name, str(resolved))
        if module_spec is None or module_spec.loader is None:
            raise ImportError(f"Could not create import spec for {resolved}")
        module = importlib.util.module_from_spec(module_spec)
        sys.modules[mod_name] = module
        module_spec.loader.exec_module(module)
        return module, resolved.parent
    module = importlib.import_module(target)
    mod_file = getattr(module, "__file__", None)
    base_dir = Path(mod_file).resolve().parent if mod_file else Path.cwd()
    return module, base_dir


def load_python_project(spec: str | Path, *, target: str | None = None) -> tuple[Project, Path]:
    """Load a `snap2motion.Project` from a `.py` file or `module[:attr]` spec.

    Returns `(project, base_dir)`.
    """
    module_target, attr = _split_spec(spec)
    module, base_dir = _import_module_from_spec(module_target)

    project: Project | None = None
    if attr is not None:
        if not hasattr(module, attr):
            raise AttributeError(f"Module {module_target!r} has no attribute {attr!r}")
        project = _extract_project(getattr(module, attr), f"{module_target}:{attr}")
    else:
        for name in _INSTANCE_CANDIDATE_NAMES:
            if hasattr(module, name):
                val = getattr(module, name)
                if isinstance(val, Project) or isinstance(getattr(val, "project", None), Project):
                    project = _extract_project(val, f"{module_target}:{name}")
                    break
        if project is None:
            for name in _FACTORY_CANDIDATE_NAMES:
                if hasattr(module, name) and callable(getattr(module, name)):
                    project = _extract_project(getattr(module, name), f"{module_target}:{name}")
                    break
        if project is None:
            # Fallback: scan exported attributes for any `Project` instance, bundle, or `*_project` factory
            for name, val in vars(module).items():
                if name.startswith("_"):
                    continue
                if isinstance(val, Project):
                    project = val
                    break
                if isinstance(getattr(val, "project", None), Project):
                    project = val.project
                    break
        if project is None:
            for name, val in vars(module).items():
                if name.startswith("_") or not callable(val) or not name.lower().endswith("project"):
                    continue
                if any(name.lower().startswith(pfx) for pfx in ("build_", "create_", "make_", "get_")):
                    try:
                        project = _extract_project(val, f"{module_target}:{name}")
                        break
                    except TypeError:
                        continue

    if project is None:
        raise ValueError(
            f"Could not locate a snap2motion.Project or factory (build_project/create_project/make_project) "
            f"in {spec!r}. Use 'path/to/file.py:attr_name' to specify it explicitly."
        )
    if target is not None:
        from .models import resolve_target_profile

        project.target_profile = resolve_target_profile(target)
        project.target = project.target_profile.name
    return project, base_dir


def resolve_project_base_path(spec: str | Path) -> Path:
    """Return the filesystem path associated with a project spec for default cache naming."""
    target, _attr = _split_spec(spec)
    path = Path(target)
    if path.exists():
        return path.resolve()
    return path


def load_sdk_project(spec: str | Path, *, target: str = "oem-2t") -> tuple[Project, Path, str]:
    """Load any project source into a `snap2motion.Project`.

    Returns `(project, base_dir, source_kind)` where `source_kind` is one of
    `'python'`, `'dsm'`, `'json'`, or `'workspace'`.
    """
    if is_python_project_spec(spec):
        project, base_dir = load_python_project(spec, target=target)
        return project, base_dir, "python"

    path = Path(spec)
    if path.is_dir():
        project = Project.from_workspace(path, target=target)
        return project, path.resolve(), "workspace"
    if path.suffix.lower() == ".json":
        project = Project.from_json(path, target=target)
        return project, path.resolve().parent, "json"
    project = Project.from_dsm(path, target=target)
    return project, path.resolve().parent, "dsm"


def load_douloi_project(spec: str | Path, *, strict: bool = True) -> tuple[Any, Path, str, Project | None]:
    """Load any project source into a `dsm_tools.DouloiProject`.

    Returns `(douloi_project, base_dir, source_kind, sdk_project_or_none)`.
    """
    from dsm_tools import DouloiProject

    if is_python_project_spec(spec):
        sdk_proj, base_dir = load_python_project(spec)
        return sdk_proj.to_douloi_project(), base_dir, "python", sdk_proj

    path = Path(spec)
    if path.is_dir():
        return DouloiProject.load_workspace(path), path.resolve(), "workspace", None
    if path.suffix.lower() == ".json":
        return DouloiProject.load_json(path), path.resolve().parent, "json", None
    return DouloiProject.load(path, strict=strict), path.resolve().parent, "dsm", None


register_project_loader(load_douloi_project, resolve_project_base_path)
