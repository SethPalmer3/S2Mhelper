"""Douloi Pascal AST nodes & recursive-descent parser for the Offline Simulator."""
from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any

from douloi_compiler.lexer import DouloiLexer, Token

# ---------------------------------------------------------------------------
# AST Nodes
# ---------------------------------------------------------------------------

@dataclass
class TypeSpec:
    kind: str  # "primitive", "alias", "string", "array", "record", "object", "pointer"
    name: str = ""
    parent_name: str | None = None
    lower: int = 0
    upper: int = 0
    elem_type: TypeSpec | None = None
    max_len: int = 100
    fields: list[tuple[str, TypeSpec, bool]] = field(default_factory=list)  # (name, type, is_static)
    consts: dict[str, Any] = field(default_factory=dict)
    types: dict[str, TypeSpec] = field(default_factory=dict)
    methods: dict[str, ProcDecl] = field(default_factory=dict)


@dataclass
class ParamDecl:
    name: str
    type_spec: TypeSpec
    is_var: bool = False


@dataclass
class VarDeclNode:
    name: str
    type_spec: TypeSpec
    is_static: bool = False


@dataclass
class ProcDecl:
    name: str
    qualified_path: list[str]
    is_func: bool
    params: list[ParamDecl]
    return_type: TypeSpec | None
    local_consts: dict[str, Any] = field(default_factory=dict)
    local_types: dict[str, TypeSpec] = field(default_factory=dict)
    local_vars: list[VarDeclNode] = field(default_factory=list)
    body: Any = None  # BlockStmt or None (forward)
    owner_type_name: str | None = None


@dataclass
class ProgramAST:
    consts: dict[str, Any] = field(default_factory=dict)
    types: dict[str, TypeSpec] = field(default_factory=dict)
    vars: list[VarDeclNode] = field(default_factory=list)
    procs: dict[str, ProcDecl] = field(default_factory=dict)  # UPPER qualified path -> ProcDecl


# --- Statements ---
@dataclass
class BlockStmt:
    stmts: list[Any]


@dataclass
class AssignStmt:
    target: Any  # Expr
    value: Any   # Expr


@dataclass
class CallStmt:
    expr: Any    # Designator / CallExpr


@dataclass
class IfStmt:
    cond: Any
    then_stmt: Any
    else_stmt: Any | None = None


@dataclass
class WhileStmt:
    cond: Any
    body: Any


@dataclass
class RepeatStmt:
    stmts: list[Any]
    cond: Any


@dataclass
class ForStmt:
    var_name: str
    start_expr: Any
    end_expr: Any
    downto: bool
    body: Any


@dataclass
class LoopStmt:
    count_expr: Any
    body: Any


@dataclass
class CaseStmt:
    expr: Any
    branches: list[tuple[list[tuple[Any, Any | None]], Any]]
    else_stmt: Any | None = None


@dataclass
class TryRecoverStmt:
    try_stmt: Any
    recover_stmt: Any


@dataclass
class ExitStmt:
    pass


# --- Expressions ---
@dataclass
class LiteralExpr:
    value: Any


@dataclass
class UnaryExpr:
    op: str
    operand: Any


@dataclass
class BinaryExpr:
    op: str
    left: Any
    right: Any


@dataclass
class IdentExpr:
    name: str


@dataclass
class MemberExpr:
    obj: Any
    member: str


@dataclass
class IndexExpr:
    obj: Any
    indices: list[Any]


@dataclass
class DerefExpr:
    obj: Any


@dataclass
class CallExpr:
    callee: Any
    args: list[Any]


@dataclass
class TaskAddrExpr:
    target: Any


@dataclass
class AddrExpr:
    target: Any


# ---------------------------------------------------------------------------
# Douloi Pascal AST Parser (reusing DouloiLexer)
# ---------------------------------------------------------------------------

class _ASTParser:
    def __init__(self, source: str, filename: str = "source.aut", consts: dict[str, Any] | None = None) -> None:
        self.ast = ProgramAST()
        self._consts: dict[str, Any] = {
            "TRUE": True,
            "FALSE": False,
            "ON": True,
            "OFF": False,
            "PI": math.pi,
            "NIL": None,
            "XAXIS": 0, "YAXIS": 1, "ZAXIS": 2, "UAXIS": 3, "VAXIS": 4, "WAXIS": 5,
            "RAXIS": 6, "SAXIS": 7, "TAXIS": 8, "OAXIS": 9, "PAXIS": 10, "QAXIS": 11,
            "LAXIS": 12, "MAXIS": 13, "NAXIS": 14, "IAXIS": 15,
            # Douloi TPlate drawing colors (matching DOULOI_DRAW_COLORS)
            "BLACK": 0, "RED": 1, "GREEN": 2, "BLUE": 3, "YELLOW": 4,
            "MAGENTA": 5, "CYAN": 6, "WHITE": 7, "TRANSPARENT": 8,
            # Douloi TPlate line styles
            "SOLID": 0, "DASH": 1, "DOT": 2, "DASHDOT": 3, "DASHDOTDOT": 4, "NONE": 5,
        }
        if consts:
            for k, v in consts.items():
                self._consts[k.upper()] = v
        self.lexer = DouloiLexer(
            source,
            filename=filename,
            symbol_lookup=self._lookup_cond_sym,
        )

    def _lookup_cond_sym(self, name: str) -> tuple[bool, Any]:
        key = name.upper()
        if key in self._consts:
            return True, self._consts[key]
        return False, None

    def _peek(self) -> Token:
        return self.lexer.peek()

    def _next(self) -> Token:
        return self.lexer.next()

    def _try(self, kind: str) -> Token | None:
        if self._peek().kind == kind:
            return self._next()
        return None

    def _match(self, kind: str) -> Token:
        t = self._peek()
        if t.kind != kind:
            raise SyntaxError(f"{t.filename}:{t.line}:{t.col}: Expected {kind}, got {t.kind} ({t.text!r})")
        return self._next()

    def _expect_ident(self) -> str:
        t = self._peek()
        if t.kind in ("IDENT", "STRING", "ABS", "ROUND", "TRUNC", "SQRT", "WRITE", "WRITELN", "READ", "READLN"):
            return self._next().text
        raise SyntaxError(f"{t.filename}:{t.line}:{t.col}: Expected identifier, got {t.kind} ({t.text!r})")

    def parse(self) -> ProgramAST:
        while self._peek().kind != "EOF":
            k = self._peek().kind
            if k == ";":
                self._next()
            elif k in ("PUBLIC", "STATIC"):
                self._next()
            elif k == "CONST":
                name, val = self._parse_const_decl()
                self.ast.consts[name.upper()] = val
                self._consts[name.upper()] = val
            elif k == "TYPE":
                name, ts = self._parse_type_decl()
                self.ast.types[name.upper()] = ts
            elif k == "VAR":
                for vd in self._parse_var_decl(require_var=True):
                    self.ast.vars.append(vd)
            elif k in ("PROCEDURE", "FUNCTION"):
                pd = self._parse_proc_or_func(enclosing_obj=None)
                qkey = ".".join(pd.qualified_path).upper()
                if pd.body is not None or qkey not in self.ast.procs:
                    self.ast.procs[qkey] = pd
            else:
                # Skip unexpected top-level token safely
                self._next()
        return self.ast

    def _parse_const_decl(self) -> tuple[str, Any]:
        self._match("CONST")
        name = self._expect_ident()
        self._match("=")
        expr = self._parse_expr()
        self._try(";")
        val = self._eval_const_ast(expr)
        return name, val

    def _eval_const_ast(self, expr: Any) -> Any:
        if isinstance(expr, LiteralExpr):
            return expr.value
        if isinstance(expr, IdentExpr):
            u = expr.name.upper()
            return self._consts.get(u, 0)
        if isinstance(expr, UnaryExpr):
            v = self._eval_const_ast(expr.operand)
            if expr.op == "-":
                return -v
            if expr.op == "+":
                return +v
            if expr.op == "NOT":
                return (not v) if isinstance(v, bool) else (~int(v))
            return v
        if isinstance(expr, BinaryExpr):
            lv = self._eval_const_ast(expr.left)
            rv = self._eval_const_ast(expr.right)
            op = expr.op
            if op == "+": return lv + rv
            if op == "-": return lv - rv
            if op == "*": return lv * rv
            if op == "/": return lv / rv if rv else 0.0
            if op == "DIV": return int(lv) // int(rv) if int(rv) else 0
            if op == "MOD": return int(lv) % int(rv) if int(rv) else 0
            if op == "AND": return (lv and rv) if isinstance(lv, bool) else (int(lv) & int(rv))
            if op == "OR": return (lv or rv) if isinstance(lv, bool) else (int(lv) | int(rv))
            if op == "XOR": return (lv ^ rv) if isinstance(lv, bool) else (int(lv) ^ int(rv))
            if op == "=": return lv == rv
            if op == "<>": return lv != rv
            if op == "<": return lv < rv
            if op == "<=": return lv <= rv
            if op == ">": return lv > rv
            if op == ">=": return lv >= rv
        return 0

    def _parse_type_decl(self) -> tuple[str, TypeSpec]:
        self._match("TYPE")
        name = self._expect_ident()
        self._match("=")
        ts = self._parse_type_spec(type_name=name)
        self._try(";")
        return name, ts

    def _parse_type_spec(self, type_name: str = "") -> TypeSpec:
        t = self._peek()
        if t.kind == "^":
            self._next()
            target = self._expect_ident()
            return TypeSpec(kind="pointer", name=type_name or f"^{target}")
        if t.kind == "STRING":
            self._next()
            max_len = 100
            if self._try("["):
                cap = self._eval_const_ast(self._parse_expr())
                self._match("]")
                max_len = int(cap)
            return TypeSpec(kind="string", name=type_name or f"STRING[{max_len}]", max_len=max_len)
        if t.kind == "ARRAY":
            self._next()
            self._match("[")
            dims: list[tuple[int, int]] = []
            while True:
                lo = int(self._eval_const_ast(self._parse_expr()))
                self._match("..")
                hi = int(self._eval_const_ast(self._parse_expr()))
                dims.append((lo, hi))
                if not self._try(","):
                    break
            self._match("]")
            self._match("OF")
            elem = self._parse_type_spec()
            cur = elem
            for lo, hi in reversed(dims):
                cur = TypeSpec(kind="array", name=type_name or f"ARRAY[{lo}..{hi}]", lower=lo, upper=hi, elem_type=cur)
            return cur
        if t.kind == "RECORD":
            self._next()
            rec = TypeSpec(kind="record", name=type_name or "RECORD")
            while self._peek().kind not in ("END", "EOF"):
                if self._try(";"):
                    continue
                self._try("VAR")
                names = [self._expect_ident()]
                while self._try(","):
                    names.append(self._expect_ident())
                self._match(":")
                ft = self._parse_type_spec()
                self._try(";")
                for nm in names:
                    rec.fields.append((nm, ft, False))
            self._match("END")
            return rec
        if t.kind == "OBJECT":
            return self._parse_object_type(type_name)
        if t.kind == "IDENT":
            nm = self._next().text
            while self._try("."):
                nm += "." + self._expect_ident()
            u = nm.upper()
            if u in ("INTEGER", "SMALLINT", "WORD", "BYTE", "LONGINT", "QUADINT", "SINGLE", "DOUBLE", "NUMBER", "BOOLEAN", "POINTER"):
                return TypeSpec(kind="primitive", name=u)
            return TypeSpec(kind="alias", name=nm)
        raise SyntaxError(f"{t.filename}:{t.line}:{t.col}: Expected type spec, got {t.kind} ({t.text!r})")

    def _parse_object_type(self, type_name: str) -> TypeSpec:
        self._match("OBJECT")
        parent_name: str | None = None
        if self._try("("):
            parent_name = self._expect_ident()
            self._match(")")
        obj = TypeSpec(kind="object", name=type_name or "OBJECT", parent_name=parent_name)
        while self._peek().kind not in ("END", "EOF"):
            k = self._peek().kind
            if k == ";":
                self._next()
            elif k in ("PUBLIC", "STATIC"):
                self._next()
            elif k == "CONST":
                cn, cv = self._parse_const_decl()
                obj.consts[cn.upper()] = cv
                self._consts[cn.upper()] = cv
            elif k == "TYPE":
                tn, ts = self._parse_type_decl()
                obj.types[tn.upper()] = ts
                # Also register globally so nested types like TBooleanUIElement resolve easily
                self.ast.types[tn.upper()] = ts
            elif k == "VAR":
                for vd in self._parse_var_decl(require_var=True):
                    obj.fields.append((vd.name, vd.type_spec, vd.is_static))
            elif k in ("PROCEDURE", "FUNCTION"):
                pd = self._parse_proc_or_func(enclosing_obj=obj)
                obj.methods[pd.name.upper()] = pd
            elif k == "IDENT":
                for vd in self._parse_var_decl(require_var=False):
                    obj.fields.append((vd.name, vd.type_spec, vd.is_static))
            else:
                raise SyntaxError(f"{self._peek().filename}:{self._peek().line}:{self._peek().col}: Unexpected {k} in OBJECT")
        self._match("END")
        return obj

    def _parse_var_decl(self, require_var: bool) -> list[VarDeclNode]:
        if require_var:
            self._match("VAR")
        names = [self._expect_ident()]
        while self._try(","):
            names.append(self._expect_ident())
        self._match(":")
        ts = self._parse_type_spec(type_name=names[0] if len(names) == 1 else "")
        if self._peek().kind == "IDENT" and self._peek().text.upper() == "ABSOLUTE":
            self._next()
            self._parse_expr()
        self._try(";")
        is_static = False
        while self._peek().kind in ("STATIC", "PUBLIC") or (
            self._peek().kind == "IDENT" and self._peek().text.upper() == "ABSOLUTE"
        ):
            tk = self._next()
            if tk.kind == "STATIC":
                is_static = True
            elif tk.kind == "IDENT":
                self._parse_expr()
            self._try(";")
        return [VarDeclNode(name=nm, type_spec=ts, is_static=is_static) for nm in names]

    def _parse_proc_or_func(self, enclosing_obj: TypeSpec | None) -> ProcDecl:
        is_func = self._next().kind == "FUNCTION"
        path = [self._expect_ident()]
        while self._try("."):
            path.append(self._expect_ident())
        params: list[ParamDecl] = []
        if self._try("("):
            if self._peek().kind != ")":
                while True:
                    is_var = self._try("VAR") is not None
                    pnames = [self._expect_ident()]
                    while self._try(","):
                        pnames.append(self._expect_ident())
                    self._match(":")
                    pt = self._parse_type_spec()
                    for pn in pnames:
                        params.append(ParamDecl(name=pn, type_spec=pt, is_var=is_var))
                    if not self._try(";"):
                        break
            self._match(")")
        ret_t: TypeSpec | None = None
        if is_func:
            self._match(":")
            ret_t = self._parse_type_spec()
        self._try(";")
        while self._try(";"):
            pass

        is_forward = False
        is_external = False
        while self._peek().kind in ("FORWARD", "EXTERNAL", "INTERRUPT", "LINKTO", "PUBLIC"):
            mk = self._next().kind
            if mk == "FORWARD":
                is_forward = True
            elif mk == "EXTERNAL":
                is_external = True
                if self._peek().kind in ("INT", "STRING", "IDENT"):
                    self._next()
            elif mk == "LINKTO":
                if self._peek().kind in ("INT", "STRING", "IDENT"):
                    self._next()
            self._try(";")

        pd = ProcDecl(
            name=path[-1],
            qualified_path=path,
            is_func=is_func,
            params=params,
            return_type=ret_t,
            owner_type_name=enclosing_obj.name if enclosing_obj else None,
        )
        if is_forward or is_external:
            return pd

        while self._peek().kind in ("CONST", "TYPE", "VAR"):
            k = self._peek().kind
            if k == "CONST":
                cn, cv = self._parse_const_decl()
                pd.local_consts[cn.upper()] = cv
            elif k == "TYPE":
                tn, ts = self._parse_type_decl()
                pd.local_types[tn.upper()] = ts
            elif k == "VAR":
                pd.local_vars.extend(self._parse_var_decl(require_var=True))

        pd.body = self._parse_block()
        self._try(";")
        return pd

    # --- Statements ---

    def _parse_block(self) -> BlockStmt:
        self._match("BEGIN")
        stmts: list[Any] = []
        while self._peek().kind not in ("END", "EOF"):
            if self._try(";"):
                continue
            stmts.append(self._parse_stmt())
            self._try(";")
        self._match("END")
        return BlockStmt(stmts)

    def _parse_stmt(self) -> Any:
        k = self._peek().kind
        if k == "BEGIN":
            return self._parse_block()
        if k == "IF":
            self._next()
            cond = self._parse_expr()
            self._match("THEN")
            then_s = self._parse_stmt()
            else_s = None
            if self._try("ELSE"):
                else_s = self._parse_stmt()
            return IfStmt(cond, then_s, else_s)
        if k == "WHILE":
            self._next()
            cond = self._parse_expr()
            self._match("DO")
            body = self._parse_stmt()
            return WhileStmt(cond, body)
        if k == "REPEAT":
            self._next()
            stmts: list[Any] = []
            while self._peek().kind not in ("UNTIL", "EOF"):
                if self._try(";"):
                    continue
                stmts.append(self._parse_stmt())
                self._try(";")
            self._match("UNTIL")
            cond = self._parse_expr()
            return RepeatStmt(stmts, cond)
        if k == "FOR":
            self._next()
            vname = self._expect_ident()
            if not self._try(":="):
                self._match("=")
            start_e = self._parse_expr()
            downto = False
            if self._try("DOWNTO"):
                downto = True
            else:
                self._match("TO")
            end_e = self._parse_expr()
            self._match("DO")
            body = self._parse_stmt()
            return ForStmt(vname, start_e, end_e, downto, body)
        if k == "LOOP":
            self._next()
            cnt = self._parse_expr()
            self._match("DO")
            body = self._parse_stmt()
            return LoopStmt(cnt, body)
        if k == "TRY":
            self._next()
            try_s = self._parse_stmt()
            self._try(";")
            self._match("RECOVER")
            rec_s = self._parse_stmt()
            return TryRecoverStmt(try_s, rec_s)
        if k == "EXIT":
            self._next()
            return ExitStmt()
        if k == "IDENT" and self._peek().text.upper() == "CASE":
            return self._parse_case_stmt()
        if k in ("END", "ELSE", "UNTIL", "RECOVER", ";"):
            return BlockStmt([])

        # Assignment or procedure call
        lhs = self._parse_designator()
        if self._peek().kind in (":=", "="):
            self._next()
            rhs = self._parse_expr()
            return AssignStmt(lhs, rhs)
        return CallStmt(lhs)

    def _parse_case_stmt(self) -> CaseStmt:
        self._next()  # CASE
        expr = self._parse_expr()
        self._match("OF")
        branches: list[tuple[list[tuple[Any, Any | None]], Any]] = []
        else_stmt: Any | None = None
        while self._peek().kind not in ("END", "EOF"):
            if self._try(";"):
                continue
            if self._try("ELSE"):
                else_stmt = self._parse_stmt()
                self._try(";")
                break
            labels: list[tuple[Any, Any | None]] = []
            while True:
                lo = self._parse_expr()
                hi = self._parse_expr() if self._try("..") else None
                labels.append((lo, hi))
                if not self._try(","):
                    break
            self._match(":")
            stmt = self._parse_stmt()
            self._try(";")
            branches.append((labels, stmt))
        self._match("END")
        return CaseStmt(expr, branches, else_stmt)

    # --- Expressions ---

    def _parse_expr(self) -> Any:
        left = self._parse_simple_expr()
        while self._peek().kind in ("=", "<>", "<", "<=", ">", ">="):
            op = self._next().kind
            right = self._parse_simple_expr()
            left = BinaryExpr(op, left, right)
        return left

    def _parse_simple_expr(self) -> Any:
        left = self._parse_term()
        while self._peek().kind in ("+", "-", "OR", "XOR"):
            op = self._next().kind
            right = self._parse_term()
            left = BinaryExpr(op, left, right)
        return left

    def _parse_term(self) -> Any:
        left = self._parse_factor()
        while self._peek().kind in ("*", "/", "DIV", "MOD", "AND") or (
            self._peek().kind == "IDENT" and self._peek().text.upper() in ("SHL", "SHR")
        ):
            t = self._next()
            op = t.text.upper() if t.kind == "IDENT" else t.kind
            right = self._parse_factor()
            left = BinaryExpr(op, left, right)
        return left

    def _parse_factor(self) -> Any:
        t = self._peek()
        k = t.kind
        if k == "INT":
            self._next()
            return LiteralExpr(int(t.value))
        if k == "FLOAT":
            self._next()
            return LiteralExpr(float(t.value))
        if k == "STRING":
            self._next()
            return LiteralExpr(str(t.value))
        if k == "NULL":
            self._next()
            return LiteralExpr(None)
        if k in ("+", "-", "NOT"):
            self._next()
            return UnaryExpr(k, self._parse_factor())
        if k == "(":
            self._next()
            e = self._parse_expr()
            self._match(")")
            return e
        if k == "TASKADDR":
            self._next()
            self._match("(")
            inner = self._parse_designator(allow_call=False)
            self._match(")")
            return TaskAddrExpr(inner)
        if k == "ADDR":
            self._next()
            self._match("(")
            inner = self._parse_designator(allow_call=False)
            self._match(")")
            return AddrExpr(inner)
        if k == "SIZEOF":
            self._next()
            self._match("(")
            self._parse_expr()
            self._match(")")
            return LiteralExpr(4)
        if k in ("ABS", "ROUND", "TRUNC", "SQRT", "HIGHINTEGER", "HIGHSMALLINT", "LOWINTEGER", "LOWSMALLINT", "HIGHLONGINT", "LOWLONGINT"):
            fn = self._next().kind
            self._match("(")
            arg = self._parse_expr()
            self._match(")")
            return CallExpr(IdentExpr(fn), [arg])
        if k in ("IDENT", "WRITE", "WRITELN", "READ", "READLN"):
            return self._parse_designator(allow_call=True)
        raise SyntaxError(f"{t.filename}:{t.line}:{t.col}: Unexpected token {k} ({t.text!r}) in expression")

    def _parse_designator(self, allow_call: bool = True) -> Any:
        node: Any = IdentExpr(self._expect_ident())
        while True:
            k = self._peek().kind
            if k == ".":
                self._next()
                node = MemberExpr(node, self._expect_ident())
            elif k == "[":
                self._next()
                idxs: list[Any] = []
                while True:
                    idxs.append(self._parse_expr())
                    if not self._try(","):
                        break
                self._match("]")
                node = IndexExpr(node, idxs)
            elif k == "^":
                self._next()
                node = DerefExpr(node)
            elif k == "(" and allow_call:
                self._next()
                args: list[Any] = []
                if self._peek().kind != ")":
                    while True:
                        args.append(self._parse_expr())
                        if not self._try(","):
                            break
                self._match(")")
                node = CallExpr(node, args)
            else:
                break
        return node


