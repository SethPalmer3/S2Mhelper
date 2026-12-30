"""Python reimplementation of the Snap2Motion & Douloi Pascal Compiler."""
from .arm_thumb2 import Thumb2Assembler
from .compiler import CompileError, CompileResult, DouloiCompiler
from .enc import decrypt_enc_source, encrypt_byte, decrypt_byte
from .lexer import DouloiLexer, LexError, Token
from .project_codegen import (
    GeneratedProjectSource,
    generate_project_pascal,
    generate_source_aut,
    generate_standard_aut,
    resolve_extra_include_path,
)
from .symbols import TARGET_PROFILES, TargetProfile, SymbolTable

__all__ = [
    "CompileError",
    "CompileResult",
    "DouloiCompiler",
    "DouloiLexer",
    "GeneratedProjectSource",
    "LexError",
    "SymbolTable",
    "TARGET_PROFILES",
    "TargetProfile",
    "Thumb2Assembler",
    "Token",
    "decrypt_byte",
    "decrypt_enc_source",
    "encrypt_byte",
    "generate_project_pascal",
    "generate_source_aut",
    "generate_standard_aut",
    "resolve_extra_include_path",
]
