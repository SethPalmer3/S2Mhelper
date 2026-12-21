"""Douloi Pascal Single-Pass Recursive-Descent Compiler to ARMv7E-M Thumb-2.

Faithful Python reimplementation of MotionLib32.dll Units 45, 48, 186, 347, and 349.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from pathlib import Path
import struct
from typing import Any

from .arm_thumb2 import (
    COND_AL, COND_EQ, COND_GE, COND_GT, COND_LE, COND_LT, COND_NE,
    REG_AX, REG_BX, REG_CX, REG_DI, REG_DX, REG_FP, REG_LR, REG_R12,
    REG_SI, REG_SP, REG_TA, REG_TD,
    Thumb2Assembler,
)
from .lexer import DouloiLexer, LexError, Token
from .symbols import (
    ArrayType, ConstSymbol, DRef, DouloiType, FieldInfo, ObjectType,
    ParamSpec, PointerType, ProcSymbol, RecordType, Scope, StringType,
    Symbol, SymbolTable, TARGET_PROFILES, TargetProfile, TypeSymbol, VarSymbol,
)


class CompileError(Exception):
    def __init__(self, message: str, filename: str = "", line: int = 0, col: int = 0) -> None:
        loc = f"{filename}:{line}:{col}: " if filename else ""
        super().__init__(f"{loc}{message}")
        self.message = message
        self.filename = filename
        self.line = line
        self.col = col


@dataclass
class CompileResult:
    target: TargetProfile
    sram_code: bytes
    sections: dict[int, bytes]
    data_used: int
    sram_code_used: int
    flash_code_used: int
    assembly_listing: str
    symbol_tree: str
    symbols: SymbolTable
    label_addresses: dict[int, int]
    string_literals: dict[int, bytes]
    warnings: list[str] = field(default_factory=list)


class DouloiCompiler:
    """Single-pass Douloi Pascal compiler emitting ARMv7E-M Thumb-2 machine code."""

    def __init__(
        self,
        target: str | TargetProfile = "cub",
        search_dirs: list[Path] | None = None,
        emit_comments: bool = True,
    ) -> None:
        if isinstance(target, str):
            key = target.lower()
            if key not in TARGET_PROFILES:
                raise ValueError(f"Unknown target profile {target!r}; choose from {sorted(TARGET_PROFILES)}")
            self.profile = TARGET_PROFILES[key]
        else:
            self.profile = target

        self.search_dirs: list[Path] = list(search_dirs or [])
        self.symtab = SymbolTable(self.profile)
        self.asm = Thumb2Assembler(
            code_base=self.profile.code_base,
            code_capacity=self.profile.code_capacity,
            data_base=self.profile.data_base,
            data_capacity=self.profile.data_capacity,
            emit_comments=emit_comments,
        )
        self.lexer: DouloiLexer | None = None
        self.trace_mode: bool = False
        self.current_proc: ProcSymbol | None = None
        self.current_exit_label: int = 0
        self.current_result_var: VarSymbol | None = None
        self.current_local_offset: int = 0
        self.warnings: list[str] = []
        self._anon_counter = 0

    # ------------------------------------------------------------------
    # Public compilation entry points
    # ------------------------------------------------------------------

    def compile_source(self, source: str, filename: str = "<source>") -> None:
        """Compile a Douloi Pascal source string into the current compiler state."""
        self.lexer = DouloiLexer(
            source=source,
            filename=filename,
            search_dirs=self.search_dirs,
            symbol_lookup=self._preprocessor_lookup,
            on_directive=self._handle_compiler_directive,
        )
        self._parse_top_level()

    def compile_file(self, path: str | Path) -> None:
        """Compile a Douloi Pascal file (.pas, .inc, .aut, .enc) into the current state."""
        p = Path(path)
        raw = p.read_text(encoding="latin-1")
        if p.parent not in self.search_dirs:
            self.search_dirs.insert(0, p.parent)
        self.compile_source(raw, filename=str(p))

    def finalize(self) -> CompileResult:
        """Run multi-pass branch relaxation, assemble Thumb-2 machine code, and build outputs."""
        # Stub any declared-but-undefined forward procedures so assembly always links cleanly
        self._emit_unresolved_forward_stubs()
        sram_code, sections = self.asm.assemble()
        return CompileResult(
            target=self.profile,
            sram_code=sram_code,
            sections=sections,
            data_used=self.symtab.data_used,
            sram_code_used=self.asm.sram_code_used,
            flash_code_used=self.asm.flash_code_used,
            assembly_listing=self.asm.format_assembly_listing(self.symtab.data_used),
            symbol_tree=self.symtab.format_symbol_tree(self.asm.label_addresses),
            symbols=self.symtab,
            label_addresses=dict(self.asm.label_addresses),
            string_literals=dict(self.symtab.string_literals),
            warnings=list(self.warnings),
        )

    def _emit_unresolved_forward_stubs(self) -> None:
        visited: set[int] = set()

        def walk(scope: Scope) -> None:
            if id(scope) in visited:
                return
            visited.add(id(scope))
            for sym in scope.symbols.values():
                if isinstance(sym, ProcSymbol) and not sym.is_defined and not sym.is_builtin and sym.label_id:
                    if sym.label_id not in {it.label_id for it in self.asm.items if it.kind == "label"}:
                        self.warnings.append(f"Forward declaration never defined: {sym.name}")
                        self.asm.place_label(sym.label_id, f"; stub for undefined forward {sym.name}")
                        self.asm.push_reg(REG_LR)
                        self.asm.emit_return(sym.param_bytes + (4 if sym.owner_object else 0))
                elif isinstance(sym, TypeSymbol) and isinstance(sym.type, ObjectType) and sym.type.scope:
                    walk(sym.type.scope)
                elif isinstance(sym, VarSymbol) and isinstance(sym.type, ObjectType) and sym.type.scope:
                    walk(sym.type.scope)

        walk(self.symtab.global_scope)

    # ------------------------------------------------------------------
    # Lexer / Preprocessor callbacks
    # ------------------------------------------------------------------

    def _preprocessor_lookup(self, name: str) -> tuple[bool, Any]:
        sym = self.symtab.lookup(name)
        if sym is None:
            return False, None
        if isinstance(sym, ConstSymbol):
            return True, sym.value
        return True, 1

    def _handle_compiler_directive(self, cmd: str, arg: str) -> None:
        if cmd == "C":
            try:
                cap = self._parse_int_str(arg)
                self.asm.code_capacity = cap
                self.asm.comment(f"; {{$C {cap}}} RAM code capacity set to {cap}")
            except ValueError:
                pass
        elif cmd == "F":
            if arg.upper() == "RETURN":
                self.asm.return_from_flash_section()
            else:
                parts = arg.split()
                if parts:
                    try:
                        addr = self._parse_int_str(parts[0])
                        cap = self._parse_int_str(parts[1]) if len(parts) > 1 else 0x40000
                        self.asm.switch_flash_section(addr, cap)
                    except ValueError:
                        pass
        elif cmd == "T+":
            self.trace_mode = True
        elif cmd == "T-":
            self.trace_mode = False
        elif cmd == "Q":
            self.asm.comment(f"; {{$Q {arg}}}")
        elif cmd == "A":
            self.asm.comment(f"; {arg}")

    @staticmethod
    def _parse_int_str(s: str) -> int:
        s = s.strip()
        if s.startswith("$"):
            return int(s[1:], 16)
        return int(s, 0)

    # ------------------------------------------------------------------
    # Token helpers
    # ------------------------------------------------------------------

    def _peek(self) -> Token:
        assert self.lexer is not None
        return self.lexer.peek()

    def _next(self) -> Token:
        assert self.lexer is not None
        return self.lexer.next()

    def _err(self, msg: str, tok: Token | None = None) -> CompileError:
        t = tok or self._peek()
        return CompileError(msg, t.filename, t.line, t.col)

    def _warn(self, msg: str, tok: Token | None = None) -> None:
        t = tok or self._peek()
        self.warnings.append(f"{t.filename}:{t.line}:{t.col}: [Snap2Motion quirk] {msg}")

    def _match(self, kind: str) -> Token:
        t = self._peek()
        if t.kind != kind:
            raise self._err(f"Expecting {kind} but got {t.kind} ({t.text!r})", t)
        return self._next()

    def _try_match(self, kind: str) -> Token | None:
        if self._peek().kind == kind:
            return self._next()
        return None

    def _expect_ident(self) -> Token:
        t = self._peek()
        # Douloi Pascal occasionally uses contextual keywords as identifiers/field names
        if t.kind == "IDENT":
            return self._next()
        raise self._err(f"Expecting identifier but got {t.kind} ({t.text!r})", t)

    # ------------------------------------------------------------------
    # Top-level parsing (matches 0x00a60be8)
    # ------------------------------------------------------------------

    def _parse_top_level(self) -> None:
        while self._peek().kind != "EOF":
            k = self._peek().kind
            if k == ";":
                self._next()
            elif k == "CONST":
                self._parse_const_decl(self.symtab.current_scope)
            elif k == "TYPE":
                self._parse_type_decl(self.symtab.current_scope)
            elif k == "VAR":
                self._parse_var_decl(self.symtab.current_scope, storage="global")
            elif k in ("PROCEDURE", "FUNCTION"):
                self._parse_proc_or_func_decl(is_method_header_only=False)
            elif k in ("PUBLIC", "STATIC"):
                self._next()
            elif k == "BEGIN":
                # Optional top-level anonymous block
                self._parse_compound_stmt()
                self._try_match(";")
                self._try_match(".")
            elif k == ".":
                self._next()
            elif k == "IDENT":
                # Bare field/var declaration (e.g. standalone .enc include file normally included inside an Object)
                self._parse_var_decl(self.symtab.current_scope, storage="global", require_var_kw=False)
            else:
                raise self._err(f"Unexpected top-level token {k} ({self._peek().text!r})")

    # ------------------------------------------------------------------
    # Constant declarations & constant expression evaluator (0x00a5d624)
    # ------------------------------------------------------------------

    def _parse_const_decl(self, scope: Scope) -> None:
        self._match("CONST")
        name_tok = self._expect_ident()
        if self._try_match(":"):
            ctype = self._parse_type_spec(scope)
            self._match("=")
            val, _ = self._eval_const_expr()
            self._match(";")
            scope.define(ConstSymbol(name_tok.text, "const", val, ctype), allow_redefine=True)
        else:
            self._match("=")
            val, ctype = self._eval_const_expr()
            self._match(";")
            scope.define(ConstSymbol(name_tok.text, "const", val, ctype), allow_redefine=True)

    def _eval_const_expr(self) -> tuple[Any, DouloiType]:
        val, ty = self._eval_const_add()
        while self._peek().kind in ("=", "<>", "<", "<=", ">", ">="):
            op = self._next().kind
            rv, _ = self._eval_const_add()
            res = {
                "=": val == rv, "<>": val != rv, "<": val < rv,
                "<=": val <= rv, ">": val > rv, ">=": val >= rv,
            }[op]
            val, ty = (-1 if res else 0), self.symtab.t_boolean
        return val, ty

    def _eval_const_add(self) -> tuple[Any, DouloiType]:
        val, ty = self._eval_const_mul()
        while self._peek().kind in ("+", "-", "OR", "XOR"):
            op = self._next().kind
            rv, rty = self._eval_const_mul()
            if op == "+":
                val = val + rv
                ty = self._promote_numeric(ty, rty)
            elif op == "-":
                val = val - rv
                ty = self._promote_numeric(ty, rty)
            elif op == "OR":
                val = int(val) | int(rv)
                ty = self.symtab.t_longint
            elif op == "XOR":
                val = int(val) ^ int(rv)
                ty = self.symtab.t_longint
        return val, ty

    def _eval_const_mul(self) -> tuple[Any, DouloiType]:
        val, ty = self._eval_const_unary()
        while self._peek().kind in ("*", "/", "DIV", "MOD", "AND"):
            op = self._next().kind
            rv, rty = self._eval_const_unary()
            if op == "*":
                val = val * rv
                ty = self._promote_numeric(ty, rty)
            elif op == "/":
                val = float(val) / float(rv) if rv != 0 else 0.0
                ty = self.symtab.t_double
            elif op == "DIV":
                val = int(val) // int(rv) if rv != 0 else 0
                ty = self.symtab.t_longint
            elif op == "MOD":
                val = int(val) % int(rv) if rv != 0 else 0
                ty = self.symtab.t_longint
            elif op == "AND":
                val = int(val) & int(rv)
                ty = self.symtab.t_longint
        return val, ty

    def _eval_const_unary(self) -> tuple[Any, DouloiType]:
        k = self._peek().kind
        if k == "-":
            self._next()
            v, ty = self._eval_const_unary()
            return -v, ty
        if k == "+":
            self._next()
            return self._eval_const_unary()
        if k == "NOT":
            self._next()
            v, ty = self._eval_const_unary()
            return (~int(v)), ty
        return self._eval_const_atom()

    def _eval_const_atom(self) -> tuple[Any, DouloiType]:
        t = self._peek()
        if t.kind == "INT":
            self._next()
            ty = self.symtab.t_integer if -32768 <= t.value <= 32767 else self.symtab.t_longint
            return t.value, ty
        if t.kind == "FLOAT":
            self._next()
            return t.value, self.symtab.t_double
        if t.kind == "STRING":
            self._next()
            return t.value, self.symtab.t_string
        if t.kind == "(":
            self._next()
            v, ty = self._eval_const_expr()
            self._match(")")
            return v, ty
        if t.kind == "SIZEOF":
            self._next()
            self._match("(")
            nm = self._expect_ident().text
            self._match(")")
            sym = self.symtab.lookup(nm)
            if isinstance(sym, TypeSymbol) and sym.type:
                return sym.type.size, self.symtab.t_longint
            if isinstance(sym, VarSymbol) and sym.type:
                return sym.type.size, self.symtab.t_longint
            raise self._err(f"Unknown SizeOf target {nm!r}", t)
        if t.kind == "IDENT":
            self._next()
            sym = self._resolve_dotted_symbol(t.text)
            if isinstance(sym, ConstSymbol):
                return sym.value, sym.type or self.symtab.t_longint
            raise self._err(f"Constant expression requires constant symbol, got {t.text!r}", t)
        raise self._err(f"Unexpected token {t.kind} ({t.text!r}) in constant expression", t)

    def _resolve_dotted_symbol(self, first_name: str) -> Symbol | None:
        sym = self.symtab.lookup(first_name)
        while self._peek().kind == ".":
            self._next()
            member_tok = self._expect_ident()
            if isinstance(sym, (VarSymbol, TypeSymbol)) and isinstance(sym.type, ObjectType):
                found = sym.type.lookup_member(member_tok.text)
                if found is None and sym.type.scope is not None:
                    found = sym.type.scope.lookup(member_tok.text)
                sym = found
            else:
                return None
        return sym

    # ------------------------------------------------------------------
    # Type declarations (matches 0x00a5d25c, 0x00a5d440, 0x00a5d8fc, 0x00a5ef2c, 0x00a5f344)
    # ------------------------------------------------------------------

    def _parse_type_decl(self, scope: Scope) -> None:
        self._match("TYPE")
        name_tok = self._expect_ident()
        self._match("=")
        t = self._parse_type_spec(scope, type_name=name_tok.text)
        self._match(";")
        scope.define(TypeSymbol(name_tok.text, "type", t), allow_redefine=True)

    def _parse_type_spec(
        self,
        scope: Scope,
        type_name: str | None = None,
        is_singleton: bool = False,
    ) -> DouloiType:
        t = self._peek()
        if t.kind == "^":
            self._next()
            base_tok = self._expect_ident()
            base_t = self.symtab.lookup_type(base_tok.text)
            return PointerType(name=type_name or f"^{base_tok.text}", size=4, kind="pointer", target=base_t)

        if t.kind == "STRING":
            self._next()
            if self._try_match("["):
                cap, _ = self._eval_const_expr()
                self._match("]")
                max_len = int(cap)
                return StringType(name=type_name or f"STRING[{max_len}]", size=max_len + 1, kind="string", max_len=max_len)
            return self.symtab.t_string

        if t.kind == "ARRAY":
            self._next()
            self._match("[")
            dims: list[tuple[int, int]] = []
            while True:
                lo_v, _ = self._eval_const_expr()
                self._match("..")
                hi_v, _ = self._eval_const_expr()
                dims.append((int(lo_v), int(hi_v)))
                if not self._try_match(","):
                    break
            self._match("]")
            self._match("OF")
            elem_t = self._parse_type_spec(scope)
            cur_t = elem_t
            for lo, hi in reversed(dims):
                length = max(0, hi - lo + 1)
                cur_t = ArrayType(
                    name=type_name or f"ARRAY[{lo}..{hi}] OF {cur_t.name}",
                    size=length * cur_t.size,
                    kind="array",
                    lower=lo,
                    upper=hi,
                    element_type=cur_t,
                )
            return cur_t

        if t.kind == "RECORD":
            return self._parse_record_type(scope, type_name)

        if t.kind == "OBJECT":
            return self._parse_object_type(scope, type_name, is_singleton=is_singleton)

        if t.kind == "IDENT":
            self._next()
            resolved = self.symtab.lookup_type(t.text)
            if resolved is None:
                # Try dotted type name (e.g. Obj.InnerType)
                sym = self._resolve_dotted_symbol(t.text)
                if isinstance(sym, TypeSymbol) and sym.type is not None:
                    return sym.type
                raise self._err(f"Unrecognized Type: {t.text!r}", t)
            return resolved

        raise self._err(f"Expecting a type for definition, got {t.kind} ({t.text!r})", t)

    def _parse_record_type(self, scope: Scope, type_name: str | None) -> RecordType:
        self._match("RECORD")
        rec = RecordType(name=type_name or self._anon_name("REC"), size=0, kind="record")
        while self._peek().kind not in ("END", "EOF"):
            if self._try_match(";"):
                continue
            self._try_match("VAR")
            names = [self._expect_ident().text]
            while self._try_match(","):
                names.append(self._expect_ident().text)
            self._match(":")
            ftype = self._parse_type_spec(scope)
            self._try_match(";")
            for nm in names:
                rec.add_field(nm, ftype)
        self._match("END")
        return rec

    def _parse_object_type(
        self,
        parent_scope: Scope,
        type_name: str | None,
        is_singleton: bool = False,
    ) -> ObjectType:
        self._match("OBJECT")
        parent_obj: ObjectType | None = None
        if self._try_match("("):
            ptok = self._expect_ident()
            pt = self.symtab.lookup_type(ptok.text)
            if not isinstance(pt, ObjectType):
                raise self._err(f"Expecting an object type here, got {ptok.text!r}", ptok)
            parent_obj = pt
            self._match(")")

        oname = type_name or self._anon_name("OBJ")
        obj_scope = Scope(name=oname, parent=parent_scope)
        obj = ObjectType(
            name=oname,
            size=parent_obj.size if parent_obj else 0,
            kind="object",
            parent=parent_obj,
            scope=obj_scope,
            is_singleton=is_singleton,
        )
        obj_scope.owner_object = obj
        # Pre-register type name so self-referential methods/pointers can resolve it
        if type_name:
            parent_scope.define(TypeSymbol(type_name, "type", obj), allow_redefine=True)

        self.symtab.push_scope(obj_scope)
        try:
            while self._peek().kind not in ("END", "EOF"):
                k = self._peek().kind
                if k == ";":
                    self._next()
                elif k in ("PUBLIC", "STATIC"):
                    self._next()
                elif k == "CONST":
                    self._parse_const_decl(obj_scope)
                elif k == "TYPE":
                    self._parse_type_decl(obj_scope)
                elif k == "VAR":
                    self._parse_object_field_decl(obj, obj_scope, explicit_var=True)
                elif k in ("PROCEDURE", "FUNCTION"):
                    self._parse_proc_or_func_decl(is_method_header_only=False, enclosing_object=obj)
                elif k == "IDENT":
                    self._parse_object_field_decl(obj, obj_scope, explicit_var=False)
                else:
                    raise self._err(f"Expecting a variable, PROCEDURE, FUNCTION, TYPE or END inside OBJECT, got {k} ({self._peek().text!r})")
        finally:
            self.symtab.pop_scope()

        self._match("END")
        return obj

    def _parse_object_field_decl(self, obj: ObjectType, obj_scope: Scope, explicit_var: bool) -> None:
        if explicit_var:
            self._match("VAR")
        names = [self._expect_ident().text]
        while self._try_match(","):
            names.append(self._expect_ident().text)
        self._match(":")
        ftype = self._parse_type_spec(
            obj_scope,
            type_name=f"{obj.name}.{names[0]}" if len(names) == 1 else None,
            is_singleton=obj.is_singleton,
        )
        # Optional absolute / static / public
        abs_addr: int | None = None
        if self._peek().kind == "IDENT" and self._peek().text.upper() == "ABSOLUTE":
            self._next()
            av, _ = self._eval_const_expr()
            abs_addr = int(av)
        self._try_match(";")
        is_static = False
        while self._peek().kind in ("STATIC", "PUBLIC"):
            if self._next().kind == "STATIC":
                is_static = True
            self._try_match(";")

        for nm in names:
            if abs_addr is not None:
                vs = VarSymbol(nm, "var", ftype, "absolute", abs_addr, owner_object=obj)
                obj_scope.define(vs, allow_redefine=True)
            elif is_static:
                addr = self.symtab.alloc_global(ftype.size)
                vs = VarSymbol(nm, "var", ftype, "global", addr, is_static=True, owner_object=obj)
                obj_scope.define(vs, allow_redefine=True)
            else:
                fi = obj.add_field(nm, ftype)
                vs = VarSymbol(nm, "var", ftype, "field", fi.offset, owner_object=obj)
                obj_scope.define(vs, allow_redefine=True)

    def _anon_name(self, prefix: str) -> str:
        self._anon_counter += 1
        return f"__ANON_{prefix}_{self._anon_counter}"

    # ------------------------------------------------------------------
    # Variable declarations (matches 0x00a5e7a0, 0x00a6012c)
    # ------------------------------------------------------------------

    def _parse_var_decl(self, scope: Scope, storage: str, require_var_kw: bool = True) -> None:
        if require_var_kw:
            self._match("VAR")
        names = [self._expect_ident().text]
        while self._try_match(","):
            names.append(self._expect_ident().text)
        self._match(":")
        inline_name = names[0] if len(names) == 1 else None
        vtype = self._parse_type_spec(scope, type_name=inline_name, is_singleton=(storage == "global"))

        abs_addr: int | None = None
        if self._peek().kind == "IDENT" and self._peek().text.upper() == "ABSOLUTE":
            self._next()
            av, _ = self._eval_const_expr()
            abs_addr = int(av)

        self._match(";")

        is_static = False
        is_public = False
        while self._peek().kind in ("STATIC", "PUBLIC") or (
            self._peek().kind == "IDENT" and self._peek().text.upper() == "ABSOLUTE"
        ):
            tmod = self._next()
            if tmod.kind == "STATIC":
                is_static = True
            elif tmod.kind == "PUBLIC":
                is_public = True
            else:
                av, _ = self._eval_const_expr()
                abs_addr = int(av)
            self._try_match(";")

        for nm in names:
            if abs_addr is not None:
                vs = VarSymbol(nm, "var", vtype, "absolute", abs_addr, is_public=is_public)
            elif storage == "global" or is_static:
                addr = self.symtab.alloc_global(vtype.size)
                vs = VarSymbol(nm, "var", vtype, "global", addr, is_static=is_static, is_public=is_public)
            else:
                sz = (vtype.size + 3) & ~3
                self.current_local_offset += sz
                vs = VarSymbol(nm, "var", vtype, "local", -self.current_local_offset)
            scope.define(vs, allow_redefine=True)

    # ------------------------------------------------------------------
    # Procedure & Function declarations/definitions (matches 0x00a5f844)
    # ------------------------------------------------------------------

    def _parse_proc_or_func_decl(
        self,
        is_method_header_only: bool = False,
        enclosing_object: ObjectType | None = None,
    ) -> None:
        is_func = self._next().kind == "FUNCTION"
        # Parse potentially dotted name: ProcName or Obj.SubObj.MethodName
        path = [self._expect_ident().text]
        while self._try_match("."):
            path.append(self._expect_ident().text)

        target_obj = enclosing_object
        target_scope = self.symtab.current_scope
        pushed_scopes: list[Scope] = []

        if len(path) > 1:
            # Resolve object chain for out-of-line method definition (e.g. FlashManager.Initialize or Main.LED1.Turn)
            cur_sym: Symbol | None = self.symtab.lookup(path[0])
            for seg in path[1:-1]:
                if isinstance(cur_sym, (VarSymbol, TypeSymbol)) and isinstance(cur_sym.type, ObjectType):
                    if cur_sym.type.scope:
                        pushed_scopes.append(cur_sym.type.scope)
                    cur_sym = cur_sym.type.lookup_member(seg)
                else:
                    raise self._err(f"Unable to resolve object path {'.'.join(path[:-1])!r}")
            if isinstance(cur_sym, (VarSymbol, TypeSymbol)) and isinstance(cur_sym.type, ObjectType):
                target_obj = cur_sym.type
                assert target_obj.scope is not None
                target_scope = target_obj.scope
                pushed_scopes.append(target_scope)
            else:
                raise self._err(f"Expected object in qualified procedure name {'.'.join(path)!r}")

        proc_name = path[-1]
        qualified_name = ".".join(path) if len(path) > 1 else (f"{target_obj.name}.{proc_name}" if target_obj else proc_name)

        # Parse parameter list
        params: list[ParamSpec] = []
        if self._try_match("("):
            if self._peek().kind != ")":
                while True:
                    is_var = self._try_match("VAR") is not None
                    pnames = [self._expect_ident().text]
                    while self._try_match(","):
                        pnames.append(self._expect_ident().text)
                    self._match(":")
                    ptype = self._parse_type_spec(target_scope)
                    for pn in pnames:
                        params.append(ParamSpec(name=pn, type=ptype, is_var=is_var))
                    if not self._try_match(";"):
                        break
            self._match(")")

        ret_type: DouloiType | None = None
        if is_func:
            self._match(":")
            ret_tok = self._peek()
            ret_type = self._parse_type_spec(target_scope)
            if ret_type.kind == "string":
                self._warn(
                    f"Function {proc_name!r} returns a string; Snap2Motion MotionLib32.dll forbids "
                    f"string return types (use a VAR string parameter instead).",
                    ret_tok,
                )

        self._match(";")
        while self._try_match(";"):
            pass

        # Modifiers: FORWARD, EXTERNAL, INTERRUPT, LINKTO
        is_forward = False
        is_external = False
        is_interrupt = False
        while self._peek().kind in ("FORWARD", "EXTERNAL", "INTERRUPT", "LINKTO", "PUBLIC"):
            mk_tok = self._next()
            mk = mk_tok.kind
            if mk == "FORWARD":
                is_forward = True
            elif mk == "EXTERNAL":
                is_external = True
                # Optional external address or DLL name
                if self._peek().kind in ("INT", "STRING", "IDENT"):
                    self._next()
            elif mk == "INTERRUPT":
                is_interrupt = True
                if is_func or params:
                    self._warn(
                        f"Interrupt handler {proc_name!r} cannot be a function or have parameters "
                        f"in Snap2Motion MotionLib32.dll (0x00a5dea4).",
                        mk_tok,
                    )
            elif mk == "LINKTO":
                if self._peek().kind in ("IDENT", "STRING", "INT"):
                    self._next()
            self._try_match(";")

        # Compute parameter stack layout (Pascal calling convention:
        # Caller pushes param_0, param_1, ..., param_{n-1}, then [Self if method].
        # Prologue does PUSH {LR}; PUSH {FP}; MOV FP, SP.
        # So [FP+0] = saved FP, [FP+4] = saved LR, [FP+8] = Self (if method) or last param!)
        cur_off = 8 + (4 if target_obj is not None else 0)
        for ps in reversed(params):
            ps.offset = cur_off
            cur_off += 4 if ps.is_var else ps.type.stack_size
        param_bytes = cur_off - 8 - (4 if target_obj is not None else 0)

        # Reuse existing forward declaration if present
        existing = target_scope.lookup_local(proc_name)
        if isinstance(existing, ProcSymbol) and existing.is_forward:
            proc_sym = existing
            if params and not proc_sym.params:
                proc_sym.params = params
                proc_sym.param_bytes = param_bytes
            if ret_type is not None:
                proc_sym.return_type = ret_type
            proc_sym.is_interrupt = proc_sym.is_interrupt or is_interrupt
        else:
            lid = self.asm.new_label(qualified_name)
            proc_sym = ProcSymbol(
                name=proc_name,
                kind="func" if is_func else "proc",
                params=params,
                return_type=ret_type,
                owner_object=target_obj,
                label_id=lid,
                is_forward=is_forward,
                is_defined=False,
                is_interrupt=is_interrupt,
                is_external=is_external,
                param_bytes=param_bytes,
            )
            target_scope.define(proc_sym, allow_redefine=True)

        if is_forward or is_external or is_method_header_only:
            return

        # Compile procedure/function body!
        proc_sym.is_defined = True
        proc_sym.is_forward = False

        # Push any object scopes for qualified definitions
        for sc in pushed_scopes:
            self.symtab.push_scope(sc)

        proc_scope = Scope(name=qualified_name, parent=self.symtab.current_scope, owner_proc=proc_sym)
        proc_sym.scope = proc_scope
        self.symtab.push_scope(proc_scope)

        prev_proc = self.current_proc
        prev_exit = self.current_exit_label
        prev_res = self.current_result_var
        prev_local_off = self.current_local_offset

        self.current_proc = proc_sym
        self.current_exit_label = self.asm.new_label(f"{qualified_name}_exit")
        self.current_local_offset = 0
        self.current_result_var = None

        try:
            # Register parameters in local scope
            for ps in proc_sym.params:
                proc_scope.define(VarSymbol(
                    name=ps.name,
                    kind="var",
                    type=ps.type,
                    storage="param",
                    offset=ps.offset,
                    is_var_param=ps.is_var,
                ), allow_redefine=True)

            # Register hidden return value variable for functions (accessible via func name & Result)
            if proc_sym.return_type is not None:
                rsz = (proc_sym.return_type.size + 3) & ~3
                self.current_local_offset += rsz
                res_var = VarSymbol(
                    name=proc_sym.name,
                    kind="var",
                    type=proc_sym.return_type,
                    storage="local",
                    offset=-self.current_local_offset,
                )
                self.current_result_var = res_var
                proc_scope.define(res_var, allow_redefine=True)
                proc_scope.define(VarSymbol(
                    name="Result",
                    kind="var",
                    type=proc_sym.return_type,
                    storage="local",
                    offset=-self.current_local_offset,
                ), allow_redefine=True)

            # Parse local const / type / var declarations
            while self._peek().kind in ("CONST", "TYPE", "VAR"):
                k = self._peek().kind
                if k == "CONST":
                    self._parse_const_decl(proc_scope)
                elif k == "TYPE":
                    self._parse_type_decl(proc_scope)
                elif k == "VAR":
                    self._parse_var_decl(proc_scope, storage="local")

            proc_sym.local_bytes = self.current_local_offset

            # --- Emit ARM Thumb-2 Prologue (matches 0x00a5fbbf) ---
            self.asm.comment(f"; ---- {qualified_name} ----")
            self.asm.place_label(proc_sym.label_id, f"; start of {qualified_name} body")
            self.asm.push_reg(REG_LR)
            self.asm.push_reg(REG_FP)
            self.asm.mov_reg(REG_FP, REG_SP)
            if proc_sym.local_bytes > 0:
                self.asm.sub_imm(REG_SP, REG_SP, proc_sym.local_bytes, "; allocate local variable space")
            if proc_sym.owner_object is not None:
                # Save caller SI (R5), load Self from [FP+8] into SI (R5)
                self.asm.push_reg(REG_SI, "; save caller Self")
                self.asm.ldr(REG_SI, REG_FP, 8, "; load Self into SI")
            if proc_sym.is_interrupt:
                for r in (REG_AX, REG_BX, REG_CX, REG_DX, REG_DI, REG_SI):
                    self.asm.push_reg(r)

            # Parse compound body: BEGIN ... END;
            self._parse_compound_stmt()
            self._try_match(";")

            # --- Emit ARM Thumb-2 Epilogue (matches 0x00a5fd48..0x00a5fe67) ---
            self.asm.place_label(self.current_exit_label, f"; exit of {qualified_name}")
            if self.current_result_var is not None:
                self._load_var_to_reg(self.current_result_var)
            if proc_sym.is_interrupt:
                for r in (REG_SI, REG_DI, REG_DX, REG_CX, REG_BX, REG_AX):
                    self.asm.pop_reg(r)
            if proc_sym.owner_object is not None:
                self.asm.pop_reg(REG_SI, "; restore caller Self")
            if proc_sym.local_bytes > 0:
                self.asm.mov_reg(REG_SP, REG_FP, "; Dispose local storage")
            self.asm.pop_reg(REG_FP, "; Undo stack frame")
            total_cleanup = proc_sym.param_bytes + (4 if proc_sym.owner_object is not None else 0)
            self.asm.emit_return(total_cleanup)
        finally:
            self.current_proc = prev_proc
            self.current_exit_label = prev_exit
            self.current_result_var = prev_res
            self.current_local_offset = prev_local_off
            self.symtab.pop_scope()
            for _ in pushed_scopes:
                self.symtab.pop_scope()

    # ------------------------------------------------------------------
    # Statements (matches 0x00a5c078..0x00a5d044)
    # ------------------------------------------------------------------

    def _parse_compound_stmt(self) -> None:
        self._match("BEGIN")
        while self._peek().kind not in ("END", "EOF"):
            if self._try_match(";"):
                continue
            self._parse_stmt()
            self._try_match(";")
        self._match("END")

    def _parse_stmt(self) -> None:
        t = self._peek()
        k = t.kind
        if k in ("END", "ELSE", "UNTIL", "RECOVER", ";", "EOF"):
            return
        if self.trace_mode:
            fw = self.symtab.lookup("CheckSingleStepInternal")
            if isinstance(fw, ProcSymbol) and fw.firmware_addr:
                self.asm.call_addr(fw.firmware_addr, "CheckSingleStepInternal", "; Single Step Line")

        if k == "BEGIN":
            self._parse_compound_stmt()
        elif k == "IF":
            self._parse_if_stmt()
        elif k == "WHILE":
            self._parse_while_stmt()
        elif k == "REPEAT":
            self._parse_repeat_stmt()
        elif k == "FOR":
            self._parse_for_stmt()
        elif k == "LOOP":
            self._parse_loop_stmt()
        elif k == "TRY":
            self._parse_try_recover_stmt()
        elif k == "EXIT":
            self._next()
            if not self.current_exit_label:
                raise self._err("Exit expected inside procedure or function", t)
            self.asm.branch(self.current_exit_label, COND_AL, "; jump to procedure exit")
        elif k in ("WRITE", "WRITELN", "READ", "READLN"):
            self._parse_io_stmt(obj_ref=None)
        elif k == "IDENT":
            self._parse_ident_stmt()
        else:
            raise self._err(f"Unexpected token {k} ({t.text!r}) at start of statement", t)

    def _parse_if_stmt(self) -> None:
        self._match("IF")
        self.asm.comment("; if condition")
        cond = self._parse_expr()
        self._load_dref_to_reg(cond)
        self.asm.cmp_imm(REG_AX, 0)
        lbl_false = self.asm.new_label()
        self.asm.branch(lbl_false, COND_EQ)
        self._match("THEN")
        self.asm.comment("; statements to do if true")
        self._parse_stmt()
        if self._peek().kind == "ELSE":
            self._next()
            lbl_end = self.asm.new_label()
            self.asm.branch(lbl_end, COND_AL)
            self.asm.place_label(lbl_false, "; end of if part, beginning of else part")
            self._parse_stmt()
            self.asm.place_label(lbl_end, "; end of else part")
        else:
            self.asm.place_label(lbl_false, "; end of if part")

    def _parse_while_stmt(self) -> None:
        self._match("WHILE")
        lbl_start = self.asm.new_label()
        lbl_end = self.asm.new_label()
        self.asm.place_label(lbl_start, "; start of while condition")
        cond = self._parse_expr()
        self._load_dref_to_reg(cond)
        self.asm.cmp_imm(REG_AX, 0)
        self.asm.branch(lbl_end, COND_EQ)
        self._match("DO")
        self._parse_stmt()
        self.asm.branch(lbl_start, COND_AL)
        self.asm.place_label(lbl_end, "; end of while block")

    def _parse_repeat_stmt(self) -> None:
        self._match("REPEAT")
        lbl_start = self.asm.new_label()
        self.asm.place_label(lbl_start, "; start of repeat loop")
        while self._peek().kind not in ("UNTIL", "EOF"):
            if self._try_match(";"):
                continue
            self._parse_stmt()
            self._try_match(";")
        self._match("UNTIL")
        cond = self._parse_expr()
        self._load_dref_to_reg(cond)
        self.asm.cmp_imm(REG_AX, 0)
        self.asm.branch(lbl_start, COND_EQ)

    def _parse_for_stmt(self) -> None:
        self._match("FOR")
        var_ref = self._parse_lvalue()
        self._match(":=")
        lo_ref = self._parse_expr()
        self._emit_assign(var_ref, lo_ref)
        downto = False
        if self._try_match("TO"):
            downto = False
        elif self._try_match("DOWNTO"):
            downto = True
        else:
            raise self._err("Expecting TO or DOWNTO in FOR loop")
        hi_ref = self._parse_expr()
        # Evaluate upper/lower bound once and save on stack
        self._load_dref_to_reg(hi_ref)
        self.asm.push_reg(REG_AX, "; save FOR loop bound")
        self._match("DO")

        lbl_test = self.asm.new_label()
        lbl_end = self.asm.new_label()
        self.asm.place_label(lbl_test, "; start of for loop test")
        self._load_dref_to_reg(var_ref)
        self.asm.ldr(REG_BX, REG_SP, 0)
        self.asm.cmp_reg(REG_AX, REG_BX)
        self.asm.branch(lbl_end, COND_LT if downto else COND_GT)

        self._parse_stmt()

        # Increment or decrement loop variable
        self._load_dref_to_reg(var_ref)
        if downto:
            self.asm.sub_imm(REG_AX, REG_AX, 1)
        else:
            self.asm.add_imm(REG_AX, REG_AX, 1)
        self._store_reg_to_dref(var_ref)
        self.asm.branch(lbl_test, COND_AL)
        self.asm.place_label(lbl_end, "; end of For loop")
        self.asm.add_imm(REG_SP, REG_SP, 4, "; discard FOR loop bound")

    def _parse_loop_stmt(self) -> None:
        self._match("LOOP")
        cnt = self._parse_expr()
        self._load_dref_to_reg(cnt)
        self.asm.push_reg(REG_AX, "; loop counter")
        self._match("DO")
        lbl_test = self.asm.new_label()
        lbl_end = self.asm.new_label()
        self.asm.place_label(lbl_test, "; start of loop test")
        self.asm.ldr(REG_AX, REG_SP, 0)
        self.asm.cmp_imm(REG_AX, 0)
        self.asm.branch(lbl_end, COND_LE)
        self._parse_stmt()
        self.asm.ldr(REG_AX, REG_SP, 0)
        self.asm.sub_imm(REG_AX, REG_AX, 1)
        self.asm.str_(REG_AX, REG_SP, 0)
        self.asm.branch(lbl_test, COND_AL)
        self.asm.place_label(lbl_end, "; end of For loop")
        self.asm.add_imm(REG_SP, REG_SP, 4)

    def _parse_try_recover_stmt(self) -> None:
        """Compile `try <stmt> recover <stmt>` (matches 0x00a5c604)."""
        self._match("TRY")
        lbl_recover = self.asm.new_label()
        lbl_end = self.asm.new_label()
        # Push recovery handler address
        self.asm.load_label_addr(REG_AX, lbl_recover, thumb_bit=True)
        self.asm.push_reg(REG_AX)
        self._call_fw("PushRecoverHandlerInternal")
        self._parse_stmt()
        self._try_match(";")
        self._call_fw("PopRecoverHandlerInternal")
        self.asm.branch(lbl_end, COND_AL)
        self._match("RECOVER")
        self.asm.place_label(lbl_recover, "; start of recover block")
        self._parse_stmt()
        self._call_fw("ClearTaskEscapeCode")
        self.asm.place_label(lbl_end, "; end of recover block")

    def _parse_io_stmt(self, obj_ref: DRef | None) -> None:
        kw = self._next().kind  # WRITE, WRITELN, READ, READLN
        args: list[DRef] = []
        if self._try_match("("):
            if self._peek().kind != ")":
                while True:
                    args.append(self._parse_expr())
                    if not self._try_match(","):
                        break
            self._match(")")
        for a in args:
            if kw in ("WRITE", "WRITELN"):
                if a.type.kind == "string":
                    self._push_dref_addr(a)
                    self._call_fw("WriteString")
                elif a.type.kind == "double":
                    self._load_dref_to_reg(a)
                    self.asm.push_64()
                    self._call_fw("WriteDouble")
                elif a.type.kind == "single":
                    self._load_dref_to_reg(a)
                    self.asm.push_reg(REG_AX)
                    self._call_fw("SingleToDoubleFunctionInternal")
                    self.asm.push_64()
                    self._call_fw("WriteDouble")
                elif a.type.kind in ("integer", "boolean"):
                    self._load_dref_to_reg(a)
                    self.asm.push_reg(REG_AX)
                    self._call_fw("WriteInteger")
                else:
                    self._load_dref_to_reg(a)
                    self.asm.push_reg(REG_AX)
                    self._call_fw("WriteLongint")
            else:
                self._push_dref_addr(a)
                self._call_fw("ReadVarInternal")

    def _parse_ident_stmt(self) -> None:
        """Parse assignment, compound assignment, increment, or procedure/method call."""
        ref, proc_sym, self_ref = self._parse_designator(allow_proc_call=True)
        if proc_sym is not None:
            self._emit_call(proc_sym, self_ref)
            return
        assert ref is not None
        k = self._peek().kind
        if k in (":=", "="):
            self._next()
            rhs = self._parse_expr()
            self._emit_assign(ref, rhs)
        elif k in ("+=", "-=", "*=", "/="):
            op = self._next().kind[0]
            rhs = self._parse_expr()
            res = self._emit_binary_op(op, ref, rhs)
            self._emit_assign(ref, res)
        elif k == "++":
            self._next()
            one = DRef(self.symtab.t_longint, "const", value=1)
            res = self._emit_binary_op("+", ref, one)
            self._emit_assign(ref, res)
        else:
            raise self._err(f"Expecting assignment, array bracket or field period, got {k} ({self._peek().text!r})")

    # ------------------------------------------------------------------
    # Designator / LValue / Method resolution
    # ------------------------------------------------------------------

    def _parse_lvalue(self) -> DRef:
        ref, proc_sym, _ = self._parse_designator(allow_proc_call=False)
        if ref is None or proc_sym is not None:
            raise self._err("Expected assignable variable/lvalue")
        return ref

    def _parse_designator(self, allow_proc_call: bool = True) -> tuple[DRef | None, ProcSymbol | None, DRef | str | None]:
        """Parse `ident (.field | [idx] | ^)*`.

        Returns (dref, proc_sym, self_ref) where self_ref is:
          - None: free procedure/function
          - "SI": implicit Self in current method (REG_SI)
          - DRef: explicit receiver object whose address should be pushed as Self
        """
        tok = self._expect_ident()
        sym = self.symtab.lookup(tok.text)

        if isinstance(sym, ProcSymbol) and sym is self.current_proc and self.current_result_var is not None:
            if self._peek().kind in (":=", "="):
                sym = self.current_result_var

        if sym is None:
            raise self._err(f"Unable to find symbol {tok.text!r}", tok)

        if isinstance(sym, ProcSymbol):
            if allow_proc_call:
                self_ref: str | None = (
                    "SI"
                    if (sym.owner_object is not None and self.current_proc and self.current_proc.owner_object)
                    else None
                )
                return None, sym, self_ref
            raise self._err(f"Procedure {tok.text!r} is not an lvalue", tok)

        if isinstance(sym, ConstSymbol):
            return DRef(sym.type or self.symtab.t_longint, "const", value=sym.value, symbol=sym), None, None

        if not isinstance(sym, VarSymbol) or sym.type is None:
            raise self._err(f"Symbol {tok.text!r} cannot be used as a value", tok)

        ref = self._var_to_dref(sym)
        return self._parse_designator_suffixes(ref, allow_proc_call)

    def _parse_designator_suffixes(self, ref: DRef, allow_proc_call: bool) -> tuple[DRef | None, ProcSymbol | None, DRef | str | None]:
        from_array_elem_mode: str | None = None
        while True:
            k = self._peek().kind
            if k == ".":
                self._next()
                if self._peek().kind in ("WRITE", "WRITELN", "READ", "READLN"):
                    if allow_proc_call:
                        self._parse_io_stmt(obj_ref=ref)
                        return None, ProcSymbol("__DONE__", "proc", is_builtin=True, firmware_addr=0), None
                mtok = self._expect_ident()
                if not isinstance(ref.type, RecordType):
                    raise self._err(f"Cannot access field {mtok.text!r} on non-record/object type {ref.type.name!r}", mtok)
                if isinstance(ref.type, ObjectType):
                    member = ref.type.lookup_member(mtok.text)
                    if member is None and ref.type.scope is not None:
                        # Matches MotionLib32.dll @ 0x00508058: Obj.Member pushes Obj's scope
                        # onto the scope stack, allowing fallback to enclosing/global constants
                        # (e.g. FlashManager.MaxPersistentWords when defined globally in standard.aut).
                        fallback = ref.type.scope.lookup(mtok.text)
                        if isinstance(fallback, (ConstSymbol, VarSymbol)):
                            member = fallback
                    if isinstance(member, ProcSymbol):
                        if not allow_proc_call:
                            raise self._err(f"Method {mtok.text!r} is not an lvalue", mtok)
                        if from_array_elem_mode is not None and self.profile.arch == "thumb2":
                            area = "Unexpected Area 1" if from_array_elem_mode == "global" else "Unexpected Area 2"
                            self._warn(
                                f"Calling method {mtok.text!r} on an element of an array of objects "
                                f"triggers {area!r} (and broken Self push for runtime indices) in "
                                f"Snap2Motion ARM MotionLib32.dll (0x00500308). Use explicit fields instead.",
                                mtok,
                            )
                        return None, member, ref
                    if isinstance(member, ConstSymbol):
                        ref = DRef(member.type or self.symtab.t_longint, "const", value=member.value, symbol=member)
                        from_array_elem_mode = None
                        continue
                    if isinstance(member, VarSymbol) and member.storage in ("global", "absolute"):
                        ref = self._var_to_dref(member)
                        from_array_elem_mode = None
                        continue
                fi = ref.type.lookup_field(mtok.text) if isinstance(ref.type, ObjectType) else ref.type.fields.get(mtok.text.upper())
                if fi is None:
                    raise self._err(f"Unable to find path member: {ref.type.name}.{mtok.text}", mtok)
                ref = self._dref_add_offset(ref, fi.offset, fi.type)
                from_array_elem_mode = None

            elif k == "[":
                bracket_tok = self._next()
                while True:
                    idx_expr = self._parse_expr()
                    if isinstance(ref.type, ArrayType) and ref.type.element_type is not None:
                        elem_t = ref.type.element_type
                        lo = ref.type.lower
                        hi = ref.type.upper
                        base_mode = ref.mode
                        # Quirk check 1: Constant array index out of bounds (MotionLib32.dll @ 0x004ff031)
                        if idx_expr.mode == "const" and isinstance(idx_expr.value, (int, float)):
                            iv = int(idx_expr.value)
                            if iv < lo or iv > hi:
                                self._warn(
                                    f"Constant array index {iv} is outside declared bounds [{lo}..{hi}]; "
                                    f"Snap2Motion MotionLib32.dll rejects this with 'Array Index is out of bounds'.",
                                    bracket_tok,
                                )
                        # Quirk check 2: ARM Error 31034 (MotionLib32.dll @ 0x004fa590)
                        # Only triggers on reusable `Type ... = object` types (not singletons like
                        # `var FlashManager: object` or `var Main: Object(TPlate)` which have fixed global RAM).
                        cur_owner = self.current_proc.owner_object if self.current_proc else None
                        is_non_singleton_field = (
                            base_mode == "field"
                            and (cur_owner is None or not cur_owner.is_singleton)
                        )
                        if (
                            self.profile.arch == "thumb2"
                            and is_non_singleton_field
                            and idx_expr.mode != "const"
                        ):
                            self._warn(
                                f"Runtime-indexed array field inside a reusable Type object method triggers "
                                f"Fatal Error 31034 in Snap2Motion ARM MotionLib32.dll (unported x86 ADD EDI,ESI "
                                f"stub at 0x004fa590). Use plate-level arrays or explicit fields instead.",
                                bracket_tok,
                            )
                        is_builtin_axis_arr = (
                            ref.symbol is not None and ref.symbol.name.upper() == "AXIS"
                        )
                        self._push_dref_addr(ref)
                        self._load_dref_to_reg(idx_expr)
                        if lo != 0:
                            self.asm.sub_imm(REG_AX, REG_AX, lo)
                        if elem_t.size != 1:
                            if elem_t.size in (2, 4, 8, 16, 32, 64):
                                shift = elem_t.size.bit_length() - 1
                                self.asm.lsl_imm(REG_AX, REG_AX, shift)
                            else:
                                self.asm.mov_imm(REG_BX, elem_t.size)
                                self.asm.mul_reg(REG_AX, REG_AX, REG_BX)
                        self.asm.pop_reg(REG_DI)
                        self.asm.add_reg(REG_DI, REG_DI, REG_AX)
                        ref = DRef(elem_t, "indirect_reg", offset=0)
                        from_array_elem_mode = (
                            base_mode
                            if (isinstance(elem_t, ObjectType) and not is_builtin_axis_arr)
                            else None
                        )
                    elif isinstance(ref.type, StringType):
                        self._push_dref_addr(ref)
                        self._load_dref_to_reg(idx_expr)
                        self.asm.pop_reg(REG_DI)
                        self.asm.add_reg(REG_DI, REG_DI, REG_AX)
                        ref = DRef(self.symtab.t_integer, "indirect_reg", offset=0)
                        from_array_elem_mode = None
                    else:
                        raise self._err(f"Cannot index non-array type {ref.type.name!r}")
                    if not self._try_match(","):
                        break
                self._match("]")

            elif k == "^":
                self._next()
                if not isinstance(ref.type, PointerType):
                    raise self._err(f"Cannot dereference non-pointer type {ref.type.name!r}")
                self._load_dref_to_reg(ref)
                self.asm.mov_reg(REG_DI, REG_AX)
                target_t = ref.type.target or self.symtab.t_longint
                ref = DRef(target_t, "indirect_reg", offset=0)
                from_array_elem_mode = None
            else:
                break

        return ref, None, None

    def _var_to_dref(self, vs: VarSymbol) -> DRef:
        assert vs.type is not None
        if vs.storage in ("global", "absolute"):
            return DRef(vs.type, "global", offset=vs.offset, symbol=vs)
        if vs.storage == "local":
            return DRef(vs.type, "local", offset=vs.offset, symbol=vs)
        if vs.storage == "param":
            return DRef(vs.type, "param", offset=vs.offset, is_var_param=vs.is_var_param, symbol=vs)
        if vs.storage == "field":
            return DRef(vs.type, "field", offset=vs.offset, symbol=vs)
        raise self._err(f"Unknown storage class {vs.storage!r}")

    def _dref_add_offset(self, base: DRef, delta: int, new_type: DouloiType) -> DRef:
        if base.mode == "global":
            return DRef(new_type, "global", offset=base.offset + delta)
        if base.mode == "local":
            return DRef(new_type, "local", offset=base.offset + delta)
        if base.mode == "field":
            return DRef(new_type, "field", offset=base.offset + delta)
        if base.mode == "param" and not base.is_var_param:
            return DRef(new_type, "param", offset=base.offset + delta)
        # Indirect (var param or indirect_reg): materialize address into DI
        self._load_dref_addr_to_reg(base, REG_DI)
        if delta != 0:
            self.asm.add_imm(REG_DI, REG_DI, delta)
        return DRef(new_type, "indirect_reg", offset=0)

    # ------------------------------------------------------------------
    # Expressions (matches 0x00a5a7f4..0x00a5b6e8)
    # ------------------------------------------------------------------

    def _parse_expr(self) -> DRef:
        left = self._parse_simple_expr()
        k = self._peek().kind
        if k in ("=", "<>", "<", "<=", ">", ">="):
            op = self._next().kind
            right = self._parse_simple_expr()
            return self._emit_compare(op, left, right)
        return left

    def _parse_simple_expr(self) -> DRef:
        left = self._parse_term()
        while self._peek().kind in ("+", "-", "OR", "XOR"):
            op = self._next().kind
            right = self._parse_term()
            left = self._emit_binary_op(op, left, right)
        return left

    def _parse_term(self) -> DRef:
        left = self._parse_factor()
        while self._peek().kind in ("*", "/", "DIV", "MOD", "AND"):
            op = self._next().kind
            right = self._parse_factor()
            left = self._emit_binary_op(op, left, right)
        return left

    def _parse_factor(self) -> DRef:
        t = self._peek()
        k = t.kind
        if k == "INT":
            self._next()
            ty = self.symtab.t_integer if -32768 <= t.value <= 32767 else self.symtab.t_longint
            return DRef(ty, "const", value=t.value)
        if k == "FLOAT":
            self._next()
            return DRef(self.symtab.t_double, "const", value=t.value)
        if k == "STRING":
            self._next()
            addr = self.symtab.alloc_string_literal(t.value)
            return DRef(self.symtab.t_string, "global", offset=addr)
        if k == "(":
            self._next()
            r = self._parse_expr()
            self._match(")")
            return r
        if k == "-":
            self._next()
            r = self._parse_factor()
            if r.mode == "const" and isinstance(r.value, (int, float)):
                return DRef(r.type, "const", value=-r.value)
            self._load_dref_to_reg(r)
            if r.type.kind == "single":
                self.asm.push_reg(REG_AX)
                self._call_fw("SingleNegateInternal")
            elif r.type.kind == "double":
                self.asm.push_64()
                self._call_fw("DoubleNegateInternal")
            else:
                self.asm.neg_reg(REG_AX)
            return DRef(r.type, "reg")
        if k == "+":
            self._next()
            return self._parse_factor()
        if k == "NOT":
            self._next()
            r = self._parse_factor()
            if r.mode == "const" and isinstance(r.value, int):
                if r.type.kind == "boolean":
                    return DRef(self.symtab.t_boolean, "const", value=(0 if r.value else -1))
                return DRef(r.type, "const", value=~r.value)
            self._load_dref_to_reg(r)
            if r.type.kind == "boolean":
                lbl_true = self.asm.new_label()
                lbl_end = self.asm.new_label()
                self.asm.cmp_imm(REG_AX, 0)
                self.asm.branch(lbl_true, COND_EQ)
                self.asm.mov_imm(REG_AX, 0)
                self.asm.branch(lbl_end, COND_AL)
                self.asm.place_label(lbl_true, ";assign true value")
                self.asm.mov_imm(REG_AX, -1)
                self.asm.place_label(lbl_end, ";end of not")
            else:
                self.asm.mvn_reg(REG_AX, REG_AX)
            return DRef(r.type, "reg")

        # Built-in keyword functions (matches 0x00a588a0..0x00a5983c)
        if k == "ADDR":
            self._next()
            self._match("(")
            target = self._parse_lvalue()
            self._match(")")
            self._load_dref_addr_to_reg(target, REG_AX)
            return DRef(self.symtab.t_longint, "reg")

        if k == "TASKADDR":
            self._next()
            self._match("(")
            ref, proc_sym, _ = self._parse_designator(allow_proc_call=True)
            self._match(")")
            if proc_sym is not None:
                if proc_sym.firmware_addr is not None:
                    self.asm.mov_imm(REG_AX, proc_sym.firmware_addr | 1)
                else:
                    self.asm.load_label_addr(REG_AX, proc_sym.label_id, thumb_bit=True)
                return DRef(self.symtab.t_longint, "reg")
            raise self._err("TaskAddr expects a procedure name", t)

        if k == "SIZEOF":
            self._next()
            self._match("(")
            nm = self._expect_ident().text
            self._match(")")
            sym = self.symtab.lookup(nm)
            if isinstance(sym, (TypeSymbol, VarSymbol)) and sym.type:
                return DRef(self.symtab.t_longint, "const", value=sym.type.size)
            raise self._err(f"Unknown SizeOf target {nm!r}", t)

        if k in ("ABS", "SQRT", "ROUND", "TRUNC"):
            self._next()
            self._match("(")
            arg = self._parse_expr()
            self._match(")")
            return self._emit_builtin_math(k, arg)

        if k in ("LOWINTEGER", "LOWSMALLINT", "HIGHINTEGER", "HIGHSMALLINT", "LOWLONGINT", "HIGHLONGINT"):
            self._next()
            self._match("(")
            arg = self._parse_expr()
            self._match(")")
            self._load_dref_to_reg(arg)
            if k in ("LOWINTEGER", "LOWSMALLINT"):
                self.asm.sxth(REG_AX, REG_AX)
                return DRef(self.symtab.t_integer, "reg")
            if k in ("HIGHINTEGER", "HIGHSMALLINT"):
                self.asm.asr_imm(REG_AX, REG_AX, 16)
                return DRef(self.symtab.t_integer, "reg")
            if k == "LOWLONGINT":
                return DRef(self.symtab.t_longint, "reg")
            # HIGHLONGINT: high dword is in REG_DX
            self.asm.mov_reg(REG_AX, REG_DX)
            return DRef(self.symtab.t_longint, "reg")

        if k == "IDENT":
            # Check for explicit type cast: TypeName(expr) (e.g. TDistributedT1Axis(anAxis))
            sym = self.symtab.lookup(t.text)
            if isinstance(sym, TypeSymbol) and sym.type is not None:
                self._next()
                self._match("(")
                inner = self._parse_expr()
                self._match(")")
                return self._emit_type_cast(inner, sym.type)

            ref, proc_sym, self_ref = self._parse_designator(allow_proc_call=True)
            if proc_sym is not None:
                return self._emit_call(proc_sym, self_ref)
            assert ref is not None
            return ref

        raise self._err(f"Unexpected token {k} ({t.text!r}) in expression", t)

    # ------------------------------------------------------------------
    # Call emission (Pascal calling convention)
    # ------------------------------------------------------------------

    def _emit_call(self, proc: ProcSymbol, self_ref: DRef | str | None) -> DRef:
        if proc.name == "__DONE__":
            return DRef(self.symtab.t_longint, "reg")

        # If receiver address is in REG_DI (indirect_reg from array/pointer), save it before evaluating args
        saved_di = isinstance(self_ref, DRef) and self_ref.mode == "indirect_reg"
        if saved_di:
            self.asm.push_reg(REG_DI, "; save indirect Self across args")

        call_tok = self._peek()
        args: list[tuple[DRef, Token]] = []
        if self._try_match("("):
            if self._peek().kind != ")":
                while True:
                    arg_tok = self._peek()
                    args.append((self._parse_expr(), arg_tok))
                    if not self._try_match(","):
                        break
            self._match(")")

        # Push arguments left-to-right (so param[n-1] is nearest Self / FP+12)
        arg_bytes = 0
        for idx, (arg, arg_tok) in enumerate(args):
            pspec = proc.params[idx] if idx < len(proc.params) else None
            if pspec is not None and pspec.is_var:
                # Quirk check: MotionLib32.dll @ 0x00a5b906 enforces strict type-object
                # pointer identity on non-literal VAR parameters (except strings & object subtypes).
                if arg.mode != "const" and pspec.type.kind not in ("string", "pointer"):
                    if isinstance(pspec.type, ArrayType):
                        if arg.type is not pspec.type:
                            self._warn(
                                f"Passing {arg.type.name!r} to VAR array parameter {pspec.name!r} "
                                f"(type {pspec.type.name!r}) fails strict type-identity check in "
                                f"Snap2Motion MotionLib32.dll (0x00a5b906); both must share the exact same named Type.",
                                arg_tok,
                            )
                    elif isinstance(pspec.type, ObjectType) and isinstance(arg.type, ObjectType):
                        if not arg.type.is_subtype_of(pspec.type):
                            self._warn(
                                f"Passing object {arg.type.name!r} to VAR parameter {pspec.name!r} "
                                f"(type {pspec.type.name!r}) fails subtype check in Snap2Motion MotionLib32.dll.",
                                arg_tok,
                            )
                    elif arg.type.kind != pspec.type.kind and arg.type.kind != "pointer":
                        self._warn(
                            f"Passing {arg.type.name!r} to VAR parameter {pspec.name!r} "
                            f"(type {pspec.type.name!r}) triggers type mismatch in Snap2Motion MotionLib32.dll.",
                            arg_tok,
                        )
                self._push_dref_addr(arg)
                arg_bytes += 4
            elif pspec is not None:
                self._push_converted(arg, pspec.type)
                arg_bytes += pspec.type.stack_size
            else:
                self._push_dref_value(arg)
                arg_bytes += 4 if arg.type.kind == "string" else arg.type.stack_size

        # Push Self LAST so [FP+8] is ALWAYS Self!
        if self_ref == "SI":
            self.asm.push_reg(REG_SI, "; push self offset")
        elif isinstance(self_ref, DRef):
            if saved_di:
                # Reload saved DI from [SP + arg_bytes]
                self.asm.ldr(REG_AX, REG_SP, arg_bytes, "; reload indirect Self")
                self.asm.push_reg(REG_AX, "; push self offset")
            else:
                self._load_dref_addr_to_reg(self_ref, REG_AX)
                self.asm.push_reg(REG_AX, "; push self offset")

        if proc.firmware_addr is not None:
            self.asm.call_addr(proc.firmware_addr, proc.name)
        else:
            self.asm.call_label(proc.label_id)

        if saved_di:
            self.asm.add_imm(REG_SP, REG_SP, 4, "; pop saved indirect Self")

        ret_t = proc.return_type or self.symtab.t_longint
        return DRef(ret_t, "reg")

    def _call_fw(self, name: str) -> None:
        sym = self.symtab.lookup(name)
        if isinstance(sym, ProcSymbol) and sym.firmware_addr is not None:
            self.asm.call_addr(sym.firmware_addr, name)

    # ------------------------------------------------------------------
    # Value loading / storing / type conversions / operations
    # ------------------------------------------------------------------

    def _load_var_to_reg(self, vs: VarSymbol) -> None:
        self._load_dref_to_reg(self._var_to_dref(vs))

    def _load_dref_addr_to_reg(self, ref: DRef, rd: int) -> None:
        if ref.mode == "global":
            self.asm.mov_imm(rd, ref.offset)
        elif ref.mode == "local":
            self.asm.add_imm(rd, REG_FP, ref.offset)
        elif ref.mode == "param":
            if ref.is_var_param:
                self.asm.ldr(rd, REG_FP, ref.offset)
            else:
                self.asm.add_imm(rd, REG_FP, ref.offset)
        elif ref.mode == "field":
            self.asm.add_imm(rd, REG_SI, ref.offset)
        elif ref.mode == "indirect_reg":
            self.asm.add_imm(rd, REG_DI, ref.offset)
        else:
            raise self._err(f"Cannot take address of expression with mode {ref.mode!r}")

    def _push_dref_addr(self, ref: DRef) -> None:
        self._load_dref_addr_to_reg(ref, REG_AX)
        self.asm.push_reg(REG_AX)

    def _load_dref_to_reg(self, ref: DRef) -> None:
        """Load value of `ref` into R0 (or R0:R3 for 64-bit DOUBLE/QUADINT)."""
        if ref.mode == "reg":
            return
        if ref.mode == "const":
            if ref.type.kind == "double":
                lo, hi = struct.unpack("<II", struct.pack("<d", float(ref.value)))
                self.asm.mov_imm(REG_AX, lo)
                self.asm.mov_imm(REG_DX, hi)
            elif ref.type.kind == "single":
                (bits,) = struct.unpack("<I", struct.pack("<f", float(ref.value)))
                self.asm.mov_imm(REG_AX, bits)
            elif ref.type.kind == "quadint":
                v = int(ref.value) & 0xFFFFFFFFFFFFFFFF
                self.asm.mov_imm(REG_AX, v & 0xFFFFFFFF)
                self.asm.mov_imm(REG_DX, (v >> 32) & 0xFFFFFFFF)
            else:
                self.asm.mov_imm(REG_AX, int(ref.value))
            return

        if ref.mode == "global":
            off = self.asm.ensure_ta(ref.offset)
            base_reg = REG_TA
        elif ref.mode == "local":
            base_reg, off = REG_FP, ref.offset
        elif ref.mode == "param":
            if ref.is_var_param:
                self.asm.ldr(REG_TA, REG_FP, ref.offset)
                self.asm.invalidate_ta()
                base_reg, off = REG_TA, 0
            else:
                base_reg, off = REG_FP, ref.offset
        elif ref.mode == "field":
            base_reg, off = REG_SI, ref.offset
        elif ref.mode == "indirect_reg":
            base_reg, off = REG_DI, ref.offset
        else:
            return

        if ref.type.size == 2:
            self.asm.ldrsh(REG_AX, base_reg, off)
        elif ref.type.size == 8:
            self.asm.ldr(REG_AX, base_reg, off)
            self.asm.ldr(REG_DX, base_reg, off + 4)
        else:
            self.asm.ldr(REG_AX, base_reg, off)

    def _store_reg_to_dref(self, ref: DRef) -> None:
        """Store R0 (or R0:R3 for 8-byte) into lvalue `ref`."""
        if ref.mode == "global":
            off = self.asm.ensure_ta(ref.offset)
            base_reg = REG_TA
        elif ref.mode == "local":
            base_reg, off = REG_FP, ref.offset
        elif ref.mode == "param":
            if ref.is_var_param:
                self.asm.ldr(REG_TA, REG_FP, ref.offset)
                self.asm.invalidate_ta()
                base_reg, off = REG_TA, 0
            else:
                base_reg, off = REG_FP, ref.offset
        elif ref.mode == "field":
            base_reg, off = REG_SI, ref.offset
        elif ref.mode == "indirect_reg":
            base_reg, off = REG_DI, ref.offset
        else:
            raise self._err(f"Cannot store into mode {ref.mode!r}")

        if ref.type.size == 2:
            self.asm.strh(REG_AX, base_reg, off)
        elif ref.type.size == 8:
            self.asm.str_(REG_AX, base_reg, off)
            self.asm.str_(REG_DX, base_reg, off + 4)
        else:
            self.asm.str_(REG_AX, base_reg, off)

    def _push_dref_value(self, ref: DRef) -> None:
        if ref.type.kind == "string":
            self._push_dref_addr(ref)
            return
        self._load_dref_to_reg(ref)
        if ref.type.size == 8:
            self.asm.push_64()
        else:
            self.asm.push_reg(REG_AX)

    def _push_converted(self, ref: DRef, target: DouloiType) -> None:
        if target.kind == "string":
            self._push_dref_addr(ref)
            return
        conv = self._convert_reg_type(ref, target)
        if conv.type.size == 8:
            self.asm.push_64()
        else:
            self.asm.push_reg(REG_AX)

    def _convert_reg_type(self, ref: DRef, target: DouloiType) -> DRef:
        """Load `ref` into R0(/R3) and convert to `target` type if needed."""
        if ref.mode == "const":
            if target.kind == "double" and isinstance(ref.value, (int, float)):
                self._load_dref_to_reg(DRef(self.symtab.t_double, "const", value=float(ref.value)))
                return DRef(target, "reg")
            if target.kind == "single" and isinstance(ref.value, (int, float)):
                self._load_dref_to_reg(DRef(self.symtab.t_single, "const", value=float(ref.value)))
                return DRef(target, "reg")
            if target.kind in ("integer", "longint", "boolean", "pointer") and isinstance(ref.value, (int, float)):
                self.asm.mov_imm(REG_AX, int(ref.value))
                return DRef(target, "reg")

        self._load_dref_to_reg(ref)
        sk, tk = ref.type.kind, target.kind
        if sk == tk:
            return DRef(target, "reg")
        if sk in ("integer", "boolean") and tk == "longint":
            return DRef(target, "reg")  # Already sign-extended by LDRSH
        if sk == "longint" and tk in ("integer", "boolean"):
            self.asm.sxth(REG_AX, REG_AX)
            return DRef(target, "reg")
        if sk == "integer" and tk == "single":
            self.asm.push_reg(REG_AX)
            self._call_fw("IntegerToSingleInternal")
            return DRef(target, "reg")
        if sk == "longint" and tk == "single":
            self.asm.push_reg(REG_AX)
            self._call_fw("LongintToSingleInternal")
            return DRef(target, "reg")
        if sk == "integer" and tk == "double":
            self.asm.push_reg(REG_AX)
            self._call_fw("IntegerToDoubleInternal")
            return DRef(target, "reg")
        if sk == "longint" and tk == "double":
            self.asm.push_reg(REG_AX)
            self._call_fw("LongintToDoubleInternal")
            return DRef(target, "reg")
        if sk == "single" and tk == "double":
            self.asm.push_reg(REG_AX)
            self._call_fw("SingleToDoubleFunctionInternal")
            return DRef(target, "reg")
        if sk == "double" and tk == "single":
            self.asm.push_64()
            self._call_fw("DoubleToSingleFunctionInternal")
            return DRef(target, "reg")
        return DRef(target, "reg")

    def _emit_type_cast(self, inner: DRef, target: DouloiType) -> DRef:
        if isinstance(target, ObjectType):
            # Reinterpret object reference
            return DRef(target, inner.mode, value=inner.value, offset=inner.offset, is_var_param=inner.is_var_param, symbol=inner.symbol)
        return self._convert_reg_type(inner, target)

    def _emit_assign(self, lhs: DRef, rhs: DRef) -> None:
        if lhs.type.kind == "string":
            self._push_dref_addr(lhs)
            self._push_dref_addr(rhs)
            self._call_fw("StringCopy")
            return
        if isinstance(lhs.type, RecordType) and lhs.type.size > 8:
            # Struct/object shallow copy (dword loop)
            if lhs.mode == "indirect_reg":
                self.asm.push_reg(REG_DI)
            self._load_dref_addr_to_reg(rhs, REG_BX)
            if lhs.mode == "indirect_reg":
                self.asm.pop_reg(REG_DI)
            else:
                self._load_dref_addr_to_reg(lhs, REG_DI)
            for off in range(0, lhs.type.size, 4):
                if off + 4 <= lhs.type.size:
                    self.asm.ldr(REG_AX, REG_BX, off)
                    self.asm.str_(REG_AX, REG_DI, off)
                elif off + 2 <= lhs.type.size:
                    self.asm.ldrh(REG_AX, REG_BX, off)
                    self.asm.strh(REG_AX, REG_DI, off)
            return

        # If lhs uses DI (indirect_reg), preserve DI while evaluating/converting rhs
        if lhs.mode == "indirect_reg":
            self.asm.push_reg(REG_DI)
            self._convert_reg_type(rhs, lhs.type)
            self.asm.pop_reg(REG_DI)
        else:
            self._convert_reg_type(rhs, lhs.type)
        self._store_reg_to_dref(lhs)

    def _promote_numeric(self, a: DouloiType, b: DouloiType) -> DouloiType:
        order = {"boolean": 0, "integer": 1, "longint": 2, "quadint": 3, "single": 4, "double": 5}
        if order.get(a.kind, 2) >= order.get(b.kind, 2):
            return a
        return b

    def _emit_binary_op(self, op: str, left: DRef, right: DRef) -> DRef:
        # String concatenation
        if op == "+" and (left.type.kind == "string" or right.type.kind == "string"):
            tmp_addr = self.symtab.alloc_global(256)
            tmp_ref = DRef(self.symtab.t_string, "global", offset=tmp_addr)
            self._push_dref_addr(tmp_ref)
            self._push_dref_addr(left)
            self._push_dref_addr(right)
            self._call_fw("StringConcat")
            return tmp_ref

        # Constant folding
        if left.mode == "const" and right.mode == "const" and isinstance(left.value, (int, float)) and isinstance(right.value, (int, float)):
            res_t = self.symtab.t_double if op == "/" else self._promote_numeric(left.type, right.type)
            if op == "+":
                return DRef(res_t, "const", value=left.value + right.value)
            if op == "-":
                return DRef(res_t, "const", value=left.value - right.value)
            if op == "*":
                return DRef(res_t, "const", value=left.value * right.value)
            if op == "/" and right.value != 0:
                return DRef(self.symtab.t_double, "const", value=float(left.value) / float(right.value))
            if op == "DIV" and int(right.value) != 0:
                return DRef(self.symtab.t_longint, "const", value=int(left.value) // int(right.value))
            if op == "MOD" and int(right.value) != 0:
                return DRef(self.symtab.t_longint, "const", value=int(left.value) % int(right.value))
            if op == "AND":
                return DRef(res_t, "const", value=int(left.value) & int(right.value))
            if op == "OR":
                return DRef(res_t, "const", value=int(left.value) | int(right.value))
            if op == "XOR":
                return DRef(res_t, "const", value=int(left.value) ^ int(right.value))

        res_t = self.symtab.t_double if (op == "/" and not (left.type.kind == "single" and right.type.kind == "single")) else self._promote_numeric(left.type, right.type)

        # Floating point ops -> firmware soft-float helpers
        if res_t.kind in ("single", "double"):
            self._convert_reg_type(left, res_t)
            if res_t.kind == "double":
                self.asm.push_64()
            else:
                self.asm.push_reg(REG_AX)
            self._convert_reg_type(right, res_t)
            if res_t.kind == "double":
                self.asm.push_64()
            else:
                self.asm.push_reg(REG_AX)
            pfx = "Double" if res_t.kind == "double" else "Single"
            fn = {"+": f"{pfx}AddInternal", "-": f"{pfx}SubInternal",
                  "*": f"{pfx}MultiplyInternal", "/": f"{pfx}DivideInternal"}[op]
            self._call_fw(fn)
            return DRef(res_t, "reg")

        # Integer / Boolean ops in ARM Thumb-2 registers
        self._load_dref_to_reg(left)
        self.asm.push_reg(REG_AX)
        self._load_dref_to_reg(right)
        self.asm.mov_reg(REG_BX, REG_AX)
        self.asm.pop_reg(REG_AX)

        if op == "+":
            self.asm.add_reg(REG_AX, REG_AX, REG_BX)
        elif op == "-":
            self.asm.sub_reg(REG_AX, REG_AX, REG_BX)
        elif op == "*":
            self.asm.mul_reg(REG_AX, REG_AX, REG_BX)
        elif op == "DIV":
            self.asm.sdiv_reg(REG_AX, REG_AX, REG_BX)
        elif op == "MOD":
            self.asm.sdiv_reg(REG_TD, REG_AX, REG_BX)
            self.asm.mls_reg(REG_AX, REG_TD, REG_BX, REG_AX)
        elif op == "AND":
            self.asm.and_reg(REG_AX, REG_AX, REG_BX)
        elif op == "OR":
            self.asm.orr_reg(REG_AX, REG_AX, REG_BX)
        elif op == "XOR":
            self.asm.eor_reg(REG_AX, REG_AX, REG_BX)

        return DRef(res_t, "reg")

    def _emit_compare(self, op: str, left: DRef, right: DRef) -> DRef:
        if left.type.kind == "string" or right.type.kind == "string":
            self._push_dref_addr(left)
            self._push_dref_addr(right)
            self._call_fw("StringsAreEqual")
            if op == "<>":
                self.asm.cmp_imm(REG_AX, 0)
                lbl_t, lbl_e = self.asm.new_label(), self.asm.new_label()
                self.asm.branch(lbl_t, COND_EQ)
                self.asm.mov_imm(REG_AX, 0)
                self.asm.branch(lbl_e, COND_AL)
                self.asm.place_label(lbl_t)
                self.asm.mov_imm(REG_AX, -1)
                self.asm.place_label(lbl_e)
            return DRef(self.symtab.t_boolean, "reg")

        cmp_t = self._promote_numeric(left.type, right.type)
        if cmp_t.kind in ("single", "double"):
            self._convert_reg_type(left, cmp_t)
            if cmp_t.kind == "double":
                self.asm.push_64()
            else:
                self.asm.push_reg(REG_AX)
            self._convert_reg_type(right, cmp_t)
            if cmp_t.kind == "double":
                self.asm.push_64()
            else:
                self.asm.push_reg(REG_AX)
            self._call_fw("DoubleCompareInternal" if cmp_t.kind == "double" else "SingleCompareInternal")
            self.asm.cmp_imm(REG_AX, 0)
        else:
            self._load_dref_to_reg(left)
            self.asm.push_reg(REG_AX)
            self._load_dref_to_reg(right)
            self.asm.mov_reg(REG_BX, REG_AX)
            self.asm.pop_reg(REG_AX)
            self.asm.cmp_reg(REG_AX, REG_BX)

        cond = {"=": COND_EQ, "<>": COND_NE, "<": COND_LT, "<=": COND_LE, ">": COND_GT, ">=": COND_GE}[op]
        lbl_true = self.asm.new_label()
        lbl_end = self.asm.new_label()
        self.asm.branch(lbl_true, cond)
        self.asm.mov_imm(REG_AX, 0)
        self.asm.branch(lbl_end, COND_AL)
        self.asm.place_label(lbl_true, "; set value to true")
        self.asm.mov_imm(REG_AX, -1)
        self.asm.place_label(lbl_end, "; boolean value assign end")
        return DRef(self.symtab.t_boolean, "reg")

    def _emit_builtin_math(self, kw: str, arg: DRef) -> DRef:
        if kw == "ABS":
            if arg.type.kind == "single":
                self._load_dref_to_reg(arg)
                self.asm.push_reg(REG_AX)
                self._call_fw("SingleAbsInternal")
                return DRef(self.symtab.t_single, "reg")
            if arg.type.kind == "double":
                self._load_dref_to_reg(arg)
                self.asm.push_64()
                self._call_fw("DoubleAbsInternal")
                return DRef(self.symtab.t_double, "reg")
            self._load_dref_to_reg(arg)
            lbl_pos = self.asm.new_label()
            self.asm.cmp_imm(REG_AX, 0)
            self.asm.branch(lbl_pos, COND_GE)
            self.asm.neg_reg(REG_AX)
            self.asm.place_label(lbl_pos, "; past abs negation")
            return DRef(arg.type, "reg")

        if kw == "SQRT":
            if arg.type.kind == "single":
                self._load_dref_to_reg(arg)
                self.asm.push_reg(REG_AX)
                self._call_fw("SingleSqrtInternal")
                return DRef(self.symtab.t_single, "reg")
            self._convert_reg_type(arg, self.symtab.t_double)
            self.asm.push_64()
            self._call_fw("DoubleSqrtInternal")
            return DRef(self.symtab.t_double, "reg")

        if kw in ("ROUND", "TRUNC"):
            if arg.type.kind == "single":
                self._load_dref_to_reg(arg)
                self.asm.push_reg(REG_AX)
                self._call_fw("SingleRoundInternal" if kw == "ROUND" else "SingleTruncInternal")
                return DRef(self.symtab.t_longint, "reg")
            if arg.type.kind == "double":
                self._load_dref_to_reg(arg)
                self.asm.push_64()
                self._call_fw("DoubleRoundInternal" if kw == "ROUND" else "DoubleTruncInternal")
                return DRef(self.symtab.t_longint, "reg")
            self._load_dref_to_reg(arg)
            return DRef(self.symtab.t_longint, "reg")

        raise self._err(f"Unhandled builtin math keyword {kw}")
