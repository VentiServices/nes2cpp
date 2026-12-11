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

## Instruction decoding

The decoder recognizes all 151 documented NMOS 6502 opcodes. It reads
one instruction at a time, without executing it.

```python
from converter.decoder import decode

branch = decode(bytes.fromhex("D0 FC"))
assert (branch.mnemonic, branch.mode, branch.size) == ("BNE", "relative", 2)
assert branch.operand == -4
assert branch.direct_target(0x8003) == 0x8001
```

`decode(data, offset)` takes a byte offset. `direct_target(pc)` takes the CPU
address of the opcode and resolves branches, absolute jumps and calls.
Indirect destinations return `None`. Instruction sizes count encoded bytes,
so `BRK` occupies one byte even though the CPU skips the following byte.

Use `decode_at(banks, pc, selected_bank)` to read through the cartridge
mapping. It resolves each operand byte separately if an instruction crosses
a bank boundary. An unknown bank returns `None`. Truncated instructions
and undocumented opcodes raise `ValueError`.

The converter does not yet support NES 2.0, mapper writes, automatic code
discovery or C++ generation.

## Tests

The tests construct synthetic cartridges in memory. Run them with
`python3 -m unittest discover -s tests`.

## License

[MIT](LICENSE)
