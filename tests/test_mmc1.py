"""Static MMC1 mappings with one identifying byte value per physical bank."""

import unittest

from converter.banks import PrgBanks
from converter.decoder import decode_at
from converter.ines import parse_ines


def cartridge(units=8, submapper=None):
    flags7 = 0 if submapper is None else 8
    extension = 0 if submapper is None else submapper << 4
    header = b"NES\x1a" + bytes([units, 0, 0x10, flags7, extension]) + bytes(7)
    prg = b"".join(bytes([i]) * 16384 for i in range(units))
    return parse_ines(header + prg)


class Mmc1Tests(unittest.TestCase):
    def test_reset_mode_fixes_last_bank(self):
        for submapper in (None, 0):
            with self.subTest(submapper=submapper):
                banks = PrgBanks(cartridge(submapper=submapper))
                self.assertEqual(banks.mmc1_mode, 3)
                self.assertEqual(banks.bank_count, 8)
                self.assertIsNone(banks.file_offset(0x8000))
                self.assertEqual(banks.file_offset(0xFFFC), 0x2000C)
                self.assertEqual(banks.read_byte(0xBFFF, 3), 3)
                self.assertEqual(banks.read_byte(0xC000, 3), 7)
                self.assertEqual(banks.resolve_target(3, 0xA000, 0xF000), 7)
                self.assertIsNone(banks.resolve_target(7, 0xF000, 0xA000))

    def test_mode_two_fixes_first_bank(self):
        banks = PrgBanks(cartridge(), mmc1_mode=2)
        self.assertEqual(banks.resolve_bank(0x8000), 0)
        self.assertEqual(banks.file_offset(0xBFFF, 5), 0x400F)
        self.assertEqual(banks.file_offset(0xC000, 5), 0x14010)
        self.assertIsNone(banks.file_offset(0xFFFC))
        self.assertEqual(banks.resolve_target(4, 0xC000, 0x8000), 0)
        self.assertIsNone(banks.resolve_target(0, 0x8000, 0xC000))
        with self.assertRaises(ValueError):
            banks.resolve_target(1, 0x8000, 0xC000)

    def test_paired_modes_ignore_low_selection_bit(self):
        for mode in (0, 1):
            banks = PrgBanks(cartridge(), mmc1_mode=mode)
            with self.subTest(mode=mode):
                self.assertIsNone(banks.resolve_bank(0x8000))
                self.assertIsNone(banks.resolve_bank(0xC000))
                for selection in (4, 5):
                    self.assertEqual(banks.read_byte(0x8000, selection), 4)
                    self.assertEqual(banks.read_byte(0xFFFF, selection), 5)
                self.assertEqual(banks.resolve_target(4, 0xBFFF, 0xC000), 5)
                self.assertEqual(banks.resolve_target(5, 0xC000, 0xBFFF), 4)
                with self.assertRaises(ValueError):
                    banks.resolve_target(5, 0x8000, 0xC000)

    def test_decode_across_a_paired_window(self):
        header = b"NES\x1a\x08\x00\x10" + bytes(9)
        prg = bytearray(8 * 16384)
        prg[0x13FFF:0x14002] = bytes.fromhex("4C 34 92")
        banks = PrgBanks(parse_ines(header + prg), mmc1_mode=1)
        inst = decode_at(banks, 0xBFFF, selected_bank=5)
        self.assertEqual(inst.direct_target(0xBFFF), 0x9234)

    def test_large_boards_keep_both_windows_in_same_region(self):
        rom = cartridge(32, submapper=0)
        last = PrgBanks(rom)
        self.assertIsNone(last.resolve_bank(0xFFFC))
        self.assertEqual(last.read_byte(0xC000, 2), 15)
        self.assertEqual(last.read_byte(0xC000, 18), 31)
        self.assertEqual(last.resolve_target(18, 0x8000, 0xC000), 31)
        self.assertIsNone(last.resolve_target(15, 0xC000, 0x8000))
        first = PrgBanks(rom, mmc1_mode=2)
        self.assertIsNone(first.resolve_bank(0x8000))
        self.assertEqual(first.resolve_target(18, 0xC000, 0x8000), 16)
        self.assertEqual(first.read_byte(0x8000, 15), 0)
        self.assertEqual(first.read_byte(0x8000, 16), 16)

    def test_legacy_submapper_ids_use_the_board_size(self):
        for submapper, units in ((1, 32), (2, 16), (4, 32)):
            with self.subTest(submapper=submapper):
                banks = PrgBanks(cartridge(units, submapper))
                self.assertEqual(banks.read_byte(0xC000, 0), 15)
                self.assertEqual(banks.read_byte(0xC000, units - 1), units - 1)

    def test_fixed_and_switchable_32_kib_boards(self):
        for mode in range(4):
            banks = PrgBanks(cartridge(2, submapper=5), mmc1_mode=mode)
            self.assertEqual(banks.read_byte(0x8000, 1), 0)
            self.assertEqual(banks.read_byte(0xC000, 0), 1)
            self.assertEqual(banks.resolve_target(1, 0xC000, 0x8000), 0)
        normal = PrgBanks(cartridge(2, submapper=0))
        self.assertIsNone(normal.read_byte(0x8000))
        self.assertEqual(normal.read_byte(0x8000, 1), 1)
        paired = PrgBanks(cartridge(2), mmc1_mode=0)
        self.assertEqual(paired.read_byte(0x8000), 0)
        self.assertEqual(paired.read_byte(0xC000), 1)

    def test_invalid_configurations(self):
        for units in (1, 3, 64):
            with self.assertRaisesRegex(ValueError, "MMC1 requires"):
                PrgBanks(cartridge(units))
        for mode in (-1, 4):
            with self.assertRaisesRegex(ValueError, "MMC1 PRG mode"):
                PrgBanks(cartridge(), mmc1_mode=mode)
        with self.assertRaisesRegex(ValueError, "fixed 32 KiB"):
            PrgBanks(cartridge(8, submapper=5))
        with self.assertRaisesRegex(ValueError, "unsupported MMC1 submapper"):
            PrgBanks(cartridge(8, submapper=15))
        with self.assertRaisesRegex(ValueError, "requires mapper 1"):
            PrgBanks(parse_ines(b"NES\x1a\x01" + bytes(11 + 16384)), mmc1_mode=1)
        with self.assertRaisesRegex(ValueError, "out of range"):
            PrgBanks(cartridge()).resolve_bank(0x8000, 8)
