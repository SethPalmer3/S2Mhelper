"""Douloi Pascal Lexer & Preprocessor matching MotionLib32.dll Unit 186.

Handles:
- All 55 Douloi Pascal keywords (case-insensitive)
- Decimal integers, hex literals ($xxxx), single/double floats, '...' and "..." strings
- Comments: { ... }, (* ... *), // ...
- Preprocessor directives:
    {$IFDEF sym}, {$IFNDEF sym}, {$IF expr}, {$ELSE}, {$ENDIF}
    {$I filename} / {$INCLUDE filename} (with automatic .enc decryption)
    {$E+} / {$E-} (encrypted hex blocks)
    {$C capacity}, {$F addr cap} / {$F RETURN}, {$T+} / {$T-}, {$Q id}, {$P name}, {$A ...}, {$Z ...}, {$D ...}
- Tolerates the missing-brace quirk `{$ELSE` present on line 21 of For_Cub/standard.inc.
"""
from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .enc import decrypt_enc_source


KEYWORDS: frozenset[str] = frozenset({
    "ADDR", "ABS", "AND", "ARRAY", "BEGIN", "CONST", "DOWNTO", "DO", "DIV",
    "END", "ENDIF", "ELSE", "EXIT", "EXTERNAL", "FORWARD", "FUNCTION", "FOR",
    "IF", "HIGHINTEGER", "HIGHSMALLINT", "HIGHLONGINT", "INTERRUPT", "LINKTO",
    "LOWLONGINT", "LOWINTEGER", "LOWSMALLINT", "MOD", "LOOP", "PROCEDURE", "OR",
    "OBJECT", "OF", "NOT", "PUBLIC", "NULL", "READ", "READLN", "REPEAT", "RECORD",
    "RECOVER", "ROUND", "SQRT", "STATIC", "STRING", "SIZEOF", "TASKADDR", "TRUNC",
    "THEN", "TO", "TYPE", "TRY", "VAR", "UNTIL", "WHILE", "WRITE", "WRITELN", "XOR",
})


@dataclass
class Token:
    kind: str       # Keyword name (UPPER), "IDENT", "INT", "FLOAT", "STRING", operator/punct, "DIRECTIVE", "EOF"
    value: object
    text: str
    filename: str
    line: int
    col: int


class LexError(Exception):
    def __init__(self, message: str, filename: str, line: int, col: int) -> None:
        super().__init__(f"{filename}:{line}:{col}: {message}")
        self.message = message
        self.filename = filename
        self.line = line
        self.col = col


@dataclass
class _SourceFrame:
    filename: str
    text: str
    pos: int = 0
    line: int = 1
    col: int = 1
    base_dir: Path | None = None


class DouloiLexer:
    """Streaming lexer with live preprocessor evaluation against the compiler's symbol table."""

    def __init__(
        self,
        source: str,
        filename: str = "<input>",
        search_dirs: list[Path] | None = None,
        symbol_lookup: Callable[[str], tuple[bool, object]] | None = None,
        on_directive: Callable[[str, str], None] | None = None,
    ) -> None:
        self.search_dirs: list[Path] = list(search_dirs or [])
        self.symbol_lookup = symbol_lookup or (lambda _name: (False, None))
        self.on_directive = on_directive
        self._stack: list[_SourceFrame] = []
        # Conditional compilation stack: list of (parent_active, this_branch_active, seen_else)
        self._cond_stack: list[list[bool]] = []
        self._peeked: Token | None = None
        self.push_source(source, filename)

    @property
    def active(self) -> bool:
        return all(entry[1] for entry in self._cond_stack)

    def push_source(self, source: str, filename: str, base_dir: Path | None = None) -> None:
        if "{$E+}" in source or "{$e+}" in source:
            source = decrypt_enc_source(source)
        self._stack.append(_SourceFrame(filename=filename, text=source, base_dir=base_dir))

    def push_file(self, path: Path) -> None:
        raw = path.read_text(encoding="latin-1")
        self.push_source(raw, str(path), base_dir=path.parent)

    def _resolve_include(self, inc_name: str) -> Path:
        inc_name = inc_name.strip().strip("'\"")
        candidates: list[Path] = []
        p = Path(inc_name)
        if p.is_absolute():
            candidates.append(p)
        else:
            if self._stack and self._stack[-1].base_dir:
                candidates.append(self._stack[-1].base_dir / inc_name)
            for d in self.search_dirs:
                candidates.append(d / inc_name)
            candidates.append(Path.cwd() / inc_name)
        for c in candidates:
            if c.is_file():
                return c
        frame = self._stack[-1] if self._stack else _SourceFrame("<eof>", "")
        raise LexError(f"Unable to open include file {inc_name!r}", frame.filename, frame.line, frame.col)

    def _cur(self) -> _SourceFrame | None:
        while self._stack and self._stack[-1].pos >= len(self._stack[-1].text):
            self._stack.pop()
        return self._stack[-1] if self._stack else None

    def _getc(self) -> str | None:
        f = self._cur()
        if f is None:
            return None
        ch = f.text[f.pos]
        f.pos += 1
        if ch == "\n":
            f.line += 1
            f.col = 1
        else:
            f.col += 1
        return ch

    def _peekc(self, offset: int = 0) -> str:
        f = self._cur()
        if f is None or f.pos + offset >= len(f.text):
            return ""
        return f.text[f.pos + offset]

    def peek(self) -> Token:
        if self._peeked is None:
            self._peeked = self._next_token()
        return self._peeked

    def next(self) -> Token:
        tok = self.peek()
        self._peeked = None
        return tok

    def _eval_if_expr(self, expr: str) -> bool:
        """Evaluate {$IF <sym> [<op> <val>] [AND/OR ...]} matching 0x0060bb68."""
        expr = expr.strip()
        if not expr:
            return False
        # Split on top-level OR / AND (case-insensitive)
        parts_or = self._split_logic(expr, "OR")
        if len(parts_or) > 1:
            return any(self._eval_if_expr(p) for p in parts_or)
        parts_and = self._split_logic(expr, "AND")
        if len(parts_and) > 1:
            return all(self._eval_if_expr(p) for p in parts_and)

        # Comparison operators: <=, >=, <>, =, <, >
        for op in ("<=", ">=", "<>", "=", "<", ">"):
            if op in expr:
                lhs, rhs = expr.split(op, 1)
                lv = self._eval_cond_atom(lhs.strip())
                rv = self._eval_cond_atom(rhs.strip())
                if lv is None or rv is None:
                    return False
                if op == "=":
                    return lv == rv
                if op == "<>":
                    return lv != rv
                if op == "<":
                    return lv < rv
                if op == "<=":
                    return lv <= rv
                if op == ">":
                    return lv > rv
                if op == ">=":
                    return lv >= rv
        # Bare symbol truthiness
        val = self._eval_cond_atom(expr)
        return bool(val) if val is not None else False

    @staticmethod
    def _split_logic(expr: str, kw: str) -> list[str]:
        tokens = expr.split()
        out: list[str] = []
        cur: list[str] = []
        for t in tokens:
            if t.upper() == kw:
                out.append(" ".join(cur))
                cur = []
            else:
                cur.append(t)
        out.append(" ".join(cur))
        return out

    def _eval_cond_atom(self, atom: str) -> int | float | None:
        if not atom:
            return None
        u = atom.upper()
        if u == "TRUE":
            return 1
        if u == "FALSE":
            return 0
        if atom.startswith("$"):
            try:
                return int(atom[1:], 16)
            except ValueError:
                return None
        try:
            return int(atom)
        except ValueError:
            pass
        try:
            return float(atom)
        except ValueError:
            pass
        found, val = self.symbol_lookup(atom)
        if not found:
            return None
        if isinstance(val, bool):
            return 1 if val else 0
        if isinstance(val, (int, float)):
            return val
        return 1

    def _handle_directive(self, body: str, frame: _SourceFrame, line: int, col: int) -> None:
        body = body.strip()
        if not body:
            return
        upper = body.upper()

        # Conditional compilation directives are ALWAYS processed even inside inactive branches
        # Matches MotionLib32.dll @ 0x0060c3ec: IF + optional N + skip to space (handles {$IFDEF}, {$IFNDEF}, and typo {$IFNFDEF}!)
        if upper.startswith("IF ") or upper == "IF":
            expr = body[2:].strip()
            parent_ok = self.active
            val = self._eval_if_expr(expr) if parent_ok else False
            self._cond_stack.append([parent_ok, parent_ok and val, False])
            return
        if upper.startswith("IF") and len(upper) > 2:
            negate = upper[2] == "N"
            parts = body.split(None, 1)
            sym = parts[1].strip() if len(parts) > 1 else ""
            parent_ok = self.active
            defined, _ = self.symbol_lookup(sym)
            cond = (not defined) if negate else defined
            self._cond_stack.append([parent_ok, parent_ok and cond, False])
            return
        if upper == "ELSE" or upper.startswith("ELSE ") or upper.startswith("ELSE\r") or upper.startswith("ELSE\n"):
            if not self._cond_stack:
                raise LexError("Else conditional compiling directive not expected", frame.filename, line, col)
            entry = self._cond_stack[-1]
            if entry[2]:
                raise LexError("Duplicate {$ELSE} directive", frame.filename, line, col)
            entry[2] = True
            entry[1] = entry[0] and (not entry[1])
            return
        if upper == "ENDIF":
            if not self._cond_stack:
                raise LexError("Conditional define underflow", frame.filename, line, col)
            self._cond_stack.pop()
            return

        if not self.active:
            return

        # Active non-conditional directives
        if upper.startswith("I ") or upper.startswith("INCLUDE "):
            inc_file = body.split(None, 1)[1].strip()
            inc_path = self._resolve_include(inc_file)
            self.push_file(inc_path)
            return

        # Notify compiler for {$C ...}, {$F ...}, {$T+/-}, {$Q ...}, {$P ...}, {$A ...}, {$Z ...}, {$D ...}
        parts = body.split(None, 1)
        d_cmd = parts[0].upper()
        d_arg = parts[1].strip() if len(parts) > 1 else ""
        if self.on_directive is not None:
            self.on_directive(d_cmd, d_arg)

    def _read_brace_comment_or_directive(self) -> None:
        frame = self._cur()
        assert frame is not None
        start_line, start_col = frame.line, frame.col
        # Consume '{'
        self._getc()
        if self._peekc() == "$":
            self._getc()  # consume '$'
            chars: list[str] = []
            while True:
                ch = self._getc()
                if ch is None:
                    raise LexError("Unterminated compiler directive", frame.filename, start_line, start_col)
                if ch == "}":
                    break
                # Handle missing '}' on {$ELSE followed by newline & another {$...} (e.g. For_Cub/standard.inc L21!)
                if ch in ("\r", "\n"):
                    cur_txt = "".join(chars).strip().upper()
                    if cur_txt in ("ELSE", "ENDIF"):
                        break
                chars.append(ch)
            self._handle_directive("".join(chars), frame, start_line, start_col)
        else:
            # Regular { ... } comment
            while True:
                ch = self._getc()
                if ch is None or ch == "}":
                    break

    def _next_token(self) -> Token:
        while True:
            f = self._cur()
            if f is None:
                if self._cond_stack:
                    raise LexError("Conditional Defines are not balanced", "<eof>", 0, 0)
                return Token("EOF", None, "", "<eof>", 0, 0)

            ch = self._peekc()
            if not ch:
                continue

            # Whitespace
            if ch in (" ", "\t", "\r", "\n", "\x0c", "\x1a"):
                self._getc()
                continue

            # Brace comment or compiler directive {$...}
            if ch == "{":
                self._read_brace_comment_or_directive()
                continue

            # (* ... *) comment
            if ch == "(" and self._peekc(1) == "*":
                self._getc()
                self._getc()
                while True:
                    c = self._getc()
                    if c is None:
                        break
                    if c == "*" and self._peekc() == ")":
                        self._getc()
                        break
                continue

            # // line comment
            if ch == "/" and self._peekc(1) == "/":
                while True:
                    c = self._getc()
                    if c is None or c == "\n":
                        break
                continue

            # If currently inside a false {$IF...} branch, skip everything except directives/comments
            if not self.active:
                self._getc()
                continue

            line, col, fname = f.line, f.col, f.filename

            # Identifiers and keywords
            if ch.isalpha() or ch == "_":
                buf = [self._getc()]
                while True:
                    c = self._peekc()
                    if c and (c.isalnum() or c == "_"):
                        buf.append(self._getc())
                    else:
                        break
                text = "".join(buf)
                u = text.upper()
                if u in KEYWORDS:
                    return Token(u, u, text, fname, line, col)
                return Token("IDENT", text, text, fname, line, col)

            # Hex integer literal: $xxxx
            if ch == "$":
                self._getc()
                buf = []
                while True:
                    c = self._peekc()
                    if c and c in "0123456789abcdefABCDEF":
                        buf.append(self._getc())
                    else:
                        break
                if not buf:
                    raise LexError("Expected hex digits after '$'", fname, line, col)
                text = "$" + "".join(buf)
                val = int("".join(buf), 16)
                # Keep 32-bit unsigned value (negative if bit 31 set only when converted to signed)
                return Token("INT", val, text, fname, line, col)

            # Numeric literal (integer or float)
            if ch.isdigit():
                buf = [self._getc()]
                is_float = False
                while self._peekc().isdigit():
                    buf.append(self._getc())
                if self._peekc() == "." and self._peekc(1) != ".":
                    is_float = True
                    buf.append(self._getc())
                    while self._peekc().isdigit():
                        buf.append(self._getc())
                if self._peekc() in ("e", "E"):
                    is_float = True
                    buf.append(self._getc())
                    if self._peekc() in ("+", "-"):
                        buf.append(self._getc())
                    while self._peekc().isdigit():
                        buf.append(self._getc())
                text = "".join(buf)
                if is_float:
                    return Token("FLOAT", float(text), text, fname, line, col)
                return Token("INT", int(text), text, fname, line, col)

            # String literals: '...' or "..."
            if ch in ("'", '"'):
                quote = self._getc()
                buf = []
                while True:
                    c = self._getc()
                    if c is None:
                        raise LexError("Unterminated string literal", fname, line, col)
                    if c == quote:
                        if self._peekc() == quote:
                            buf.append(self._getc())
                            continue
                        break
                    buf.append(c)
                text = "".join(buf)
                return Token("STRING", text, f"{quote}{text}{quote}", fname, line, col)

            # Two-character operators
            c2 = ch + self._peekc(1)
            if c2 in (":=", "<>", "<=", ">=", "..", "++", "+=", "-=", "*=", "/="):
                self._getc()
                self._getc()
                return Token(c2, c2, c2, fname, line, col)

            # Single-character operators and punctuation
            if ch in "+-*/=<>.,;:()[]^@&":
                self._getc()
                return Token(ch, ch, ch, fname, line, col)

            raise LexError(f"Unexpected character {ch!r}", fname, line, col)
