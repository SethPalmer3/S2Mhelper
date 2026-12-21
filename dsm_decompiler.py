from __future__ import annotations

from dataclasses import dataclass, field, asdict, fields, MISSING
import json
import argparse
from pathlib import Path
from typing import Callable
import re
import sys

if __name__ == "__main__":
    sys.modules.setdefault("dsm_decompiler", sys.modules[__name__])


# ---------------------------------------------------------------------------
# Formatting Helpers (Object Pascal serialization conventions)
# ---------------------------------------------------------------------------

def parse_bool(line: str) -> bool:
    val = line.strip().upper()
    if val == "TRUE":
        return True
    if val == "FALSE":
        return False
    raise ValueError(f"Expected TRUE/FALSE, got {line!r}")


def format_bool(value: bool) -> str:
    return "TRUE" if value else "FALSE"


def format_pascal_float(value: float) -> str:
    """Format a float to match Object Pascal WriteLn scientific notation:
    e.g. ' 1.00000000000000E+0000' or '-1.00000000000000E+0000'."""
    sign = "-" if value < 0 else " "
    mantissa, exp = f"{abs(value):.14E}".split("E")
    exp_sign = exp[0]
    exp_num = int(exp[1:])
    return f"{sign}{mantissa}E{exp_sign}{exp_num:04d}"


def parse_int_pair(line: str) -> tuple[int, int]:
    parts = line.split()
    return int(parts[0]), int(parts[1])


def parse_ref_line(line: str) -> tuple[int, str]:
    """Parse lines like '0 {reference}' or '0   {persistent index}'."""
    parts = line.split("{", 1)
    ref_id = int(parts[0].strip())
    raw_suffix = line[len(str(ref_id)):]
    return ref_id, raw_suffix


# ---------------------------------------------------------------------------
# Stream Cursor
# ---------------------------------------------------------------------------

class LineReader:
    def __init__(self, text: str) -> None:
        self._lines = text.splitlines()
        self._pos = 0

    def next(self) -> str:
        if self._pos >= len(self._lines):
            raise EOFError(f"Unexpected end of file at line {self._pos + 1}")
        line = self._lines[self._pos]
        self._pos += 1
        return line

    def peek(self) -> str:
        if self._pos >= len(self._lines):
            raise EOFError(f"Unexpected end of file at line {self._pos + 1}")
        return self._lines[self._pos]

    def unknown_element_error(self, category: str, registry: str, preview: int = 35) -> NotImplementedError:
        start = self._pos
        begin, end = max(0, start - 5), min(len(self._lines), start + preview)
        excerpt = "\n".join(
            f"{'>>' if i == start else '  '} {i + 1:6d} | {self._lines[i]!r}"
            for i in range(begin, end)
        )
        name = self._lines[start] if start < len(self._lines) else "<EOF>"
        return NotImplementedError(
            f"Unsupported {category} class {name!r} at input line {start + 1}.\n"
            f"Register a parser in {registry}.\nRaw input context:\n{excerpt}\n"
            "The unknown record boundary cannot be determined automatically; subsequent lines may belong to other records."
        )

    def remaining(self) -> list[str]:
        return self._lines[self._pos:]


# ---------------------------------------------------------------------------
# Hardware / IO Models
# ---------------------------------------------------------------------------

@dataclass
class AxisGroup:
    reference: int
    reference_suffix: str
    name: str
    int_params: list[int]          # 8 fiels; field 0 # of axises, field 2.. axis index
    default_speed: float
    default_accel: float
    default_decel: float
    invert_coords: bool
    counts_per_unit: float
    micro_steps_per_step: int
    flag_2: bool

    @classmethod
    def parse(cls, reader: LineReader) -> AxisGroup:
        class_name = reader.next()
        if class_name != "TAxisGroup":
            raise ValueError(f"Expected TAxisGroup, got {class_name!r}")
        ref, ref_suffix = parse_ref_line(reader.next())
        name = reader.next()
        int_params = [int(reader.next()) for _ in range(8)]
        f1 = float(reader.next())
        f2 = float(reader.next())
        f3 = float(reader.next())
        invert_coords = parse_bool(reader.next())
        f4 = float(reader.next())
        int_last = int(reader.next())
        flag_2 = parse_bool(reader.next())
        return cls(
            reference=ref,
            reference_suffix=ref_suffix,
            name=name,
            int_params=int_params,
            default_speed=f1,
            default_accel=f2,
            default_decel=f3,
            invert_coords=invert_coords,
            counts_per_unit=f4,
            micro_steps_per_step=int_last,
            flag_2=flag_2,
        )

    def to_lines(self) -> list[str]:
        return [
            "TAxisGroup",
            f"{self.reference}{self.reference_suffix}",
            self.name,
            *[str(v) for v in self.int_params],
            format_pascal_float(self.default_speed),
            format_pascal_float(self.default_accel),
            format_pascal_float(self.default_decel),
            format_bool(self.invert_coords),
            format_pascal_float(self.counts_per_unit),
            str(self.micro_steps_per_step),
            format_bool(self.flag_2),
        ]


@dataclass
class NamedIO:
    reference: int
    reference_suffix: str
    name: str
    param_1: int
    io_type: int                   # 1=Input, 2=Output, 3=Analog Input, 4=Analog Output
    channel: int
    inverted: bool
    persistent_index: int
    persistent_suffix: str

    @classmethod
    def parse(cls, reader: LineReader) -> NamedIO:
        class_name = reader.next()
        if class_name != "TNamedIO":
            raise ValueError(f"Expected TNamedIO, got {class_name!r}")
        ref, ref_suffix = parse_ref_line(reader.next())
        name = reader.next()
        param_1 = int(reader.next())
        io_type = int(reader.next())
        channel = int(reader.next())
        inverted = parse_bool(reader.next())
        p_idx, p_suffix = parse_ref_line(reader.next())
        return cls(
            reference=ref,
            reference_suffix=ref_suffix,
            name=name,
            param_1=param_1,
            io_type=io_type,
            channel=channel,
            inverted=inverted,
            persistent_index=p_idx,
            persistent_suffix=p_suffix,
        )

    def to_lines(self) -> list[str]:
        return [
            "TNamedIO",
            f"{self.reference}{self.reference_suffix}",
            self.name,
            str(self.param_1),
            str(self.io_type),
            str(self.channel),
            format_bool(self.inverted),
            f"{self.persistent_index}{self.persistent_suffix}",
        ]


# ---------------------------------------------------------------------------
# User-Defined Data & Pascal Code Models
# ---------------------------------------------------------------------------

def strip_syntax_sugar(stripped_def: str) -> str:
    return re.split(r"[^a-zA-Z0-9_]", stripped_def, maxsplit=1)[0]


def _extract_code_header(code_lines: list[str]) -> tuple[str, str]:
    """Extract (keyword, name) from the first non-blank, non-comment line of a code block."""
    for raw in code_lines:
        s = raw.strip()
        if not s or s.startswith("//") or s.startswith("{"):
            continue
        parts = s.split(None, 1)
        if len(parts) == 2:
            return parts[0], strip_syntax_sugar(parts[1])
        return parts[0], ""
    return "", ""

@dataclass
class DefinedDataItem:
    class_name: str
    reference: int
    reference_suffix: str

    def to_lines(self) -> list[str]:
        raise NotImplementedError


@dataclass
class UserCodeBlock(DefinedDataItem):
    """Covers TUserProcedure, TUserFunction, and TUserType."""
    pre_flag: bool
    source_code: str               # Raw Douloi Pascal source (lines joined by \n)
    post_flag: bool
    type_code_block: str = ""
    defined_name: str = ""

    def __str__(self) -> str:
        return f"{self.type_code_block} {self.defined_name}"

    @classmethod
    def parse(cls, reader: LineReader) -> UserCodeBlock:
        class_name = reader.next()
        if class_name not in ("TUserProcedure", "TUserFunction", "TUserType"):
            raise ValueError(f"Unexpected code block class {class_name!r}")
        ref, ref_suffix = parse_ref_line(reader.next())
        pre_flag = parse_bool(reader.next())
        line_count = int(reader.next())
        code_lines = [reader.next() for _ in range(line_count)]
        post_flag = parse_bool(reader.next())
        type_block, trimmed_defined_name = _extract_code_header(code_lines)
        return cls(
            class_name=class_name,
            reference=ref,
            reference_suffix=ref_suffix,
            pre_flag=pre_flag,
            source_code="\n".join(code_lines),
            post_flag=post_flag,
            type_code_block=type_block,
            defined_name=trimmed_defined_name
        )

    def to_lines(self) -> list[str]:
        code_lines = self.source_code.split("\n") if self.source_code else []
        return [
            self.class_name,
            f"{self.reference}{self.reference_suffix}",
            format_bool(self.pre_flag),
            str(len(code_lines)),
            *code_lines,
            format_bool(self.post_flag),
        ]


@dataclass
class UserVariable(DefinedDataItem):
    flag_1: bool
    name: str
    var_type: str                  # e.g. 'Number'
    flag_2: bool
    initial_value: str             # Stored as str to support numeric/string types
    param_1: int
    param_2: int

    def __str__(self) -> str:
        return f"{self.name}:{self.var_type}"

    @classmethod
    def parse(cls, reader: LineReader) -> UserVariable:
        class_name = reader.next()
        ref, ref_suffix = parse_ref_line(reader.next())
        return cls(
            class_name=class_name,
            reference=ref,
            reference_suffix=ref_suffix,
            flag_1=parse_bool(reader.next()),
            name=reader.next(),
            var_type=reader.next(),
            flag_2=parse_bool(reader.next()),
            initial_value=reader.next(),
            param_1=int(reader.next()),
            param_2=int(reader.next()),
        )

    def to_lines(self) -> list[str]:
        return [
            self.class_name,
            f"{self.reference}{self.reference_suffix}",
            format_bool(self.flag_1),
            self.name,
            self.var_type,
            format_bool(self.flag_2),
            self.initial_value,
            str(self.param_1),
            str(self.param_2),
        ]


@dataclass
class UserConstant(DefinedDataItem):
    flag_1: bool
    name: str
    value: str

    def __str__(self) -> str:
        return f"{self.name}={self.value}"

    @classmethod
    def parse(cls, reader: LineReader) -> UserConstant:
        class_name = reader.next()
        ref, ref_suffix = parse_ref_line(reader.next())
        return cls(
            class_name=class_name,
            reference=ref,
            reference_suffix=ref_suffix,
            flag_1=parse_bool(reader.next()),
            name=reader.next(),
            value=reader.next(),
        )

    def to_lines(self) -> list[str]:
        return [
            self.class_name,
            f"{self.reference}{self.reference_suffix}",
            format_bool(self.flag_1),
            self.name,
            self.value,
        ]


@dataclass
class UserIncludeFile(DefinedDataItem):
    flag_1: bool
    filename: str
    path: str
    display_name: str

    def __str__(self) -> str:
        return self.filename

    @classmethod
    def parse(cls, reader: LineReader) -> UserIncludeFile:
        class_name = reader.next()
        ref, ref_suffix = parse_ref_line(reader.next())
        return cls(
            class_name=class_name,
            reference=ref,
            reference_suffix=ref_suffix,
            flag_1=parse_bool(reader.next()),
            filename=reader.next(),
            path=reader.next(),
            display_name=reader.next(),
        )

    def to_lines(self) -> list[str]:
        return [
            self.class_name,
            f"{self.reference}{self.reference_suffix}",
            format_bool(self.flag_1),
            self.filename,
            self.path,
            self.display_name,
        ]


DEFINED_DATA_REGISTRY: dict[str, Callable[[LineReader], DefinedDataItem]] = {
    "TUserVariable": UserVariable.parse,
    "TUserConstant": UserConstant.parse,
    "TUserType": UserCodeBlock.parse,
    "TUserProcedure": UserCodeBlock.parse,
    "TUserFunction": UserCodeBlock.parse,
    "TUserIncludeFile": UserIncludeFile.parse,
}


def parse_defined_data(reader: LineReader) -> DefinedDataItem:
    class_name = reader.peek()
    parser = DEFINED_DATA_REGISTRY.get(class_name)
    if parser is None:
        raise reader.unknown_element_error("defined data", "DEFINED_DATA_REGISTRY")
    return parser(reader)


# ---------------------------------------------------------------------------
# Douloi graphical program: typed blocks, fields, and expressions
# ---------------------------------------------------------------------------

# A graphical element is length-delimited by its declared field count, never
# by looking ahead for another T-prefixed token (which may be user text).
# Values intentionally retain the Pascal spelling, including spaces and
# exponent formatting. Named keys make fields editable without losing bits.
BLOCK_CLASSES = {
    "TBlock", "TBlock_C", "TBlock_E", "TBlock_H", "TBlock_R",
    "TBlock_Tasks", "TBlock_Procedure", "TBlock_Show", "TBlock_OnEvent",
    "TNumericExpression", "TBooleanExpression", "TComment",
}
FIELD_CLASSES = {
    "TStaticField", "TNumericField", "TBooleanField", "TStringField",
    "TPathNameField", "TParameterNameField", "TLocalListField",
    "TNumberVariableListField", "TBooleanVariableListField",
    "TDigitalInputListField", "TDigitalOutputListField", "TAnalogInputListField",
    "TNAxisListField", "T1AxisListField", "TPlateListField",
    "TModbusWordOrNumberListField", "TModbusCoilListField",
    "TConditionallyPresentIndexField", "TConditionallyPresentAccessorField",
}
SIMPLE_LIST_FIELDS = {
    "TNumberVariableListField", "TBooleanVariableListField", "TDigitalInputListField",
    "TDigitalOutputListField", "TAnalogInputListField", "TNAxisListField",
    "T1AxisListField", "TPlateListField",
    "TModbusWordOrNumberListField", "TModbusCoilListField",
}


def _read_fields(reader: LineReader, labels: tuple[str, ...]) -> dict:
    return {key: reader.next() for key in labels}


@dataclass
class BlockGap:
    """Link/subgraph delimiters interleaved with blocks in the native stream."""
    values: list[str]
    class_name: str = 'BlockGap'

    def to_lines(self) -> list[str]:
        return list(self.values)


@dataclass
class BlockField:
    class_name: str
    reference: int
    reference_suffix: str
    bounds: list[int]             # left, top, right, bottom
    expression: BlockNode | None # Nested expression replacing 'nil'
    properties: dict             # Named field values, not an opaque payload

    @classmethod
    def parse(cls, reader: LineReader) -> BlockField:
        kind = reader.peek()
        if kind not in FIELD_CLASSES:
            raise reader.unknown_element_error('block field', 'FIELD_CLASSES')
        reader.next()
        ref, suffix = parse_ref_line(reader.next())
        bounds = [int(v) for v in reader.next().split()]
        if len(bounds) != 4:
            raise ValueError(f"Invalid field rectangle at line {reader._pos}")
        link = reader.peek()
        if link == 'nil':
            reader.next()
            expr = None
        elif link in ('TNumericExpression', 'TBooleanExpression'):
            expr = BlockNode.parse(reader)
        else:
            raise reader.unknown_element_error('nested expression', 'BLOCK_CLASSES')
        p: dict = {}
        if kind in ('TStaticField', 'TConditionallyPresentAccessorField'):
            p = _read_fields(reader, ('type_hint', 'visible', 'caption', 'pascal_code'))
        elif kind in ('TNumericField', 'TConditionallyPresentIndexField'):
            if expr is None:
                p = _read_fields(reader, ('value_type', 'enabled', 'value', 'value_flag'))

        elif kind == 'TBooleanField':
            if expr is None:
                p = _read_fields(reader, ('value_type', 'enabled', 'value', 'true_label', 'false_label'))
        elif kind == 'TStringField':
            if expr is None:
                p = _read_fields(reader, ('value_type', 'enabled', 'value'))
        elif kind == 'TPathNameField':
            p = _read_fields(reader, ('type_hint', 'visible', 'display_name',
                                      'qualified_name', 'scope', 'member_name',
                                      'flag_1', 'flag_2', 'flag_3'))
        elif kind == 'TParameterNameField':
            p = _read_fields(reader, ('type_hint', 'visible', 'display_name', 'code_name',
                                      'value_type', 'result_type', 'enabled',
                                      'default_value', 'value_flag'))
        else:
            p = _read_fields(reader, ('type_hint', 'visible', 'display_name', 'code_name'))
            if kind in SIMPLE_LIST_FIELDS:
                p['selected_index'] = reader.next()
                if kind == 'T1AxisListField':
                    p['extra_flag'] = reader.next()
                if kind == 'TPlateListField':
                    # Unlike axis or I/O lists, the plate choices are serialized.
                    count = int(p['selected_index'])
                    p['choices'] = [dict(zip(('display_name', 'code_name'),
                                            (reader.next(), reader.next())))
                                    for _ in range(count)]
            elif kind == 'TLocalListField':
                n = int(reader.next())
                p['choices'] = [dict(zip(('display_name', 'code_name'),
                                        (reader.next(), reader.next()))) for _ in range(n)]
            else:
                raise reader.unknown_element_error('block field', 'FIELD_CLASSES')
        return cls(kind, ref, suffix, bounds, expr, p)

    def to_lines(self) -> list[str]:
        lines = [self.class_name, f'{self.reference}{self.reference_suffix}',
                 ' '.join(map(str, self.bounds))]
        lines.extend(self.expression.to_lines() if self.expression else ['nil'])
        k, p = self.class_name, self.properties
        if k in ('TStaticField', 'TConditionallyPresentAccessorField'):
            keys = ('type_hint', 'visible', 'caption', 'pascal_code')
        elif k in ('TNumericField', 'TConditionallyPresentIndexField'):
            keys = () if self.expression else ('value_type', 'enabled', 'value', 'value_flag')
        elif k == 'TBooleanField':
            keys = () if self.expression else ('value_type', 'enabled', 'value', 'true_label', 'false_label')
        elif k == 'TStringField':
            keys = () if self.expression else ('value_type', 'enabled', 'value')
        elif k == 'TPathNameField':
            keys = ('type_hint', 'visible', 'display_name', 'qualified_name', 'scope',
                    'member_name', 'flag_1', 'flag_2', 'flag_3')
        elif k == 'TParameterNameField':
            keys = ('type_hint', 'visible', 'display_name', 'code_name',
                    'value_type', 'result_type', 'enabled', 'default_value', 'value_flag')
        else:
            keys = ('type_hint', 'visible', 'display_name', 'code_name')
        lines.extend(p[key] for key in keys)
        if k in SIMPLE_LIST_FIELDS:
            lines.append(p['selected_index'])
            if k == 'T1AxisListField':
                lines.append(p['extra_flag'])
            if k == 'TPlateListField':
                for choice in p['choices']:
                    lines.extend([choice['display_name'], choice['code_name']])
        elif k == 'TLocalListField':
            lines.append(str(len(p['choices'])))
            for choice in p['choices']:
                lines.extend([choice['display_name'], choice['code_name']])
        return lines


@dataclass
class BlockNode:
    class_name: str
    reference: int
    reference_suffix: str
    reference_link: int
    reference_link_suffix: str
    geometry: list[int]          # x, y, color/style, width, height
    fields: list[BlockField]
    properties: dict             # Flags, expression result, or comment lines

    @classmethod
    def parse(cls, reader: LineReader) -> BlockNode:
        kind = reader.peek()
        if kind not in BLOCK_CLASSES:
            raise reader.unknown_element_error('block / expression', 'BLOCK_CLASSES')
        reader.next()
        ref, suffix = parse_ref_line(reader.next())
        link, link_suffix = parse_ref_line(reader.next())
        geometry = [int(v) for v in reader.next().split()]
        if len(geometry) != 5:
            raise ValueError(f"Invalid block geometry at line {reader._pos}")
        count = int(reader.next())
        entries = [BlockField.parse(reader) for _ in range(count)]
        if kind == 'TNumericExpression':
            p = (_read_fields(reader, ('value_type', 'result_type', 'enabled',
                                       'default_value', 'value_flag'))
                 if reader._lines[reader._pos:reader._pos + 2] == ['Number', 'Number'] else {})
        elif kind == 'TBooleanExpression':
            p = (_read_fields(reader, ('value_type', 'result_type', 'enabled',
                                       'default_value', 'true_label', 'false_label'))
                 if reader._lines[reader._pos:reader._pos + 2] == ['Boolean', 'Boolean'] else {})
        elif kind == 'TComment':
            p = {'visible': reader.next()}
            n = int(reader.next())
            p['caption_lines'] = [reader.next() for _ in range(n)]
            m = int(reader.next())
            p['code_lines'] = [reader.next() for _ in range(m)]
        else:
            p = _read_fields(reader, ('flag_1', 'flag_2', 'flag_3'))
        return cls(kind, ref, suffix, link, link_suffix, geometry, entries, p)

    def iter_blocks(self):
        """Yield this block/expression, then its nested expression blocks."""
        yield self
        for entry in self.fields:
            if entry.expression:
                yield from entry.expression.iter_blocks()

    def iter_fields(self):
        """Yield all fields, including those inside nested expressions."""
        for entry in self.fields:
            yield entry
            if entry.expression:
                yield from entry.expression.iter_fields()

    def to_lines(self) -> list[str]:
        lines = [self.class_name, f'{self.reference}{self.reference_suffix}',
                 f'{self.reference_link}{self.reference_link_suffix}',
                 ' '.join(map(str, self.geometry)), str(len(self.fields))]
        for entry in self.fields:
            lines.extend(entry.to_lines())
        p = self.properties
        if self.class_name == 'TNumericExpression':
            keys = ('value_type', 'result_type', 'enabled', 'default_value', 'value_flag')
        elif self.class_name == 'TBooleanExpression':
            keys = ('value_type', 'result_type', 'enabled', 'default_value',
                    'true_label', 'false_label')
        elif self.class_name == 'TComment':
            lines.extend([p['visible'], str(len(p['caption_lines'])),
                          *p['caption_lines'], str(len(p['code_lines'])), *p['code_lines']])
            return lines
        else:
            keys = ('flag_1', 'flag_2', 'flag_3')
        if p:
            lines.extend(p[key] for key in keys)
        return lines


def _restore_block(data: dict) -> BlockNode:
    item = dict(data)
    item['fields'] = [_restore_field(x) for x in data['fields']]
    if item['class_name'] not in BLOCK_CLASSES:
        raise ValueError(f"Unknown JSON block class {item['class_name']!r}")
    return _restore(BlockNode, item)


def _restore_field(data: dict) -> BlockField:
    item = dict(data)
    if item['class_name'] not in FIELD_CLASSES:
        raise ValueError(f"Unknown JSON field class {item['class_name']!r}")
    item['expression'] = _restore_block(item['expression']) if item['expression'] else None
    return _restore(BlockField, item)


# ---------------------------------------------------------------------------
# UI Control Models
# ---------------------------------------------------------------------------

@dataclass
class BaseControl:
    class_name: str
    reference: int
    reference_suffix: str
    name: str
    top_left: tuple[int, int]
    bottom_right: tuple[int, int]
    bg_color: int                  # Delphi TColor (BGR int or negative system color)
    font_name: str
    font_flag: int
    font_color: int
    font_size: int
    extra_int: int
    procedures: list[UserCodeBlock]
    block_stream: list[BlockNode | BlockGap] # Typed blocks and link/subgraph delimiters
    diagnostic_marker: str         # Typically '0 0  diagnostic marker'

    @classmethod
    def _parse_base_fields(cls, class_name: str, reader: LineReader) -> dict:
        ref, ref_suffix = parse_ref_line(reader.next())
        name = reader.next()
        top_left = parse_int_pair(reader.next())
        bottom_right = parse_int_pair(reader.next())
        bg_color = int(reader.next())
        font_name = reader.next()
        font_flag = int(reader.next())
        font_color = int(reader.next())
        font_size = int(reader.next())
        extra_int = int(reader.next())
        proc_count = int(reader.next())
        procedures = [UserCodeBlock.parse(reader) for _ in range(proc_count)]
        # Graphical records are not simply a flat block list: nil, Boolean,
        # and occasionally numeric link markers delimit subgraphs. Parse all
        # declared blocks/fields, and preserve only the linking runs as gaps.
        block_stream: list[BlockNode | BlockGap] = []
        while '  diagnostic marker' not in reader.peek():
            if reader.peek() in BLOCK_CLASSES:
                block_stream.append(BlockNode.parse(reader))
            else:
                gap = []
                while reader.peek() not in BLOCK_CLASSES and '  diagnostic marker' not in reader.peek():
                    # Refuse to silently flatten a previously unseen graphical
                    # class into marker strings. Native records start with a
                    # class name followed by a {reference} header.
                    if (re.fullmatch(r'T[A-Z][A-Za-z_0-9]*', reader.peek())
                            and reader._pos + 1 < len(reader._lines)
                            and re.fullmatch(r'\s*-?\d+\s*\{reference\}',
                                             reader._lines[reader._pos + 1])):
                        raise reader.unknown_element_error('graphical block', 'BLOCK_CLASSES')
                    gap.append(reader.next())
                block_stream.append(BlockGap(gap))
        diagnostic_marker = reader.next()
        return {
            "class_name": class_name,
            "reference": ref,
            "reference_suffix": ref_suffix,
            "name": name,
            "top_left": top_left,
            "bottom_right": bottom_right,
            "bg_color": bg_color,
            "font_name": font_name,
            "font_flag": font_flag,
            "font_color": font_color,
            "font_size": font_size,
            "extra_int": extra_int,
            "procedures": procedures,
            "block_stream": block_stream,
            "diagnostic_marker": diagnostic_marker,
        }

    def _base_to_lines(self) -> list[str]:
        lines = [
            self.class_name,
            f"{self.reference}{self.reference_suffix}",
            self.name,
            f"{self.top_left[0]} {self.top_left[1]}",
            f"{self.bottom_right[0]} {self.bottom_right[1]}",
            str(self.bg_color),
            self.font_name,
            str(self.font_flag),
            str(self.font_color),
            str(self.font_size),
            str(self.extra_int),
            str(len(self.procedures)),
        ]
        for proc in self.procedures:
            lines.extend(proc.to_lines())
        for item in self.block_stream:
            lines.extend(item.to_lines())
        lines.append(self.diagnostic_marker)
        return lines

    def to_lines(self) -> list[str]:
        raise NotImplementedError


@dataclass
class ControlPlate(BaseControl):
    title: str = ""
    children: list[BaseControl] = field(default_factory=list)
    defined_data: list[DefinedDataItem] = field(default_factory=list)
    window_style: int = 0          # Win32 style bitmask
    flag_1: bool = True
    flag_2: bool = False
    tail_int: int = 1
    declared_child_count: int | None = None  # Preserve project metadata when discrepant

    @classmethod
    def parse(cls, reader: LineReader, *, strict: bool = False) -> ControlPlate:
        """
        Extract data from file
        """
        class_name = reader.next() # TUserProcedure etc.
        base = cls._parse_base_fields(class_name, reader)
        title = reader.next()
        child_count = int(reader.next())
        children = []
        for _ in range(child_count):
            # Some files declare more child slots than populated records.
            if (not strict
                    and reader.peek().isdigit()
                    and reader._pos + 1 < len(reader._lines)
                    and reader._lines[reader._pos + 1] in DEFINED_DATA_REGISTRY):
                break
            children.append(parse_control(reader, strict=strict))
        data_count = int(reader.next())
        defined_data = [parse_defined_data(reader) for _ in range(data_count)]
        window_style = int(reader.next())
        flag_1 = parse_bool(reader.next())
        flag_2 = parse_bool(reader.next())
        tail_int = int(reader.next())
        return cls(
            **base,
            title=title,
            children=children,
            defined_data=defined_data,
            window_style=window_style,
            flag_1=flag_1,
            flag_2=flag_2,
            tail_int=tail_int,
            declared_child_count=child_count,
        )

    def to_lines(self) -> list[str]:
        """
        To recompile a project
        """
        lines = self._base_to_lines()
        lines.append(self.title)
        lines.append(str(self.declared_child_count if self.declared_child_count is not None else len(self.children)))
        for child in self.children:
            lines.extend(child.to_lines())
        lines.append(str(len(self.defined_data)))
        for item in self.defined_data:
            lines.extend(item.to_lines())
        lines.extend([
            str(self.window_style),
            format_bool(self.flag_1),
            format_bool(self.flag_2),
            str(self.tail_int),
        ])
        return lines


@dataclass
class ControlStatic(BaseControl):
    text: str = ""
    tail_int: int = 0

    @classmethod
    def parse(cls, reader: LineReader) -> ControlStatic:
        class_name = reader.next()
        base = cls._parse_base_fields(class_name, reader)
        text = reader.next()
        tail_int = int(reader.next())
        return cls(**base, text=text, tail_int=tail_int)

    def to_lines(self) -> list[str]:
        lines = self._base_to_lines()
        lines.append(self.text)
        lines.append(str(self.tail_int))
        return lines

@dataclass
class ControlEditor(BaseControl):
    default_value: str = ""
    text_alignment: int = 0# 0 = left, 1 = center, 2 = right

    @classmethod
    def parse(cls, reader: LineReader) -> ControlEditor:
        class_name = reader.next()
        base = cls._parse_base_fields(class_name, reader)
        default_value = reader.next()
        text_alignment = int(reader.next())
        return cls(
                **base,
                default_value=default_value,
                text_alignment=text_alignment,
            )

    def to_lines(self) -> list[str]:
        lines = self._base_to_lines()
        lines.append(self.default_value)
        lines.append(str(self.text_alignment))
        return lines

@dataclass
class ControlListBox(BaseControl):
    """Snap2Motion TControlListBox (ULists).

    Binary-verified against Snap2Motion.exe (TControlListBox.Save @ 0x0073c67c,
    TControlListBox.Load @ 0x0073c6cc, TControlListBox.Create @ 0x0073bd3c):
    immediately after BaseControl fields, exactly three tail lines are stored:
      1. list_style (int, +0x40): 1 = Always Present Full Size, 2 = Drop Down Style List
      2. flag_1 (bool, +0x44): legacy/reserved boolean (default FALSE)
      3. flag_2 (bool, +0x45): legacy/reserved boolean (default TRUE)
    List items are never serialized in .DSM files; they are populated at runtime
    via Douloi Pascal Write/Writeln calls.
    """
    list_style: int = 1  # 1 = Always Present Full Size, 2 = Drop Down Style List
    flag_1: bool = False
    flag_2: bool = True

    @classmethod
    def parse(cls, reader: LineReader) -> ControlListBox:
        class_name = reader.next()
        base = cls._parse_base_fields(class_name, reader)
        list_style = int(reader.next())
        flag_1 = parse_bool(reader.next())
        flag_2 = parse_bool(reader.next())
        return cls(
            **base,
            list_style=list_style,
            flag_1=flag_1,
            flag_2=flag_2,
        )

    def to_lines(self) -> list[str]:
        lines = self._base_to_lines()
        lines.append(str(self.list_style))
        lines.append(format_bool(self.flag_1))
        lines.append(format_bool(self.flag_2))
        return lines

@dataclass
class ControlButton(BaseControl):
    caption: str = ""
    checked_flag: bool = False

    @classmethod
    def parse(cls, reader: LineReader) -> ControlButton:
        name = reader.next()
        base = cls._parse_base_fields(name, reader)
        return cls(**base, caption=reader.next(), checked_flag=parse_bool(reader.next()))

    def to_lines(self) -> list[str]:
        return self._base_to_lines() + [self.caption, format_bool(self.checked_flag)]


@dataclass
class ControlBitmapPart:
    """Visual bitmap graphic part child inside a TControlPlate (TBitmapPart).

    Unlike BaseControl subclasses, TBitmapPart has no font, procedures,
    block_stream, or diagnostic marker — it stores bounds, transparent color,
    pixel offset, dimensions, and `width * height` hex color lines.
    """
    class_name: str = "TBitmapPart"
    reference: int = 0
    reference_suffix: str = " {reference}"
    name: str = ""
    top_left: tuple[int, int] = (0, 0)
    bottom_right: tuple[int, int] = (0, 0)
    bg_color: int = 536870911
    offset: tuple[int, int] = (0, 0)
    width: int = 0
    height: int = 0
    pixels: list[str] = field(default_factory=list)

    @classmethod
    def parse(cls, reader: LineReader) -> ControlBitmapPart:
        class_name = reader.next()
        ref, ref_suffix = parse_ref_line(reader.next())
        name = reader.next()
        top_left = parse_int_pair(reader.next())
        bottom_right = parse_int_pair(reader.next())
        bg_color = int(reader.next())
        offset = parse_int_pair(reader.next())
        width = int(reader.next())
        height = int(reader.next())
        pixel_count = max(0, width) * max(0, height)
        pixels = [reader.next() for _ in range(pixel_count)]
        return cls(
            class_name=class_name,
            reference=ref,
            reference_suffix=ref_suffix,
            name=name,
            top_left=top_left,
            bottom_right=bottom_right,
            bg_color=bg_color,
            offset=offset,
            width=width,
            height=height,
            pixels=pixels,
        )

    def to_lines(self) -> list[str]:
        return [
            self.class_name,
            f"{self.reference}{self.reference_suffix}",
            self.name,
            f"{self.top_left[0]} {self.top_left[1]}",
            f"{self.bottom_right[0]} {self.bottom_right[1]}",
            str(self.bg_color),
            f"{self.offset[0]} {self.offset[1]}",
            str(self.width),
            str(self.height),
            *self.pixels,
        ]


CONTROL_REGISTRY: dict[str, Callable[[LineReader], BaseControl | ControlBitmapPart]] = {
    "TControlPlate": ControlPlate.parse,
    "TControlButton": ControlButton.parse,
    "TControlStatic": ControlStatic.parse,
    "TControlEditor": ControlEditor.parse,
    "TControlListBox": ControlListBox.parse,
    "TBitmapPart": ControlBitmapPart.parse,
}


def parse_control(reader: LineReader, *, strict: bool = False) -> BaseControl:
    class_name = reader.peek()
    parser = CONTROL_REGISTRY.get(class_name)
    if parser is None:
        raise reader.unknown_element_error("control", "CONTROL_REGISTRY")
    if class_name == "TControlPlate":
        return ControlPlate.parse(reader, strict=strict)
    return parser(reader)


# ---------------------------------------------------------------------------
# Project Root & Footer
# ---------------------------------------------------------------------------

@dataclass
class ProjectFooter:
    startup_screen: int            # e.g. 2; 0 = blocks, 1 = setup, 2 = console
    sample_rate: int               # e.g. 1000
    flag_1: bool                   # e.g. FALSE
    num_defines: int               # e.g. 0
    define_constants: list[tuple[str, str, bool]]
    param_4: int                   # e.g. 1
    extra_text: str                # Typically empty line "" or .enc include
    custom_colors: list[str] = field(default_factory=list)
    trailing_lines: list[str] = field(default_factory=list)
    has_custom_colors: bool = True

    @classmethod
    def parse(cls, reader: LineReader) -> ProjectFooter:
        startup_screen = int(reader.next())
        sample_rate = int(reader.next())
        flag_1 = parse_bool(reader.next())
        num_defines = int(reader.next())
        define_constants = []
        for _ in range(num_defines):
            define_desc = reader.next()
            define_def = reader.next()
            post_define_flag = parse_bool(reader.next())
            define_constants.append((define_desc, define_def, post_define_flag))
        param_4 = int(reader.next())
        extra_text = reader.next()
        if reader._pos >= len(reader._lines):
            return cls(
                startup_screen=startup_screen,
                sample_rate=sample_rate,
                flag_1=flag_1,
                num_defines=num_defines,
                define_constants=define_constants,
                param_4=param_4,
                extra_text=extra_text,
                custom_colors=[],
                trailing_lines=[],
                has_custom_colors=False,
            )
        color_count = int(reader.next())
        custom_colors = [reader.next() for _ in range(color_count)]
        trailing_lines = reader.remaining()
        reader._pos = len(reader._lines)
        return cls(
            startup_screen=startup_screen,
            sample_rate=sample_rate,
            flag_1=flag_1,
            num_defines=num_defines,
            define_constants=define_constants,
            param_4=param_4,
            extra_text=extra_text,
            custom_colors=custom_colors,
            trailing_lines=trailing_lines,
            has_custom_colors=True,
        )

    def to_lines(self) -> list[str]:
        define_list = [
            item
            for desc, definition, flag in self.define_constants
            for item in (desc, definition, format_bool(flag))
        ]
        lines = [
            str(self.startup_screen),
            str(self.sample_rate),
            format_bool(self.flag_1),
            str(len(self.define_constants)),
            *define_list,
            str(self.param_4),
            self.extra_text,
        ]
        if self.has_custom_colors or self.custom_colors or self.trailing_lines:
            lines.append(str(len(self.custom_colors)))
            lines.extend(self.custom_colors)
            lines.extend(self.trailing_lines)
        return lines


@dataclass
class DouloiProject:
    header: str
    version: str
    axis_groups: list[AxisGroup]
    named_ios: list[NamedIO]
    controls: list[BaseControl]
    footer: ProjectFooter

    def iter_graphical_blocks(self):
        """Walk all controls and yield their blocks, including expressions."""
        def walk_control(control):
            for item in getattr(control, "block_stream", ()):
                if isinstance(item, BlockNode):
                    yield from item.iter_blocks()
            if isinstance(control, ControlPlate):
                for child in control.children:
                    yield from walk_control(child)
        for control in self.controls:
            yield from walk_control(control)

    def to_dict(self) -> dict:
        return asdict(self)

    def to_json(
        self,
        indent: int = 2,
        *,
        validate: bool = False,
        auto_fix: bool = True,
        strict_refs: bool = False,
    ) -> str:
        if validate:
            report = self.validate(auto_fix=auto_fix, strict_refs=strict_refs)
            if not report.ok:
                raise DSMValidationError(report)
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=True)

    def dump_json(
        self,
        path: str | Path,
        indent: int = 2,
        *,
        validate: bool = True,
        auto_fix: bool = True,
        strict_refs: bool = False,
    ) -> ValidationReport | None:
        report: ValidationReport | None = None
        if validate:
            report = self.validate(auto_fix=auto_fix, strict_refs=strict_refs)
            if not report.ok:
                raise DSMValidationError(report)
        Path(path).write_text(json.dumps(self.to_dict(), indent=indent, ensure_ascii=True) + "\n", encoding="utf-8")
        return report

    @classmethod
    def from_dict(cls, data: dict) -> DouloiProject:
        if not isinstance(data, dict) or data.get("header") != "Douloi Block Program":
            raise ValueError("Invalid Douloi JSON project root/header")
        return cls(
            header=data["header"], version=data["version"],
            axis_groups=[_restore(AxisGroup, x) for x in data["axis_groups"]],
            named_ios=[_restore(NamedIO, x) for x in data["named_ios"]],
            controls=[_restore_control(x) for x in data["controls"]],
            footer=_restore(ProjectFooter, data["footer"]),
        )

    @classmethod
    def from_json(cls, text: str) -> DouloiProject:
        return cls.from_dict(json.loads(text))

    @classmethod
    def load_workspace(cls, workspace_dir: str | Path) -> DouloiProject:
        """Load a split workspace directory (`project.json` + `code/*.pas`)."""
        return import_workspace(workspace_dir)

    def dump_workspace(
        self,
        workspace_dir: str | Path,
        *,
        validate: bool = True,
        auto_fix: bool = True,
        strict_refs: bool = False,
    ) -> tuple[ValidationReport | None, int]:
        """Export project into a Git-friendly split workspace (`project.json` + `code/*.pas`)."""
        return export_workspace(
            self,
            workspace_dir,
            validate=validate,
            auto_fix=auto_fix,
            strict_refs=strict_refs,
        )

    @classmethod
    def load_json(cls, path: str | Path) -> DouloiProject:
        return cls.from_json(Path(path).read_text(encoding="utf-8"))

    @classmethod
    def loads(cls, text: str, *, strict: bool = False) -> DouloiProject:
        reader = LineReader(text)
        header = reader.next()
        if header != "Douloi Block Program":
            raise ValueError(f"Invalid header: {header!r}")
        version = reader.next()

        axis_count = int(reader.next())
        axis_groups = [AxisGroup.parse(reader) for _ in range(axis_count)]

        io_count = int(reader.next())
        named_ios = [NamedIO.parse(reader) for _ in range(io_count)]

        control_count = int(reader.next())
        controls = [parse_control(reader, strict=strict) for _ in range(control_count)]

        footer = ProjectFooter.parse(reader)
        return cls(
            header=header,
            version=version,
            axis_groups=axis_groups,
            named_ios=named_ios,
            controls=controls,
            footer=footer,
        )

    @classmethod
    def load(cls, path: str | Path, *, strict: bool = False) -> DouloiProject:
        return cls.loads(Path(path).read_text(encoding="latin-1"), strict=strict)

    def validate(
        self,
        *,
        auto_fix: bool = True,
        strict_refs: bool = False,
    ) -> ValidationReport:
        """Validate (and optionally auto-fix) DSM/JSON project structural & Douloi Pascal integrity."""
        return validate_project(self, auto_fix=auto_fix, strict_refs=strict_refs)

    def trim(
        self,
        options: TrimOptions | None = None,
        *,
        measure_target: str | None = None,
        compile_to_flash: bool = True,
        snap_dir: str | Path = r"C:\Program Files (x86)\Snap2Motion",
    ) -> TrimReport:
        """Safely slim down unused stubs, dead code/variables, and repeated call patterns."""
        return trim_project(
            self,
            options,
            measure_target=measure_target,
            compile_to_flash=compile_to_flash,
            snap_dir=snap_dir,
        )

    def dumps(
        self,
        line_ending: str = "\r\n",
        *,
        validate: bool = True,
        auto_fix: bool = True,
        strict_refs: bool = False,
        verify_roundtrip: bool = False,
    ) -> str:
        if validate:
            report = self.validate(auto_fix=auto_fix, strict_refs=strict_refs)
            if not report.ok:
                raise DSMValidationError(report)

        lines: list[str] = [self.header, self.version]

        lines.append(str(len(self.axis_groups)))
        for ag in self.axis_groups:
            lines.extend(ag.to_lines())

        lines.append(str(len(self.named_ios)))
        for io in self.named_ios:
            lines.extend(io.to_lines())

        lines.append(str(len(self.controls)))
        for ctrl in self.controls:
            lines.extend(ctrl.to_lines())

        lines.extend(self.footer.to_lines())
        text = line_ending.join(lines) + line_ending

        if verify_roundtrip:
            try:
                DouloiProject.loads(text, strict=True)
            except Exception as exc:
                rep = ValidationReport(issues=[
                    ValidationIssue(
                        severity="error",
                        code="ROUNDTRIP_PARSE_FAILED",
                        location="<serialized .dsm>",
                        message=f"Generated .DSM failed strict Snap2Motion re-parse: {exc}",
                        hint="Check plate child counts, block_stream terminators ('nil'), and diagnostic markers.",
                    )
                ])
                raise DSMValidationError(rep) from exc
        return text

    def dump(
        self,
        path: str | Path,
        line_ending: str = "\r\n",
        *,
        validate: bool = True,
        auto_fix: bool = True,
        strict_refs: bool = False,
        verify_roundtrip: bool = True,
    ) -> ValidationReport | None:
        report: ValidationReport | None = None
        if validate:
            report = self.validate(auto_fix=auto_fix, strict_refs=strict_refs)
            if not report.ok:
                raise DSMValidationError(report)
        text = self.dumps(
            line_ending,
            validate=False,
            verify_roundtrip=verify_roundtrip,
        )
        Path(path).write_bytes(text.encode("latin-1"))
        return report


# ---------------------------------------------------------------------------
# JSON reconstruction and command-line conversion
# ---------------------------------------------------------------------------
def _restore(model: type, data: dict):
    if not isinstance(data, dict):
        raise ValueError(f"Expected JSON object for {model.__name__}")
    schema = {f.name: f for f in fields(model)}
    missing = {name for name, f in schema.items()
               if f.default is MISSING and f.default_factory is MISSING} - data.keys()
    extra = data.keys() - schema.keys()
    if missing or extra:
        raise ValueError(f"Invalid {model.__name__} fields: missing={sorted(missing)}, extra={sorted(extra)}")
    values = dict(data)
    if issubclass(model, BaseControl):
        values["top_left"] = tuple(values["top_left"])
        values["bottom_right"] = tuple(values["bottom_right"])
        values["procedures"] = [_restore(UserCodeBlock, x) for x in values["procedures"]]
        values["block_stream"] = [(_restore(BlockGap, x) if x.get('class_name') == 'BlockGap'
                                   else _restore_block(x)) for x in values["block_stream"]]
    elif model is ControlBitmapPart:
        values["top_left"] = tuple(values["top_left"])
        values["bottom_right"] = tuple(values["bottom_right"])
        values["offset"] = tuple(values["offset"])
    if model is ControlPlate:
        values["children"] = [_restore_control(x) for x in values["children"]]
        values["defined_data"] = [_restore_defined(x) for x in values["defined_data"]]
    return model(**values)


def _restore_control(data: dict) -> BaseControl | ControlBitmapPart:
    models = {
        "TControlPlate": ControlPlate,
        "TControlButton": ControlButton,
        "TControlStatic": ControlStatic,
        "TControlEditor": ControlEditor,
        "TControlListBox": ControlListBox,
        "TBitmapPart": ControlBitmapPart,
    }
    kind = data.get("class_name") if isinstance(data, dict) else None
    if kind not in models:
        raise ValueError(f"Unsupported JSON control class {kind!r}")
    return _restore(models[kind], data)


def _restore_defined(data: dict) -> DefinedDataItem:
    models = {"TUserVariable": UserVariable, "TUserConstant": UserConstant,
              "TUserType": UserCodeBlock, "TUserProcedure": UserCodeBlock,
              "TUserFunction": UserCodeBlock, "TUserIncludeFile": UserIncludeFile}
    kind = data.get("class_name") if isinstance(data, dict) else None
    if kind not in models:
        raise ValueError(f"Unsupported JSON defined data class {kind!r}")
    return _restore(models[kind], data)



# Re-export validation, workspace, & trimming helpers for backwards compatibility
from dsm_tools.trimmer import (  # noqa: E402
    CompiledSizeSnapshot,
    TrimOptions,
    TrimReport,
    measure_compiled_size,
    trim_project,
)
from dsm_tools.validator import (  # noqa: E402
    DSMValidationError,
    ValidationIssue,
    ValidationReport,
    validate_project,
)
from dsm_tools.workspace import (  # noqa: E402
    export_workspace,
    import_workspace,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Convert, split/merge, trim, and validate Douloi Snap2Motion .DSM projects"
    )
    parser.add_argument("input", type=Path, help="Input .dsm file, .json file, or split workspace directory")
    parser.add_argument("output", nargs="?", type=Path, help="Output .json file, .dsm file, or split workspace directory")
    parser.add_argument("--format", choices=("dsm", "json"), help="Explicit output format")
    parser.add_argument("--split", action="store_true", help="Split project into a Git-friendly folder (project.json + code/*.pas)")
    parser.add_argument("--merge", action="store_true", help="Merge a split workspace folder back into a .dsm (or .json) file")
    parser.add_argument("--trim", action="store_true", help="Heuristically trim dead code, unused vars, empty stubs & repeated call pairs")
    parser.add_argument("--aggressive", action="store_true", help="With --trim: also strip comments, dead constants, and all unreferenced empty stubs")
    parser.add_argument("--strip-comments", action="store_true", help="With --trim: strip non-directive Pascal comments and blank lines")
    parser.add_argument("--dry-run", action="store_true", help="With --trim: report what would be trimmed without writing output")
    parser.add_argument("--keep", action="append", default=[], help="With --trim: symbol name to always keep (repeatable)")
    parser.add_argument("--target", help="With --trim: measure before/after compiled Flash/SRAM/Data size for target (e.g. oem-2t-512)")
    parser.add_argument("--flash", action="store_true", help="With --trim --target: measure with CompileToFlash enabled")
    parser.add_argument("--verbose", action="store_true", help="With --trim: list every removed symbol and factored helper")
    parser.add_argument("--check", action="store_true", help="Validate only without writing an output file")
    parser.add_argument("--no-fix", action="store_true", help="Report auto-fixable issues as errors instead of fixing them")
    parser.add_argument("--no-validate", action="store_true", help="Skip format and Douloi Pascal validation")
    parser.add_argument("--strict", action="store_true", help="Treat dangling member references as hard errors")
    parser.add_argument("--in-place", action="store_true", help="Allow writing repaired/trimmed output back to the input file")
    args = parser.parse_args(argv)

    if args.split and args.merge:
        parser.error("Cannot specify both --split and --merge")

    if args.input.is_dir() or args.merge:
        project = DouloiProject.load_workspace(args.input)
    elif args.input.suffix.lower() == ".json":
        project = DouloiProject.load_json(args.input)
    else:
        project = DouloiProject.load(args.input)

    auto_fix = not args.no_fix

    if args.trim:
        trim_opts = TrimOptions(
            strip_comments=args.strip_comments,
            aggressive=args.aggressive,
            keep_symbols=set(args.keep or ()),
        )
        trim_rep = project.trim(
            trim_opts,
            measure_target=args.target,
            compile_to_flash=args.flash,
        )
        print(trim_rep.format(verbose=args.verbose))
        if args.dry_run:
            return 0
        default_out = (
            args.input
            if args.in_place and not args.input.is_dir()
            else args.input.with_name(f"{args.input.stem}_trimmed.dsm")
        )
        out_path = args.output or default_out
        if not args.in_place and not args.input.is_dir() and out_path.resolve() == args.input.resolve():
            parser.error("Output must not overwrite the input (pass --in-place to overwrite)")
        try:
            if out_path.suffix.lower() == ".json" or args.format == "json":
                vrep = project.dump_json(
                    out_path,
                    validate=(not args.no_validate),
                    auto_fix=auto_fix,
                    strict_refs=args.strict,
                )
            else:
                vrep = project.dump(
                    out_path,
                    validate=(not args.no_validate),
                    auto_fix=auto_fix,
                    strict_refs=args.strict,
                    verify_roundtrip=(not args.no_validate),
                )
        except DSMValidationError as exc:
            print(str(exc))
            return 1
        if vrep is not None and vrep.issues:
            print(vrep.format())
        print(f"Wrote trimmed project -> {out_path}")
        return 0

    if args.check:
        report = project.validate(auto_fix=auto_fix, strict_refs=args.strict)
        print(report.format())
        return 0 if report.ok else 1

    if args.split:
        out_dir = args.output or args.input.with_suffix("")
        if out_dir.is_file():
            parser.error(f"--split output path must be a directory, got existing file: {out_dir}")
        try:
            report, pas_count = project.dump_workspace(
                out_dir,
                validate=(not args.no_validate),
                auto_fix=auto_fix,
                strict_refs=args.strict,
            )
        except DSMValidationError as exc:
            print(str(exc))
            return 1
        if report is not None and report.issues:
            print(report.format())
        print(f"Split {args.input} -> {out_dir} (project.json + {pas_count} .pas file(s), {project.version})")
        return 0

    default_fmt = "dsm" if (args.input.is_dir() or args.merge or args.input.suffix.lower() == ".json") else "json"
    fmt = args.format or (args.output.suffix.lower().lstrip(".") if args.output else default_fmt)
    if fmt not in ("json", "dsm"):
        parser.error("Output must end in .json or .dsm, or specify --format")
    if args.output:
        output = args.output
    elif args.input.is_dir():
        output = args.input.with_suffix("." + fmt)
    else:
        output = args.input if args.in_place else args.input.with_suffix("." + fmt)
    if not args.in_place and not args.input.is_dir() and output.resolve() == args.input.resolve():
        parser.error("Output must not overwrite the input (pass --in-place to overwrite)")

    try:
        if fmt == "json":
            report = project.dump_json(
                output,
                validate=(not args.no_validate),
                auto_fix=auto_fix,
                strict_refs=args.strict,
            )
        else:
            report = project.dump(
                output,
                validate=(not args.no_validate),
                auto_fix=auto_fix,
                strict_refs=args.strict,
                verify_roundtrip=(not args.no_validate),
            )
    except DSMValidationError as exc:
        print(str(exc))
        return 1

    if report is not None and report.issues:
        print(report.format())
    print(f"Converted {args.input} -> {output} ({project.version})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
