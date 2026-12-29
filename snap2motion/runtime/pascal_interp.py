"""Compact Douloi Object-Based Pascal interpreter for cooperative offline execution.

Executes raw Pascal procedures (from `.DSM` imports or `attach_pascal_procedure(...)`)
inside `ProjectRuntime` / `TaskScheduler` right alongside Python procedures.
"""
from __future__ import annotations

import math
import re
from typing import Any

from ..models import EscapeError
from .scheduler import abort_task, begin_task, delay, escape, escape_code, task_present, yield_task


class PascalRuntimeError(RuntimeError):
    """Raised when an inline Douloi Pascal procedure cannot be parsed or executed."""


class _ExitProcedure(Exception):
    pass


# ---------------------------------------------------------------------------
# Lexer
# ---------------------------------------------------------------------------

_TOKEN_RE = re.compile(
    r"""
    (?P<ws>\s+)
    |(?P<bcmt>\{[^}]*\})
    |(?P<lcmt>//[^\n]*)
    |(?P<hex>\$[0-9A-Fa-f]+)
    |(?P<str>'(?:''|[^'])*')
    |(?P<num>\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)
    |(?P<op>:=|<>|<=|>=|\+=|-=|\*=|/=|\.\.|[+\-*/=<>(),.;:\[\]^])
    |(?P<id>[A-Za-z_][A-Za-z0-9_]*)
    """,
    re.VERBOSE,
)


def _tokenize_pascal(source: str) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    for match in _TOKEN_RE.finditer(source):
        kind = match.lastgroup
        text = match.group(0)
        if kind in ("ws", "bcmt", "lcmt"):
            continue
        if kind == "hex":
            tokens.append(("NUM", str(int(text[1:], 16))))
        elif kind == "num":
            tokens.append(("NUM", text))
        elif kind == "str":
            tokens.append(("STR", text[1:-1].replace("''", "'")))
        elif kind == "id":
            tokens.append(("ID", text))
        elif kind == "op":
            tokens.append(("OP", text))
    tokens.append(("EOF", ""))
    return tokens


# ---------------------------------------------------------------------------
# Lightweight Interpreter
# ---------------------------------------------------------------------------

class _TokenCursor:
    def __init__(self, tokens: list[tuple[str, str]]) -> None:
        self.tokens = tokens
        self.pos = 0

    def peek(self) -> tuple[str, str]:
        return self.tokens[self.pos]

    def advance(self) -> tuple[str, str]:
        tok = self.tokens[self.pos]
        if self.pos < len(self.tokens) - 1:
            self.pos += 1
        return tok

    def match_upper(self, word: str) -> bool:
        kind, text = self.peek()
        if kind in ("ID", "OP") and text.upper() == word.upper():
            self.advance()
            return True
        return False

    def match_op(self, op: str) -> bool:
        kind, text = self.peek()
        if kind == "OP" and text == op:
            self.advance()
            return True
        return False

    def save(self) -> int:
        return self.pos

    def restore(self, pos: int) -> None:
        self.pos = pos


class PascalInterpreter:
    """Interprets a single Douloi Pascal procedure against a live `ProjectRuntime`."""

    def __init__(self, runtime: Any) -> None:
        self.runtime = runtime

    def run(self, source_code: str, owner_path: str = "", args: list[Any] | None = None) -> Any:
        tokens = _tokenize_pascal(source_code)
        cursor = _TokenCursor(tokens)
        locals_map: dict[str, Any] = {}
        proc_name = ""

        # Parse optional `procedure Name(params); var ...; begin ... end;` header
        if cursor.match_upper("PROCEDURE") or cursor.match_upper("FUNCTION"):
            _, proc_name = cursor.advance()
            while cursor.match_op("."):
                _, proc_name = cursor.advance()
            param_names: list[str] = []
            if cursor.match_op("("):
                while not cursor.match_op(")") and cursor.peek()[0] != "EOF":
                    cursor.match_upper("VAR")
                    names_group: list[str] = []
                    while cursor.peek()[0] == "ID":
                        names_group.append(cursor.advance()[1].upper())
                        if not cursor.match_op(","):
                            break
                    if cursor.match_op(":"):
                        while cursor.peek()[1] not in (";", ")") and cursor.peek()[0] != "EOF":
                            cursor.advance()
                    param_names.extend(names_group)
                    cursor.match_op(";")
            if cursor.match_op(":"):
                cursor.advance()
            cursor.match_op(";")
            if args:
                for name, val in zip(param_names, args):
                    locals_map[name] = val
            if proc_name:
                locals_map[proc_name.upper()] = 0
                locals_map["RESULT"] = 0

        # Skip local var/const/type declarations before BEGIN
        while cursor.peek()[0] != "EOF" and cursor.peek()[1].upper() != "BEGIN":
            if cursor.match_upper("VAR") or cursor.match_upper("STATIC"):
                cursor.match_upper("VAR")
                names_group = []
                while cursor.peek()[0] == "ID":
                    names_group.append(cursor.advance()[1].upper())
                    if not cursor.match_op(","):
                        break
                if cursor.match_op(":"):
                    type_name = cursor.advance()[1].upper()
                    default_val: Any = False if type_name == "BOOLEAN" else "" if type_name.startswith("STRING") else 0
                    for name in names_group:
                        locals_map.setdefault(name, default_val)
                while cursor.peek()[1] != ";" and cursor.peek()[1].upper() != "BEGIN" and cursor.peek()[0] != "EOF":
                    cursor.advance()
                cursor.match_op(";")
            else:
                cursor.advance()

        try:
            self._exec_stmt(cursor, locals_map, owner_path)
        except _ExitProcedure:
            pass
        return locals_map.get("RESULT", locals_map.get(proc_name.upper(), None))

    def _resolve_dotted(self, parts: list[str], locals_map: dict[str, Any], owner_path: str) -> tuple[str, Any]:
        """Resolve a dotted identifier path into `(kind, value_or_path)`."""
        upper_first = parts[0].upper()
        if len(parts) == 1 and upper_first in locals_map:
            return "local", upper_first

        full_candidate = ".".join(parts)
        owner_parts = [p for p in owner_path.split(".") if p]
        candidates = [full_candidate]
        for depth in range(len(owner_parts), 0, -1):
            candidates.append(".".join(owner_parts[:depth]) + "." + full_candidate)

        for cand in candidates:
            upper_cand = cand.upper()
            if upper_cand in self.runtime.variables:
                return "var", upper_cand
            if cand in self.runtime.hardware.axes or any(k.upper() == upper_cand for k in self.runtime.hardware.axes):
                for key in self.runtime.hardware.axes:
                    if key.upper() == upper_cand:
                        return "axis", key
            if upper_cand in self.runtime.dispatcher.controls_by_path:
                return "ctrl", upper_cand
            if upper_cand in {k.upper() for k in self.runtime.hardware.digital_inputs}:
                return "di", next(k for k in self.runtime.hardware.digital_inputs if k.upper() == upper_cand)
            if upper_cand in {k.upper() for k in self.runtime.hardware.digital_outputs}:
                return "do", next(k for k in self.runtime.hardware.digital_outputs if k.upper() == upper_cand)
            if upper_cand in {k.upper() for k in self.runtime.hardware.analog_inputs}:
                return "ai", next(k for k in self.runtime.hardware.analog_inputs if k.upper() == upper_cand)
            if upper_cand in {k.upper() for k in self.runtime.hardware.analog_outputs}:
                return "ao", next(k for k in self.runtime.hardware.analog_outputs if k.upper() == upper_cand)
            if upper_cand in {k.upper() for k in self.runtime.hardware.persistent_vars}:
                return "pvar", next(k for k in self.runtime.hardware.persistent_vars if k.upper() == upper_cand)
            if upper_cand in self.runtime.constants:
                return "const", self.runtime.constants[upper_cand]

        return "path", full_candidate

    def _read_path_value(self, parts: list[str], locals_map: dict[str, Any], owner_path: str) -> Any:
        if len(parts) >= 2:
            parent_kind, parent_ref = self._resolve_dotted(parts[:-1], locals_map, owner_path)
            prop = parts[-1].upper()
            if parent_kind == "axis":
                axis = self.runtime.hardware.axes[parent_ref]
                if prop == "ACTUALPOSITION":
                    return axis.position
                if prop == "COMMANDEDPOSITION":
                    return axis.target
                if prop == "ENCODERPOSITION":
                    return axis.encoder_position
                if prop == "ERRORPOSITION":
                    return axis.target - axis.position
                if prop == "MOVEISFINISHED":
                    return axis.move_is_finished
                if prop == "MOTORISON":
                    return axis.motor_on
            elif parent_kind == "di":
                di = self.runtime.hardware.digital_inputs[parent_ref]
                if prop == "ISON":
                    return di.is_on
                if prop == "ISOFF":
                    return di.is_off
                if prop == "DIRECTVALUE":
                    return di.raw_state
            elif parent_kind == "do":
                do = self.runtime.hardware.digital_outputs[parent_ref]
                return do.is_on if prop == "ISON" else do.is_off
            elif parent_kind == "ai" and prop == "VOLTAGE":
                return self.runtime.hardware.analog_inputs[parent_ref].voltage
            elif parent_kind == "pvar" and prop == "VALUE":
                return self.runtime.hardware.persistent_vars[parent_ref].value

        kind, ref = self._resolve_dotted(parts, locals_map, owner_path)
        if kind == "local":
            return locals_map[ref]
        if kind == "var":
            return self.runtime.variables[ref]
        if kind == "const":
            return ref
        if kind == "pvar":
            return self.runtime.hardware.persistent_vars[ref].value
        return 0

    def _write_path_value(
        self,
        parts: list[str],
        value: Any,
        locals_map: dict[str, Any],
        owner_path: str,
        index: int | None = None,
    ) -> None:
        kind, ref = self._resolve_dotted(parts, locals_map, owner_path)
        if kind == "var":
            if index is not None and isinstance(self.runtime.variables[ref], list):
                low = self.runtime.variable_lower_bounds.get(ref, 0)
                self.runtime.variables[ref][int(index) - low] = value
            else:
                self.runtime.variables[ref] = value
            return
        if kind == "pvar":
            self.runtime.hardware.persistent_vars[ref].set_value(value)
            return
        if kind == "local":
            locals_map[ref] = value
            return
        locals_map[parts[-1].upper()] = value

    def _exec_stmt(self, cursor: _TokenCursor, locals_map: dict[str, Any], owner_path: str) -> None:
        while cursor.match_op(";"):
            pass
        kind, text = cursor.peek()
        upper = text.upper()
        if kind == "EOF" or upper in ("END", "ELSE", "UNTIL", "RECOVER"):
            return

        if cursor.match_upper("BEGIN"):
            while cursor.peek()[0] != "EOF" and cursor.peek()[1].upper() != "END":
                self._exec_stmt(cursor, locals_map, owner_path)
                cursor.match_op(";")
            cursor.match_upper("END")
            return

        if cursor.match_upper("EXIT"):
            raise _ExitProcedure()

        if cursor.match_upper("IF"):
            cond = self._eval_expr(cursor, locals_map, owner_path)
            cursor.match_upper("THEN")
            if cond:
                self._exec_stmt(cursor, locals_map, owner_path)
                if cursor.match_upper("ELSE"):
                    self._skip_stmt(cursor)
            else:
                self._skip_stmt(cursor)
                if cursor.match_upper("ELSE"):
                    self._exec_stmt(cursor, locals_map, owner_path)
            return

        if cursor.match_upper("WHILE"):
            cond_pos = cursor.save()
            while self._eval_expr(cursor, locals_map, owner_path):
                cursor.match_upper("DO")
                self._exec_stmt(cursor, locals_map, owner_path)
                cursor.restore(cond_pos)
            cursor.match_upper("DO")
            self._skip_stmt(cursor)
            return

        if cursor.match_upper("REPEAT"):
            body_pos = cursor.save()
            while True:
                cursor.restore(body_pos)
                while cursor.peek()[1].upper() != "UNTIL" and cursor.peek()[0] != "EOF":
                    self._exec_stmt(cursor, locals_map, owner_path)
                    cursor.match_op(";")
                cursor.match_upper("UNTIL")
                if self._eval_expr(cursor, locals_map, owner_path):
                    break
            return

        if cursor.match_upper("LOOP"):
            iterations = int(self._eval_expr(cursor, locals_map, owner_path))
            cursor.match_upper("DO")
            body_pos = cursor.save()
            for _ in range(max(0, iterations)):
                cursor.restore(body_pos)
                self._exec_stmt(cursor, locals_map, owner_path)
            if iterations <= 0:
                self._skip_stmt(cursor)
            return

        if cursor.match_upper("FOR"):
            var_name = cursor.advance()[1].upper()
            if cursor.match_op(":=") or cursor.match_op("="):
                start_val = int(self._eval_expr(cursor, locals_map, owner_path))
            else:
                start_val = 0
            is_down = cursor.match_upper("DOWNTO")
            if not is_down:
                cursor.match_upper("TO")
            end_val = int(self._eval_expr(cursor, locals_map, owner_path))
            cursor.match_upper("DO")
            body_pos = cursor.save()
            step = -1 if is_down else 1
            rng = range(start_val, end_val + step, step)
            executed = False
            for current_val in rng:
                executed = True
                locals_map[var_name] = current_val
                cursor.restore(body_pos)
                self._exec_stmt(cursor, locals_map, owner_path)
            if not executed:
                self._skip_stmt(cursor)
            return

        if cursor.match_upper("TRY"):
            try:
                self._exec_stmt(cursor, locals_map, owner_path)
                if cursor.match_upper("RECOVER"):
                    self._skip_stmt(cursor)
            except EscapeError as exc:
                locals_map["ESCAPECODE"] = exc.code
                while cursor.peek()[1].upper() != "RECOVER" and cursor.peek()[0] != "EOF":
                    cursor.advance()
                if cursor.match_upper("RECOVER"):
                    self._exec_stmt(cursor, locals_map, owner_path)
            return

        # Assignment or call statement
        parts = [cursor.advance()[1]]
        while cursor.match_op("."):
            parts.append(cursor.advance()[1])
        index_val: int | None = None
        if cursor.match_op("["):
            index_val = int(self._eval_expr(cursor, locals_map, owner_path))
            cursor.match_op("]")

        if cursor.match_op(":=") or cursor.match_op("="):
            rhs = self._eval_expr(cursor, locals_map, owner_path)
            self._write_path_value(parts, rhs, locals_map, owner_path, index_val)
            return
        for op_tok, arith in (("+=", lambda a, b: a + b), ("-=", lambda a, b: a - b), ("*=", lambda a, b: a * b), ("/=", lambda a, b: a / b)):
            if cursor.match_op(op_tok):
                rhs = self._eval_expr(cursor, locals_map, owner_path)
                cur = self._read_path_value(parts, locals_map, owner_path)
                self._write_path_value(parts, arith(cur, rhs), locals_map, owner_path, index_val)
                return

        args: list[Any] = []
        if cursor.match_op("("):
            while not cursor.match_op(")") and cursor.peek()[0] != "EOF":
                args.append(self._eval_expr(cursor, locals_map, owner_path))
                if not cursor.match_op(","):
                    cursor.match_op(")")
                    break
        self._invoke_call(parts, args, locals_map, owner_path)

    def _skip_stmt(self, cursor: _TokenCursor) -> None:
        if cursor.match_upper("BEGIN"):
            depth = 1
            while depth > 0 and cursor.peek()[0] != "EOF":
                tok = cursor.advance()[1].upper()
                if tok in ("BEGIN", "TRY"):
                    depth += 1
                elif tok == "END":
                    depth -= 1
            return
        if cursor.match_upper("IF"):
            while cursor.peek()[1].upper() != "THEN" and cursor.peek()[0] != "EOF":
                cursor.advance()
            cursor.match_upper("THEN")
            self._skip_stmt(cursor)
            if cursor.match_upper("ELSE"):
                self._skip_stmt(cursor)
            return
        if cursor.match_upper("WHILE") or cursor.match_upper("FOR") or cursor.match_upper("LOOP"):
            while cursor.peek()[1].upper() != "DO" and cursor.peek()[0] != "EOF":
                cursor.advance()
            cursor.match_upper("DO")
            self._skip_stmt(cursor)
            return
        while cursor.peek()[1] not in (";", "ELSE", "END", "UNTIL", "RECOVER") and cursor.peek()[0] != "EOF":
            if cursor.peek()[1].upper() in ("ELSE", "END", "UNTIL", "RECOVER"):
                break
            cursor.advance()

    def _invoke_call(
        self, parts: list[str], args: list[Any], locals_map: dict[str, Any], owner_path: str
    ) -> Any:
        upper_name = parts[0].upper()
        if len(parts) == 1:
            if upper_name == "YIELD":
                yield_task()
                return None
            if upper_name == "DELAY":
                delay(float(args[0]) if args else 0.0)
                return None
            if upper_name == "BEGINTASK" and args:
                return begin_task(str(args[0]))
            if upper_name == "ABORTTASK" and args:
                return abort_task(str(args[0]))
            if upper_name == "TASKPRESENT" and args:
                return task_present(str(args[0]))
            if upper_name == "TASKADDR" and args:
                return str(args[0])
            if upper_name == "ESCAPE":
                escape(int(args[0]) if args else 1)
                return None
            if upper_name == "ESCAPECODE":
                return locals_map.get("ESCAPECODE", escape_code())
            if upper_name == "TURNYELLOWLED" and args:
                self.runtime.hardware.yellow_led_on = bool(args[0])
                return None
            if upper_name == "SETSAMPLERATE" and args:
                self.runtime.hardware.sample_rate_hz = int(args[0])
                return None
            if upper_name == "SHUTDOWNTASKS":
                return self.runtime.stop_all_tasks()
            if upper_name == "ABS" and args:
                return abs(args[0])
            if upper_name == "SQRT" and args:
                return math.sqrt(float(args[0]))
            if upper_name == "ROUND" and args:
                return round(float(args[0]))
            if upper_name == "TRUNC" and args:
                return int(float(args[0]))
            if upper_name == "LENGTH" and args:
                return len(str(args[0]))

        # Method calls on axes, I/O, controls, or Prompter
        if len(parts) >= 2:
            parent_kind, parent_ref = self._resolve_dotted(parts[:-1], locals_map, owner_path)
            method = parts[-1].upper()
            if parent_kind == "axis":
                axis = self.runtime.hardware.axes[parent_ref]
                if method == "MOVETO":
                    axis.begin_move_to(args[0])
                    while not axis.move_is_finished:
                        yield_task()
                elif method == "MOVEBY":
                    axis.begin_move_by(args[0])
                    while not axis.move_is_finished:
                        yield_task()
                elif method == "BEGINMOVETO":
                    axis.begin_move_to(args[0])
                elif method == "BEGINMOVEBY":
                    axis.begin_move_by(args[0])
                elif method == "JOG":
                    axis.jog(args[0])
                elif method in ("STOP", "BEGINSTOP", "ABORT"):
                    axis.begin_stop()
                elif method == "SETSPEED":
                    axis.speed = float(args[0])
                elif method == "SETACCEL":
                    axis.accel = float(args[0])
                elif method == "SETDECEL":
                    axis.decel = float(args[0])
                elif method == "SETMOTOR":
                    axis.motor_on = bool(args[0])
                return None
            if parent_kind == "do" and method == "TURN":
                self.runtime.hardware.digital_outputs[parent_ref].turn(bool(args[0]))
                return None
            if parent_kind == "ao" and method == "SETVOLTAGE":
                self.runtime.hardware.analog_outputs[parent_ref].voltage = float(args[0])
                return None
            if parent_kind == "pvar":
                pvar = self.runtime.hardware.persistent_vars[parent_ref]
                if method == "SETVALUE":
                    pvar.set_value(args[0])
                elif method == "INCREMENTBY":
                    pvar.increment_by(args[0])
                return None
            if parent_kind == "ctrl":
                adapter = self.runtime.dispatcher.controls_by_path[parent_ref]
                if method in ("WRITE", "WRITELN"):
                    adapter.write_text("".join(str(a) for a in args), newline=(method == "WRITELN"))
                elif method == "CLEAR":
                    adapter.clear()
                elif method == "SETCAPTION" and args:
                    adapter.set_caption(str(args[0]))
                elif method == "POPUP":
                    adapter.popup()
                elif method == "CLOSE":
                    adapter.close_plate()
                return None

        # Otherwise try calling a registered project procedure
        full_proc = ".".join(parts)
        return self.runtime.call_procedure_by_name(full_proc, args, owner_path=owner_path)

    # --- Expression Evaluator ---

    def _eval_expr(self, cursor: _TokenCursor, locals_map: dict[str, Any], owner_path: str) -> Any:
        return self._eval_compare(cursor, locals_map, owner_path)

    def _eval_compare(self, cursor: _TokenCursor, locals_map: dict[str, Any], owner_path: str) -> Any:
        left = self._eval_add(cursor, locals_map, owner_path)
        while cursor.peek()[0] == "OP" and cursor.peek()[1] in ("=", "<>", "<", "<=", ">", ">="):
            op = cursor.advance()[1]
            right = self._eval_add(cursor, locals_map, owner_path)
            if op == "=":
                left = left == right
            elif op == "<>":
                left = left != right
            elif op == "<":
                left = left < right
            elif op == "<=":
                left = left <= right
            elif op == ">":
                left = left > right
            elif op == ">=":
                left = left >= right
        return left

    def _eval_add(self, cursor: _TokenCursor, locals_map: dict[str, Any], owner_path: str) -> Any:
        left = self._eval_mul(cursor, locals_map, owner_path)
        while True:
            if cursor.match_op("+"):
                right = self._eval_mul(cursor, locals_map, owner_path)
                left = f"{left}{right}" if isinstance(left, str) or isinstance(right, str) else left + right
            elif cursor.match_op("-"):
                left = left - self._eval_mul(cursor, locals_map, owner_path)
            elif cursor.match_upper("OR"):
                right = self._eval_mul(cursor, locals_map, owner_path)
                left = bool(left) or bool(right)
            elif cursor.match_upper("XOR"):
                right = self._eval_mul(cursor, locals_map, owner_path)
                left = bool(left) != bool(right)
            else:
                break
        return left

    def _eval_mul(self, cursor: _TokenCursor, locals_map: dict[str, Any], owner_path: str) -> Any:
        left = self._eval_unary(cursor, locals_map, owner_path)
        while True:
            if cursor.match_op("*"):
                left = left * self._eval_unary(cursor, locals_map, owner_path)
            elif cursor.match_op("/"):
                right = self._eval_unary(cursor, locals_map, owner_path)
                left = float(left) / float(right) if right else 0.0
            elif cursor.match_upper("DIV"):
                right = self._eval_unary(cursor, locals_map, owner_path)
                left = int(left) // int(right) if right else 0
            elif cursor.match_upper("MOD"):
                right = self._eval_unary(cursor, locals_map, owner_path)
                left = int(left) % int(right) if right else 0
            elif cursor.match_upper("AND"):
                right = self._eval_unary(cursor, locals_map, owner_path)
                left = bool(left) and bool(right)
            else:
                break
        return left

    def _eval_unary(self, cursor: _TokenCursor, locals_map: dict[str, Any], owner_path: str) -> Any:
        if cursor.match_op("-"):
            return -self._eval_unary(cursor, locals_map, owner_path)
        if cursor.match_op("+"):
            return +self._eval_unary(cursor, locals_map, owner_path)
        if cursor.match_upper("NOT"):
            return not bool(self._eval_unary(cursor, locals_map, owner_path))
        return self._eval_primary(cursor, locals_map, owner_path)

    def _eval_primary(self, cursor: _TokenCursor, locals_map: dict[str, Any], owner_path: str) -> Any:
        kind, text = cursor.peek()
        if kind == "NUM":
            cursor.advance()
            return float(text) if ("." in text or "e" in text.lower()) else int(text)
        if kind == "STR":
            cursor.advance()
            return text
        if cursor.match_op("("):
            value = self._eval_expr(cursor, locals_map, owner_path)
            cursor.match_op(")")
            return value
        if kind == "ID":
            upper = text.upper()
            if upper in ("TRUE", "ON"):
                cursor.advance()
                return True
            if upper in ("FALSE", "OFF"):
                cursor.advance()
                return False
            if upper == "ESCAPECODE":
                cursor.advance()
                return locals_map.get("ESCAPECODE", escape_code())
            if upper == "TASKADDR":
                cursor.advance()
                cursor.match_op("(")
                tparts = [cursor.advance()[1]]
                while cursor.match_op("."):
                    tparts.append(cursor.advance()[1])
                cursor.match_op(")")
                return ".".join(tparts)

            parts = [cursor.advance()[1]]
            while cursor.match_op("."):
                parts.append(cursor.advance()[1])
            if cursor.match_op("("):
                args: list[Any] = []
                while not cursor.match_op(")") and cursor.peek()[0] != "EOF":
                    args.append(self._eval_expr(cursor, locals_map, owner_path))
                    if not cursor.match_op(","):
                        cursor.match_op(")")
                        break
                return self._invoke_call(parts, args, locals_map, owner_path)
            if cursor.match_op("["):
                index_val = int(self._eval_expr(cursor, locals_map, owner_path))
                cursor.match_op("]")
                arr = self._read_path_value(parts, locals_map, owner_path)
                if isinstance(arr, list):
                    kind_r, ref_r = self._resolve_dotted(parts, locals_map, owner_path)
                    low = self.runtime.variable_lower_bounds.get(ref_r, 0) if kind_r == "var" else 0
                    return arr[index_val - low]
                return 0
            return self._read_path_value(parts, locals_map, owner_path)
        return 0
