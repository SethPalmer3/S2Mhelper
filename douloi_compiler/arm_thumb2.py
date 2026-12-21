"""ARMv7E-M Thumb-2 Assembler & Object Code Emitter matching MotionLib32.dll Unit 45.

Virtual register mapping (from MotionLib32.dll Unit 45 init @ 0x00a6ec6a):
    R0  (0)  = AX/EAX (Accumulator / primary expression register)
    R1  (1)  = BX/EBX (Secondary operand register)
    R2  (2)  = CX/ECX (Shift / count / loop register)
    R3  (3)  = DX/EDX (High dword of 64-bit DOUBLE/QUADINT pair R0:R3)
    R4  (4)  = DI/EDI (Index / indirect address register)
    R5  (5)  = SI/ESI (Object Self pointer register)
    R6  (6)  = TD     (Temp Data)
    R7  (7)  = TA     (Temp Address, with constant-address caching)
    R8  (8)  = TD2    (Temp Data 2)
    R9  (9)  = TD3    (Temp Data 3)
    R10 (10) = R10    (Scratch)
    R11 (11) = FP/BP  (Frame Pointer)
    R12 (12) = R12    (IP / scratch)
    R13 (13) = SP     (Stack Pointer)
    R14 (14) = LR     (Link Register)
    R15 (15) = PC     (Program Counter)
"""
from __future__ import annotations
from dataclasses import dataclass
import struct


R0, R1, R2, R3, R4, R5, R6, R7 = 0, 1, 2, 3, 4, 5, 6, 7
R8, R9, R10, R11, R12, R13, R14, R15 = 8, 9, 10, 11, 12, 13, 14, 15

REG_AX = R0
REG_BX = R1
REG_CX = R2
REG_DX = R3
REG_DI = R4
REG_SI = R5
REG_TD = R6
REG_TA = R7
REG_TD2 = R8
REG_TD3 = R9
REG_FP = R11
REG_R12 = R12
REG_SP = R13
REG_LR = R14
REG_PC = R15

REG_NAMES = (
    "R0", "R1", "R2", "R3", "R4", "R5", "TD", "TA",
    "TD2", "TD3", "R10", "FP", "R12", "SP", "LR", "PC",
)

# ARM condition codes (matching CondCode @ 0x004f28e0)
COND_EQ = 0x0
COND_NE = 0x1
COND_CS = 0x2
COND_CC = 0x3
COND_MI = 0x4
COND_PL = 0x5
COND_HI = 0x8
COND_LS = 0x9
COND_GE = 0xA
COND_LT = 0xB
COND_GT = 0xC
COND_LE = 0xD
COND_AL = 0xE

COND_NAMES = {
    COND_EQ: "EQ", COND_NE: "NE", COND_CS: "CS", COND_CC: "CC",
    COND_MI: "MI", COND_PL: "PL", COND_HI: "HI", COND_LS: "LS",
    COND_GE: "GE", COND_LT: "LT", COND_GT: "GT", COND_LE: "LE",
    COND_AL: "AL",
}


def encode_thumb16(hw: int) -> bytes:
    return struct.pack("<H", hw & 0xFFFF)


def encode_thumb32(hw1: int, hw2: int) -> bytes:
    """Thumb-2 32-bit instructions are stored as two little-endian 16-bit halfwords."""
    return struct.pack("<HH", hw1 & 0xFFFF, hw2 & 0xFFFF)


def try_thumb_modified_imm(val: int) -> int | None:
    """Encode a 32-bit value as a Thumb-2 modified immediate (12-bit i:imm3:imm8)."""
    val &= 0xFFFFFFFF
    if val <= 0xFF:
        return val
    b0 = val & 0xFF
    if val == ((b0 << 16) | b0):
        return (1 << 8) | b0
    b1 = (val >> 8) & 0xFF
    if val == ((b1 << 24) | (b1 << 8)):
        return (2 << 8) | b1
    if val == ((b0 << 24) | (b0 << 16) | (b0 << 8) | b0):
        return (3 << 8) | b0
    for rot in range(8, 32):
        byte_val = ((val << rot) | (val >> (32 - rot))) & 0xFFFFFFFF
        if (byte_val & 0x00FFFFFF) == 0 and (byte_val >> 24) >= 0x80:
            abc = (byte_val >> 24) & 0x7F
            return ((rot & 0x1F) << 7) | abc
    return None


def _pack_mod_imm_bits(code12: int) -> tuple[int, int]:
    i_bit = (code12 >> 11) & 1
    imm3 = (code12 >> 8) & 7
    imm8 = code12 & 0xFF
    return (i_bit << 10), (imm3 << 12) | imm8


def encode_movw(rd: int, imm16: int) -> bytes:
    imm16 &= 0xFFFF
    imm4 = (imm16 >> 12) & 0xF
    i_bit = (imm16 >> 11) & 1
    imm3 = (imm16 >> 8) & 7
    imm8 = imm16 & 0xFF
    hw1 = 0xF240 | (i_bit << 10) | imm4
    hw2 = (imm3 << 12) | ((rd & 0xF) << 8) | imm8
    return encode_thumb32(hw1, hw2)


def encode_movt(rd: int, imm16: int) -> bytes:
    imm16 &= 0xFFFF
    imm4 = (imm16 >> 12) & 0xF
    i_bit = (imm16 >> 11) & 1
    imm3 = (imm16 >> 8) & 7
    imm8 = imm16 & 0xFF
    hw1 = 0xF2C0 | (i_bit << 10) | imm4
    hw2 = (imm3 << 12) | ((rd & 0xF) << 8) | imm8
    return encode_thumb32(hw1, hw2)


def encode_b_narrow(rel: int) -> bytes:
    return encode_thumb16(0xE000 | ((rel >> 1) & 0x7FF))


def encode_bcc_narrow(cond: int, rel: int) -> bytes:
    return encode_thumb16(0xD000 | ((cond & 0xF) << 8) | ((rel >> 1) & 0xFF))


def encode_b_wide(rel: int) -> bytes:
    s = (rel >> 24) & 1
    i1 = (rel >> 23) & 1
    i2 = (rel >> 22) & 1
    j1 = (~(i1 ^ s)) & 1
    j2 = (~(i2 ^ s)) & 1
    imm10 = (rel >> 12) & 0x3FF
    imm11 = (rel >> 1) & 0x7FF
    hw1 = 0xF000 | (s << 10) | imm10
    hw2 = 0x9000 | (j1 << 13) | (j2 << 11) | imm11
    return encode_thumb32(hw1, hw2)


def encode_bcc_wide(cond: int, rel: int) -> bytes:
    s = (rel >> 20) & 1
    j2 = (rel >> 19) & 1
    j1 = (rel >> 18) & 1
    imm6 = (rel >> 12) & 0x3F
    imm11 = (rel >> 1) & 0x7FF
    hw1 = 0xF000 | (s << 10) | ((cond & 0xF) << 6) | imm6
    hw2 = 0x8000 | (j1 << 13) | (j2 << 11) | imm11
    return encode_thumb32(hw1, hw2)


def encode_bl(rel: int) -> bytes:
    s = (rel >> 24) & 1
    i1 = (rel >> 23) & 1
    i2 = (rel >> 22) & 1
    j1 = (~(i1 ^ s)) & 1
    j2 = (~(i2 ^ s)) & 1
    imm10 = (rel >> 12) & 0x3FF
    imm11 = (rel >> 1) & 0x7FF
    hw1 = 0xF000 | (s << 10) | imm10
    hw2 = 0xD000 | (j1 << 13) | (j2 << 11) | imm11
    return encode_thumb32(hw1, hw2)


@dataclass
class AsmItem:
    kind: str  # "instr", "label", "branch", "call", "addr_load", "comment", "section"
    mnemonic: str = ""
    operands: str = ""
    comment: str = ""
    raw: bytes = b""
    address: int = 0
    label_id: int = 0
    target_label: int = 0
    target_addr: int | None = None
    cond: int = COND_AL
    wide: bool = False
    reg: int = R0
    section_addr: int = 0
    section_cap: int = 0
    section_return: bool = False

    @property
    def size(self) -> int:
        if self.kind in ("label", "comment", "section"):
            return 0
        if self.kind == "branch":
            return 4 if self.wide else 2
        if self.kind == "call":
            return 10 if self.wide else 4
        if self.kind == "addr_load":
            return 8
        return len(self.raw)


class Thumb2Assembler:
    """Single-pass Thumb-2 instruction builder with multi-pass branch relaxation."""

    def __init__(
        self,
        code_base: int = 0x0007A120,
        code_capacity: int = 0x0007A120,
        data_base: int = 0x00000001,
        data_capacity: int = 0x0007A120,
        emit_comments: bool = True,
    ) -> None:
        self.code_base = code_base
        self.code_capacity = code_capacity
        self.data_base = data_base
        self.data_capacity = data_capacity
        self.emit_comments = emit_comments
        self.items: list[AsmItem] = []
        self.next_label_id = 1
        self.label_names: dict[int, str] = {}
        self.label_addresses: dict[int, int] = {}
        self.sram_code_used = 0
        self.flash_code_used = 0
        self.flash_base = 0
        self.flash_capacity = 0
        self.in_flash = False
        self._ta_cached_addr: int | None = None

    def invalidate_ta(self) -> None:
        self._ta_cached_addr = None

    def new_label(self, name: str | None = None) -> int:
        lid = self.next_label_id
        self.next_label_id += 1
        if name:
            self.label_names[lid] = name
        return lid

    def place_label(self, lid: int, comment: str = "") -> AsmItem:
        self.invalidate_ta()
        lbl = self.label_names.get(lid, f"Label_{lid}")
        it = AsmItem(kind="label", mnemonic=f"{lbl}:", label_id=lid, comment=comment)
        self.items.append(it)
        return it

    def comment(self, text: str) -> None:
        if self.emit_comments:
            self.items.append(AsmItem(kind="comment", comment=text))

    def switch_flash_section(self, addr: int, cap: int) -> None:
        self.invalidate_ta()
        self.flash_base = addr
        self.flash_capacity = cap
        self.in_flash = True
        self.items.append(AsmItem(
            kind="section",
            section_addr=addr,
            section_cap=cap,
            section_return=False,
            comment=f"; new flash target ${addr:08X} cap={cap}",
        ))

    def return_from_flash_section(self) -> None:
        self.invalidate_ta()
        self.in_flash = False
        self.items.append(AsmItem(
            kind="section",
            section_return=True,
            comment="; returning to previous flash target",
        ))

    def _emit(self, raw: bytes, mnemonic: str, operands: str = "", comment: str = "") -> AsmItem:
        it = AsmItem(kind="instr", mnemonic=mnemonic, operands=operands, raw=raw, comment=comment)
        self.items.append(it)
        return it

    def nop(self, comment: str = "") -> None:
        self._emit(encode_thumb16(0xBF00), "NOP", "", comment)

    def mov_reg(self, rd: int, rm: int, comment: str = "") -> None:
        if rd == REG_TA:
            self.invalidate_ta()
        if rd == rm:
            return
        hw = 0x4600 | (((rd >> 3) & 1) << 7) | ((rm & 0xF) << 3) | (rd & 7)
        self._emit(encode_thumb16(hw), "MOV", f"{REG_NAMES[rd]}, {REG_NAMES[rm]}", comment)

    def mov_imm(self, rd: int, imm: int, comment: str = "") -> None:
        if rd == REG_TA:
            self._ta_cached_addr = imm & 0xFFFFFFFF
        uval = imm & 0xFFFFFFFF
        if imm < 0:
            inv = (~uval) & 0xFFFFFFFF
            mi = try_thumb_modified_imm(inv)
            if mi is not None:
                h1, h2 = _pack_mod_imm_bits(mi)
                self._emit(
                    encode_thumb32(0xF06F | h1, h2 | ((rd & 0xF) << 8)),
                    "MVN", f"{REG_NAMES[rd]}, #{inv}", comment,
                )
                return
        if rd <= 7 and 0 <= uval <= 0xFF:
            self._emit(encode_thumb16(0x2000 | (rd << 8) | uval), "MOV", f"{REG_NAMES[rd]}, #{uval}", comment)
            return
        mi = try_thumb_modified_imm(uval)
        if mi is not None:
            h1, h2 = _pack_mod_imm_bits(mi)
            self._emit(
                encode_thumb32(0xF04F | h1, h2 | ((rd & 0xF) << 8)),
                "MOV", f"{REG_NAMES[rd]}, #0x{uval:X}", comment,
            )
            return
        lo = uval & 0xFFFF
        hi = (uval >> 16) & 0xFFFF
        self._emit(encode_movw(rd, lo), "MOVW", f"{REG_NAMES[rd]}, #0x{lo:04X}", comment)
        if hi != 0:
            self._emit(encode_movt(rd, hi), "MOVT", f"{REG_NAMES[rd]}, #0x{hi:04X}")

    def load_label_addr(self, rd: int, label_id: int, thumb_bit: bool = True, comment: str = "") -> None:
        if rd == REG_TA:
            self.invalidate_ta()
        lbl = self.label_names.get(label_id, f"Label_{label_id}")
        it = AsmItem(
            kind="addr_load",
            mnemonic="MOVW/T",
            operands=f"{REG_NAMES[rd]}, ={lbl}",
            target_label=label_id,
            reg=rd,
            wide=thumb_bit,
            comment=comment,
        )
        self.items.append(it)

    def ensure_ta(self, addr: int) -> int:
        addr &= 0xFFFFFFFF
        if self._ta_cached_addr is not None:
            delta = addr - self._ta_cached_addr
            if 0 <= delta <= 4092:
                return delta
        self.mov_imm(REG_TA, addr)
        self._ta_cached_addr = addr
        return 0

    def push_reg(self, reg: int, comment: str = "") -> None:
        if reg <= 7:
            self._emit(encode_thumb16(0xB400 | (1 << reg)), "PUSH", f"{{{REG_NAMES[reg]}}}", comment)
        elif reg == REG_LR:
            self._emit(encode_thumb16(0xB500), "PUSH", "{LR}", comment)
        else:
            hw1 = 0xF84D
            hw2 = ((reg & 0xF) << 12) | 0x0D04
            self._emit(encode_thumb32(hw1, hw2), "PUSH", f"{{{REG_NAMES[reg]}}}", comment)

    def pop_reg(self, reg: int, comment: str = "") -> None:
        if reg == REG_TA:
            self.invalidate_ta()
        if reg <= 7:
            self._emit(encode_thumb16(0xBC00 | (1 << reg)), "POP", f"{{{REG_NAMES[reg]}}}", comment)
        elif reg == REG_PC:
            self._emit(encode_thumb16(0xBD00), "POP", "{PC}", comment)
        else:
            hw1 = 0xF85D
            hw2 = ((reg & 0xF) << 12) | 0x0B04
            self._emit(encode_thumb32(hw1, hw2), "POP", f"{{{REG_NAMES[reg]}}}", comment)

    def push_64(self, comment: str = "") -> None:
        self.push_reg(REG_DX, comment)
        self.push_reg(REG_AX)

    def pop_64(self, comment: str = "") -> None:
        self.pop_reg(REG_AX, comment)
        self.pop_reg(REG_DX)

    def _mem_imm(self, base_op_pos: int, base_op_neg: int, mn: str, rt: int, rn: int, offset: int, comment: str = "") -> None:
        if rt == REG_TA and mn.startswith("LDR"):
            self.invalidate_ta()
        if 0 <= offset <= 4095:
            hw1 = base_op_pos | (rn & 0xF)
            hw2 = ((rt & 0xF) << 12) | (offset & 0xFFF)
            self._emit(encode_thumb32(hw1, hw2), mn, f"{REG_NAMES[rt]}, [{REG_NAMES[rn]}, #{offset}]", comment)
        elif -255 <= offset < 0:
            hw1 = base_op_neg | (rn & 0xF)
            hw2 = ((rt & 0xF) << 12) | 0x0C00 | ((-offset) & 0xFF)
            self._emit(encode_thumb32(hw1, hw2), mn, f"{REG_NAMES[rt]}, [{REG_NAMES[rn]}, #{offset}]", comment)
        else:
            self.mov_imm(REG_TA, offset)
            self.add_reg(REG_TA, rn, REG_TA)
            self._mem_imm(base_op_pos, base_op_neg, mn, rt, REG_TA, 0, comment)

    def ldr(self, rt: int, rn: int, offset: int = 0, comment: str = "") -> None:
        self._mem_imm(0xF8D0, 0xF850, "LDR", rt, rn, offset, comment)

    def ldrsh(self, rt: int, rn: int, offset: int = 0, comment: str = "") -> None:
        self._mem_imm(0xF9B0, 0xF930, "LDRSH", rt, rn, offset, comment)

    def ldrh(self, rt: int, rn: int, offset: int = 0, comment: str = "") -> None:
        self._mem_imm(0xF8B0, 0xF830, "LDRH", rt, rn, offset, comment)

    def ldrsb(self, rt: int, rn: int, offset: int = 0, comment: str = "") -> None:
        self._mem_imm(0xF990, 0xF910, "LDRSB", rt, rn, offset, comment)

    def ldrb(self, rt: int, rn: int, offset: int = 0, comment: str = "") -> None:
        self._mem_imm(0xF890, 0xF810, "LDRB", rt, rn, offset, comment)

    def str_(self, rt: int, rn: int, offset: int = 0, comment: str = "") -> None:
        self._mem_imm(0xF8C0, 0xF840, "STR", rt, rn, offset, comment)

    def strh(self, rt: int, rn: int, offset: int = 0, comment: str = "") -> None:
        self._mem_imm(0xF8A0, 0xF820, "STRH", rt, rn, offset, comment)

    def strb(self, rt: int, rn: int, offset: int = 0, comment: str = "") -> None:
        self._mem_imm(0xF880, 0xF800, "STRB", rt, rn, offset, comment)

    def add_reg(self, rd: int, rn: int, rm: int, comment: str = "") -> None:
        if rd == REG_TA:
            self.invalidate_ta()
        if rd <= 7 and rn <= 7 and rm <= 7:
            self._emit(encode_thumb16(0x1800 | (rm << 6) | (rn << 3) | rd),
                       "ADD", f"{REG_NAMES[rd]}, {REG_NAMES[rn]}, {REG_NAMES[rm]}", comment)
        else:
            hw1 = 0xEB00 | (rn & 0xF)
            hw2 = ((rd & 0xF) << 8) | (rm & 0xF)
            self._emit(encode_thumb32(hw1, hw2),
                       "ADD", f"{REG_NAMES[rd]}, {REG_NAMES[rn]}, {REG_NAMES[rm]}", comment)

    def add_imm(self, rd: int, rn: int, imm: int, comment: str = "") -> None:
        if rd == REG_TA:
            self.invalidate_ta()
        if imm == 0:
            if rd != rn:
                self.mov_reg(rd, rn, comment)
            return
        if imm < 0:
            self.sub_imm(rd, rn, -imm, comment)
            return
        if rd == REG_SP and rn == REG_SP and (imm & 3) == 0 and imm <= 508:
            self._emit(encode_thumb16(0xB000 | (imm >> 2)), "ADD", f"SP, #{imm}", comment)
            return
        if 0 <= imm <= 4095:
            i_bit = (imm >> 11) & 1
            imm3 = (imm >> 8) & 7
            imm8 = imm & 0xFF
            hw1 = 0xF200 | (i_bit << 10) | (rn & 0xF)
            hw2 = (imm3 << 12) | ((rd & 0xF) << 8) | imm8
            self._emit(encode_thumb32(hw1, hw2), "ADD", f"{REG_NAMES[rd]}, {REG_NAMES[rn]}, #{imm}", comment)
            return
        mi = try_thumb_modified_imm(imm)
        if mi is not None:
            h1, h2 = _pack_mod_imm_bits(mi)
            self._emit(encode_thumb32(0xF100 | h1 | (rn & 0xF), h2 | ((rd & 0xF) << 8)),
                       "ADD", f"{REG_NAMES[rd]}, {REG_NAMES[rn]}, #{imm}", comment)
            return
        tmp = REG_TD if rd != REG_TD and rn != REG_TD else REG_R12
        self.mov_imm(tmp, imm)
        self.add_reg(rd, rn, tmp, comment)

    def sub_reg(self, rd: int, rn: int, rm: int, comment: str = "") -> None:
        if rd == REG_TA:
            self.invalidate_ta()
        if rd <= 7 and rn <= 7 and rm <= 7:
            self._emit(encode_thumb16(0x1A00 | (rm << 6) | (rn << 3) | rd),
                       "SUB", f"{REG_NAMES[rd]}, {REG_NAMES[rn]}, {REG_NAMES[rm]}", comment)
        else:
            hw1 = 0xEBA0 | (rn & 0xF)
            hw2 = ((rd & 0xF) << 8) | (rm & 0xF)
            self._emit(encode_thumb32(hw1, hw2),
                       "SUB", f"{REG_NAMES[rd]}, {REG_NAMES[rn]}, {REG_NAMES[rm]}", comment)

    def sub_imm(self, rd: int, rn: int, imm: int, comment: str = "") -> None:
        if rd == REG_TA:
            self.invalidate_ta()
        if imm == 0:
            if rd != rn:
                self.mov_reg(rd, rn, comment)
            return
        if imm < 0:
            self.add_imm(rd, rn, -imm, comment)
            return
        if rd == REG_SP and rn == REG_SP and (imm & 3) == 0 and imm <= 508:
            self._emit(encode_thumb16(0xB080 | (imm >> 2)), "SUB", f"SP, #{imm}", comment)
            return
        if 0 <= imm <= 4095:
            i_bit = (imm >> 11) & 1
            imm3 = (imm >> 8) & 7
            imm8 = imm & 0xFF
            hw1 = 0xF2A0 | (i_bit << 10) | (rn & 0xF)
            hw2 = (imm3 << 12) | ((rd & 0xF) << 8) | imm8
            self._emit(encode_thumb32(hw1, hw2), "SUB", f"{REG_NAMES[rd]}, {REG_NAMES[rn]}, #{imm}", comment)
            return
        mi = try_thumb_modified_imm(imm)
        if mi is not None:
            h1, h2 = _pack_mod_imm_bits(mi)
            self._emit(encode_thumb32(0xF1A0 | h1 | (rn & 0xF), h2 | ((rd & 0xF) << 8)),
                       "SUB", f"{REG_NAMES[rd]}, {REG_NAMES[rn]}, #{imm}", comment)
            return
        tmp = REG_TD if rd != REG_TD and rn != REG_TD else REG_R12
        self.mov_imm(tmp, imm)
        self.sub_reg(rd, rn, tmp, comment)

    def mul_reg(self, rd: int, rn: int, rm: int, comment: str = "") -> None:
        hw1 = 0xFB00 | (rn & 0xF)
        hw2 = 0xF000 | ((rd & 0xF) << 8) | (rm & 0xF)
        self._emit(encode_thumb32(hw1, hw2), "MUL", f"{REG_NAMES[rd]}, {REG_NAMES[rn]}, {REG_NAMES[rm]}", comment)

    def sdiv_reg(self, rd: int, rn: int, rm: int, comment: str = "") -> None:
        hw1 = 0xFB90 | (rn & 0xF)
        hw2 = 0xF0F0 | ((rd & 0xF) << 8) | (rm & 0xF)
        self._emit(encode_thumb32(hw1, hw2), "SDIV", f"{REG_NAMES[rd]}, {REG_NAMES[rn]}, {REG_NAMES[rm]}", comment)

    def mls_reg(self, rd: int, rn: int, rm: int, ra: int, comment: str = "") -> None:
        hw1 = 0xFB00 | (rn & 0xF)
        hw2 = ((ra & 0xF) << 12) | ((rd & 0xF) << 8) | 0x0010 | (rm & 0xF)
        self._emit(encode_thumb32(hw1, hw2), "MLS", f"{REG_NAMES[rd]}, {REG_NAMES[rn]}, {REG_NAMES[rm]}, {REG_NAMES[ra]}", comment)

    def and_reg(self, rd: int, rn: int, rm: int, comment: str = "") -> None:
        hw1 = 0xEA00 | (rn & 0xF)
        hw2 = ((rd & 0xF) << 8) | (rm & 0xF)
        self._emit(encode_thumb32(hw1, hw2), "AND", f"{REG_NAMES[rd]}, {REG_NAMES[rn]}, {REG_NAMES[rm]}", comment)

    def orr_reg(self, rd: int, rn: int, rm: int, comment: str = "") -> None:
        hw1 = 0xEA40 | (rn & 0xF)
        hw2 = ((rd & 0xF) << 8) | (rm & 0xF)
        self._emit(encode_thumb32(hw1, hw2), "ORR", f"{REG_NAMES[rd]}, {REG_NAMES[rn]}, {REG_NAMES[rm]}", comment)

    def eor_reg(self, rd: int, rn: int, rm: int, comment: str = "") -> None:
        hw1 = 0xEA80 | (rn & 0xF)
        hw2 = ((rd & 0xF) << 8) | (rm & 0xF)
        self._emit(encode_thumb32(hw1, hw2), "EOR", f"{REG_NAMES[rd]}, {REG_NAMES[rn]}, {REG_NAMES[rm]}", comment)

    def neg_reg(self, rd: int, comment: str = "") -> None:
        if rd <= 7:
            self._emit(encode_thumb16(0x4240 | (rd << 3) | rd), "RSBS", f"{REG_NAMES[rd]}, {REG_NAMES[rd]}, #0", comment or "; negate register")
        else:
            self._emit(encode_thumb32(0xF1C0 | (rd & 0xF), (rd & 0xF) << 8), "RSB", f"{REG_NAMES[rd]}, {REG_NAMES[rd]}, #0", comment)

    def mvn_reg(self, rd: int, rm: int, comment: str = "") -> None:
        if rd <= 7 and rm <= 7:
            self._emit(encode_thumb16(0x43C0 | (rm << 3) | rd), "MVNS", f"{REG_NAMES[rd]}, {REG_NAMES[rm]}", comment)
        else:
            self._emit(encode_thumb32(0xEA6F, ((rd & 0xF) << 8) | (rm & 0xF)), "MVN", f"{REG_NAMES[rd]}, {REG_NAMES[rm]}", comment)

    def sxth(self, rd: int, rm: int, comment: str = "") -> None:
        if rd <= 7 and rm <= 7:
            self._emit(encode_thumb16(0xB200 | (rm << 3) | rd), "SXTH", f"{REG_NAMES[rd]}, {REG_NAMES[rm]}", comment)
        else:
            self._emit(encode_thumb32(0xFA0F, 0xF080 | ((rd & 0xF) << 8) | (rm & 0xF)), "SXTH", f"{REG_NAMES[rd]}, {REG_NAMES[rm]}", comment)

    def lsl_imm(self, rd: int, rm: int, shift: int, comment: str = "") -> None:
        shift &= 31
        if shift == 0:
            self.mov_reg(rd, rm, comment)
            return
        if rd <= 7 and rm <= 7:
            self._emit(encode_thumb16((shift << 6) | (rm << 3) | rd), "LSL", f"{REG_NAMES[rd]}, {REG_NAMES[rm]}, #{shift}", comment)
        else:
            imm3 = (shift >> 2) & 7
            imm2 = shift & 3
            hw2 = (imm3 << 12) | ((rd & 0xF) << 8) | (imm2 << 6) | (rm & 0xF)
            self._emit(encode_thumb32(0xEA4F, hw2), "LSL", f"{REG_NAMES[rd]}, {REG_NAMES[rm]}, #{shift}", comment)

    def asr_imm(self, rd: int, rm: int, shift: int, comment: str = "") -> None:
        shift &= 31
        if shift == 0:
            self.mov_reg(rd, rm, comment)
            return
        if rd <= 7 and rm <= 7:
            self._emit(encode_thumb16(0x1000 | (shift << 6) | (rm << 3) | rd), "ASR", f"{REG_NAMES[rd]}, {REG_NAMES[rm]}, #{shift}", comment)
        else:
            imm3 = (shift >> 2) & 7
            imm2 = shift & 3
            hw2 = (imm3 << 12) | ((rd & 0xF) << 8) | (imm2 << 6) | 0x0020 | (rm & 0xF)
            self._emit(encode_thumb32(0xEA4F, hw2), "ASR", f"{REG_NAMES[rd]}, {REG_NAMES[rm]}, #{shift}", comment)

    def cmp_reg(self, rn: int, rm: int, comment: str = "") -> None:
        if rn <= 7 and rm <= 7:
            self._emit(encode_thumb16(0x4280 | (rm << 3) | rn), "CMP", f"{REG_NAMES[rn]}, {REG_NAMES[rm]}", comment)
        else:
            hw = 0x4500 | (((rn >> 3) & 1) << 7) | ((rm & 0xF) << 3) | (rn & 7)
            self._emit(encode_thumb16(hw), "CMP", f"{REG_NAMES[rn]}, {REG_NAMES[rm]}", comment)

    def cmp_imm(self, rn: int, imm: int, comment: str = "") -> None:
        if rn <= 7 and 0 <= imm <= 255:
            self._emit(encode_thumb16(0x2800 | (rn << 8) | imm), "CMP", f"{REG_NAMES[rn]}, #{imm}", comment)
            return
        mi = try_thumb_modified_imm(imm & 0xFFFFFFFF)
        if mi is not None:
            h1, h2 = _pack_mod_imm_bits(mi)
            self._emit(encode_thumb32(0xF1B0 | h1 | (rn & 0xF), h2 | 0x0F00), "CMP", f"{REG_NAMES[rn]}, #{imm}", comment)
            return
        tmp = REG_TD if rn != REG_TD else REG_R12
        self.mov_imm(tmp, imm)
        self.cmp_reg(rn, tmp, comment)

    def branch(self, label_id: int, cond: int = COND_AL, comment: str = "") -> AsmItem:
        self.invalidate_ta()
        lbl = self.label_names.get(label_id, f"Label_{label_id}")
        mn = "B" if cond == COND_AL else f"B{COND_NAMES[cond]}"
        it = AsmItem(kind="branch", mnemonic=mn, operands=lbl, target_label=label_id, cond=cond, wide=False, comment=comment)
        self.items.append(it)
        return it

    def call_label(self, label_id: int, comment: str = "") -> AsmItem:
        self.invalidate_ta()
        lbl = self.label_names.get(label_id, f"Label_{label_id}")
        it = AsmItem(kind="call", mnemonic="BL", operands=lbl, target_label=label_id, comment=comment)
        self.items.append(it)
        return it

    def call_addr(self, target_addr: int, name: str = "", comment: str = "") -> AsmItem:
        self.invalidate_ta()
        op = name if name else f"0x{target_addr:08X}"
        it = AsmItem(kind="call", mnemonic="BL", operands=op, target_addr=target_addr, comment=comment)
        self.items.append(it)
        return it

    def blx_reg(self, rm: int, comment: str = "") -> None:
        self.invalidate_ta()
        self._emit(encode_thumb16(0x4780 | ((rm & 0xF) << 3)), "BLX", REG_NAMES[rm], comment)

    def bx_lr(self, comment: str = "") -> None:
        self.invalidate_ta()
        self._emit(encode_thumb16(0x4770), "BX", "LR", comment)

    def emit_return(self, param_bytes: int = 0) -> None:
        self.invalidate_ta()
        if param_bytes == 0:
            self.pop_reg(REG_PC, "; return")
        else:
            self.pop_reg(REG_LR, "; recover return address")
            self.add_imm(REG_SP, REG_SP, param_bytes, "; pop parameters")
            self.bx_lr("; return")

    def assemble(self) -> tuple[bytes, dict[int, bytes]]:
        for _ in range(10):
            self._assign_addresses()
            changed = False
            for it in self.items:
                if it.kind == "branch" and not it.wide:
                    tgt = self.label_addresses.get(it.target_label)
                    if tgt is None:
                        raise ValueError(f"Unresolved branch to label {self.label_names.get(it.target_label, it.target_label)}")
                    rel = tgt - it.address - 4
                    if it.cond == COND_AL:
                        if not (-2048 <= rel <= 2046):
                            it.wide = True
                            changed = True
                    else:
                        if not (-256 <= rel <= 254):
                            it.wide = True
                            changed = True
                elif it.kind == "call" and not it.wide:
                    tgt = it.target_addr if it.target_addr is not None else self.label_addresses.get(it.target_label)
                    if tgt is None:
                        raise ValueError(f"Unresolved call to label {self.label_names.get(it.target_label, it.target_label)}")
                    rel = (tgt & ~1) - it.address - 4
                    if not (-16777216 <= rel <= 16777214):
                        it.wide = True
                        changed = True
            if not changed:
                break

        self._assign_addresses()

        sections: dict[int, bytearray] = {self.code_base: bytearray()}
        cur_base = self.code_base
        saved_base = self.code_base
        sram_end = self.code_base
        flash_end = self.flash_base

        for it in self.items:
            if it.kind == "section":
                if it.section_return:
                    cur_base = saved_base
                else:
                    saved_base = cur_base
                    cur_base = it.section_addr
                    sections.setdefault(cur_base, bytearray())
                continue
            if it.kind in ("label", "comment"):
                continue

            if it.kind == "branch":
                tgt = self.label_addresses[it.target_label]
                rel = tgt - it.address - 4
                if it.cond == COND_AL:
                    it.raw = encode_b_wide(rel) if it.wide else encode_b_narrow(rel)
                else:
                    it.raw = encode_bcc_wide(it.cond, rel) if it.wide else encode_bcc_narrow(it.cond, rel)
            elif it.kind == "call":
                tgt = it.target_addr if it.target_addr is not None else self.label_addresses[it.target_label]
                rel = (tgt & ~1) - it.address - 4
                if not it.wide and -16777216 <= rel <= 16777214:
                    it.raw = encode_bl(rel)
                else:
                    t = tgt | 1
                    it.raw = encode_movw(REG_TA, t & 0xFFFF) + encode_movt(REG_TA, (t >> 16) & 0xFFFF) + encode_thumb16(0x4780 | (REG_TA << 3))
                    it.mnemonic = "BLX"
                    it.operands = f"TA ; 0x{tgt:08X} ({it.operands})"
            elif it.kind == "addr_load":
                tgt = self.label_addresses[it.target_label]
                if it.wide:
                    tgt |= 1
                it.raw = encode_movw(it.reg, tgt & 0xFFFF) + encode_movt(it.reg, (tgt >> 16) & 0xFFFF)

            buf = sections.setdefault(cur_base, bytearray())
            rel_off = it.address - cur_base
            if rel_off > len(buf):
                buf.extend(b"\x00" * (rel_off - len(buf)))
            buf.extend(it.raw)
            if cur_base == self.code_base:
                sram_end = max(sram_end, it.address + len(it.raw))
            else:
                flash_end = max(flash_end, it.address + len(it.raw))

        self.sram_code_used = max(0, sram_end - self.code_base)
        self.flash_code_used = max(0, flash_end - self.flash_base) if self.flash_base else 0
        return bytes(sections[self.code_base]), {k: bytes(v) for k, v in sections.items()}

    def _assign_addresses(self) -> None:
        addr = self.code_base
        saved_addr = addr
        self.label_addresses.clear()
        for it in self.items:
            if it.kind == "section":
                it.address = addr
                if it.section_return:
                    addr = (saved_addr & ~0xFFF) + 0x1000 if saved_addr != self.code_base else saved_addr
                else:
                    saved_addr = addr
                    addr = it.section_addr
                continue
            it.address = addr
            if it.kind == "label":
                self.label_addresses[it.label_id] = addr
            else:
                addr += it.size

    def format_assembly_listing(self, data_used: int = 0) -> str:
        lines = [
            "; Assembly code listing from douloi_compiler (Python rewrite of MotionLib32)",
            ";",
            "; This code was produced by the Douloi Pascal compiler",
            "; which also directly produced the binary ARM Thumb-2 object code",
            "; equivalent. This file is an output of the process and",
            "; is for reference only",
            ";",
        ]
        for it in self.items:
            if it.kind == "comment":
                lines.append(it.comment)
            elif it.kind == "section":
                lines.append(f"0x{it.address:08X}                      {it.comment}")
            elif it.kind == "label":
                cmt = f"  {it.comment}" if it.comment else ""
                lines.append(f"0x{it.address:08X}                      {it.mnemonic}{cmt}")
            else:
                hex_bytes = " ".join(f"{b:02X}" for b in it.raw)
                cmt = f"  {it.comment}" if it.comment else ""
                op_part = f"{it.mnemonic:<8s} {it.operands}".rstrip()
                lines.append(f"0x{it.address:08X}  {hex_bytes:<20s}  {op_part}{cmt}")

        lines.extend([
            "",
            "Assembly Information",
            "_____________________",
            "",
            f"Data Area Used_______: {data_used} bytes",
            f"Data Capacity________: {self.data_capacity} bytes",
        ])
        if self.flash_base:
            lines.extend([
                f"SRam Code Area Used__: {self.sram_code_used} bytes",
                f"SRam Code Capacity __: {self.code_capacity} bytes",
                f"Flash Code Area Used_: {self.flash_code_used} bytes",
                f"Flash Code Capacity__: {self.flash_capacity} bytes",
            ])
        else:
            lines.extend([
                f"Code Area Used_______: {self.sram_code_used} bytes",
                f"Code Capacity________: {self.code_capacity} bytes",
            ])
        lines.append("")
        lines.append("End of assembly listing")
        return "\n".join(lines) + "\n"
