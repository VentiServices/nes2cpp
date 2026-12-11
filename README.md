# nes2cpp

A desktop toolkit for translating Nintendo Entertainment System (NES) programs
into C++ and using execution traces to produce annotated 6502 assembly.

The first part of the converter reads iNES 1.0 cartridges and maps CPU
addresses to bytes in the original ROM file. The bank mapping is adapted
from [Jason Hall's nes2cpp](https://github.com/jasonbrianhall/nes2cpp).

## Cartridge mapping

From the repository root, use Python 3 and the standard library to look up
the file offset of the reset vector in your own cartridge image.

```python
from pathlib import Path

from converter.banks import PrgBanks
from converter.ines import parse_ines

rom = parse_ines(Path("cartridge.nes").read_bytes())
banks = PrgBanks(rom)
print(banks.file_offset(0xFFFC))
```

| Mapper | CPU addresses `$8000`–`$FFFF` |
| --- | --- |
| 0 (NROM), 3 (CNROM) | Fixed 32 KiB or a mirrored 16 KiB bank |
| 2 (UxROM) | Switchable 16 KiB at `$8000`, last bank fixed at `$C000` |
| 7 (AxROM) | One switchable 32 KiB bank |

For a switchable window, pass the selected bank when known, as in
`banks.read_byte(0x8000, selected_bank=1)`. An unknown selection returns
`None`. Invalid addresses and bank numbers raise `ValueError`. File offsets
include the header and optional trainer.

Some older tools wrote text into the iNES header. When any of bytes 12–15
are nonzero, the parser uses only the mapper bits in byte 6.

For direct jumps, `banks.resolve_target(source_bank, source, target)`
infers the destination bank from the instruction's location. A jump from
the fixed UxROM bank into the switchable window returns `None` because
the source alone cannot tell us which bank is selected.

The converter does not yet support NES 2.0, mapper writes, disassembly
or C++ generation.

## Tests

The tests construct synthetic cartridges in memory. Run them with
`python3 -m unittest discover -s tests`.

## License

[MIT](LICENSE)
