"""Static PRG address mapping for NROM, MMC1, UxROM, CNROM and AxROM."""

from __future__ import annotations

from collections.abc import Iterable

from .ines import Cartridge


def _window(address: int) -> int:
    if not 0x8000 <= address <= 0xFFFF:
        raise ValueError("CPU address outside PRG ROM")
    return 0 if address < 0xC000 else 1


def _unique_bank(candidates: Iterable[int]) -> int | None:
    """A bank is knowable only if all compatible selections agree."""
    banks = set(candidates)
    if not banks:
        raise ValueError("source bank does not map to the source address")
    return banks.pop() if len(banks) == 1 else None


class PrgBanks:
    """Map CPU addresses to physical PRG banks without emulating mapper writes."""

    def __init__(self, rom: Cartridge, *, mmc1_mode: int | None = None):
        self.rom = rom
        size = len(rom.prg_rom)
        if mmc1_mode is not None and rom.mapper != 1:
            raise ValueError("MMC1 mode requires mapper 1")
        if rom.mapper in (0, 3):  # NROM and CNROM
            if size not in (0x4000, 0x8000):
                raise ValueError("fixed PRG ROM must be 16 or 32 KiB")
            self.bank_size = size
        elif rom.mapper == 1:  # MMC1
            self.bank_size = 0x4000
            if mmc1_mode is None:
                mmc1_mode = 3  # Control register reset configuration.
            if mmc1_mode not in (0, 1, 2, 3):
                raise ValueError("MMC1 PRG mode must be in the range 0–3")
            if rom.submapper not in (0, 1, 2, 4, 5):
                raise ValueError(f"unsupported MMC1 submapper {rom.submapper}")
            if rom.submapper == 5 and size != 0x8000:
                raise ValueError("MMC1 submapper 5 requires fixed 32 KiB PRG ROM")
            if size not in (32768, 65536, 131072, 262144, 524288):
                raise ValueError("MMC1 requires 32, 64, 128, 256 or 512 KiB PRG ROM")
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
        self.mmc1_mode = mmc1_mode
        self.bank_count = size // self.bank_size

        # One (lower, upper) pair per selection. A 32 KiB physical bank
        # spans both windows, while 16 KiB banks can differ across them.
        self._windows = tuple(self._bank_pair(bank) for bank in range(self.bank_count))
        self._fixed = tuple(_unique_bank(column) for column in zip(*self._windows))

    def _bank_pair(self, bank: int) -> tuple[int, int]:
        if self.rom.mapper == 2:
            return bank, self.bank_count - 1
        if self.rom.mapper != 1:
            return bank, bank
        if self.rom.submapper == 5:
            return 0, 1
        if self.mmc1_mode in (0, 1):
            return bank & ~1, bank | 1

        # A 512 KiB board selects one 256 KiB region for both windows.
        # Bank indices include that outer bit, even for the fixed window.
        first = bank & ~0x0F
        if self.mmc1_mode == 2:
            return first, bank
        return bank, min(first + 15, self.bank_count - 1)

    def resolve_bank(
        self, address: int, selected_bank: int | None = None
    ) -> int | None:
        """Return the physical bank, or None if the selection is unknown."""
        window = _window(address)
        if selected_bank is None:
            return self._fixed[window]
        if not 0 <= selected_bank < self.bank_count:
            raise ValueError("PRG bank out of range")
        return self._windows[selected_bank][window]

    def resolve_target(self, source_bank: int, source: int, target: int) -> int | None:
        """Infer a direct jump's target bank from its source location alone."""
        src, dst = _window(source), _window(target)
        return _unique_bank(
            pair[dst] for pair in self._windows if pair[src] == source_bank
        )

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
