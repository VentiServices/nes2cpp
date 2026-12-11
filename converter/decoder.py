"""Decode the documented NMOS 6502 instruction set used by the NES."""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import NamedTuple

from .banks import PrgBanks


class Opcode(NamedTuple):
    mnemonic: str
    mode: str
    size: int


def _opcode_table() -> dict[int, Opcode]:
    table = {}

    def group(mode: str, size: int, **codes: int) -> None:
        for mnemonic, code in codes.items():
            if code in table:
                raise ValueError(f"duplicate opcode ${code:02X}")
            table[code] = Opcode(mnemonic, mode, size)

    group(
        "implied", 1,
        BRK=0x00, PHP=0x08, CLC=0x18, PLP=0x28, SEC=0x38,
        RTI=0x40, PHA=0x48, CLI=0x58, RTS=0x60, PLA=0x68,
        SEI=0x78, DEY=0x88, TXA=0x8A, TYA=0x98, TXS=0x9A,
        TAY=0xA8, TAX=0xAA, CLV=0xB8, TSX=0xBA, INY=0xC8,
        DEX=0xCA, CLD=0xD8, INX=0xE8, NOP=0xEA, SED=0xF8,
    )
    group("accumulator", 1, ASL=0x0A, ROL=0x2A, LSR=0x4A, ROR=0x6A)
    group(
        "relative", 2,
        BPL=0x10, BMI=0x30, BVC=0x50, BVS=0x70,
        BCC=0x90, BCS=0xB0, BNE=0xD0, BEQ=0xF0,
    )
    group(
        "immediate", 2,
        ORA=0x09, AND=0x29, EOR=0x49, ADC=0x69, LDY=0xA0, LDX=0xA2,
        LDA=0xA9, CPY=0xC0, CMP=0xC9, CPX=0xE0, SBC=0xE9,
    )
    group(
        "zero_page", 2,
        ORA=0x05, ASL=0x06, BIT=0x24, AND=0x25, ROL=0x26, EOR=0x45,
        LSR=0x46, ADC=0x65, ROR=0x66, STY=0x84, STA=0x85, STX=0x86,
        LDY=0xA4, LDA=0xA5, LDX=0xA6, CPY=0xC4, CMP=0xC5, DEC=0xC6,
        CPX=0xE4, SBC=0xE5, INC=0xE6,
    )
    group(
        "zero_page_x", 2,
        ORA=0x15, ASL=0x16, AND=0x35, ROL=0x36, EOR=0x55, LSR=0x56,
        ADC=0x75, ROR=0x76, STY=0x94, STA=0x95, LDY=0xB4, LDA=0xB5,
        CMP=0xD5, DEC=0xD6, SBC=0xF5, INC=0xF6,
    )
    group("zero_page_y", 2, STX=0x96, LDX=0xB6)
    group(
        "indexed_indirect", 2,
        ORA=0x01, AND=0x21, EOR=0x41, ADC=0x61,
        STA=0x81, LDA=0xA1, CMP=0xC1, SBC=0xE1,
    )
    group(
        "indirect_indexed", 2,
        ORA=0x11, AND=0x31, EOR=0x51, ADC=0x71,
        STA=0x91, LDA=0xB1, CMP=0xD1, SBC=0xF1,
    )
    group(
        "absolute", 3,
        ORA=0x0D, ASL=0x0E, JSR=0x20, BIT=0x2C, AND=0x2D, ROL=0x2E,
        JMP=0x4C, EOR=0x4D, LSR=0x4E, ADC=0x6D, ROR=0x6E, STY=0x8C,
        STA=0x8D, STX=0x8E, LDY=0xAC, LDA=0xAD, LDX=0xAE, CPY=0xCC,
        CMP=0xCD, DEC=0xCE, CPX=0xEC, SBC=0xED, INC=0xEE,
    )
    group(
        "absolute_x", 3,
        ORA=0x1D, ASL=0x1E, AND=0x3D, ROL=0x3E, EOR=0x5D, LSR=0x5E,
        ADC=0x7D, ROR=0x7E, STA=0x9D, LDY=0xBC, LDA=0xBD, CMP=0xDD,
        DEC=0xDE, SBC=0xFD, INC=0xFE,
    )
    group(
        "absolute_y", 3,
        ORA=0x19, AND=0x39, EOR=0x59, ADC=0x79, STA=0x99,
        LDA=0xB9, LDX=0xBE, CMP=0xD9, SBC=0xF9,
    )
    group("indirect", 3, JMP=0x6C)
    return table


OPCODES = MappingProxyType(_opcode_table())


@dataclass(frozen=True)
class Instruction:
    opcode: int
    mnemonic: str
    mode: str
    size: int
    operand: int | None

    def direct_target(self, pc: int) -> int | None:
        """Return a direct branch, jump or call destination given the opcode's PC."""
        if not 0 <= pc <= 0xFFFF:
            raise ValueError("PC outside the 16-bit address space")
        if self.mode == "relative" and self.operand is not None:
            return (pc + self.size + self.operand) & 0xFFFF
        if self.mode == "absolute" and self.mnemonic in ("JMP", "JSR"):
            return self.operand
        return None


def _lookup(code: int) -> Opcode:
    if code not in OPCODES:
        raise ValueError(f"undocumented opcode ${code:02X}")
    return OPCODES[code]


def decode(data: bytes, offset: int = 0) -> Instruction:
    """Decode one instruction. Only branch displacements are signed."""
    if not 0 <= offset < len(data):
        raise ValueError("missing opcode at the requested offset")
    code = data[offset]
    op = _lookup(code)
    end = offset + op.size
    if end > len(data):
        raise ValueError(f"truncated {op.mnemonic} instruction at offset {offset}")
    operand = None
    if op.size > 1:
        raw = data[offset + 1 : end]
        operand = int.from_bytes(raw, "little", signed=op.mode == "relative")
    return Instruction(code, op.mnemonic, op.mode, op.size, operand)


def decode_at(
    banks: PrgBanks, pc: int, selected_bank: int | None = None
) -> Instruction | None:
    """Read each byte through the mapper, including operands across PRG windows."""
    code = banks.read_byte(pc, selected_bank)
    if code is None:
        return None
    data = bytearray([code])
    for delta in range(1, _lookup(code).size):
        value = banks.read_byte(pc + delta, selected_bank)
        if value is None:
            return None
        data.append(value)
    return decode(bytes(data))
