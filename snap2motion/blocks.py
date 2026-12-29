"""Snap2Motion graphical block stream models (re-exported from `dsm_tools.ast`) & builder API.

Eliminates duplicate AST/parser definitions by reusing `dsm_tools.ast`'s canonical
`BlockNode`, `BlockField`, and `BlockGap` classes and `douloi_compiler.project_codegen`'s
block-to-Pascal emitter directly.
"""
from __future__ import annotations

from typing import Any

from douloi_compiler.project_codegen import reconstruct_block_stream_pascal
from dsm_tools.ast import (
    BLOCK_CLASSES,
    FIELD_CLASSES,
    SIMPLE_LIST_FIELDS,
    BlockField,
    BlockGap,
    BlockNode,
    parse_ref_line,
)


def _make_static_field(text: str, pascal_code: str | None = None) -> BlockField:
    return BlockField(
        class_name="TStaticField",
        reference=0,
        reference_suffix=" {reference}",
        bounds=[0, 0, 80, 24],
        expression=None,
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
            reference=0,
            reference_suffix=" {reference}",
            reference_link=0,
            reference_link_suffix=" {ReferenceLink}",
            geometry=[20, self._next_y, 16777215, 240, 32],
            fields=fields,
            properties={"flag_1": "TRUE", "flag_2": "FALSE", "flag_3": "TRUE"},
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
            reference=0,
            reference_suffix=" {reference}",
            reference_link=0,
            reference_link_suffix=" {ReferenceLink}",
            geometry=[20, self._next_y, 16777215, 240, 28],
            fields=[],
            properties={"visible": "TRUE", "caption_lines": [text], "code_lines": []},
        )
        self._next_y += 34
        self._control.block_stream.append(node)
        return self


__all__ = [
    "BLOCK_CLASSES",
    "BlockField",
    "BlockGap",
    "BlockNode",
    "FIELD_CLASSES",
    "GraphicalBlockBuilder",
    "SIMPLE_LIST_FIELDS",
    "parse_ref_line",
    "reconstruct_block_stream_pascal",
]
