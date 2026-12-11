"""Read the cartridge sections of an iNES 1.0 image."""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Cartridge:
    mapper: int
    trainer: bytes = field(repr=False)
    prg_rom: bytes = field(repr=False)
    chr_rom: bytes = field(repr=False)

    @property
    def prg_offset(self) -> int:
        """File offset of the first PRG byte."""
        return 16 + len(self.trainer)

    @property
    def uses_chr_ram(self) -> bool:
        return not self.chr_rom


def parse_ines(data: bytes) -> Cartridge:
    """Read an image independently of whether its mapper is supported."""
    if len(data) < 16:
        raise ValueError("truncated iNES header")
    if data[:4] != b"NES\x1a":
        raise ValueError("invalid iNES signature")
    if data[7] & 0x0C == 0x08:
        raise ValueError("NES 2.0 is not supported")
    if data[4] == 0:
        raise ValueError("missing PRG ROM")

    # Older tools wrote signatures across bytes 7–15, including mapper bits.
    mapper = data[6] >> 4
    if not any(data[12:16]):
        mapper |= data[7] & 0xF0
    prg_start = 16 + (512 if data[6] & 0x04 else 0)
    chr_start = prg_start + data[4] * 0x4000
    chr_end = chr_start + data[5] * 0x2000

    if len(data) < prg_start:
        raise ValueError("truncated trainer")
    if len(data) < chr_start:
        raise ValueError("truncated PRG ROM")
    if len(data) < chr_end:
        raise ValueError("truncated CHR ROM")

    return Cartridge(
        mapper=mapper,
        trainer=data[16:prg_start],
        prg_rom=data[prg_start:chr_start],
        chr_rom=data[chr_start:chr_end],
    )
