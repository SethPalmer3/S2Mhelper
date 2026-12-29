"""Python AST -> Douloi Object-Based Pascal transpiler.

Allows Snap2Motion projects authored completely in Python to attach normal Python functions
(`@btn.on_click`, `@plate.on_autostart`, `@plate.procedure`, etc.) that BOTH:
  1. Run natively in Python via `ProjectRuntime` / `TaskScheduler`, AND
  2. Transpile cleanly to authentic Douloi Pascal for `.DSM` export and `MotionLib32.dll`
     compilation to real OEM-2T / Cub / MMC / IMC hardware.
"""
from __future__ import annotations

import ast
import inspect
import textwrap
from typing import Any, Callable

from .controls import (
    Button,
    ControlBase,
    Editor,
    HostFileProxy,
    ListBox,
    Plate,
    ProcedureHandle,
    PrompterControl,
    StaticText,
)
from .models import (
    AnalogInput,
    AnalogOutput,
    AxisGroup,
    DigitalInput,
    DigitalOutput,
    EscapeError,
    PersistentVar,
    PlateConstant,
    PlateVariable,
    ProcedureSpec,
)


_ANNOTATION_TO_PASCAL_TYPE: dict[str, str] = {
    "int": "longint",
    "longint": "longint",
    "smallint": "integer",
    "integer": "integer",
    "word": "word",
    "byte": "byte",
    "float": "double",
    "double": "double",
    "number": "double",
    "single": "single",
    "bool": "boolean",
    "boolean": "boolean",
    "str": "string[100]",
    "string": "string[100]",
}

_AXIS_METHOD_MAP: dict[str, str] = {
    "move_to": "MoveTo",
    "move_by": "MoveBy",
    "begin_move_to": "BeginMoveTo",
    "begin_move_by": "BeginMoveBy",
    "jog": "Jog",
    "stop": "Stop",
    "begin_stop": "BeginStop",
    "abort": "Abort",
    "wait_until_move_is_finished": "WaitUntilMoveIsFinished",
    "set_speed": "SetSpeed",
    "set_accel": "SetAccel",
    "set_decel": "SetDecel",
    "set_motor": "SetMotor",
    "set_servo": "SetServo",
    "set_enable": "SetEnable",
    "set_counts_per_user_unit": "SetCountsPerUserUnit",
    "set_microsteps_per_step": "SetMicrostepsPerStep",
    "set_coordinate_inversion": "SetCoordinateInversion",
    "set_actual_position": "SetActualPosition",
    "set_commanded_position": "SetCommandedPosition",
    "set_encoder_position": "SetEncoderPosition",
    "set_positive_limit": "SetPositiveLimit",
    "set_negative_limit": "SetNegativeLimit",
    "set_gain": "SetGain",
    "set_zero": "SetZero",
    "set_integrator": "SetIntegrator",
    "set_torque_limit": "SetTorqueLimit",
}

_AXIS_PROPERTY_MAP: dict[str, str] = {
    "actual_position": "ActualPosition",
    "commanded_position": "CommandedPosition",
    "encoder_position": "EncoderPosition",
    "error_position": "ErrorPosition",
    "destination_position": "DestinationPosition",
    "move_is_finished": "MoveIsFinished",
    "motor_is_on": "MotorIsOn",
    "servo_is_on": "ServoIsOn",
}

_PLATE_METHOD_MAP: dict[str, str] = {
    "popup": "PopUp",
    "close": "Close",
    "clear": "Clear",
    "update": "Update",
    "clear_last": "ClearLast",
    "set_coordinate_frame": "SetCoordinateFrame",
    "set_line_style": "SetLineStyle",
    "set_line_color": "SetLineColor",
    "set_body_color": "SetBodyColor",
    "set_line_color_rgb": "SetLineColorRGB",
    "set_body_color_rgb": "SetBodyColorRGB",
    "draw_line": "DrawLine",
    "draw_rectangle": "DrawRectangle",
    "draw_rounded_rectangle": "DrawRoundedRectangle",
    "draw_ellipse": "DrawEllipse",
    "draw_diamond": "DrawDiamond",
    "draw_text": "DrawText",
    "set_text_height": "SetTextHeight",
}

_CONTROL_METHOD_MAP: dict[str, str] = {
    "write": "Write",
    "writeln": "Writeln",
    "clear": "Clear",
    "reset": "Reset",
    "set_decimal_place": "SetDecimalPlace",
    "set_caption": "SetCaption",
    "add_item": "Writeln",
    "set_selection_index": "SetSelectionIndex",
    "get_selection_index": "GetSelectionIndex",
    "readln_into": "Readln",
}

_FILE_METHOD_MAP: dict[str, str] = {
    "assign": "Assign",
    "reset": "Reset",
    "rewrite": "Rewrite",
    "close": "Close",
    "write": "Write",
    "writeln": "Writeln",
}

_RTOS_CALL_MAP: dict[str, str] = {
    "delay": "Delay",
    "yield_task": "Yield",
    "shutdown_tasks": "ShutdownTasks",
    "escape": "Escape",
    "escape_code": "EscapeCode",
    "turn_yellow_led": "TurnYellowLED",
    "set_sample_rate": "SetSampleRate",
    "shutdown_all_axes": "ShutdownAllAxes",
}


class TranspileError(ValueError):
    """Raised when a Python procedure cannot be translated to Douloi Pascal."""


def _pascal_string_literal(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def _build_binding_env(func: Callable[..., Any]) -> dict[str, Any]:
    env: dict[str, Any] = dict(getattr(func, "__globals__", {}) or {})
    closure = getattr(func, "__closure__", None)
    code = getattr(func, "__code__", None)
    if closure and code:
        for var_name, cell in zip(code.co_freevars, closure):
            try:
                env[var_name] = cell.cell_contents
            except ValueError:
                pass
    return env


def _parse_annotation(annotation: ast.expr | None) -> tuple[str, bool, bool]:
    """Return `(pascal_type, is_ref, is_static)` for a Python type annotation node."""
    if annotation is None:
        return "double", False, False
    if isinstance(annotation, ast.Subscript):
        wrapper = ""
        if isinstance(annotation.value, ast.Name):
            wrapper = annotation.value.id
        elif isinstance(annotation.value, ast.Attribute):
            wrapper = annotation.value.attr
        inner_type, _, _ = _parse_annotation(annotation.slice)
        if wrapper == "Ref":
            return inner_type, True, False
        if wrapper == "Static":
            return inner_type, False, True
    if isinstance(annotation, ast.Name):
        key = annotation.id.lower()
        return _ANNOTATION_TO_PASCAL_TYPE.get(key, annotation.id), False, False
    if isinstance(annotation, ast.Attribute):
        key = annotation.attr.lower()
        return _ANNOTATION_TO_PASCAL_TYPE.get(key, annotation.attr), False, False
    if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
        key = annotation.value.strip().lower()
        return _ANNOTATION_TO_PASCAL_TYPE.get(key, annotation.value.strip()), False, False
    return "double", False, False


class PythonToPascalTranspiler:
    """Translates Python `def`/`async def` procedures into Douloi Object-Based Pascal."""

    def __init__(self, func: Callable[..., Any], spec: ProcedureSpec) -> None:
        self.func = func
        self.spec = spec
        self.env = _build_binding_env(func)
        self.locals: dict[str, str] = {}
        self.static_locals: dict[str, str] = {}
        self.params: set[str] = set()
        self.escape_alias: str | None = None
        self._temp_counter = 0

    def transpile(self) -> str:
        try:
            raw_source = inspect.getsource(self.func)
        except OSError as exc:
            raise TranspileError(
                f"Cannot retrieve source code for procedure {self.spec.qualified_path!r}: {exc}"
            ) from exc

        dedented = textwrap.dedent(raw_source)
        module_ast = ast.parse(dedented)
        func_node: ast.FunctionDef | ast.AsyncFunctionDef | None = None
        for node in module_ast.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                func_node = node
                break
        if func_node is None:
            raise TranspileError(f"No function definition found for {self.spec.qualified_path!r}")

        is_function = self.spec.class_name == "TUserFunction" or self.spec.return_type is not None
        return_type = self.spec.return_type
        if is_function and not return_type and func_node.returns is not None:
            return_type, _, _ = _parse_annotation(func_node.returns)

        param_decls: list[str] = []
        for arg in func_node.args.args:
            pascal_type, is_ref, _ = _parse_annotation(arg.annotation)
            if is_ref:
                param_decls.append(f"var {arg.arg}:{pascal_type}")
            else:
                param_decls.append(f"{arg.arg}:{pascal_type}")
            self.params.add(arg.arg)
            self.locals[arg.arg] = pascal_type

        header_kw = "function" if is_function else "procedure"
        param_clause = f"({'; '.join(param_decls)})" if param_decls else ""
        return_clause = f":{return_type}" if (is_function and return_type) else ""
        header_line = f"{header_kw} {self.spec.name}{param_clause}{return_clause};"

        body_lines = self._emit_block(func_node.body, indent="  ")

        decl_lines: list[str] = []
        for local_name, pascal_type in self.locals.items():
            if local_name in self.params:
                continue
            if local_name in self.static_locals:
                decl_lines.append(f"  static var {local_name}:{pascal_type};")
            else:
                decl_lines.append(f"  var {local_name}:{pascal_type};")

        output_lines = [header_line]
        output_lines.extend(decl_lines)
        output_lines.append("  begin")
        output_lines.extend(body_lines)
        output_lines.append("  end;")
        return "\n".join(output_lines)

    # --- Helpers ---

    def _resolve_object(self, node: ast.expr) -> Any:
        if isinstance(node, ast.Name) and node.id in self.env:
            return self.env[node.id]
        if isinstance(node, ast.Attribute):
            parent = self._resolve_object(node.value)
            if parent is not None:
                if isinstance(parent, Plate):
                    child = parent.get_child(node.attr)
                    if child is not None:
                        return child
                return getattr(parent, node.attr, None)
        return None

    def _infer_pascal_type(self, value_node: ast.expr | None) -> str:
        if value_node is None:
            return "double"
        if isinstance(value_node, ast.Constant):
            if isinstance(value_node.value, bool):
                return "boolean"
            if isinstance(value_node.value, int):
                return "longint"
            if isinstance(value_node.value, float):
                return "double"
            if isinstance(value_node.value, str):
                return "string[100]"
        if isinstance(value_node, ast.Call):
            if isinstance(value_node.func, ast.Attribute):
                method_name = value_node.func.attr
                if method_name in ("read_int", "get_selection_index"):
                    return "longint"
                if method_name == "read_float":
                    return "double"
                if method_name == "readln":
                    return "string[100]"
            if isinstance(value_node.func, ast.Name):
                if value_node.func.id in ("int", "round", "len"):
                    return "longint"
                if value_node.func.id in ("task_present",):
                    return "boolean"
        if isinstance(value_node, ast.Compare) or isinstance(value_node, ast.BoolOp):
            return "boolean"
        if isinstance(value_node, ast.UnaryOp) and isinstance(value_node.op, ast.Not):
            return "boolean"
        return "double"

    def _ensure_local(self, var_name: str, pascal_type: str, *, is_static: bool = False) -> None:
        if var_name not in self.locals:
            self.locals[var_name] = pascal_type
        if is_static:
            self.static_locals[var_name] = pascal_type

    def _new_temp(self, pascal_type: str = "boolean") -> str:
        self._temp_counter += 1
        temp_name = f"_py_tmp_{self._temp_counter}"
        self._ensure_local(temp_name, pascal_type)
        return temp_name

    # --- Statements ---

    def _emit_block(self, statements: list[ast.stmt], indent: str) -> list[str]:
        output_lines: list[str] = []
        for stmt in statements:
            output_lines.extend(self._emit_stmt(stmt, indent))
        return output_lines

    def _emit_stmt(self, stmt: ast.stmt, indent: str, *, suppress_trailing_semicolon: bool = False) -> list[str]:
        semi = "" if suppress_trailing_semicolon else ";"

        if isinstance(stmt, ast.Pass):
            return []

        if isinstance(stmt, ast.Expr):
            if isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str):
                comment_text = stmt.value.value.strip().replace("}", ")")
                return [f"{indent}{{ {comment_text} }}"] if comment_text else []
            expr_node = stmt.value.value if isinstance(stmt.value, ast.Await) else stmt.value
            special = self._emit_special_call_statement(expr_node, indent, semi)
            if special is not None:
                return special
            return [f"{indent}{self._emit_expr(expr_node)}{semi}"]

        if isinstance(stmt, ast.AnnAssign):
            pascal_type, _, is_static = _parse_annotation(stmt.annotation)
            if isinstance(stmt.target, ast.Name):
                self._ensure_local(stmt.target.id, pascal_type, is_static=is_static)
                if stmt.value is not None:
                    return [f"{indent}{stmt.target.id}:={self._emit_expr(stmt.value)}{semi}"]
                return []
            if stmt.value is not None:
                return self._emit_assignment(stmt.target, stmt.value, indent, semi)
            return []

        if isinstance(stmt, ast.Assign):
            if len(stmt.targets) != 1:
                raise TranspileError("Chained assignments are not supported in Douloi Pascal transpilation")
            return self._emit_assignment(stmt.targets[0], stmt.value, indent, semi)

        if isinstance(stmt, ast.AugAssign):
            op_map = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/"}
            op_symbol = op_map.get(type(stmt.op))
            if op_symbol is None:
                raise TranspileError(f"Unsupported augmented assignment operator: {type(stmt.op).__name__}")
            target_obj = self._resolve_target_object(stmt.target)
            if isinstance(target_obj, PersistentVar):
                return [f"{indent}{target_obj.pascal_path}.IncrementBy({self._emit_expr(stmt.value)}){semi}"]
            rhs_expr = self._emit_expr(stmt.value)
            lhs_expr = self._emit_target_expr(stmt.target)
            return [f"{indent}{lhs_expr}:={lhs_expr} {op_symbol} ({rhs_expr}){semi}"]

        if isinstance(stmt, ast.If):
            return self._emit_if(stmt, indent, suppress_trailing_semicolon=suppress_trailing_semicolon)

        if isinstance(stmt, ast.While):
            cond_expr = self._emit_expr(stmt.test)
            body_lines = self._emit_block(stmt.body, indent + "  ")
            if not body_lines:
                body_lines = [f"{indent}  Yield;"]
            return [
                f"{indent}while {cond_expr} do",
                f"{indent}  begin",
                *body_lines,
                f"{indent}  end{semi}",
            ]

        if isinstance(stmt, ast.For):
            return self._emit_for(stmt, indent, semi)

        if isinstance(stmt, ast.Try):
            return self._emit_try(stmt, indent, semi)

        if isinstance(stmt, ast.Return):
            if stmt.value is not None:
                return [
                    f"{indent}{self.spec.name}:={self._emit_expr(stmt.value)};",
                    f"{indent}Exit{semi}",
                ]
            return [f"{indent}Exit{semi}"]

        if isinstance(stmt, ast.Raise):
            exc_name = ""
            if isinstance(stmt.exc, ast.Call):
                if isinstance(stmt.exc.func, ast.Name):
                    exc_name = stmt.exc.func.id
                elif isinstance(stmt.exc.func, ast.Attribute):
                    exc_name = stmt.exc.func.attr
            if exc_name == "EscapeError":
                code_expr = self._emit_expr(stmt.exc.args[0]) if stmt.exc.args else "1"
                return [f"{indent}Escape({code_expr}){semi}"]
            raise TranspileError(f"Unsupported raise statement in {self.spec.qualified_path}")

        raise TranspileError(f"Unsupported Python statement {type(stmt).__name__} in {self.spec.qualified_path}")

    def _resolve_target_object(self, target: ast.expr) -> Any:
        if isinstance(target, ast.Attribute) and target.attr == "value":
            return self._resolve_object(target.value)
        return self._resolve_object(target)

    def _emit_target_expr(self, target: ast.expr) -> str:
        if isinstance(target, ast.Name):
            resolved = self.env.get(target.id)
            if isinstance(resolved, PlateVariable):
                return resolved.pascal_path
            return target.id
        if isinstance(target, ast.Attribute) and target.attr == "value":
            owner = self._resolve_object(target.value)
            if isinstance(owner, PlateVariable):
                return owner.pascal_path
        if isinstance(target, ast.Subscript):
            container = self._resolve_object(target.value)
            if isinstance(container, PlateVariable):
                return f"{container.pascal_path}[{self._emit_expr(target.slice)}]"
            return f"{self._emit_expr(target.value)}[{self._emit_expr(target.slice)}]"
        return self._emit_expr(target)

    def _emit_assignment(self, target: ast.expr, raw_value: ast.expr, indent: str, semi: str) -> list[str]:
        value_node = raw_value.value if isinstance(raw_value, ast.Await) else raw_value

        # Handle `val = editor.read_float()` / `editor.read_int()` / `editor.readln()`
        if (
            isinstance(target, ast.Name)
            and isinstance(value_node, ast.Call)
            and isinstance(value_node.func, ast.Attribute)
            and value_node.func.attr in ("read_float", "read_int", "readln")
        ):
            control_obj = self._resolve_object(value_node.func.value)
            if isinstance(control_obj, ControlBase):
                inferred = self._infer_pascal_type(value_node)
                self._ensure_local(target.id, inferred)
                return [f"{indent}{control_obj.qualified_path}.Readln({target.id}){semi}"]

        # Handle `static_ctrl.text = value` -> Clear + Writeln
        if isinstance(target, ast.Attribute) and target.attr == "text":
            control_obj = self._resolve_object(target.value)
            if isinstance(control_obj, (StaticText, Editor)):
                args = self._expand_write_args(value_node)
                return [
                    f"{indent}{control_obj.qualified_path}.Clear;",
                    f"{indent}{control_obj.qualified_path}.Writeln({', '.join(args)}){semi}",
                ]

        # Handle `button.caption = value` -> Btn.SetCaption(value)
        if isinstance(target, ast.Attribute) and target.attr == "caption":
            control_obj = self._resolve_object(target.value)
            if isinstance(control_obj, Button):
                return [f"{indent}{control_obj.qualified_path}.SetCaption({self._emit_expr(value_node)}){semi}"]

        # Handle `persistent_var.value = value` -> PVar.SetValue(value)
        if isinstance(target, ast.Attribute) and target.attr == "value":
            owner = self._resolve_object(target.value)
            if isinstance(owner, PersistentVar):
                return [f"{indent}{owner.pascal_path}.SetValue({self._emit_expr(value_node)}){semi}"]
            if isinstance(owner, PlateVariable):
                return [f"{indent}{owner.pascal_path}:={self._emit_expr(value_node)}{semi}"]

        if isinstance(target, ast.Name):
            resolved = self.env.get(target.id)
            if isinstance(resolved, PlateVariable):
                return [f"{indent}{resolved.pascal_path}:={self._emit_expr(value_node)}{semi}"]
            self._ensure_local(target.id, self._infer_pascal_type(value_node))
            return [f"{indent}{target.id}:={self._emit_expr(value_node)}{semi}"]

        lhs_expr = self._emit_target_expr(target)
        return [f"{indent}{lhs_expr}:={self._emit_expr(value_node)}{semi}"]

    def _emit_if(self, stmt: ast.If, indent: str, *, suppress_trailing_semicolon: bool = False) -> list[str]:
        semi = "" if suppress_trailing_semicolon else ";"
        has_else = bool(stmt.orelse)
        condition_expr = self._emit_expr(stmt.test)
        then_lines = self._emit_block(stmt.body, indent + "  ")
        if not then_lines:
            then_lines = [f"{indent}  Yield;"]
        lines = [
            f"{indent}if {condition_expr} then",
            f"{indent}  begin",
            *then_lines,
            f"{indent}  end" if has_else else f"{indent}  end{semi}",
        ]
        if has_else:
            if len(stmt.orelse) == 1 and isinstance(stmt.orelse[0], ast.If):
                else_if_lines = self._emit_if(
                    stmt.orelse[0], indent, suppress_trailing_semicolon=suppress_trailing_semicolon
                )
                else_if_lines[0] = f"{indent}else {else_if_lines[0].lstrip()}"
                lines.extend(else_if_lines)
            else:
                else_lines = self._emit_block(stmt.orelse, indent + "  ")
                lines.extend([
                    f"{indent}else",
                    f"{indent}  begin",
                    *else_lines,
                    f"{indent}  end{semi}",
                ])
        return lines

    def _emit_for(self, stmt: ast.For, indent: str, semi: str) -> list[str]:
        if isinstance(stmt.iter, ast.Call):
            func_name = ""
            if isinstance(stmt.iter.func, ast.Name):
                func_name = stmt.iter.func.id
            elif isinstance(stmt.iter.func, ast.Attribute):
                func_name = stmt.iter.func.attr
            if func_name == "loop" and len(stmt.iter.args) == 1:
                count_expr = self._emit_expr(stmt.iter.args[0])
                body_lines = self._emit_block(stmt.body, indent + "  ")
                return [
                    f"{indent}loop {count_expr} do",
                    f"{indent}  begin",
                    *body_lines,
                    f"{indent}  end{semi}",
                ]
            if func_name == "range" and isinstance(stmt.target, ast.Name):
                loop_var = stmt.target.id
                self._ensure_local(loop_var, "longint")
                args = stmt.iter.args
                if len(args) == 1:
                    start_expr = "0"
                    end_expr = f"({self._emit_expr(args[0])}) - 1"
                    direction = "to"
                elif len(args) == 2:
                    start_expr = self._emit_expr(args[0])
                    end_expr = f"({self._emit_expr(args[1])}) - 1"
                    direction = "to"
                else:
                    start_expr = self._emit_expr(args[0])
                    is_negative = isinstance(args[2], ast.UnaryOp) and isinstance(args[2].op, ast.USub)
                    if is_negative:
                        direction = "downto"
                        end_expr = f"({self._emit_expr(args[1])}) + 1"
                    else:
                        direction = "to"
                        end_expr = f"({self._emit_expr(args[1])}) - 1"
                body_lines = self._emit_block(stmt.body, indent + "  ")
                return [
                    f"{indent}for {loop_var}:={start_expr} {direction} {end_expr} do",
                    f"{indent}  begin",
                    *body_lines,
                    f"{indent}  end{semi}",
                ]
        raise TranspileError(f"Only `range(...)` and `loop(N)` are supported in `for` loops ({self.spec.qualified_path})")

    def _emit_try(self, stmt: ast.Try, indent: str, semi: str) -> list[str]:
        try_lines = self._emit_block(stmt.body, indent + "  ")
        recover_lines: list[str] = []
        if stmt.handlers:
            handler = stmt.handlers[0]
            previous_alias = self.escape_alias
            self.escape_alias = handler.name
            try:
                recover_lines = self._emit_block(handler.body, indent + "  ")
            finally:
                self.escape_alias = previous_alias
        return [
            f"{indent}try",
            f"{indent}  begin",
            *try_lines,
            f"{indent}  end",
            f"{indent}recover",
            f"{indent}  begin",
            *recover_lines,
            f"{indent}  end{semi}",
        ]

    def _emit_special_call_statement(self, node: ast.expr, indent: str, semi: str) -> list[str] | None:
        if not isinstance(node, ast.Call):
            return None
        func_name = ""
        if isinstance(node.func, ast.Name):
            func_name = node.func.id
        elif isinstance(node.func, ast.Attribute):
            func_name = node.func.attr
        # `wait_until(cond)` -> `while not (cond) do Yield;`
        if func_name == "wait_until" and len(node.args) == 1:
            cond_arg = node.args[0]
            cond_expr = self._emit_expr(cond_arg.body) if isinstance(cond_arg, ast.Lambda) else self._emit_expr(cond_arg)
            return [f"{indent}while not ({cond_expr}) do Yield{semi}"]
        # `wait_for_task(proc)` -> `while TaskPresent(TaskAddr(proc)) do Yield;`
        if func_name == "wait_for_task" and len(node.args) == 1:
            target_path = self._resolve_task_path(node.args[0])
            return [f"{indent}while TaskPresent(TaskAddr({target_path})) do Yield{semi}"]
        return None

    # --- Expressions ---

    def _resolve_task_path(self, node: ast.expr) -> str:
        resolved = self._resolve_object(node)
        if isinstance(resolved, ProcedureHandle):
            return resolved.qualified_path
        if isinstance(resolved, ProcedureSpec):
            return resolved.qualified_path
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        return self._emit_expr(node)

    def _expand_write_args(self, node: ast.expr) -> list[str]:
        if isinstance(node, ast.JoinedStr):
            parts: list[str] = []
            for item in node.values:
                if isinstance(item, ast.Constant) and isinstance(item.value, str):
                    if item.value:
                        parts.append(_pascal_string_literal(item.value))
                elif isinstance(item, ast.FormattedValue):
                    parts.append(self._emit_expr(item.value))
            return parts or ["''"]
        return [self._emit_expr(node)]

    def _emit_expr(self, node: ast.expr) -> str:
        if isinstance(node, ast.Await):
            return self._emit_expr(node.value)

        if isinstance(node, ast.Constant):
            if isinstance(node.value, bool):
                return "true" if node.value else "false"
            if isinstance(node.value, str):
                return _pascal_string_literal(node.value)
            if node.value is None:
                return "0"
            return repr(node.value)

        if isinstance(node, ast.JoinedStr):
            parts = self._expand_write_args(node)
            return parts[0] if len(parts) == 1 else " + ".join(parts)

        if isinstance(node, ast.Name):
            if self.escape_alias and node.id == self.escape_alias:
                return "EscapeCode"
            resolved = self.env.get(node.id)
            if isinstance(resolved, PlateConstant):
                return resolved.pascal_literal
            if isinstance(resolved, (PlateVariable, AxisGroup, ControlBase, PrompterControl, HostFileProxy)):
                return resolved.pascal_path
            if isinstance(resolved, ProcedureHandle):
                return resolved.qualified_path
            return node.id

        if isinstance(node, ast.Attribute):
            if node.attr == "value":
                owner = self._resolve_object(node.value)
                if isinstance(owner, PlateVariable):
                    return owner.pascal_path
                if isinstance(owner, PersistentVar):
                    return f"{owner.pascal_path}.Value"
            if node.attr == "code" and self.escape_alias and isinstance(node.value, ast.Name) and node.value.id == self.escape_alias:
                return "EscapeCode"

            owner = self._resolve_object(node.value)
            if isinstance(owner, Plate):
                child = owner.get_child(node.attr)
                if child is not None:
                    return child.qualified_path
            if isinstance(owner, AxisGroup) and node.attr in _AXIS_PROPERTY_MAP:
                return f"{owner.pascal_path}.{_AXIS_PROPERTY_MAP[node.attr]}"
            if isinstance(owner, DigitalInput):
                return f"{owner.pascal_path}.{'IsOn' if node.attr == 'is_on' else 'IsOff' if node.attr == 'is_off' else 'DirectValue'}"
            if isinstance(owner, DigitalOutput):
                return f"{owner.pascal_path}.{'IsOn' if node.attr == 'is_on' else 'IsOff'}"
            if isinstance(owner, AnalogInput) and node.attr == "voltage":
                return f"{owner.pascal_path}.Voltage"
            if isinstance(owner, HostFileProxy) and node.attr == "end_of_file":
                return f"{owner.pascal_path}.EndOfFile"
            if isinstance(owner, Button) and node.attr == "caption":
                return f"{owner.pascal_path}.Caption"
            return f"{self._emit_expr(node.value)}.{node.attr}"

        if isinstance(node, ast.Subscript):
            container = self._resolve_object(node.value)
            if isinstance(container, PlateVariable):
                return f"{container.pascal_path}[{self._emit_expr(node.slice)}]"
            return f"{self._emit_expr(node.value)}[{self._emit_expr(node.slice)}]"

        if isinstance(node, ast.UnaryOp):
            operand = self._emit_expr(node.operand)
            if isinstance(node.op, ast.USub):
                return f"(-{operand})"
            if isinstance(node.op, ast.UAdd):
                return f"(+{operand})"
            if isinstance(node.op, ast.Not):
                return f"(not ({operand}))"

        if isinstance(node, ast.BinOp):
            op_map = {
                ast.Add: "+",
                ast.Sub: "-",
                ast.Mult: "*",
                ast.Div: "/",
                ast.FloorDiv: "div",
                ast.Mod: "mod",
                ast.BitAnd: "and",
                ast.BitOr: "or",
                ast.BitXor: "xor",
            }
            op_symbol = op_map.get(type(node.op))
            if op_symbol is None:
                raise TranspileError(f"Unsupported binary operator {type(node.op).__name__}")
            return f"({self._emit_expr(node.left)} {op_symbol} {self._emit_expr(node.right)})"

        if isinstance(node, ast.BoolOp):
            op_symbol = " and " if isinstance(node.op, ast.And) else " or "
            return "(" + op_symbol.join(f"({self._emit_expr(v)})" for v in node.values) + ")"

        if isinstance(node, ast.Compare):
            op_map = {
                ast.Eq: "=",
                ast.NotEq: "<>",
                ast.Lt: "<",
                ast.LtE: "<=",
                ast.Gt: ">",
                ast.GtE: ">=",
            }
            pieces: list[str] = []
            left_node = node.left
            for op, right_node in zip(node.ops, node.comparators):
                op_symbol = op_map.get(type(op))
                if op_symbol is None:
                    raise TranspileError(f"Unsupported comparison operator {type(op).__name__}")
                pieces.append(f"({self._emit_expr(left_node)} {op_symbol} {self._emit_expr(right_node)})")
                left_node = right_node
            return pieces[0] if len(pieces) == 1 else "(" + " and ".join(pieces) + ")"

        if isinstance(node, ast.Call):
            return self._emit_call(node)

        raise TranspileError(f"Unsupported Python expression {type(node).__name__} in {self.spec.qualified_path}")

    def _emit_call(self, call: ast.Call) -> str:
        # Handle method calls on hardware, controls, plates, files, and prompter
        if isinstance(call.func, ast.Attribute):
            method_name = call.func.attr
            owner = self._resolve_object(call.func.value)
            rendered_args = [self._emit_expr(arg) for arg in call.args]

            if isinstance(owner, AxisGroup):
                if method_name == "set_microsteps_per_step" and not owner.is_distributed:
                    return f"SetMicrostepsPerStep({owner.pascal_path}, {', '.join(rendered_args)})"
                pascal_method = _AXIS_METHOD_MAP.get(method_name, method_name)
                return f"{owner.pascal_path}.{pascal_method}({', '.join(rendered_args)})"

            if isinstance(owner, DigitalOutput) and method_name == "turn":
                return f"{owner.pascal_path}.Turn({', '.join(rendered_args)})"

            if isinstance(owner, DigitalInput) and method_name == "turn":
                return f"{owner.pascal_path}.Turn({', '.join(rendered_args)})"

            if isinstance(owner, AnalogOutput) and method_name == "set_voltage":
                return f"{owner.pascal_path}.SetVoltage({', '.join(rendered_args)})"

            if isinstance(owner, PersistentVar):
                if method_name == "set_value":
                    return f"{owner.pascal_path}.SetValue({', '.join(rendered_args)})"
                if method_name == "increment_by":
                    return f"{owner.pascal_path}.IncrementBy({', '.join(rendered_args)})"

            if isinstance(owner, PrompterControl):
                if method_name in ("write", "writeln"):
                    expanded = []
                    for arg in call.args:
                        expanded.extend(self._expand_write_args(arg))
                    pascal_method = "Writeln" if method_name == "writeln" else "Write"
                    return f"Prompter.{pascal_method}({', '.join(expanded)})"
                if method_name == "clear":
                    return "Prompter.Clear"

            if isinstance(owner, Plate) and method_name in _PLATE_METHOD_MAP:
                pascal_method = _PLATE_METHOD_MAP[method_name]
                if not rendered_args:
                    return f"{owner.qualified_path}.{pascal_method}"
                return f"{owner.qualified_path}.{pascal_method}({', '.join(rendered_args)})"

            if isinstance(owner, ControlBase) and method_name in _CONTROL_METHOD_MAP:
                if method_name in ("write", "writeln"):
                    expanded = []
                    for arg in call.args:
                        expanded.extend(self._expand_write_args(arg))
                    pascal_method = "Writeln" if method_name == "writeln" else "Write"
                    return f"{owner.qualified_path}.{pascal_method}({', '.join(expanded)})"
                pascal_method = _CONTROL_METHOD_MAP[method_name]
                if not rendered_args:
                    return f"{owner.qualified_path}.{pascal_method}"
                return f"{owner.qualified_path}.{pascal_method}({', '.join(rendered_args)})"

            if isinstance(owner, HostFileProxy):
                if method_name in ("write", "writeln"):
                    expanded = []
                    for arg in call.args:
                        expanded.extend(self._expand_write_args(arg))
                    pascal_method = "Writeln" if method_name == "writeln" else "Write"
                    return f"{owner.pascal_path}.{pascal_method}({', '.join(expanded)})"
                pascal_method = _FILE_METHOD_MAP.get(method_name, method_name)
                if not rendered_args:
                    return f"{owner.pascal_path}.{pascal_method}"
                return f"{owner.pascal_path}.{pascal_method}({', '.join(rendered_args)})"

            # Module-qualified calls like `s2m.begin_task(...)` or `math.sqrt(...)`
            if isinstance(call.func.value, ast.Name) and call.func.value.id == "math":
                if method_name == "sqrt":
                    return f"Sqrt({', '.join(rendered_args)})"

            return self._emit_rtos_or_builtin_call(method_name, call.args)

        if isinstance(call.func, ast.Name):
            return self._emit_rtos_or_builtin_call(call.func.id, call.args)

        raise TranspileError(f"Unsupported call expression in {self.spec.qualified_path}")

    def _emit_rtos_or_builtin_call(self, func_name: str, args: list[ast.expr]) -> str:
        if func_name in ("begin_task", "abort_task", "task_present") and len(args) == 1:
            pascal_name = {
                "begin_task": "BeginTask",
                "abort_task": "AbortTask",
                "task_present": "TaskPresent",
            }[func_name]
            return f"{pascal_name}(TaskAddr({self._resolve_task_path(args[0])}))"

        if func_name in _RTOS_CALL_MAP:
            pascal_name = _RTOS_CALL_MAP[func_name]
            if not args:
                return pascal_name
            return f"{pascal_name}({', '.join(self._emit_expr(arg) for arg in args)})"

        builtin_map = {
            "abs": "Abs",
            "round": "Round",
            "int": "Trunc",
            "len": "Length",
            "sqrt": "Sqrt",
        }
        if func_name in builtin_map:
            return f"{builtin_map[func_name]}({', '.join(self._emit_expr(arg) for arg in args)})"

        resolved = self.env.get(func_name)
        if isinstance(resolved, ProcedureHandle):
            if not args:
                return resolved.qualified_path
            return f"{resolved.qualified_path}({', '.join(self._emit_expr(arg) for arg in args)})"

        rendered_args = ", ".join(self._emit_expr(arg) for arg in args)
        return f"{func_name}({rendered_args})" if rendered_args else func_name


def ensure_pascal_source(spec: ProcedureSpec) -> str:
    """Return Pascal source for `spec`, transpiling from `python_callable` if needed."""
    if spec.pascal_source.strip():
        return spec.pascal_source.strip()
    if spec.python_callable is not None:
        transpiled = PythonToPascalTranspiler(spec.python_callable, spec).transpile()
        spec.pascal_source = transpiled
        spec.transpiled = True
        return transpiled
    return ""
