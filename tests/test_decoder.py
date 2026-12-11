"""Instruction decoding from synthetic byte streams and mapped PRG windows."""

import unittest
from collections import Counter

from converter.banks import PrgBanks
from converter.decoder import OPCODES, decode, decode_at
from converter.ines import Cartridge


class DecoderTests(unittest.TestCase):
    def test_documented_instruction_set(self):
        self.assertEqual(len(OPCODES), 151)
        self.assertEqual(len({op.mnemonic for op in OPCODES.values()}), 56)
        sizes = Counter(op.size for op in OPCODES.values())
        self.assertEqual(sizes, {1: 29, 2: 74, 3: 48})
        for code in range(256):
            with self.subTest(code=hex(code)):
                data = bytes([code, 0x34, 0x12])
                if code not in OPCODES:
                    with self.assertRaisesRegex(ValueError, "undocumented opcode"):
                        decode(data)
                    continue
                op = OPCODES[code]
                instruction = decode(data[:op.size])
                self.assertEqual(instruction.opcode, code)
                self.assertEqual(instruction.operand, (None, 0x34, 0x1234)[op.size - 1])
                for end in range(1, op.size):
                    with self.assertRaisesRegex(ValueError, "truncated"):
                        decode(data[:end])

    def test_addressing_modes(self):
        for code, name, mode, size in (
            (0x00, "BRK", "implied", 1),
            (0x2A, "ROL", "accumulator", 1),
            (0xA9, "LDA", "immediate", 2),
            (0x24, "BIT", "zero_page", 2),
            (0x94, "STY", "zero_page_x", 2),
            (0xB6, "LDX", "zero_page_y", 2),
            (0xA1, "LDA", "indexed_indirect", 2),
            (0x91, "STA", "indirect_indexed", 2),
            (0xF0, "BEQ", "relative", 2),
            (0x8D, "STA", "absolute", 3),
            (0xBC, "LDY", "absolute_x", 3),
            (0xBE, "LDX", "absolute_y", 3),
            (0x6C, "JMP", "indirect", 3),
        ):
            with self.subTest(mode):
                inst = decode(bytes([code, 0x80, 0xA0]))
                actual = inst.mnemonic, inst.mode, inst.size
                self.assertEqual(actual, (name, mode, size))

    def test_offset_is_independent_of_cpu_address(self):
        stream = bytes.fromhex("EA A9 FF D0 FC")
        self.assertEqual(decode(stream, 1).operand, 255)
        branch = decode(stream, 3)
        self.assertEqual(branch.operand, -4)
        self.assertEqual(branch.direct_target(0x8003), 0x8001)
        for offset in (-1, len(stream)):
            with self.assertRaisesRegex(ValueError, "missing opcode"):
                decode(stream, offset)
        with self.assertRaisesRegex(ValueError, "missing opcode"):
            decode(b"")

    def test_relative_range_and_wraparound(self):
        for code in (0x10, 0x30, 0x50, 0x70, 0x90, 0xB0, 0xD0, 0xF0):
            with self.subTest(code=hex(code)):
                self.assertEqual(decode(bytes([code, 0x80])).direct_target(0), 0xFF82)
                self.assertEqual(decode(bytes([code, 0x7F])).direct_target(0xFFFE), 127)
        with self.assertRaises(ValueError):
            decode(b"\xD0\x00").direct_target(0x10000)

    def test_direct_and_indirect_targets(self):
        for code in (0x20, 0x4C):
            self.assertEqual(decode(bytes([code, 0xCD, 0xAB])).direct_target(0), 0xABCD)
        for code in (0x6C, 0xAD, 0x60, 0x00):
            self.assertIsNone(decode(bytes([code, 0xCD, 0xAB])).direct_target(0))

    def test_instruction_straddling_uxrom_windows(self):
        prg = bytearray(4 * 16384)
        prg[0x7FFE:0x8001] = bytes.fromhex("20 78 AA")
        prg[0xC000] = 0x92  # High byte comes from the fixed bank.
        banks = PrgBanks(Cartridge(2, b"", bytes(prg), b""))
        self.assertIsNone(decode_at(banks, 0xBFFE))
        inst = decode_at(banks, 0xBFFE, selected_bank=1)
        self.assertEqual(inst.mnemonic, "JSR")
        self.assertEqual(inst.direct_target(0xBFFE), 0x9278)

    def test_instruction_running_out_of_prg(self):
        banks = PrgBanks(Cartridge(0, b"", bytes(16383) + b"\xA9", b""))
        with self.assertRaisesRegex(ValueError, "outside PRG"):
            decode_at(banks, 0xFFFF)
