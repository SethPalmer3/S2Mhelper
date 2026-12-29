"""Compatibility re-export module backed by `snap2motion.hardware.symcache`."""
from __future__ import annotations

from snap2motion.hardware.symcache import (
    SymbolCache,
    collect_project_symbol_paths,
    compile_project_and_cache_symbols,
    compute_file_sha256,
    compute_text_sha256,
    dsm_sha256,
    parse_symbol_tree_text,
)

__all__ = [
    "SymbolCache",
    "collect_project_symbol_paths",
    "compile_project_and_cache_symbols",
    "compute_file_sha256",
    "compute_text_sha256",
    "dsm_sha256",
    "parse_symbol_tree_text",
]
