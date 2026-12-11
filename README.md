# nes2cpp

A desktop toolkit for translating Nintendo Entertainment System (NES) programs
into C++ and using execution traces to produce annotated 6502 assembly.

The converter reads iNES 1.0 and NES 2.0 cartridges, maps CPU addresses
to ROM bytes and finds reachable 6502 instructions. The NROM, UxROM, CNROM and
AxROM mappings are adapted from
[Jason Hall's nes2cpp](https://github.com/jasonbrianhall/nes2cpp).

## Cartridge mapping

From the repository root, use Python 3.15 and the standard library to look up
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
| 1 (MMC1) | A switchable 32 KiB pair or two 16 KiB windows with one fixed |
| 2 (UxROM) | Switchable 16 KiB at `$8000`, last bank fixed at `$C000` |
| 7 (AxROM) | One switchable 32 KiB bank |

For a switchable window, pass the selected bank when known, as in
`banks.read_byte(0x8000, selected_bank=1)`. An unknown selection returns
`None`. Invalid addresses and bank numbers raise `ValueError`. File offsets
include the header and optional trainer.

For direct jumps, `banks.resolve_target(source_bank, source, target)`
infers the destination bank from the instruction's location. A jump from
the fixed UxROM bank into the switchable window returns `None` because
the source alone cannot tell us which bank is selected.

### MMC1 program banks

For mapper 1, `PrgBanks(rom)` assumes the control register's reset mode
(mode 3). Power-on state can vary. To analyze a known configuration,
choose the mode explicitly.

```python
if rom.mapper == 1:
    banks = PrgBanks(rom, mmc1_mode=2)
    print(banks.file_offset(0xC000, selected_bank=1))
```

| PRG mode | `$8000–$BFFF` | `$C000–$FFFF` |
| --- | --- | --- |
| 0 or 1 | Even bank of the selected pair | Following odd bank |
| 2 | First bank | Selected bank |
| 3 | Selected bank | Last bank |

MMC1 bank numbers identify physical 16 KiB units. On a 512 KiB board,
selections 0–15 and 16–31 choose different 256 KiB regions. Each region
has its own first and last banks. Without a known region, a fixed window
can still return `None`. The mapper supports standard MMC1 layouts
(submapper 0), older submapper IDs 1, 2 and 4, and the fixed 32 KiB
layout of submapper 5.

## Cartridge headers

Use `parse_ines` even when the mapper has no address mapping yet. The
parser handles linear and exponent-multiplier ROM sizes in NES 2.0.

```python
print(rom.mapper, rom.submapper)
if rom.nes2 is not None:
    print(rom.nes2.prg_ram_size, rom.nes2.prg_nvram_size)
```

NES 2.0 declares volatile and nonvolatile RAM sizes explicitly. The
parser reports them in bytes and keeps any declared miscellaneous ROMs
together in `rom.misc_rom`. On iNES 1.0 images, absent CHR ROM implies
CHR RAM. Some older tools wrote text into the iNES 1.0 header, so nonzero
padding in bytes 12–15 causes the parser to use only the mapper bits in
byte 6. NES 2.0 uses all 12 mapper bits regardless of those fields.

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

## Static code discovery

Starting from the reset, NMI and IRQ vectors, `discover` follows both
paths of conditional branches, jumps, calls and possible return sites.
Each run analyzes one PRG mapping without executing the program.

```python
from converter.discovery import discover

graph = discover(PrgBanks(rom))
print(graph.vectors)
print(len(graph.instructions), "instructions", len(graph.edges), "edges")
for stop in sorted(graph.stops, key=lambda item: (item.pc, item.reason)):
    print(f"${stop.pc:04X}", stop.reason, stop.address)
```

`graph.instructions` maps each physical bank and CPU address to a decoded
instruction. Each edge records a source, destination and transfer kind.
Use `selected_bank` to analyze a known selection and `entries` to supply
additional CPU entry addresses. Without a selection, discovery follows
only addresses whose mapping is known.

The scanner resolves indirect jumps through ROM pointers and recognizes
common sequences that assemble a target in RAM or on the stack. It can
follow split and interleaved pointer tables, including inline tables after
a call that consumes its own return address. It uses a selector mask or
range check to bound a table. When the bound is unknown, supply an entry
count keyed by the dispatch instruction's address, for example
`discover(banks, table_lengths={0x8120: 4})`. For inline tables, use the
calling `JSR` address.

Ordinary returns and `BRK` end a path. Inspect `graph.stops` for unknown
banks, unresolved pointers or table sizes, invalid instruction bytes and
possible writes to PRG bank registers. An indirect store can end a path
when its destination depends on RAM. The scanner does not execute mapper
writes or generate C++.

## Tests

The tests construct synthetic cartridges in memory. Run them with
`python3.15 -m unittest discover -s tests`.

## License

[MIT](LICENSE)
