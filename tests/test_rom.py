"""Synthetic iNES images with a distinct byte value in each 16 KiB PRG unit."""

import unittest

from converter.banks import PrgBanks
from converter.ines import parse_ines


def image(units=1, chr_units=0, flags6=0, flags7=0):
    header = b"NES\x1a" + bytes([units, chr_units, flags6, flags7]) + bytes(8)
    trainer = b"T" * 512 if flags6 & 4 else b""
    prg = b"".join(bytes([i]) * 16384 for i in range(units))
    return header + trainer + prg + b"C" * (8192 * chr_units)


class CartridgeTests(unittest.TestCase):
    def test_sections_and_mapper_number(self):
        rom = parse_ines(image(2, 2, 0x34, 0xA0) + b"trailing data")
        self.assertEqual(rom.mapper, 0xA3)
        self.assertIsNone(rom.nes2)
        self.assertEqual(rom.submapper, 0)
        self.assertEqual(rom.trainer, b"T" * 512)
        self.assertEqual(rom.prg_offset, 528)
        self.assertEqual(rom.prg_rom, bytes(16384) + b"\x01" * 16384)
        self.assertEqual(rom.chr_rom, b"C" * 16384)
        self.assertFalse(rom.uses_chr_ram)
        with self.assertRaisesRegex(ValueError, "unsupported PRG mapper 163"):
            PrgBanks(rom)

    def test_chr_ram(self):
        rom = parse_ines(image())
        self.assertEqual(rom.trainer, b"")
        self.assertEqual(rom.chr_rom, b"")
        self.assertTrue(rom.uses_chr_ram)

    def test_legacy_text_does_not_change_mapper(self):
        data = image(8, flags6=0x20)
        for tail in (b"DiskDude!", b"\0\0\0NI 1.3", b"\x40" + bytes(4) + b"junk"):
            with self.subTest(tail):
                rom = parse_ines(data[:7] + tail + data[16:])
                self.assertEqual(rom.mapper, 2)
                self.assertEqual(PrgBanks(rom).bank_count, 8)

    def test_clean_mapper_high_bits_survive_extension_bytes(self):
        data = image(8, flags6=0x20, flags7=0x40)
        self.assertEqual(parse_ines(data).mapper, 66)
        self.assertEqual(parse_ines(data[:8] + bytes([1, 1]) + data[10:]).mapper, 66)

    def test_invalid_header(self):
        for data, reason in (
            (b"NES\x1a" + bytes(11), "header"),
            (bytes(16), "signature"),
            (image(0), "missing PRG"),
        ):
            with self.subTest(reason), self.assertRaisesRegex(ValueError, reason):
                parse_ines(data)

    def test_truncated_sections(self):
        data = image(1, 1, 0x04)
        for end, section in ((527, "trainer"), (528 + 16383, "PRG"), (-1, "CHR")):
            with self.subTest(section), self.assertRaisesRegex(ValueError, section):
                parse_ines(data[:end])


class MappingTests(unittest.TestCase):
    def test_reset_vector_in_mirrored_prg(self):
        data = image()[:-4] + b"\x34\x82\x00\x00"
        banks = PrgBanks(parse_ines(data))
        self.assertEqual(banks.file_offset(0xFFFC), len(data) - 4)
        self.assertEqual(banks.read_byte(0xFFFC), 0x34)
        self.assertEqual(banks.read_byte(0xBFFD), 0x82)

    def test_nrom_and_cnrom_mirroring(self):
        for flags in (0x00, 0x30):
            with self.subTest(flags=flags):
                small = PrgBanks(parse_ines(image(1, 1, flags)))
                self.assertEqual(small.file_offset(0x8000), 0x10)
                self.assertEqual(small.file_offset(0xC000), 0x10)
                self.assertEqual(small.file_offset(0xFFFF), 0x400F)
                large = PrgBanks(parse_ines(image(2, 1, flags)))
                self.assertEqual(large.file_offset(0xC000), 0x4010)
                self.assertEqual(large.file_offset(0xFFFF), 0x800F)
                self.assertEqual(large.read_byte(0xC000), 1)

    def test_uxrom_windows(self):
        banks = PrgBanks(parse_ines(image(8, flags6=0x20)))
        self.assertEqual(banks.file_offset(0x8000, 0), 0x10)
        self.assertEqual(banks.file_offset(0x8000, 1), 0x4010)
        self.assertEqual(banks.file_offset(0xBFFF, 1), 0x800F)
        self.assertIsNone(banks.file_offset(0x8000))
        self.assertIsNone(banks.read_byte(0xBFFF))
        self.assertEqual(banks.file_offset(0xC000), 0x1C010)
        self.assertEqual(banks.file_offset(0xFFFF, 0), 0x2000F)
        self.assertEqual(banks.read_byte(0xC000, 2), 7)
        self.assertEqual(banks.read_byte(0x8000, 7), 7)

    def test_uxrom_direct_jumps(self):
        banks = PrgBanks(parse_ines(image(8, flags6=0x20)))
        self.assertEqual(banks.resolve_target(3, 0x8000, 0xBFFF), 3)
        self.assertEqual(banks.resolve_target(3, 0x8000, 0xC000), 7)
        self.assertEqual(banks.resolve_target(7, 0xC000, 0xFFFF), 7)
        self.assertIsNone(banks.resolve_target(7, 0xC000, 0x8000))
        self.assertEqual(banks.resolve_target(7, 0x8000, 0xBFFF), 7)
        with self.assertRaises(ValueError):
            banks.resolve_target(3, 0xC000, 0x8000)

    def test_axrom_switches_the_entire_window(self):
        banks = PrgBanks(parse_ines(image(8, flags6=0x70)))
        self.assertIsNone(banks.file_offset(0xFFFF))
        self.assertEqual(banks.file_offset(0x8000, 2), 0x10010)
        self.assertEqual(banks.read_byte(0x8000, 2), 4)
        self.assertEqual(banks.read_byte(0xFFFF, 2), 5)
        self.assertEqual(banks.resolve_target(2, 0x8000, 0xFFFF), 2)

    def test_trainer_shifts_file_offsets_only(self):
        banks = PrgBanks(parse_ines(image(8, flags6=0x24)))
        self.assertEqual(banks.file_offset(0x8000, 1), 0x4210)
        self.assertEqual(banks.file_offset(0xC000), 0x1C210)
        self.assertEqual(banks.read_byte(0xC000), 7)

    def test_invalid_bank_or_address(self):
        banks = PrgBanks(parse_ines(image(8, flags6=0x20)))
        for address, bank in ((0x7FFF, 0), (0x10000, 0), (0x8000, -1), (0xC000, 8)):
            with self.subTest(addr=address, bank=bank), self.assertRaises(ValueError):
                banks.file_offset(address, bank)

    def test_invalid_prg_layouts(self):
        for units, flags in ((3, 0), (4, 0x30), (1, 0x20), (3, 0x70)):
            with self.subTest(units=units, flags=flags), self.assertRaises(ValueError):
                PrgBanks(parse_ines(image(units, flags6=flags)))
