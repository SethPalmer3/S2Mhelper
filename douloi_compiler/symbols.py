"""Douloi Pascal Type System, Symbol Table, Scopes & Firmware API Registry.

Matches MotionLib32.dll Units 38 (Drefs), 41 (Built-in type names), 48 (Symbol table),
and Firmware API initialization (@ 0x00615480).
"""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any


# ---------------------------------------------------------------------------
# Type Representations
# ---------------------------------------------------------------------------

@dataclass
class DouloiType:
    name: str
    size: int  # Size in bytes
    kind: str  # "integer", "boolean", "longint", "single", "double", "quadint", "pointer", "string", "array", "record", "object"

    @property
    def is_numeric(self) -> bool:
        return self.kind in ("integer", "longint", "single", "double", "quadint")

    @property
    def is_float(self) -> bool:
        return self.kind in ("single", "double")

    @property
    def is_ordinal(self) -> bool:
        return self.kind in ("integer", "boolean", "longint", "quadint")

    @property
    def stack_size(self) -> int:
        """Size occupied when pushed onto the ARM stack (4-byte slots for <=4B, 8 for 8B)."""
        if self.size <= 4:
            return 4
        return (self.size + 3) & ~3


@dataclass
class PointerType(DouloiType):
    target: DouloiType | None = None  # None = untyped POINTER


@dataclass
class StringType(DouloiType):
    max_len: int = 31  # STRING[N] allocates N+1 bytes (null-terminated)


@dataclass
class ArrayType(DouloiType):
    lower: int = 1
    upper: int = 1
    element_type: DouloiType | None = None

    @property
    def length(self) -> int:
        return max(0, self.upper - self.lower + 1)


@dataclass
class FieldInfo:
    name: str
    type: DouloiType
    offset: int


@dataclass
class RecordType(DouloiType):
    fields: dict[str, FieldInfo] = field(default_factory=dict)  # UPPERCASE -> FieldInfo
    field_order: list[FieldInfo] = field(default_factory=list)

    def add_field(self, name: str, ftype: DouloiType) -> FieldInfo:
        # Align 4-byte/8-byte fields on 4-byte boundary, 2-byte fields on 2-byte boundary
        align = 4 if ftype.size >= 4 else (2 if ftype.size == 2 else 1)
        if align > 1 and (self.size % align):
            self.size += align - (self.size % align)
        fi = FieldInfo(name=name, type=ftype, offset=self.size)
        self.fields[name.upper()] = fi
        self.field_order.append(fi)
        self.size += ftype.size
        return fi


@dataclass
class ObjectType(RecordType):
    parent: ObjectType | None = None
    scope: Scope | None = None  # Methods, nested constants/types/vars
    is_singleton: bool = False  # True for `var Foo: object ... end;` (fixed global RAM address)

    def lookup_field(self, name: str) -> FieldInfo | None:
        key = name.upper()
        if key in self.fields:
            return self.fields[key]
        if self.parent is not None:
            return self.parent.lookup_field(name)
        return None

    def lookup_member(self, name: str) -> Symbol | None:
        if self.scope is not None:
            sym = self.scope.lookup_local(name)
            if sym is not None:
                return sym
        if self.parent is not None:
            return self.parent.lookup_member(name)
        return None

    def is_subtype_of(self, other: ObjectType) -> bool:
        cur: ObjectType | None = self
        while cur is not None:
            if cur is other or cur.name.upper() == other.name.upper():
                return True
            cur = cur.parent
        return False


# ---------------------------------------------------------------------------
# Symbols & Scopes
# ---------------------------------------------------------------------------

@dataclass
class Symbol:
    name: str
    kind: str  # "const", "type", "var", "proc", "func", "param", "field"


@dataclass
class ConstSymbol(Symbol):
    value: Any = 0
    type: DouloiType | None = None


@dataclass
class TypeSymbol(Symbol):
    type: DouloiType | None = None


@dataclass
class VarSymbol(Symbol):
    type: DouloiType | None = None
    storage: str = "global"  # "global", "local", "param", "field", "absolute"
    offset: int = 0          # Absolute addr (global/absolute), FP-relative (local/param), or obj-relative (field)
    is_var_param: bool = False
    is_static: bool = False
    is_public: bool = False
    owner_object: ObjectType | None = None


@dataclass
class ParamSpec:
    name: str
    type: DouloiType
    is_var: bool = False
    offset: int = 0  # FP-relative offset (positive: above saved FP & LR)


@dataclass
class ProcSymbol(Symbol):
    params: list[ParamSpec] = field(default_factory=list)
    return_type: DouloiType | None = None  # None for procedure
    owner_object: ObjectType | None = None
    label_id: int = 0
    firmware_addr: int | None = None  # Non-None for built-in firmware calls
    is_forward: bool = False
    is_defined: bool = False
    is_interrupt: bool = False
    is_external: bool = False
    is_builtin: bool = False
    param_bytes: int = 0
    local_bytes: int = 0
    scope: Scope | None = None


@dataclass
class Scope:
    name: str
    parent: Scope | None = None
    symbols: dict[str, Symbol] = field(default_factory=dict)  # UPPERCASE -> Symbol
    owner_object: ObjectType | None = None
    owner_proc: ProcSymbol | None = None

    def define(self, sym: Symbol, allow_redefine: bool = False) -> Symbol:
        key = sym.name.upper()
        if not allow_redefine and key in self.symbols:
            existing = self.symbols[key]
            # Allow forward procedure/function redefinition
            if isinstance(existing, ProcSymbol) and existing.is_forward and isinstance(sym, ProcSymbol):
                self.symbols[key] = sym
                return sym
        self.symbols[key] = sym
        return sym

    def lookup_local(self, name: str) -> Symbol | None:
        return self.symbols.get(name.upper())

    def lookup(self, name: str) -> Symbol | None:
        key = name.upper()
        cur: Scope | None = self
        while cur is not None:
            if key in cur.symbols:
                return cur.symbols[key]
            if cur.owner_object is not None and cur.owner_object.parent is not None:
                m = cur.owner_object.parent.lookup_member(name)
                if m is not None:
                    return m
            cur = cur.parent
        return None


# ---------------------------------------------------------------------------
# DRef (Data Reference) - matches MotionLib32.dll Unit 38 (Drefs)
# ---------------------------------------------------------------------------

@dataclass
class DRef:
    """Describes the type, location, and addressing mode of a compiled expression."""
    type: DouloiType
    mode: str  # "reg", "const", "global", "local", "param", "field", "indirect_reg", "stack", "proc"
    value: Any = None       # Constant value if mode == "const"
    offset: int = 0         # Address / FP-offset / field-offset
    is_var_param: bool = False
    symbol: Symbol | None = None


# ---------------------------------------------------------------------------
# Target Profiles (For_Cub / For_OEM-2T / For_IMC / For_MMC / For_MAC)
# ---------------------------------------------------------------------------

@dataclass
class TargetProfile:
    name: str
    arch: str = "thumb2"
    controller_const: str = "ct_Cub"
    controller_const_val: int = 1
    data_base: int = 0x20004000
    data_capacity: int = 0x00010000
    code_base: int = 0x20014000
    code_capacity: int = 0x00010000
    firmware_base: int = 0x00008000
    standard_inc_dir: str = "For_Cub"


TARGET_PROFILES: dict[str, TargetProfile] = {
    "cub": TargetProfile(
        name="cub", arch="thumb2", controller_const="ct_Cub", controller_const_val=1,
        data_base=0x20004000, data_capacity=65536, code_base=0x20014000, code_capacity=32768,
        firmware_base=0x00008000, standard_inc_dir="For_Cub",
    ),
    "oem-2t": TargetProfile(
        name="oem-2t", arch="thumb2", controller_const="ct_OEM_2T", controller_const_val=1,
        data_base=0x20004000, data_capacity=65536, code_base=0x20014000, code_capacity=32768,
        firmware_base=0x00008000, standard_inc_dir="For_OEM-2T",
    ),
    "oem-2t-512": TargetProfile(
        name="oem-2t-512", arch="thumb2", controller_const="ct_OEM_2T", controller_const_val=2,
        data_base=0x20004000, data_capacity=65536, code_base=0x20014000, code_capacity=32768,
        firmware_base=0x00008000, standard_inc_dir="For_OEM-2T",
    ),
    "imc": TargetProfile(
        name="imc", arch="thumb2", controller_const="ct_IMC", controller_const_val=1,
        data_base=0x20004000, data_capacity=65536, code_base=0x20014000, code_capacity=32768,
        firmware_base=0x00008000, standard_inc_dir="For_IMC",
    ),
    "mmc": TargetProfile(
        name="mmc", arch="thumb2", controller_const="ct_MMC_T", controller_const_val=1,
        data_base=0x20004000, data_capacity=65536, code_base=0x20014000, code_capacity=32768,
        firmware_base=0x00008000, standard_inc_dir="For_MMC",
    ),
    "mac": TargetProfile(
        name="mac", arch="thumb2", controller_const="ct_MAC", controller_const_val=1,
        data_base=0x20004000, data_capacity=65536, code_base=0x20014000, code_capacity=65536,
        firmware_base=0x00008000, standard_inc_dir="For_MAC",
    ),
    "offline": TargetProfile(
        name="offline", arch="thumb2", controller_const="ct_Cub", controller_const_val=1,
        data_base=0x00000001, data_capacity=0x0007A120, code_base=0x0007A120, code_capacity=0x0007A120,
        firmware_base=0x00008000, standard_inc_dir="For_Cub",
    ),
}


# ---------------------------------------------------------------------------
# Symbol Table Manager
# ---------------------------------------------------------------------------

class SymbolTable:
    """Manages global/nested scopes, built-in types, RAM data allocation, and firmware stubs."""

    def __init__(self, profile: TargetProfile) -> None:
        self.profile = profile
        self.global_scope = Scope(name="SYSTEM")
        self.scope_stack: list[Scope] = [self.global_scope]
        self.data_cursor = profile.data_base
        self._next_fw_addr = profile.firmware_base
        self.firmware_table: dict[str, int] = {}

        # Primitive types (exact sizes from MotionLib32.dll VMT+0x78)
        self.t_integer = DouloiType("INTEGER", 2, "integer")
        self.t_boolean = DouloiType("BOOLEAN", 2, "boolean")
        self.t_longint = DouloiType("LONGINT", 4, "longint")
        self.t_single = DouloiType("SINGLE", 4, "single")
        self.t_double = DouloiType("DOUBLE", 8, "double")
        self.t_quadint = DouloiType("QUADINT", 8, "quadint")
        self.t_pointer = PointerType("POINTER", 4, "pointer", target=None)
        self.t_hostobj = PointerType("HOSTOBJECTPOINTERINTERNAL", 4, "pointer", target=None)
        self.t_string = StringType("STRING", 32, "string", max_len=31)

        self._register_builtins()

    @property
    def current_scope(self) -> Scope:
        return self.scope_stack[-1]

    @property
    def data_used(self) -> int:
        return max(0, self.data_cursor - self.profile.data_base)

    def push_scope(self, scope: Scope) -> None:
        self.scope_stack.append(scope)

    def pop_scope(self) -> Scope:
        return self.scope_stack.pop()

    def alloc_global(self, size: int) -> int:
        align = 4 if size >= 4 else (2 if size == 2 else 1)
        if align > 1 and (self.data_cursor % align):
            self.data_cursor += align - (self.data_cursor % align)
        addr = self.data_cursor
        self.data_cursor += max(1, size)
        return addr

    def alloc_string_literal(self, text: str) -> int:
        """Allocate a static null-terminated string literal in data RAM."""
        raw = text.encode("latin-1", errors="replace") + b"\x00"
        addr = self.alloc_global(len(raw))
        self.string_literals[addr] = raw
        return addr

    def _alloc_fw(self, name: str) -> int:
        addr = self._next_fw_addr
        self._next_fw_addr += 8
        self.firmware_table[name] = addr
        return addr

    def lookup(self, name: str) -> Symbol | None:
        return self.current_scope.lookup(name)

    def lookup_type(self, name: str) -> DouloiType | None:
        sym = self.lookup(name)
        if isinstance(sym, TypeSymbol):
            return sym.type
        return None

    def _reg_type(self, name: str, t: DouloiType) -> TypeSymbol:
        ts = TypeSymbol(name=name, kind="type", type=t)
        self.global_scope.define(ts, allow_redefine=True)
        return ts

    def _reg_fw_proc(
        self,
        scope: Scope,
        name: str,
        params: list[tuple[str, DouloiType, bool]],
        ret: DouloiType | None = None,
        owner: ObjectType | None = None,
    ) -> ProcSymbol:
        key = f"{owner.name}.{name}" if owner else name
        addr = self._alloc_fw(key)
        pspecs: list[ParamSpec] = []
        pbytes = 0
        for pname, ptype, is_var in params:
            sz = 4 if is_var else ptype.stack_size
            pspecs.append(ParamSpec(name=pname, type=ptype, is_var=is_var))
            pbytes += sz
        ps = ProcSymbol(
            name=name,
            kind="func" if ret is not None else "proc",
            params=pspecs,
            return_type=ret,
            owner_object=owner,
            firmware_addr=addr,
            is_defined=True,
            is_builtin=True,
            param_bytes=pbytes,
        )
        scope.define(ps, allow_redefine=True)
        return ps

    def _register_builtins(self) -> None:
        self.string_literals: dict[int, bytes] = {}
        # Primitive types & standard aliases
        self._reg_type("INTEGER", self.t_integer)
        self._reg_type("SMALLINT", self.t_integer)
        self._reg_type("WORD", self.t_integer)
        self._reg_type("BYTE", self.t_integer)
        self._reg_type("BOOLEAN", self.t_boolean)
        self._reg_type("LONGINT", self.t_longint)
        self._reg_type("SINGLE", self.t_single)
        self._reg_type("DOUBLE", self.t_double)
        self._reg_type("NUMBER", self.t_double)
        self._reg_type("QUADINT", self.t_quadint)
        self._reg_type("POINTER", self.t_pointer)
        self._reg_type("HOSTOBJECTPOINTERINTERNAL", self.t_hostobj)
        self._reg_type("STRING", self.t_string)

        # Built-in arrays (from 0x00509731..0x005097a0)
        self._reg_type("TMATHCOPROCESSORBUFFER", ArrayType("TMATHCOPROCESSORBUFFER", 27 * 4, "array", 1, 27, self.t_longint))
        self._reg_type("INPUTLONGARRAYTYPE", ArrayType("INPUTLONGARRAYTYPE", 3 * 4, "array", 1, 3, self.t_longint))
        self._reg_type("BOARDNUMBERSMALLINTARRAYTYPE", ArrayType("BOARDNUMBERSMALLINTARRAYTYPE", 3 * 2, "array", 1, 3, self.t_integer))

        # Built-in constants (True=-1, False=0, On=$FFFF, Off=0)
        self.global_scope.define(ConstSymbol("TRUE", "const", -1, self.t_boolean))
        self.global_scope.define(ConstSymbol("FALSE", "const", 0, self.t_boolean))
        self.global_scope.define(ConstSymbol("ON", "const", -1, self.t_boolean))
        self.global_scope.define(ConstSymbol("OFF", "const", 0, self.t_boolean))
        self.global_scope.define(ConstSymbol("NIL", "const", 0, self.t_pointer))

        I, B, L, S, D, P, STR = (
            self.t_integer, self.t_boolean, self.t_longint,
            self.t_single, self.t_double, self.t_pointer, self.t_string,
        )
        G = self.global_scope

        # Helper to define a built-in object type + optional global instance
        def make_obj(tname: str, parent: ObjectType | None = None) -> ObjectType:
            sc = Scope(name=tname, parent=G)
            ot = ObjectType(name=tname, size=0, kind="object", parent=parent, scope=sc)
            sc.owner_object = ot
            if parent is not None:
                ot.size = parent.size
            self._reg_type(tname, ot)
            return ot

        # --- TSERVERINTERNAL & Server ---
        t_server = make_obj("TSERVERINTERNAL")
        t_server.add_field("Self", L)
        for fn, params, ret in [
            ("PortWriteByte", [("anAddress", L, False), ("aByte", L, False)], None),
            ("PortWriteWord", [("anAddress", L, False), ("aWord", L, False)], None),
            ("PortWriteLongint", [("anAddress", L, False), ("aLong", L, False)], None),
            ("PortReadWord", [("adr", L, False)], I),
            ("PortReadByte", [("adr", L, False)], I),
            ("MemWriteByte", [("anAddress", L, False), ("aByte", L, False)], None),
            ("MemWriteWord", [("anAddress", L, False), ("aWord", L, False)], None),
            ("MemWriteLongint", [("anAddress", L, False), ("aDWord", L, False)], None),
            ("MemReadByte", [("adr", L, False)], I),
            ("MemReadWord", [("adr", L, False)], I),
            ("MemReadLongint", [("adr", L, False)], L),
            ("Fstat", [], I),
            ("SetFStat", [("aByte", L, False)], None),
        ]:
            self._reg_fw_proc(t_server.scope, fn, params, ret, owner=t_server)
        G.define(VarSymbol("Server", "var", t_server, "global", self.alloc_global(max(4, t_server.size))))

        # --- TISOIOINTERNAL & IsoIo ---
        t_iso = make_obj("TISOIOINTERNAL")
        t_iso.add_field("Self", L)
        for fn, params, ret in [
            ("InputBit", [("aBitNumber", L, False)], B),
            ("OutputBitIsOn", [("aBitNumber", L, False)], B),
            ("SetOutputBit", [("BitNumber", L, False), ("State", B, False)], None),
            ("SetFailSafe", [("State", B, False)], None),
        ]:
            self._reg_fw_proc(t_iso.scope, fn, params, ret, owner=t_iso)
        G.define(VarSymbol("IsoIo", "var", t_iso, "global", self.alloc_global(max(4, t_iso.size))))

        # --- TCOLOR ---
        t_color = make_obj("TCOLOR")
        t_color.add_field("Blue", I)
        t_color.add_field("Green", I)
        t_color.add_field("Red", I)
        self._reg_fw_proc(t_color.scope, "Init", [("rv", I, False), ("gv", I, False), ("bv", I, False)], None, owner=t_color)

        # --- UI Control classes (TPlate, TButton, TStatic, TEditor, TListBox, TPrompter, TFile) ---
        t_plate = make_obj("TPlate")
        t_plate.add_field("Handle", L)
        t_plate.add_field("PlatePointer", self.t_hostobj)
        for fn, params, ret in [
            ("Close", [], None),
            ("PopUp", [], None),
            ("PopUpModal", [], None),
            ("PopUpUnder", [("PlatePointer", self.t_hostobj, False)], None),
            ("Inspect", [], None),
            ("Update", [], None),
            ("UpdateLast", [], None),
            ("Clear", [], None),
            ("ClearLast", [], None),
            ("DrawLine", [("X1", D, False), ("Y1", D, False), ("X2", D, False), ("Y2", D, False)], None),
            ("DrawRectangle", [("X1", D, False), ("Y1", D, False), ("X2", D, False), ("Y2", D, False)], None),
            ("DrawDiamond", [("X1", D, False), ("Y1", D, False), ("X2", D, False), ("Y2", D, False)], None),
            ("DrawEllipse", [("X1", D, False), ("Y1", D, False), ("X2", D, False), ("Y2", D, False)], None),
            ("DrawRoundedRectangle", [("X1", D, False), ("Y1", D, False), ("X2", D, False), ("Y2", D, False)], None),
            ("DrawText", [("X1", D, False), ("Y1", D, False), ("aString", STR, True)], None),
            ("SetTextHeight", [("aHeight", D, False)], None),
            ("SetCoordinateFrame", [("X1", D, False), ("Y1", D, False), ("X2", D, False), ("Y2", D, False)], None),
            ("SetLineStyle", [("aLineStyle", I, False)], None),
            ("SetLineColor", [("aColor", I, False)], None),
            ("SetBodyColor", [("aColor", I, False)], None),
            ("SetBodyColorRGB", [("R", I, False), ("G", I, False), ("B", I, False)], None),
            ("SetBodyColorObject", [("aColor", t_color, True)], None),
            ("SetLineColorRGB", [("R", I, False), ("G", I, False), ("B", I, False)], None),
            ("SetLineColorObject", [("aColor", t_color, True)], None),
            ("DrawBitMap", [("Filename", STR, True)], None),
            ("PaintBitMap", [("Filename", STR, True)], None),
            ("SaveImageToFilename", [("Filename", STR, True)], None),
            ("GetOpenFileName", [("Filename", STR, True)], B),
            ("GetSaveFileName", [("Filename", STR, True)], B),
        ]:
            self._reg_fw_proc(t_plate.scope, fn, params, ret, owner=t_plate)

        t_button = make_obj("TButton")
        t_button.add_field("ButtonPointer", self.t_hostobj)
        self._reg_fw_proc(t_button.scope, "SetCaption", [("aString", STR, True)], None, owner=t_button)

        t_static = make_obj("TStatic")
        t_static.add_field("OWLPointer", self.t_hostobj)
        for fn, params, ret in [
            ("Reset", [], None),
            ("Clear", [], None),
            ("AdvanceToNumber", [], None),
            ("ReadLongint", [], L),
            ("ReadlnLongint", [], L),
            ("SetDecimalPlace", [("Places", I, False)], None),
            ("CenterJustify", [], None),
            ("Write", [("aString", STR, True)], None),
            ("WriteLn", [("aString", STR, True)], None),
            ("Read", [("aString", STR, True)], None),
            ("ReadLn", [("aString", STR, True)], None),
        ]:
            self._reg_fw_proc(t_static.scope, fn, params, ret, owner=t_static)

        t_editor = make_obj("TEditor", parent=t_static)
        t_listbox = make_obj("TListBox", parent=t_static)
        for fn, params, ret in [
            ("SetSelectionIndex", [("Index", L, False)], None),
            ("GetSelectionIndex", [], L),
            ("SetTabStops", [("aString", STR, True)], None),
        ]:
            self._reg_fw_proc(t_listbox.scope, fn, params, ret, owner=t_listbox)

        t_prompter = make_obj("TPROMPTER", parent=t_static)
        self._reg_fw_proc(t_prompter.scope, "Init", [], None, owner=t_prompter)
        G.define(VarSymbol("Prompter", "var", t_prompter, "global", self.alloc_global(max(4, t_prompter.size))))

        t_file = make_obj("TFile", parent=t_static)
        for fn, params, ret in [
            ("Assign", [("Filename", STR, True)], None),
            ("Rewrite", [], None),
            ("Close", [], None),
            ("EOF", [], B),
        ]:
            self._reg_fw_proc(t_file.scope, fn, params, ret, owner=t_file)

        # --- Global firmware functions (exact list from 0x00615480..0x00622744) ---
        global_fw: list[tuple[str, list[tuple[str, DouloiType, bool]], DouloiType | None]] = [
            ("VariableAddrAtName", [("s", STR, True)], L),
            ("TaskAddrAtName", [("s", STR, True)], L),
            ("VariableHasType", [("s", STR, True), ("o", STR, True)], B),
            ("MakeLongintFromHighAndLowWords", [("hw", I, False), ("lw", I, False)], L),
            ("MakeSingleFromHighAndLowWords", [("hw", I, False), ("lw", I, False)], S),
            ("BooleanAt", [("anAddress", L, False)], B),
            ("SmallIntAt", [("anAddress", L, False)], I),
            ("LongintAt", [("anAddress", L, False)], L),
            ("SingleAt", [("anAddress", L, False)], S),
            ("DoubleAt", [("anAddress", L, False)], D),
            ("ExitTask", [], None),
            ("TaskPresent", [("aProcOffset", L, False)], B),
            ("BeginTask", [("aProcOffset", L, False)], None),
            ("ExecuteTask", [("aProcOffset", L, False)], None),
            ("ScheduleTask", [("aProcOffset", L, False), ("aCount", L, False)], None),
            ("ScheduleLastTask", [("aProcOffset", L, False)], None),
            ("AbortTask", [("aProcOffset", L, False)], None),
            ("Yield", [], None),
            ("SuspendTask", [("aProcOffset", L, False)], None),
            ("ResumeTask", [("aProcOffset", L, False)], None),
            ("ConfigureIOBitAsOutput", [("BitNumber", L, False), ("State", B, False)], None),
            ("IOBitConfiguredAsOutput", [("BitNumber", L, False)], B),
            ("SetSampleRate", [("aRate", L, False)], None),
            ("SampleRate", [], L),
            ("ShutdownAllAxes", [], None),
            ("SendMessage", [("aLong", L, False)], None),
            ("DiagnosticMacroFunction", [("aLong", L, False)], L),
            ("PointerToLongint", [("ptr", P, False)], L),
            ("LongintToPointer", [("long", L, False)], P),
            ("ResetWatchdog", [], None),
            ("ClearTaskEscapeCode", [], None),
            ("ExecuteWindowsApplication", [("Filename", STR, True)], None),
            ("IntegerConfineBetween", [("v", I, False), ("lo", I, False), ("hi", I, False), ("escape", B, False)], I),
            ("LongintConfineBetween", [("v", L, False), ("lo", L, False), ("hi", L, False), ("escape", B, False)], L),
            ("ReadVarInternal", [("aPtr", L, False)], None),
            ("WriteLongint", [("aLongint", L, False)], None),
            ("WriteDouble", [("aDouble", D, False)], None),
            ("WriteInteger", [("anSmallInt", I, False)], None),
            ("WriteString", [("aString", STR, True)], None),
            # Soft-float Single runtime helpers
            ("SingleAddInternal", [("v1", S, False), ("v2", S, False)], S),
            ("SingleSubInternal", [("v1", S, False), ("v2", S, False)], S),
            ("SingleMultiplyInternal", [("v1", S, False), ("v2", S, False)], S),
            ("SingleDivideInternal", [("v1", S, False), ("v2", S, False)], S),
            ("SingleCompareInternal", [("v1", S, False), ("v2", S, False)], L),
            ("SingleNegateInternal", [("v1", S, False)], S),
            ("SingleRoundInternal", [("v1", S, False)], L),
            ("SingleTruncInternal", [("v1", S, False)], L),
            ("SingleAbsInternal", [("v1", S, False)], S),
            ("SingleSqrtInternal", [("v1", S, False)], S),
            ("IntegerToSingleInternal", [("v1", I, False)], S),
            ("LongintToSingleInternal", [("v1", L, False)], S),
            ("SingleToDoubleFunctionInternal", [("v1", S, False)], D),
            ("DoubleToSingleFunctionInternal", [("v1", D, False)], S),
            # Soft-float Double runtime helpers
            ("DoubleAddInternal", [("v1", D, False), ("v2", D, False)], D),
            ("DoubleSubInternal", [("v1", D, False), ("v2", D, False)], D),
            ("DoubleMultiplyInternal", [("v1", D, False), ("v2", D, False)], D),
            ("DoubleDivideInternal", [("v1", D, False), ("v2", D, False)], D),
            ("DoubleCompareInternal", [("v1", D, False), ("v2", D, False)], L),
            ("DoubleNegateInternal", [("v1", D, False)], D),
            ("DoubleRoundInternal", [("v1", D, False)], L),
            ("DoubleTruncInternal", [("v1", D, False)], L),
            ("DoubleAbsInternal", [("v1", D, False)], D),
            ("DoubleSqrtInternal", [("v1", D, False)], D),
            ("IntegerToDoubleInternal", [("v1", I, False)], D),
            ("LongintToDoubleInternal", [("v1", L, False)], D),
            # String helpers
            ("StringsAreEqual", [("s1", STR, True), ("s2", STR, True)], B),
            ("StringAt", [("s", STR, True), ("idx", L, False)], I),
            ("Length", [("s", STR, True)], L),
            ("StringAtPut", [("s", STR, True), ("idx", L, False), ("ch", L, False)], None),
            ("StringConcat", [("dst", STR, True), ("s1", STR, True), ("s2", STR, True)], None),
            ("StringCopy", [("dst", STR, True), ("src", STR, True)], None),
            # System / Task / Escape / Flash helpers
            ("CheckSingleStepInternal", [], None),
            ("Escape", [("anEscapeValue", L, False)], None),
            ("WatchdogHasTripped", [], B),
            ("UserHasDisabled", [], B),
            ("PerformStackOverflowEscape", [], None),
            ("CodePhraseAtPut", [("Address", L, False), ("PhraseBuffer", STR, True)], None),
            ("TimeRemaining", [], L),
            ("Breakpoint", [], None),
            ("Delay", [("aSampleCount", L, False)], None),
            ("LowInteger", [("aLong", L, False)], I),
            ("HighInteger", [("aLong", L, False)], I),
            ("LowLongint", [("aQuad", self.t_quadint, False)], L),
            ("HighLongint", [("aQuad", self.t_quadint, False)], L),
            ("MaxLongint", [("P1", L, False), ("P2", L, False)], L),
            ("MinLongint", [("P1", L, False), ("P2", L, False)], L),
            ("HighIntegerInSingle", [("aSingle", S, False)], I),
            ("LowIntegerInSingle", [("aSingle", S, False)], I),
            ("EscapeCode", [], L),
            ("FirmwareVersion", [], L),
            ("PushRecoverHandlerInternal", [("HandlerAddr", L, False)], None),
            ("PopRecoverHandlerInternal", [], None),
            # Math helpers commonly referenced
            ("Sin", [("x", D, False)], D),
            ("Cos", [("x", D, False)], D),
            ("ArcTan", [("x", D, False)], D),
            ("Ln", [("x", D, False)], D),
            ("Exp", [("x", D, False)], D),
            ("Pow", [("base", D, False), ("exp", D, False)], D),
            # Motion / Axis firmware hooks used by standard.inc & projects
            ("HandleOnEventDispatcherFault", [("Code", L, False)], None),
            ("WordSampleCount", [], I),
            ("SampleCount", [], L),
            ("LongSampleCount", [], L),
            ("InputBit", [("aBitNumber", L, False)], B),
            ("OutputBitIsOn", [("aBitNumber", L, False)], B),
            ("SetOutputBit", [("BitNumber", L, False), ("State", B, False)], None),
            ("SetFailSafe", [("State", B, False)], None),
            # MMC / EthernetVector firmware built-ins
            ("EthernetPoll", [], None),
            ("EthernetSocketInitialize", [("Socket", L, False), ("Port", L, False)], L),
            ("EthernetDataPresent", [("Socket", L, False)], L),
            ("EthernetGetData", [("Socket", L, False), ("Buf", STR, True), ("MaxLen", L, False)], L),
            ("EthernetWriteBuffer", [("Socket", L, False), ("Buf", STR, True), ("Len", L, False)], L),
            ("EthernetSetLongintIPAddress", [("IP", L, False)], None),
        ]
        for fn, params, ret in global_fw:
            self._reg_fw_proc(G, fn, params, ret)

        # --- System variables (from 0x00610580..0x00610800) ---
        for sv_name, sv_type, init_val in [
            ("CodeOrigin", L, self.profile.code_base),
            ("CodeCapacity", L, self.profile.code_capacity),
            ("DataOrigin", L, self.profile.data_base),
            ("DataCapacity", L, self.profile.data_capacity),
            ("SampleCounter", L, 0),
            ("ShiftPushed", B, 0),
            ("TaskSelf", L, 0),
            ("TaskStackLimit", L, 0),
            ("DebugLongint1", L, 0),
            ("DebugLongint2", L, 0),
            ("SingleStepActive", B, 0),
            ("SingleStepStop", B, 0),
            ("SingleSteprow", L, 0),
            ("TraceBreakpointsActive", B, 0),
            ("TraceBreakpoint1", L, 0),
            ("TraceBreakpoint2", L, 0),
            ("TraceBreakpoint3", L, 0),
            ("TraceBreakpoint4", L, 0),
            ("PositionErrorTask", L, 0),
            ("PositionErrorAxis", L, 0),
            ("ApplicationRecoverTask", L, 0),
            ("ConnectTask", L, 0),
        ]:
            G.define(VarSymbol(sv_name, "var", sv_type, "global", self.alloc_global(sv_type.size)))

        # --- Vector types (T2SINGLEVECTOR, T2VECTOR..T6VECTOR) ---
        t_2svec = make_obj("T2SINGLEVECTOR")
        t_2svec.add_field("X", S); t_2svec.add_field("Y", S)
        self._reg_fw_proc(t_2svec.scope, "Init", [("xv", S, False), ("yv", S, False)], None, owner=t_2svec)
        self._reg_fw_proc(t_2svec.scope, "Length", [], S, owner=t_2svec)

        vec_types: dict[int, ObjectType] = {}
        comp_names = ("X", "Y", "Z", "U", "V", "W")
        for dim in range(2, 7):
            vt = make_obj(f"T{dim}VECTOR")
            for c in comp_names[:dim]:
                vt.add_field(c, D)
            init_params = [(f"{c}v", D, False) for c in comp_names[:dim]]
            self._reg_fw_proc(vt.scope, "Init", init_params, None, owner=vt)
            self._reg_fw_proc(vt.scope, "Length", [], D, owner=vt)
            vec_types[dim] = vt
        G.define(VarSymbol("MousePosition", "var", vec_types[2], "global", self.alloc_global(vec_types[2].size)))

        # --- TMOVEBUFFERINTERNAL ---
        t_mbuf = make_obj("TMOVEBUFFERINTERNAL")
        for fn in ("Address", "Limit", "Head", "Tail", "BufferJustCleared", "VectorByteSize", "LowerArrayBound", "MoveType"):
            t_mbuf.add_field(fn, L)
        for pfx in ("Previous", "MoveReference", "AppendReference"):
            for c in comp_names:
                t_mbuf.add_field(f"{pfx}{c}", D)
        self._reg_fw_proc(t_mbuf.scope, "Clear", [], None, owner=t_mbuf)

        # --- T1Axis (built-in motion axis object from 0x0060ecf1..0x006139f0) ---
        t_1axis = make_obj("T1Axis")
        t_1axis.add_field("AxisDescription", L)
        t_1axis.add_field("AxisRecordAddress", L)
        t_1axis.add_field("MoveBuffer", t_mbuf)
        for fn, params, ret in [
            ("Initialize", [("anAxis", t_1axis, True)], None),
            ("Init", [("anAxis", t_1axis, True)], None),
            ("SetServo", [("aState", B, False)], None),
            ("SetMotor", [("aState", B, False)], None),
            ("Abort", [], None),
            ("Stop", [], None),
            ("BeginStop", [], None),
            ("WaitUntilMoveIsFinished", [], None),
            ("ArmCompare", [], None),
            ("Jog", [("aSpeed", D, False)], None),
            ("SetEnable", [("aState", B, False)], None),
            ("SetCaptureSource", [("aSource", L, False)], None),
            ("SetCaptureTrip", [("aState", B, False)], None),
            ("ArmCapture", [], None),
            ("CompareHasTripped", [], B),
            ("SetMotorType", [("aType", L, False)], None),
            ("SetLoopInversion", [("aState", B, False)], None),
            ("SetEnableInversion", [("aState", B, False)], None),
            ("SetCoordinateInversion", [("aState", B, False)], None),
            ("SetAccel", [("anAccel", D, False)], None),
            ("SetDecel", [("aDecel", D, False)], None),
            ("SetSpeed", [("aSpeed", D, False)], None),
            ("SetProfileVelocity", [("aSpeed", D, False)], None),
            ("SetCommandedTorque", [("aTorque", L, False)], None),
            ("SetTorqueLimit", [("aTorque", L, False)], None),
            ("SetDAC", [("aTorque", L, False)], None),
            ("SetTorqueOffset", [("aTorque", L, False)], None),
            ("SetFrictionFeedForward", [("aTorque", D, False)], None),
            ("SetVelocityFeedForward", [("aTorque", D, False)], None),
            ("SetAccelFeedForward", [("aTorque", D, False)], None),
            ("SetGain", [("aGain", L, False)], None),
            ("SetZero", [("aZero", L, False)], None),
            ("SetIntegrator", [("aKi", L, False)], None),
            ("SetErrorLimit", [("anErrorLimit", D, False)], None),
            ("SetPositiveLimit", [("aLimit", D, False)], None),
            ("SetNegativeLimit", [("aLimit", D, False)], None),
            ("SetCountsPerUserUnit", [("aCount", D, False)], None),
            ("SetMicrostepsPerStep", [("aCount", L, False)], None),
            ("SetStepWidth", [("aWidth", L, False)], None),
            ("SetMinimumStepSpeed", [("aSpeed", D, False)], None),
            ("BeginMoveTo", [("aDistance", D, False)], None),
            ("BeginMoveBy", [("aDelta", D, False)], None),
            ("MoveTo", [("aDistance", D, False)], None),
            ("MoveBy", [("aDelta", D, False)], None),
            ("BeginMoveAlongCurve", [("aDecel", D, False)], None),
            ("SetCommandedPosition", [("aPosition", D, False)], None),
            ("SetActualPosition", [("aPosition", D, False)], None),
            ("SetComparePosition", [("aPosition", D, False)], None),
            ("SetEncoderPosition", [("aPosition", D, False)], None),
            ("CountsPerUserUnit", [], D),
            ("ActualPosition", [], D),
            ("EncoderPosition", [], D),
            ("ErrorPosition", [], D),
            ("CommandedTorque", [], L),
            ("TorqueLimit", [], L),
            ("ProfilePhase", [], L),
            ("TorqueOffset", [], L),
            ("FrictionFeedForward", [], D),
            ("VelocityFeedForward", [], D),
            ("AccelFeedForward", [], D),
            ("FeedForwardTorque", [], L),
            ("CapturePosition", [], D),
            ("CommandedPosition", [], D),
            ("DestinationPosition", [], D),
            ("ProfilePosition", [], D),
            ("ProfileVelocity", [], D),
            ("ErrorLimit", [], D),
            ("PositiveLimit", [], D),
            ("NegativeLimit", [], D),
            ("MinimumStepSpeed", [], D),
            ("CaptureHasTripped", [], B),
            ("Gain", [], L),
            ("Zero", [], L),
            ("Integrator", [], L),
            ("ServoIsOn", [], B),
            ("MotorIsOn", [], B),
            ("EnableIsOn", [], B),
            ("ABit", [], B),
            ("BBit", [], B),
            ("IBit", [], B),
            ("CaptureBit", [], B),
            ("MotorType", [], L),
            ("MoveIsFinished", [], B),
            ("LoopInversionIsOn", [], B),
            ("IsPhysical", [], B),
            ("CoordinateInversionIsOn", [], B),
            ("Speed", [], D),
            ("Accel", [], D),
            ("Decel", [], D),
        ]:
            self._reg_fw_proc(t_1axis.scope, fn, params, ret, owner=t_1axis)

        # --- T2Axis..T6Axis ---
        naxis_types: dict[int, ObjectType] = {1: t_1axis}
        for dim in range(2, 7):
            ta = make_obj(f"T{dim}Axis", parent=t_1axis)
            vt = vec_types[dim]
            for c in comp_names[:dim]:
                ta.add_field(f"{c}T1Axis", t_1axis)
            dist_params = [(f"{c}Distance", D, False) for c in comp_names[:dim]]
            delta_params = [(f"d{c.lower()}", D, False) for c in comp_names[:dim]]
            init_ax_params = [(f"a{c}Axis", t_1axis, True) for c in comp_names[:dim]]
            for fn, params, ret in [
                ("Initialize", init_ax_params, None),
                ("Init", init_ax_params, None),
                ("GetCommandedPositionVector", [("aVector", vt, True)], None),
                ("GetActualPositionVector", [("aVector", vt, True)], None),
                ("GetErrorPositionVector", [("aVector", vt, True)], None),
                ("SetCommandedPositionVector", [("aVector", vt, True)], None),
                ("BeginMoveToVector", [("aVector", vt, True)], None),
                ("MoveToVector", [("aVector", vt, True)], None),
                ("BeginMoveByVector", [("aVector", vt, True)], None),
                ("MoveByVector", [("aVector", vt, True)], None),
                ("MoveTo", dist_params, None),
                ("BeginMoveTo", dist_params, None),
                ("MoveBy", delta_params, None),
                ("BeginMoveBy", delta_params, None),
                ("AppendMoveTo", dist_params, None),
                ("AppendMoveBy", delta_params, None),
                ("AppendArc", [("cx", D, False), ("cy", D, False), ("theta", D, False)], None),
            ]:
                self._reg_fw_proc(ta.scope, fn, params, ret, owner=ta)
            naxis_types[dim] = ta

        # Built-in hardware axis instances & Axis[1..16] array
        t_axis_arr = ArrayType("T1AxisArray", 16 * t_1axis.size, "array", 1, 16, t_1axis)
        G.define(VarSymbol("Axis", "var", t_axis_arr, "global", self.alloc_global(t_axis_arr.size)))
        for ax_name in (
            "XAxis", "YAxis", "ZAxis", "HiddenZAxis", "UAxis", "HiddenUAxis",
            "VAxis", "HiddenVAxis", "WAxis", "HiddenWAxis",
            "RAxis", "SAxis", "TAxis", "OAxis", "PAxis", "QAxis",
            "LAxis", "MAxis", "NAxis", "IAxis", "PsuedoAxis",
        ):
            G.define(VarSymbol(ax_name, "var", t_1axis, "global", self.alloc_global(t_1axis.size)))

        for ax_name, dim in (
            ("XYAxis", 2), ("XYZAxis", 3), ("XYZUAxis", 4), ("XYZUVAxis", 5), ("XYZUVWAxis", 6),
        ):
            at = naxis_types[dim]
            G.define(VarSymbol(ax_name, "var", at, "global", self.alloc_global(at.size)))

        # Also add EndOfFile to TFile (exact spelling from 0x00614f00)
        self._reg_fw_proc(t_file.scope, "EndOfFile", [], B, owner=t_file)

        # Register SystemSetCurrent with T1Axis parameter (exact MotionLib32 signature)
        self._reg_fw_proc(G, "SystemSetCurrent", [("anAxis", t_1axis, True), ("Amps", S, False)], None)

        # --- Standalone fallback definitions for standard.inc / Network_*.enc ---
        # Registered with allow_redefine=True so real vendor standard.inc / Network_*.enc
        # cleanly overrides them whenever installed on disk.
        self._register_standard_inc_fallbacks(make_obj, naxis_types, t_1axis, t_file)

    def _register_standard_inc_fallbacks(
        self,
        make_obj: Any,
        naxis_types: dict[int, ObjectType],
        t_1axis: ObjectType,
        t_file: ObjectType,
    ) -> None:
        I, B, L, S, D, STR = (
            self.t_integer, self.t_boolean, self.t_longint,
            self.t_single, self.t_double, self.t_string,
        )
        G = self.global_scope

        # Standard system escape code constants from standard.inc
        for cname, cval in (
            ("DivideBy0EscapeCode", 10),
            ("SampleOverrunEscapecode", 11),
            ("AxisNotValidEscapecode", 12),
            ("SpeedNegativeEscapeCode", 13),
            ("UserAccelIs0OrNegativeEscapeCode", 16),
            ("UserDecelIs0OrNegativeEscapeCode", 17),
            ("UnableToResumeTaskEscapeCode", 19),
            ("UnableToBeginTaskEscapeCode", 20),
            ("MotionOverRunEscapeCode", 23),
            ("AxisIsBusyEscapeCode", 24),
            ("ObjectNotInitializedEscapeCode", 29),
            ("ParameterOutOfRangeEscapeCode", 31),
            ("WatchdogFailedToResetEscapeCode", 32),
            ("NeighborCommunicationEscapeCode", 38),
            ("StringErrorEscapeCode", 39),
            ("FloatingPointErrorEscapeCode", 40),
            ("TaskStackOverflowEscapeCode", 41),
            ("AddressIsNilEscapeCode", 42),
            ("PositionLimitEscapeCode", 45),
            ("EthernetSocketInitializationFailed", 55),
            ("ModbusCommunicationPackageRequiredEscapeCode", 59),
            ("UnresponsiveRemoteControllerEscapeCode", 60),
        ):
            G.define(ConstSymbol(cname, "const", cval, I), allow_redefine=True)

        # Color & line-style constants from standard.inc
        for cname, cval in (
            ("Black", 0), ("Red", 1), ("Green", 2), ("Blue", 3),
            ("Yellow", 4), ("Magenta", 5), ("Cyan", 6), ("White", 7),
            ("Transparent", 8),
            ("SolidLine", 0), ("DashedLine", 1), ("DottedLine", 2),
            ("DashDotLine", 3), ("DashDotDotLine", 4), ("NullLine", 5),
        ):
            G.define(ConstSymbol(cname, "const", cval, I), allow_redefine=True)

        # BlockFile1..BlockFile5 host file proxies
        for slot in range(1, 6):
            G.define(
                VarSymbol(f"BlockFile{slot}", "var", t_file, "global", self.alloc_global(max(4, t_file.size))),
                allow_redefine=True,
            )

        # Helper global routines normally defined in standard.inc
        self._reg_fw_proc(G, "Initialize", [], None)
        self._reg_fw_proc(G, "SetMicrostepsPerStep", [("anAxis", t_1axis, True), ("aCount", L, False)], None)

        # Distributed controller base type & MasterComm singleton
        t_dist_ctrl = make_obj("TDistributedController")
        t_dist_ctrl.add_field("NodeNumber", L)
        self._reg_fw_proc(t_dist_ctrl.scope, "Initialize", [("aNodeNumber", L, False)], None, owner=t_dist_ctrl)

        mc_t = make_obj("TMasterCommFallback")
        mc_t.is_singleton = True
        self._reg_fw_proc(mc_t.scope, "Initialize", [("aCount", L, False)], None, owner=mc_t)
        self._reg_fw_proc(mc_t.scope, "SetBaudRate", [("aBaud", L, False)], None, owner=mc_t)
        self._reg_fw_proc(mc_t.scope, "Mount", [], None, owner=mc_t)
        self._reg_fw_proc(mc_t.scope, "Dismount", [], None, owner=mc_t)
        self._reg_fw_proc(mc_t.scope, "DetectRemoteControllers", [], L, owner=mc_t)
        self._reg_fw_proc(mc_t.scope, "RecoverCommunication", [], None, owner=mc_t)
        G.define(VarSymbol("MasterComm", "var", mc_t, "global", self.alloc_global(4)), allow_redefine=True)

        # Global helpers from OEM2T_Network.enc / standard.inc
        self._reg_fw_proc(G, "RemoteNetworkMount", [], None)
        self._reg_fw_proc(G, "RemoteNetworkDismount", [], None)
        self._reg_fw_proc(G, "SetCurrent", [("anAxis", t_1axis, True), ("Amps", S, False)], None)
        self._reg_fw_proc(G, "TurnYellowLED", [("aState", B, False)], None)
        self._reg_fw_proc(G, "AnalogInput", [("anIndex", L, False)], S)
        self._reg_fw_proc(G, "SetAnalogOutput", [("anIndex", L, False), ("aVoltage", S, False)], None)
        self._reg_fw_proc(G, "WaitUntilTaskIsFinished", [("aTaskAddr", L, False)], None)
        self._reg_fw_proc(G, "AddToNumber", [("aVar", D, True), ("aDelta", D, False)], None)
        self._reg_fw_proc(G, "SubtractFromNumber", [("aVar", D, True), ("aDelta", D, False)], None)
        self._reg_fw_proc(G, "AddToLongint", [("aVar", L, True), ("aDelta", L, False)], None)
        self._reg_fw_proc(G, "SubtractFromLongint", [("aVar", L, True), ("aDelta", L, False)], None)
        self._reg_fw_proc(G, "AddToInteger", [("aVar", I, True), ("aDelta", I, False)], None)
        self._reg_fw_proc(G, "SubtractFromInteger", [("aVar", I, True), ("aDelta", I, False)], None)

        # Named digital/analog I/O types (local & distributed)
        for type_name, is_digital, is_output, is_dist in (
            ("TDigitalInput", True, False, False),
            ("TDigitalOutput", True, True, False),
            ("TAnalogInput", False, False, False),
            ("TAnalogOutput", False, True, False),
            ("TDistributedDigitalInput", True, False, True),
            ("TDistributedDigitalOutput", True, True, True),
            ("TDistributedAnalogInput", False, False, True),
            ("TDistributedAnalogOutput", False, True, True),
        ):
            io_t = make_obj(type_name)
            io_t.add_field("NodeNumber", L)
            io_t.add_field("BitNumber", L)
            io_t.add_field("Inverted", B)
            if is_digital:
                self._reg_fw_proc(
                    io_t.scope, "Initialize",
                    [("aNode", L, False), ("aBit", L, False), ("aInverted", B, False)],
                    None, owner=io_t,
                )
                self._reg_fw_proc(io_t.scope, "IsOn", [], B, owner=io_t)
                self._reg_fw_proc(io_t.scope, "IsOff", [], B, owner=io_t)
                self._reg_fw_proc(io_t.scope, "WaitUntilOn", [], None, owner=io_t)
                self._reg_fw_proc(io_t.scope, "WaitUntilOff", [], None, owner=io_t)
                if is_output:
                    self._reg_fw_proc(io_t.scope, "Turn", [("aState", B, False)], None, owner=io_t)
                    self._reg_fw_proc(io_t.scope, "SetState", [("aState", B, False)], None, owner=io_t)
            else:
                self._reg_fw_proc(
                    io_t.scope, "Initialize",
                    [("aNode", L, False), ("aChannel", L, False)],
                    None, owner=io_t,
                )
                self._reg_fw_proc(io_t.scope, "Voltage", [], D, owner=io_t)
                self._reg_fw_proc(io_t.scope, "Value", [], D, owner=io_t)
                if is_output:
                    self._reg_fw_proc(io_t.scope, "SetVoltage", [("aVoltage", D, False)], None, owner=io_t)
                    self._reg_fw_proc(io_t.scope, "SetValue", [("aValue", D, False)], None, owner=io_t)

        # Persistent variable wrapper types
        for type_name, val_type in (
            ("TPersistentBoolean", B),
            ("TPersistentInteger", I),
            ("TPersistentLongint", L),
            ("TPersistentSingle", S),
            ("TPersistentDouble", D),
        ):
            pv_t = make_obj(type_name)
            pv_t.add_field("Index", L)
            pv_t.add_field("Value", val_type)
            self._reg_fw_proc(pv_t.scope, "Initialize", [("anIndex", L, False)], None, owner=pv_t)
            self._reg_fw_proc(pv_t.scope, "GetValue", [], val_type, owner=pv_t)
            self._reg_fw_proc(pv_t.scope, "SetValue", [("aValue", val_type, False)], None, owner=pv_t)
            self._reg_fw_proc(pv_t.scope, "SetTo", [("aValue", val_type, False)], None, owner=pv_t)
            self._reg_fw_proc(pv_t.scope, "IncrementBy", [("aDelta", val_type, False)], None, owner=pv_t)
            self._reg_fw_proc(pv_t.scope, "DecrementBy", [("aDelta", val_type, False)], None, owner=pv_t)

        # Distributed axis group wrappers
        for dim in range(1, 7):
            parent_axis = naxis_types[dim]
            da_t = make_obj(f"TDistributedT{dim}Axis", parent=parent_axis)
            da_t.add_field("Controller", t_dist_ctrl)
            self._reg_fw_proc(
                da_t.scope, "Initialize",
                [("aController", t_dist_ctrl, True), ("anAxisNumber", L, False)],
                None, owner=da_t,
            )
            self._reg_fw_proc(da_t.scope, "SetCurrent", [("Amps", S, False)], None, owner=da_t)
            self._reg_fw_proc(da_t.scope, "SetMicrostepsPerStep", [("aCount", L, False)], None, owner=da_t)

        # Common UI / string helper routines from standard.inc
        t_plate_type = self.lookup_type("TPlate")
        if t_plate_type is not None:
            self._reg_fw_proc(G, "SaveImage", [("aPlate", t_plate_type, True)], None)
        t_listbox_type = self.lookup_type("TListBox")
        if t_listbox_type is not None:
            for fn, ret in (
                ("ListBoxReadlnDouble", D),
                ("ListBoxReadlnSingle", S),
                ("ListBoxReadlnLongint", L),
                ("ListBoxReadlnInteger", I),
            ):
                self._reg_fw_proc(G, fn, [("aListBox", t_listbox_type, True)], ret)
            self._reg_fw_proc(G, "ListBoxReadlnString", [("aListBox", t_listbox_type, True), ("aStr", STR, True)], None)
        t_editor_type = self.lookup_type("TEditor")
        t_static_type = self.lookup_type("TStatic")
        if t_editor_type is not None:
            for fn, ret in (
                ("EditorReadlnDouble", D),
                ("EditorReadlnSingle", S),
                ("EditorReadlnLongint", L),
                ("EditorReadlnInteger", I),
            ):
                self._reg_fw_proc(G, fn, [("anEditor", t_editor_type, True)], ret)
            self._reg_fw_proc(G, "EditorReadlnString", [("anEditor", t_editor_type, True), ("aStr", STR, True)], None)
        if t_static_type is not None:
            for fn, ret in (
                ("StaticReadlnDouble", D),
                ("StaticReadlnSingle", S),
                ("StaticReadlnLongint", L),
                ("StaticReadlnInteger", I),
            ):
                self._reg_fw_proc(G, fn, [("aStatic", t_static_type, True)], ret)
        for fn, ret in (
            ("FileReadDouble", D),
            ("FileReadSingle", S),
            ("FileReadLongint", L),
            ("FileReadInteger", I),
            ("FileReadlnDouble", D),
            ("FileReadlnSingle", S),
            ("FileReadlnLongint", L),
            ("FileReadlnInteger", I),
        ):
            self._reg_fw_proc(G, fn, [("aFile", t_file, True)], ret)
        self._reg_fw_proc(G, "FileAdvanceToNextLine", [("aFile", t_file, True)], None)
        self._reg_fw_proc(G, "FileReadString", [("aFile", t_file, True), ("aStr", STR, True)], None)
        self._reg_fw_proc(G, "FileReadlnString", [("aFile", t_file, True), ("aStr", STR, True)], None)

    def format_symbol_tree(self, label_addresses: dict[int, int] | None = None) -> str:
        """Format Project Symbol Tree matching WriteOutSymbolTreeToCStringFilename."""
        lines = ["Project Symbol Tree", "===================", ""]

        def dump_scope(scope: Scope, indent: int = 0) -> None:
            pad = "  " * indent
            for sym in scope.symbols.values():
                if isinstance(sym, ConstSymbol):
                    lines.append(f"{pad}Constant: {sym.name} = {sym.value!r}")
                elif isinstance(sym, VarSymbol):
                    tname = sym.type.name if sym.type else "?"
                    sz = sym.type.size if sym.type else 0
                    lines.append(f"{pad}Variable: {sym.name} : {tname}  Address: 0x{sym.offset:08X}  Size: {sz}")
                    if isinstance(sym.type, ObjectType) and sym.type.scope and sym.type.name.upper().startswith("__ANON_"):
                        dump_scope(sym.type.scope, indent + 1)
                elif isinstance(sym, TypeSymbol):
                    t = sym.type
                    sz = t.size if t else 0
                    lines.append(f"{pad}Type: {sym.name} ({t.kind if t else '?'})  Size: {sz}")
                    if isinstance(t, ObjectType) and t.scope:
                        dump_scope(t.scope, indent + 1)
                elif isinstance(sym, ProcSymbol):
                    if sym.is_builtin:
                        continue
                    addr = (label_addresses or {}).get(sym.label_id, sym.firmware_addr or 0)
                    kind = "Function" if sym.return_type else "Procedure"
                    ret = f": {sym.return_type.name}" if sym.return_type else ""
                    lines.append(f"{pad}{kind}: {sym.name}{ret}  Address: 0x{addr:08X}  Params: {sym.param_bytes}B  Locals: {sym.local_bytes}B")

        dump_scope(self.global_scope)
        return "\n".join(lines) + "\n"
