"""Static PRG address mapping for NROM, UxROM, CNROM and AxROM."""

from __future__ import annotations

from .ines import Cartridge


class PrgBanks:
    """Map CPU addresses to physical PRG banks without emulating mapper writes."""

    def __init__(self, rom: Cartridge):
        self.rom = rom
        size = len(rom.prg_rom)
        if rom.mapper in (0, 3):  # NROM and CNROM
            if size not in (0x4000, 0x8000):
                raise ValueError("fixed PRG ROM must be 16 or 32 KiB")
            self.bank_size = size
        elif rom.mapper == 2:  # UxROM
            self.bank_size = 0x4000
            if size < 0x8000 or size % self.bank_size:
                raise ValueError("UxROM requires at least two complete 16 KiB banks")
        elif rom.mapper == 7:  # AxROM
            self.bank_size = 0x8000
            if not size or size % self.bank_size:
                raise ValueError("AxROM requires complete 32 KiB banks")
        else:
            raise ValueError(f"unsupported PRG mapper {rom.mapper}")
        self.bank_count = size // self.bank_size

    def _fixed_bank(self, address: int) -> int | None:
        if not 0x8000 <= address <= 0xFFFF:
            raise ValueError("CPU address outside PRG ROM")
        if self.bank_count == 1:
            return 0
        if self.rom.mapper == 2 and address >= 0xC000:
            return self.bank_count - 1
        return None

    def resolve_bank(
        self, address: int, selected_bank: int | None = None
    ) -> int | None:
        """Return the physical bank, or None if the selection is unknown."""
        if selected_bank is not None and not 0 <= selected_bank < self.bank_count:
            raise ValueError("PRG bank out of range")
        fixed = self._fixed_bank(address)
        return fixed if fixed is not None else selected_bank

    def resolve_target(self, source_bank: int, source: int, target: int) -> int | None:
        """Infer a direct jump's target bank from its source location alone."""
        fixed = self._fixed_bank(source)
        if fixed is not None and source_bank != fixed:
            raise ValueError("source bank does not map to the source address")
        # Execution in a fixed window reveals nothing about the switchable one.
        selected = source_bank if fixed is None else None
        return self.resolve_bank(target, selected)

    def _prg_index(self, address: int, selected_bank: int | None) -> int | None:
        bank = self.resolve_bank(address, selected_bank)
        if bank is None:
            return None
        return bank * self.bank_size + (address % self.bank_size)

    def file_offset(self, address: int, selected_bank: int | None = None) -> int | None:
        """Return the byte offset in the original iNES file, including its header."""
        index = self._prg_index(address, selected_bank)
        return None if index is None else self.rom.prg_offset + index

    def read_byte(self, address: int, selected_bank: int | None = None) -> int | None:
        """Read a PRG byte, or return None if the mapped bank is unknown."""
        index = self._prg_index(address, selected_bank)
        return None if index is None else self.rom.prg_rom[index]
