"""Snap2Motion v1.41 graphical block stream models, parser, Pascal emitter & builder API.

Supports all 12 `BLOCK_CLASSES` and 19 `FIELD_CLASSES` stored in `TControl*.block_stream`
so `.DSM` files with graphical block programs round-trip losslessly, and Python authors can
programmatically compose visual block stacks via `GraphicalBlockBuilder`.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


BLOCK_CLASSES: frozenset[str] = frozenset({
    "TBlock",
    "TBlock_C",
    "TBlock_E",
    "TBlock_H",
    "TBlock_R",
    "TBlock_Tasks",
    "TBlock_Procedure",
    "TBlock_Show",
    "TBlock_OnEvent",
    "TNumericExpression",
    "TBooleanExpression",
    "TComment",
})

FIELD_CLASSES: frozenset[str] = frozenset({
    "TStaticField",
    "TNumericField",
    "TBooleanField",
    "TStringField",
    "TPathNameField",
    "TParameterNameField",
    "TLocalListField",
    "TNumberVariableListField",
    "TBooleanVariableListField",
    "TDigitalInputListField",
    "TDigitalOutputListField",
    "TAnalogInputListField",
    "TNAxisListField",
    "T1AxisListField",
    "TPlateListField",
    "TModbusWordOrNumberListField",
    "TModbusCoilListField",
    "TConditionallyPresentIndexField",
    "TConditionallyPresentAccessorField",
})

SIMPLE_LIST_FIELDS: frozenset[str] = frozenset({
    "TNumberVariableListField",
    "TBooleanVariableListField",
    "TDigitalInputListField",
    "TDigitalOutputListField",
    "TAnalogInputListField",
    "TNAxisListField",
    "T1AxisListField",
    "TPlateListField",
    "TModbusWordOrNumberListField",
    "TModbusCoilListField",
})


def parse_ref_line(line: str) -> tuple[int, str]:
    """Parse lines like `'0 {reference}'` or `'12 {ReferenceLink}'`."""
    head = line.split("{", 1)[0].strip()
    ref_id = int(head)
    raw_suffix = line[len(str(ref_id)) :] if line.startswith(str(ref_id)) else f" {{{line.split('{', 1)[1]}" if "{" in line else ""
    return ref_id, raw_suffix


def _format_pascal_number(raw: str) -> str:
    stripped = raw.strip()
    try:
        numeric_value = float(stripped)
        if numeric_value.is_integer() and abs(numeric_value) < 1e12:
            return str(int(numeric_value))
        return repr(numeric_value)
    except ValueError:
        return stripped


@dataclass
class BlockGap:
    """Link/subgraph delimiter interleaved between graphical `BlockNode` items."""

    values: list[str] = field(default_factory=lambda: ["nil"])
    class_name: str = "BlockGap"

    def to_lines(self) -> list[str]:
        return list(self.values)


@dataclass
class BlockField:
    """One slot inside a graphical `BlockNode` (literal, dropdown, or nested expression)."""

    class_name: str
    reference: int = 0
    reference_suffix: str = " {reference}"
    bounds: list[int] = field(default_factory=lambda: [0, 0, 80, 24])
    expression: BlockNode | None = None
    properties: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def parse(cls, reader: Any) -> BlockField:
        field_class = reader.peek()
        if field_class not in FIELD_CLASSES:
            raise ValueError(f"Unsupported block field class {field_class!r} at line {reader.line_index + 1}")
        reader.next_line()
        reference_id, reference_suffix = parse_ref_line(reader.next_line())
        bounds = [int(token) for token in reader.next_line().split()]
        if len(bounds) != 4:
            raise ValueError(f"Invalid block field bounds at line {reader.line_index}: {bounds!r}")

        expression_tag = reader.peek()
        if expression_tag == "nil":
            reader.next_line()
            nested_expression = None
        elif expression_tag in ("TNumericExpression", "TBooleanExpression"):
            nested_expression = BlockNode.parse(reader)
        else:
            raise ValueError(
                f"Unsupported nested expression {expression_tag!r} at line {reader.line_index + 1}"
            )

        props: dict[str, Any] = {}
        if field_class in ("TStaticField", "TConditionallyPresentAccessorField"):
            props = {key: reader.next_line() for key in ("type_hint", "visible", "caption", "pascal_code")}
        elif field_class in ("TNumericField", "TConditionallyPresentIndexField"):
            if nested_expression is None:
                props = {key: reader.next_line() for key in ("value_type", "enabled", "value", "value_flag")}
        elif field_class == "TBooleanField":
            if nested_expression is None:
                props = {
                    key: reader.next_line()
                    for key in ("value_type", "enabled", "value", "true_label", "false_label")
                }
        elif field_class == "TStringField":
            if nested_expression is None:
                props = {key: reader.next_line() for key in ("value_type", "enabled", "value")}
        elif field_class == "TPathNameField":
            props = {
                key: reader.next_line()
                for key in (
                    "type_hint", "visible", "display_name", "qualified_name",
                    "scope", "member_name", "flag_1", "flag_2", "flag_3",
                )
            }
        elif field_class == "TParameterNameField":
            props = {
                key: reader.next_line()
                for key in (
                    "type_hint", "visible", "display_name", "code_name",
                    "value_type", "result_type", "enabled", "default_value", "value_flag",
                )
            }
        else:
            props = {
                key: reader.next_line()
                for key in ("type_hint", "visible", "display_name", "code_name")
            }
            if field_class in SIMPLE_LIST_FIELDS:
                props["selected_index"] = reader.next_line()
                if field_class == "T1AxisListField":
                    props["extra_flag"] = reader.next_line()
                if field_class == "TPlateListField":
                    choice_count = int(props["selected_index"])
                    props["choices"] = [
                        {"display_name": reader.next_line(), "code_name": reader.next_line()}
                        for _ in range(choice_count)
                    ]
            elif field_class == "TLocalListField":
                choice_count = int(reader.next_line())
                props["choices"] = [
                    {"display_name": reader.next_line(), "code_name": reader.next_line()}
                    for _ in range(choice_count)
                ]

        return cls(
            class_name=field_class,
            reference=reference_id,
            reference_suffix=reference_suffix,
            bounds=bounds,
            expression=nested_expression,
            properties=props,
        )

    def to_lines(self) -> list[str]:
        output_lines = [
            self.class_name,
            f"{self.reference}{self.reference_suffix}",
            " ".join(str(value) for value in self.bounds),
        ]
        output_lines.extend(self.expression.to_lines() if self.expression is not None else ["nil"])
        field_class = self.class_name
        props = self.properties
        if field_class in ("TStaticField", "TConditionallyPresentAccessorField"):
            ordered_keys: tuple[str, ...] = ("type_hint", "visible", "caption", "pascal_code")
        elif field_class in ("TNumericField", "TConditionallyPresentIndexField"):
            ordered_keys = () if self.expression is not None else ("value_type", "enabled", "value", "value_flag")
        elif field_class == "TBooleanField":
            ordered_keys = (
                () if self.expression is not None else ("value_type", "enabled", "value", "true_label", "false_label")
            )
        elif field_class == "TStringField":
            ordered_keys = () if self.expression is not None else ("value_type", "enabled", "value")
        elif field_class == "TPathNameField":
            ordered_keys = (
                "type_hint", "visible", "display_name", "qualified_name",
                "scope", "member_name", "flag_1", "flag_2", "flag_3",
            )
        elif field_class == "TParameterNameField":
            ordered_keys = (
                "type_hint", "visible", "display_name", "code_name",
                "value_type", "result_type", "enabled", "default_value", "value_flag",
            )
        else:
            ordered_keys = ("type_hint", "visible", "display_name", "code_name")

        output_lines.extend(str(props[key]) for key in ordered_keys)
        if field_class in SIMPLE_LIST_FIELDS:
            output_lines.append(str(props["selected_index"]))
            if field_class == "T1AxisListField":
                output_lines.append(str(props["extra_flag"]))
            if field_class == "TPlateListField":
                for choice in props.get("choices", []):
                    output_lines.extend([str(choice["display_name"]), str(choice["code_name"])])
        elif field_class == "TLocalListField":
            choices = props.get("choices", [])
            output_lines.append(str(len(choices)))
            for choice in choices:
                output_lines.extend([str(choice["display_name"]), str(choice["code_name"])])
        return output_lines


@dataclass
class BlockNode:
    """Graphical block statement, container, procedure header, expression, or comment."""

    class_name: str
    reference: int = 0
    reference_suffix: str = " {reference}"
    reference_link: int = 0
    reference_link_suffix: str = " {ReferenceLink}"
    geometry: list[int] = field(default_factory=lambda: [20, 20, 16777215, 220, 32])
    fields: list[BlockField] = field(default_factory=list)
    properties: dict[str, Any] = field(default_factory=lambda: {"flag_1": "TRUE", "flag_2": "FALSE", "flag_3": "TRUE"})

    @classmethod
    def parse(cls, reader: Any) -> BlockNode:
        block_class = reader.peek()
        if block_class not in BLOCK_CLASSES:
            raise ValueError(f"Unsupported block class {block_class!r} at line {reader.line_index + 1}")
        reader.next_line()
        reference_id, reference_suffix = parse_ref_line(reader.next_line())
        reference_link, reference_link_suffix = parse_ref_line(reader.next_line())
        geometry = [int(token) for token in reader.next_line().split()]
        if len(geometry) != 5:
            raise ValueError(f"Invalid block geometry at line {reader.line_index}: {geometry!r}")
        field_count = int(reader.next_line())
        block_fields = [BlockField.parse(reader) for _ in range(field_count)]

        if block_class == "TNumericExpression":
            next_two = reader.peek_slice(2)
            props = (
                {key: reader.next_line() for key in ("value_type", "result_type", "enabled", "default_value", "value_flag")}
                if next_two == ["Number", "Number"]
                else {}
            )
        elif block_class == "TBooleanExpression":
            next_two = reader.peek_slice(2)
            props = (
                {
                    key: reader.next_line()
                    for key in ("value_type", "result_type", "enabled", "default_value", "true_label", "false_label")
                }
                if next_two == ["Boolean", "Boolean"]
                else {}
            )
        elif block_class == "TComment":
            visible = reader.next_line()
            caption_count = int(reader.next_line())
            caption_lines = [reader.next_line() for _ in range(caption_count)]
            code_count = int(reader.next_line())
            code_lines = [reader.next_line() for _ in range(code_count)]
            props = {"visible": visible, "caption_lines": caption_lines, "code_lines": code_lines}
        else:
            props = {key: reader.next_line() for key in ("flag_1", "flag_2", "flag_3")}

        return cls(
            class_name=block_class,
            reference=reference_id,
            reference_suffix=reference_suffix,
            reference_link=reference_link,
            reference_link_suffix=reference_link_suffix,
            geometry=geometry,
            fields=block_fields,
            properties=props,
        )

    def to_lines(self) -> list[str]:
        output_lines = [
            self.class_name,
            f"{self.reference}{self.reference_suffix}",
            f"{self.reference_link}{self.reference_link_suffix}",
            " ".join(str(value) for value in self.geometry),
            str(len(self.fields)),
        ]
        for block_field in self.fields:
            output_lines.extend(block_field.to_lines())
        props = self.properties
        if self.class_name == "TNumericExpression":
            ordered_keys = ("value_type", "result_type", "enabled", "default_value", "value_flag")
        elif self.class_name == "TBooleanExpression":
            ordered_keys = ("value_type", "result_type", "enabled", "default_value", "true_label", "false_label")
        elif self.class_name == "TComment":
            caption_lines = props.get("caption_lines", [])
            code_lines = props.get("code_lines", [])
            output_lines.extend([
                str(props.get("visible", "TRUE")),
                str(len(caption_lines)),
                *caption_lines,
                str(len(code_lines)),
                *code_lines,
            ])
            return output_lines
        else:
            ordered_keys = ("flag_1", "flag_2", "flag_3")
        if props:
            output_lines.extend(str(props[key]) for key in ordered_keys)
        return output_lines


# ---------------------------------------------------------------------------
# Block Stream -> Douloi Pascal Reconstruction
# ---------------------------------------------------------------------------

def _field_to_pascal(block_field: BlockField) -> str:
    if block_field.expression is not None:
        return _expression_block_to_pascal(block_field.expression)
    field_class = block_field.class_name
    props = block_field.properties
    if field_class == "TStaticField":
        return str(props.get("pascal_code", ""))
    if field_class == "TConditionallyPresentAccessorField":
        return str(props.get("pascal_code", "")) if str(props.get("visible", "TRUE")).upper() == "TRUE" else ""
    if field_class == "TConditionallyPresentIndexField":
        if str(props.get("value_flag", "FALSE")).upper() == "TRUE":
            return f"[{_format_pascal_number(str(props.get('value', '1')))}]"
        return ""
    if field_class == "TNumericField":
        return _format_pascal_number(str(props.get("value", "0")))
    if field_class == "TBooleanField":
        return str(props.get("value", "FALSE")).lower()
    if field_class == "TStringField":
        text = str(props.get("value", "")).replace("'", "''")
        return f"'{text}'"
    if field_class == "TPathNameField":
        return str(props.get("qualified_name") or props.get("member_name") or "")
    if field_class == "TParameterNameField":
        return str(props.get("code_name") or _format_pascal_number(str(props.get("default_value", "0"))))
    if field_class in SIMPLE_LIST_FIELDS or field_class == "TLocalListField":
        return str(props.get("code_name", ""))
    return ""


def _expression_block_to_pascal(node: BlockNode) -> str:
    expression_text = "".join(_field_to_pascal(block_field) for block_field in node.fields).strip()
    return f"({expression_text})" if expression_text else "0"


def _block_header_code(node: BlockNode) -> str:
    return "".join(_field_to_pascal(block_field) for block_field in node.fields).strip()


def reconstruct_block_stream_pascal(
    block_stream: list[BlockNode | BlockGap],
    owner_path: str,
) -> tuple[list[str], list[str], list[str], list[tuple[str, str]]]:
    """Convert a control's graphical `block_stream` into Douloi Pascal.

    Returns `(forward_declarations, method_bodies, special_proc_names, on_event_triggers)`.
    """
    if not block_stream:
        return [], [], [], []

    forward_decls: list[str] = []
    method_bodies: list[str] = []
    special_names: list[str] = []
    on_event_triggers: list[tuple[str, str]] = []

    cursor = 0
    stream_len = len(block_stream)

    def emit_statement_block(start_index: int, indent: str) -> tuple[list[str], int]:
        item = block_stream[start_index]
        if item.class_name == "BlockGap":
            return [], start_index + 1
        if item.class_name == "TComment":
            comment_lines = [
                f"{indent}{{ {comment_text} }}"
                for comment_text in item.properties.get("caption_lines", [])
                if comment_text.strip()
            ]
            return comment_lines, start_index + 1

        header_code = _block_header_code(item)
        if item.class_name == "TBlock_Tasks":
            task_op = header_code or "BeginTask"
            index = start_index + 1
            if index < stream_len and block_stream[index].class_name == "BlockGap":
                index += 1
            target_name = ""
            if index < stream_len and block_stream[index].class_name == "TBlock":
                target_name = _block_header_code(block_stream[index]).rstrip(";").strip()
                index += 1
            if index < stream_len and block_stream[index].class_name == "BlockGap":
                index += 1
            if target_name:
                return [f"{indent}{task_op}(TaskAddr({target_name}));"], index
            return [f"{indent}{{ empty {task_op} block }}"], index

        if item.class_name in ("TBlock_C", "TBlock_E"):
            lines = [f"{indent}{header_code}", f"{indent}  begin"]
            index = start_index + 1
            if index < stream_len and block_stream[index].class_name == "BlockGap":
                index += 1
            while index < stream_len:
                current = block_stream[index]
                if current.class_name == "BlockGap":
                    index += 1
                    break
                if current.class_name in ("TBlock_H", "TBlock_Procedure", "TBlock_OnEvent"):
                    break
                nested_lines, index = emit_statement_block(index, indent + "  ")
                lines.extend(nested_lines)
            lines.append(f"{indent}  end;")
            return lines, index

        if item.class_name == "TBlock_R":
            lines = [f"{indent}repeat"]
            index = start_index + 1
            if index < stream_len and block_stream[index].class_name == "BlockGap":
                index += 1
            while index < stream_len:
                current = block_stream[index]
                if current.class_name == "BlockGap":
                    index += 1
                    break
                if current.class_name in ("TBlock_H", "TBlock_Procedure", "TBlock_OnEvent"):
                    break
                nested_lines, index = emit_statement_block(index, indent + "  ")
                lines.extend(nested_lines)
            lines.append(f"{indent}{header_code or 'until true;'}")
            return lines, index

        statement = header_code.strip()
        if statement and not statement.endswith(";"):
            statement += ";"
        return ([f"{indent}{statement}"] if statement else []), start_index + 1

    on_event_counter = 0
    while cursor < stream_len:
        item = block_stream[cursor]
        if item.class_name in ("BlockGap", "TComment"):
            cursor += 1
            continue
        if item.class_name in ("TBlock_H", "TBlock_Procedure", "TBlock_OnEvent"):
            if item.class_name == "TBlock_OnEvent":
                on_event_counter += 1
                proc_name = f"OnEventActions_{on_event_counter}"
                condition_expr = _block_header_code(item) or "false"
                on_event_triggers.append((condition_expr, f"{owner_path}.{proc_name}"))
            else:
                proc_name = (_block_header_code(item) or f"BlockProc_{cursor}").split()[0].rstrip(";")
            forward_decls.append(f"  procedure {proc_name}; forward;")
            if proc_name.upper() in ("SETUP", "AUTOSTART", "AUTOSTARTLAST", "AUTOINITIALIZE"):
                special_names.append(proc_name)
            body_lines = [f"procedure {owner_path}.{proc_name};", "  begin"]
            cursor += 1
            while cursor < stream_len:
                current = block_stream[cursor]
                if current.class_name in ("TBlock_H", "TBlock_Procedure", "TBlock_OnEvent"):
                    break
                if current.class_name == "BlockGap":
                    cursor += 1
                    continue
                emitted_lines, cursor = emit_statement_block(cursor, "  ")
                body_lines.extend(emitted_lines)
            body_lines.append("  end;")
            method_bodies.extend(body_lines)
            method_bodies.append("")
        else:
            cursor += 1

    return forward_decls, method_bodies, special_names, on_event_triggers


# ---------------------------------------------------------------------------
# Programmatic Graphical Block Builder
# ---------------------------------------------------------------------------

def _make_static_field(text: str, pascal_code: str | None = None) -> BlockField:
    return BlockField(
        class_name="TStaticField",
        properties={
            "type_hint": "0",
            "visible": "TRUE",
            "caption": text,
            "pascal_code": text if pascal_code is None else pascal_code,
        },
    )


class GraphicalBlockBuilder:
    """Ergonomic Python builder for Snap2Motion visual `block_stream` programs."""

    def __init__(self, target_control: Any) -> None:
        self._control = target_control
        self._next_y = 20

    def _clear_default_nil_gap(self) -> None:
        stream = self._control.block_stream
        if len(stream) == 1 and isinstance(stream[0], BlockGap) and stream[0].values == ["nil"]:
            stream.clear()

    def _append_node(self, class_name: str, fields: list[BlockField]) -> BlockNode:
        self._clear_default_nil_gap()
        node = BlockNode(
            class_name=class_name,
            geometry=[20, self._next_y, 16777215, 240, 32],
            fields=fields,
        )
        self._next_y += 40
        self._control.block_stream.append(node)
        return node

    def add_procedure_stack(self, name: str) -> GraphicalBlockBuilder:
        self._append_node("TBlock_Procedure", [_make_static_field(name)])
        return self

    def add_on_event_stack(self, condition_pascal: str) -> GraphicalBlockBuilder:
        self._append_node("TBlock_OnEvent", [_make_static_field(condition_pascal)])
        return self

    def statement(self, pascal_statement: str) -> GraphicalBlockBuilder:
        self._append_node("TBlock", [_make_static_field(pascal_statement)])
        return self

    def begin_task_block(self, target_task_path: str) -> GraphicalBlockBuilder:
        self._append_node("TBlock_Tasks", [_make_static_field("BeginTask")])
        self._control.block_stream.append(BlockGap(["nil"]))
        self._append_node("TBlock", [_make_static_field(target_task_path)])
        self._control.block_stream.append(BlockGap(["nil"]))
        return self

    def if_then(self, condition_pascal: str, body_statements: list[str]) -> GraphicalBlockBuilder:
        self._append_node("TBlock_C", [_make_static_field(f"if {condition_pascal} then")])
        self._control.block_stream.append(BlockGap(["nil"]))
        for stmt in body_statements:
            self.statement(stmt)
        self._control.block_stream.append(BlockGap(["nil"]))
        return self

    def if_then_else(
        self,
        condition_pascal: str,
        then_statements: list[str],
        else_statements: list[str],
    ) -> GraphicalBlockBuilder:
        self._append_node("TBlock_C", [_make_static_field(f"if {condition_pascal} then")])
        self._control.block_stream.append(BlockGap(["nil"]))
        for stmt in then_statements:
            self.statement(stmt)
        self._control.block_stream.append(BlockGap(["nil"]))
        self._append_node("TBlock_E", [_make_static_field("else")])
        self._control.block_stream.append(BlockGap(["nil"]))
        for stmt in else_statements:
            self.statement(stmt)
        self._control.block_stream.append(BlockGap(["nil"]))
        return self

    def while_loop(self, condition_pascal: str, body_statements: list[str]) -> GraphicalBlockBuilder:
        self._append_node("TBlock_C", [_make_static_field(f"while {condition_pascal} do")])
        self._control.block_stream.append(BlockGap(["nil"]))
        for stmt in body_statements:
            self.statement(stmt)
        self._control.block_stream.append(BlockGap(["nil"]))
        return self

    def repeat_until(self, condition_pascal: str, body_statements: list[str]) -> GraphicalBlockBuilder:
        self._append_node("TBlock_R", [_make_static_field(f"until {condition_pascal};")])
        self._control.block_stream.append(BlockGap(["nil"]))
        for stmt in body_statements:
            self.statement(stmt)
        self._control.block_stream.append(BlockGap(["nil"]))
        return self

    def comment(self, text: str) -> GraphicalBlockBuilder:
        self._clear_default_nil_gap()
        node = BlockNode(
            class_name="TComment",
            geometry=[20, self._next_y, 16777215, 240, 28],
            fields=[],
            properties={"visible": "TRUE", "caption_lines": [text], "code_lines": []},
        )
        self._next_y += 34
        self._control.block_stream.append(node)
        return self
