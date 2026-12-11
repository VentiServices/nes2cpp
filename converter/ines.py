"""Read the cartridge sections of an iNES 1.0 or NES 2.0 image."""

from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import sha256


@dataclass(frozen=True)
class Nes2Header:
    """Hardware information from NES 2.0. All memory sizes are in bytes."""

    submapper: int
    prg_ram_size: int
    prg_nvram_size: int
    chr_ram_size: int
    chr_nvram_size: int
    timing: int
    console_type: int
    vs_ppu: int | None
    vs_hardware: int | None
    extended_console: int | None
    misc_rom_count: int
    expansion_device: int


@dataclass(frozen=True)
class Cartridge:
    mapper: int
    trainer: bytes = field(repr=False)
    prg_rom: bytes = field(repr=False)
    chr_rom: bytes = field(repr=False)
    flags6: int = 0
    nes2: Nes2Header | None = None
    misc_rom: bytes = field(default=b"", repr=False)
    rom_sha256: str | None = field(default=None, repr=False, compare=False)

    @property
    def submapper(self) -> int:
        return self.nes2.submapper if self.nes2 else 0

    @property
    def prg_offset(self) -> int:
        """File offset of the first PRG byte."""
        return 16 + len(self.trainer)

    @property
    def uses_chr_ram(self) -> bool:
        if self.nes2:
            return bool(self.nes2.chr_ram_size or self.nes2.chr_nvram_size)
        return not self.chr_rom


def _rom_size(low: int, high: int, unit: int) -> int:
    if high == 0x0F:
        # Exponent and odd multiplier encode bytes directly.
        return (1 << (low >> 2)) * (2 * (low & 3) + 1)
    return ((high << 8) | low) * unit


def _ram_size(shift: int) -> int:
    return 64 << shift if shift else 0


def _nes2_header(data: bytes) -> Nes2Header:
    console = data[7] & 3
    return Nes2Header(
        submapper=data[8] >> 4,
        prg_ram_size=_ram_size(data[10] & 0x0F),
        prg_nvram_size=_ram_size(data[10] >> 4),
        chr_ram_size=_ram_size(data[11] & 0x0F),
        chr_nvram_size=_ram_size(data[11] >> 4),
        timing=data[12] & 3,
        console_type=console,
        vs_ppu=data[13] & 0x0F if console == 1 else None,
        vs_hardware=data[13] >> 4 if console == 1 else None,
        extended_console=data[13] & 0x0F if console == 3 else None,
        misc_rom_count=data[14] & 3,
        expansion_device=data[15] & 0x7F,
    )


def parse_ines(data: bytes) -> Cartridge:
    """Read an image independently of whether its mapper is supported."""
    if len(data) < 16:
        raise ValueError("truncated iNES header")
    if data[:4] != b"NES\x1a":
        raise ValueError("invalid iNES signature")

    nes2 = _nes2_header(data) if (data[7] & 0x0C) == 0x08 else None
    mapper = data[6] >> 4
    # In legacy images, tools sometimes wrote text over the upper mapper bits.
    if nes2 or not any(data[12:16]):
        mapper |= data[7] & 0xF0
    if nes2:
        mapper |= (data[8] & 0x0F) << 8

    sizes = data[9] if nes2 else 0
    prg_size = _rom_size(data[4], sizes & 0x0F, 0x4000)
    chr_size = _rom_size(data[5], sizes >> 4, 0x2000)
    if prg_size == 0:
        raise ValueError("missing PRG ROM")

    prg_start = 16 + (512 if data[6] & 0x04 else 0)
    chr_start = prg_start + prg_size
    chr_end = chr_start + chr_size

    if len(data) < prg_start:
        raise ValueError("truncated trainer")
    if len(data) < chr_start:
        raise ValueError("truncated PRG ROM")
    if len(data) < chr_end:
        raise ValueError("truncated CHR ROM")
    misc_count = nes2.misc_rom_count if nes2 else 0
    if len(data) - chr_end < misc_count:
        raise ValueError("truncated miscellaneous ROM data")

    return Cartridge(
        mapper=mapper,
        trainer=data[16:prg_start],
        prg_rom=data[prg_start:chr_start],
        chr_rom=data[chr_start:chr_end],
        flags6=data[6],
        nes2=nes2,
        misc_rom=data[chr_end:] if misc_count else b"",
        rom_sha256=sha256(data).hexdigest(),
    )
