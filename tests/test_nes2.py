"""NES 2.0 headers built from explicit fields and synthetic payloads."""

import unittest

from converter.banks import PrgBanks
from converter.ines import parse_ines


def header(fields):
    """Supply bytes 4–15 in hexadecimal and pad omitted fields with zeroes."""
    return b"NES\x1a" + bytes.fromhex(fields).ljust(12, b"\0")


class Nes2Tests(unittest.TestCase):
    def test_mapper_number_survives_nonzero_hardware_fields(self):
        data = header("02 01 34 A8 B5 00 00 07 02 00 00 01")
        rom = parse_ines(data + b"T" * 512 + b"P" * 32768 + b"C" * 8192)
        self.assertEqual((rom.mapper, rom.submapper), (0x5A3, 11))
        self.assertEqual(rom.prg_offset, 528)
        self.assertEqual(rom.trainer, b"T" * 512)
        self.assertEqual(rom.prg_rom, b"P" * 32768)
        self.assertEqual(rom.chr_rom, b"C" * 8192)
        self.assertEqual(rom.nes2.timing, 2)
        self.assertEqual(rom.nes2.expansion_device, 1)
        self.assertTrue(rom.uses_chr_ram)
        with self.assertRaisesRegex(ValueError, "unsupported PRG mapper"):
            PrgBanks(rom)

    def test_linear_sizes_with_zero_low_byte(self):
        data = header("00 01 00 08 00 01")
        rom = parse_ines(data + bytes(4 * 1024 * 1024) + b"C" * 8192)
        self.assertEqual(len(rom.prg_rom), 4 * 1024 * 1024)
        self.assertEqual(rom.chr_rom, b"C" * 8192)
        data = header("01 00 00 08 00 10")
        rom = parse_ines(data + bytes(16384 + 2 * 1024 * 1024))
        self.assertEqual(len(rom.chr_rom), 2 * 1024 * 1024)

    def test_exponent_multiplier_sizes(self):
        # 3 * 2^13 PRG bytes and 5 * 2^10 CHR bytes.
        data = header("35 2A 00 08 00 FF")
        rom = parse_ines(data + b"P" * 24576 + b"C" * 5120)
        self.assertEqual(rom.prg_rom, b"P" * 24576)
        self.assertEqual(rom.chr_rom, b"C" * 5120)
        for value, size in enumerate((1024, 3072, 5120, 7168)):
            with self.subTest(multiplier=value):
                data = header(f"01 {0x28 + value:02X} 00 08 00 F0")
                rom = parse_ines(data + bytes(16384 + size))
                self.assertEqual(len(rom.chr_rom), size)

    def test_no_implicit_chr_ram(self):
        rom = parse_ines(header("01 00 00 08") + bytes(16384))
        self.assertFalse(rom.uses_chr_ram)
        self.assertEqual(rom.nes2.prg_ram_size, 0)
        self.assertEqual(rom.nes2.chr_nvram_size, 0)
        self.assertEqual(PrgBanks(rom).file_offset(0xFFFC), 0x400C)

    def test_volatile_and_nonvolatile_ram(self):
        rom = parse_ines(header("01 00 02 08 00 00 76 85") + bytes(16384))
        self.assertTrue(rom.uses_chr_ram)
        self.assertEqual(rom.nes2.prg_ram_size, 4096)
        self.assertEqual(rom.nes2.prg_nvram_size, 8192)
        self.assertEqual(rom.nes2.chr_ram_size, 2048)
        self.assertEqual(rom.nes2.chr_nvram_size, 16384)

    def test_console_specific_data_and_misc_rom(self):
        data = header("01 01 00 09 00 00 00 00 01 25 02 00")
        rom = parse_ines(data + bytes(24576) + b"extra")
        self.assertEqual(rom.nes2.console_type, 1)
        self.assertEqual((rom.nes2.vs_ppu, rom.nes2.vs_hardware), (5, 2))
        self.assertIsNone(rom.nes2.extended_console)
        self.assertEqual(rom.nes2.misc_rom_count, 2)
        self.assertEqual(rom.misc_rom, b"extra")
        data = header("01 00 00 0B 00 00 00 00 00 06")
        rom = parse_ines(data + bytes(16384))
        self.assertEqual(rom.nes2.extended_console, 6)
        self.assertIsNone(rom.nes2.vs_ppu)

    def test_invalid_or_truncated_sections(self):
        for fields, length, reason in (
            ("00 00 00 08", 0, "missing PRG"),
            ("01 00 04 08", 511, "truncated trainer"),
            ("01 00 00 08 00 01", 16384, "truncated PRG"),
            ("FF 00 00 08 00 0F", 0, "truncated PRG"),
            ("01 01 00 08 00 10", 24576, "truncated CHR"),
            ("01 00 00 08 00 00 00 00 00 00 01", 16384, "truncated misc"),
        ):
            with self.subTest(fields), self.assertRaisesRegex(ValueError, reason):
                parse_ines(header(fields) + bytes(length))
