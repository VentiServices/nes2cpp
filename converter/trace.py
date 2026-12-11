"""Read and write ROM-bound JSON Lines execution traces."""

import json
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import NamedTuple, TextIO

from .banks import PrgBanks
from .ines import Cartridge


_FORMAT = "nes2cpp.trace"
_VERSION = 1
_DIGEST = re.compile(r"[0-9a-fA-F]{64}")
_HEADER_FIELDS = {"format", "version", "rom_sha256"}
_EXEC_FIELDS = {"type", "pc", "bank", "selected_bank"}


class BankState(NamedTuple):
    """PRG bank selection and, on MMC1, the active control-register mode."""

    selected_bank: int | None
    mmc1_mode: int | None = None


@dataclass(frozen=True, slots=True)
class Execution:
    """An observed opcode address and the PRG mapping active at that address."""

    pc: int
    bank: int
    selected_bank: int | None
    mmc1_mode: int | None = None

    @property
    def state(self) -> BankState:
        return BankState(self.selected_bank, self.mmc1_mode)


def _digest(rom: Cartridge) -> str:
    if rom.rom_sha256 is None or not _DIGEST.fullmatch(rom.rom_sha256):
        raise ValueError("trace identity requires parse_ines(original_image_bytes)")
    return rom.rom_sha256.lower()


def _unique_fields(pairs: list[tuple[str, object]]) -> dict:
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate field {key!r}")
        obj[key] = value
    return obj


def _object(line: str) -> dict:
    obj = json.loads(line, object_pairs_hook=_unique_fields)
    if not isinstance(obj, dict):
        raise ValueError("expected a JSON object")
    return obj


def _fields(obj: dict, expected: set[str]) -> None:
    missing = expected - obj.keys()
    if missing:
        raise ValueError(f"missing field {min(missing)!r}")
    extra = obj.keys() - expected
    if extra:
        raise ValueError(f"unexpected field {min(extra)!r}")


class _MappingValidator:
    def __init__(self, rom: Cartridge):
        self.rom = rom
        self.layouts: dict[int | None, PrgBanks] = {}

    def validate(self, event: Execution) -> None:
        if type(event.pc) is not int or not 0x8000 <= event.pc <= 0xFFFF:
            raise ValueError("pc must be an integer in the PRG range $8000–$FFFF")
        if type(event.bank) is not int or event.bank < 0:
            raise ValueError("bank must be a nonnegative integer")
        selected, mode = event.state
        if selected is not None and (type(selected) is not int or selected < 0):
            raise ValueError("selected_bank must be a nonnegative integer or null")
        if self.rom.mapper == 1:
            if type(mode) is not int or not 0 <= mode <= 3:
                raise ValueError("MMC1 execution requires integer mmc1_mode 0–3")
        elif mode is not None:
            raise ValueError("mmc1_mode is only valid for mapper 1")

        if mode not in self.layouts:
            self.layouts[mode] = PrgBanks(self.rom, mmc1_mode=mode)
        physical = self.layouts[mode].resolve_bank(event.pc, selected)
        if physical is None:
            raise ValueError("selected_bank is required for this switchable address")
        if physical != event.bank:
            raise ValueError(
                f"${event.pc:04X} maps to bank {physical}, recorded {event.bank}"
            )


def read_trace(source: Iterable[str], rom: Cartridge) -> Iterator[Execution]:
    """Yield validated records in file order, including repeated observations."""
    digest = _digest(rom)
    lines = iter(source)
    first = next(lines, None)
    if first is None:
        raise ValueError("trace line 1: missing header")
    try:
        header = _object(first)
        _fields(header, _HEADER_FIELDS)
        if header["format"] != _FORMAT:
            raise ValueError("unrecognized trace format")
        if type(header["version"]) is not int or header["version"] != _VERSION:
            raise ValueError(f"unsupported trace version {header['version']!r}")
        recorded = header["rom_sha256"]
        if not isinstance(recorded, str) or not _DIGEST.fullmatch(recorded):
            raise ValueError("rom_sha256 must contain 64 hexadecimal digits")
        if recorded.lower() != digest:
            raise ValueError("ROM SHA-256 mismatch")
    except ValueError as exc:
        raise ValueError(f"trace line 1: {exc}") from exc

    mappings = _MappingValidator(rom)
    fields = _EXEC_FIELDS | {"mmc1_mode"} if rom.mapper == 1 else _EXEC_FIELDS
    for number, line in enumerate(lines, 2):
        try:
            obj = _object(line)
            if obj.get("type") != "exec":
                raise ValueError("expected an exec record")
            _fields(obj, fields)
            event = Execution(
                obj["pc"], obj["bank"], obj["selected_bank"], obj.get("mmc1_mode")
            )
            mappings.validate(event)
        except ValueError as exc:
            raise ValueError(f"trace line {number}: {exc}") from exc
        yield event


def write_trace(
    destination: TextIO, rom: Cartridge, events: Iterable[Execution]
) -> None:
    """Write each record after validation. A later error leaves the valid prefix."""

    def write(obj: dict) -> None:
        destination.write(json.dumps(obj, separators=(",", ":")) + "\n")

    write({"format": _FORMAT, "version": _VERSION, "rom_sha256": _digest(rom)})
    mappings = _MappingValidator(rom)
    for number, event in enumerate(events, 2):
        try:
            if not isinstance(event, Execution):
                raise ValueError("expected an Execution record")
            mappings.validate(event)
        except ValueError as exc:
            raise ValueError(f"trace line {number}: {exc}") from exc
        obj = {
            "type": "exec", "pc": event.pc,
            "bank": event.bank, "selected_bank": event.selected_bank,
        }
        if event.mmc1_mode is not None:
            obj["mmc1_mode"] = event.mmc1_mode
        write(obj)
