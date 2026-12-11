"""Find reachable 6502 instructions in one static PRG mapping."""

from collections import defaultdict, deque
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import NamedTuple

from .banks import PrgBanks
from .decoder import OPCODES, Instruction, decode_at
from .dispatch import (
    PointerTable,
    dispatch_target,
    inline_engine,
    inline_table,
    pointer_high,
)
from .ines import Cartridge
from .trace import BankState, read_trace


_WRITES = frozenset({"STA", "STX", "STY", "INC", "DEC", "ASL", "LSR", "ROL", "ROR"})


class Location(NamedTuple):
    bank: int
    pc: int


class Edge(NamedTuple):
    source: Location
    target: Location
    kind: str


class Stop(NamedTuple):
    pc: int
    reason: str
    address: int | None = None


@dataclass
class Discovery:
    """Reachable code and transfers, plus the paths needing more information."""

    vectors: dict[str, int | None] = field(default_factory=dict)
    instructions: dict[Location, Instruction] = field(default_factory=dict)
    edges: set[Edge] = field(default_factory=set)
    stops: set[Stop] = field(default_factory=set)
    observed: set[Location] = field(default_factory=set)


def _may_switch_prg(banks: PrgBanks, op: Instruction) -> bool:
    if banks.rom.mapper not in (1, 2, 7) or banks.bank_count == 1:
        return False
    if banks.rom.mapper == 1 and banks.rom.submapper == 5:
        return False
    if op.mnemonic not in _WRITES:
        return False
    if op.mode in ("indexed_indirect", "indirect_indexed"):
        return True  # The effective destination depends on RAM.
    if op.mode in ("absolute", "absolute_x", "absolute_y"):
        max_index = 0 if op.mode == "absolute" else 255
        return op.operand + max_index >= 0x8000
    return False


class _Scanner:
    def __init__(
        self, banks: PrgBanks, selected: int | None, lengths: Mapping[int, int]
    ):
        self.banks = banks
        self.selected = selected
        self.lengths = lengths
        self.result = Discovery()
        self.queue: deque[Location] = deque()
        self.scheduled: set[Location] = set()
        self.previous: dict[Location, Location | None] = {}
        self.dispatches: dict[Location, Location] = {}
        self.engine_exits: set[Location] = set()

    def _byte(self, address: int) -> int | None:
        if 0x8000 <= address <= 0xFFFF:
            return self.banks.read_byte(address, self.selected)
        return None

    def _word(self, low: int, high: int) -> int | None:
        lo, hi = self._byte(low), self._byte(high)
        return None if lo is None or hi is None else lo | (hi << 8)

    def _schedule(
        self, pc: int, source: Location | None = None, kind: str = "entry"
    ) -> Location | None:
        origin = source.pc if source else pc
        if not 0x8000 <= pc <= 0xFFFF:
            self.result.stops.add(Stop(origin, "outside_prg", pc))
            return None
        bank = self.banks.resolve_bank(pc, self.selected)
        if bank is None:
            self.result.stops.add(Stop(origin, "unknown_bank", pc))
            return None
        here = Location(bank, pc)
        if source:
            self.result.edges.add(Edge(source, here, kind))
            if kind == "next":
                prior = self.previous.setdefault(here, source)
                if prior != source:
                    self.previous[here] = None  # Overlapping instruction streams.
        if here not in self.scheduled:
            self.scheduled.add(here)
            self.queue.append(here)
        return here

    def _peek(self, pc: int) -> Instruction | None:
        """Speculative engine lookahead must not create reachable instructions."""
        code = self._byte(pc)
        if code not in OPCODES or pc + OPCODES[code].size > 0x10000:
            return None
        return decode_at(self.banks, pc, self.selected)

    def _visit(self, here: Location) -> None:
        pc = here.pc
        code = self._byte(pc)
        if code not in OPCODES:
            self.result.stops.add(Stop(pc, "undocumented_opcode"))
            return
        if pc + OPCODES[code].size > 0x10000:
            self.result.stops.add(Stop(pc, "truncated_instruction"))
            return
        op = decode_at(self.banks, pc, self.selected)
        if op is None:
            self.result.stops.add(Stop(pc, "unknown_bank", 0xC000))
            return
        self.result.instructions[here] = op
        after = (pc + op.size) & 0xFFFF
        if _may_switch_prg(self.banks, op):
            self.result.stops.add(Stop(pc, "mapper_write", op.operand))
            return
        if op.mnemonic == "BRK":
            return
        if op.mnemonic in ("RTS", "RTI"):
            self.dispatches[here] = here
            return
        if op.mode == "indirect":
            if op.operand < 0x8000:
                self.dispatches[here] = here
            else:
                dest = self._word(op.operand, pointer_high(op.operand))
                if dest is None:
                    self.result.stops.add(Stop(pc, "unknown_bank", op.operand))
                else:
                    self._schedule(dest, here, "indirect")
            return

        target = op.direct_target(pc)
        if op.mnemonic == "JMP":
            self._schedule(target, here, "jump")
            return
        if op.mnemonic == "JSR":
            callee = self._schedule(target, here, "call")
            end = inline_engine(self._peek, target) if callee else None
            if end is not None:
                exit_site = Location(self.banks.resolve_bank(end, self.selected), end)
                self.engine_exits.add(exit_site)
                self.dispatches[here] = exit_site
            else:
                self._schedule(after, here, "resume")
            return
        if op.mode == "relative":
            self._schedule(target, here, "branch")
        self._schedule(after, here, "next")

    def _prefix(self, site: Location) -> list[Instruction]:
        # Range check, shift, index transfer, two load/store pairs and PHP.
        prefix = []
        for _ in range(9):
            prior = self.previous.get(site)
            if prior is None:
                break
            prefix.append(self.result.instructions[prior])
            site = prior
        return prefix[::-1]

    def _table(self, site: Location, origin: Location, table: PointerTable) -> bool:
        count = self.lengths.get(site.pc, table.count)
        if count is None:
            return False
        if count * table.stride > 256:
            raise ValueError("table exceeds the 8-bit index range")
        for offset in range(0, count * table.stride, table.stride):
            low, high = table.low + offset, table.high + offset
            if site != origin and offset == 254:
                # Inline engines increment Y twice from 254. The second
                # increment wraps to zero relative to the saved JSR address.
                high = site.pc + 2
            value = self._word(low, high)
            if value is None:
                self.result.stops.add(Stop(site.pc, "unreadable_table", low))
                continue
            self._schedule((value + table.adjustment) & 0xFFFF, origin, "table")
        return True

    def _recover(self) -> set[Stop]:
        # Wait for the direct paths to settle before looking back from a jump.
        # Newly found handlers can themselves contain further dispatches.
        unresolved = set()
        for site, origin in list(self.dispatches.items()):
            if site in self.engine_exits:
                del self.dispatches[site]
                continue
            op = self.result.instructions[site]
            prefix = self._prefix(site)
            if op.mnemonic == "JSR":
                dest = inline_table(site.pc + op.size, prefix)
            else:
                dest = dispatch_target(op, prefix)
            if dest is None:
                if op.mnemonic == "JMP":
                    unresolved.add(Stop(site.pc, "indirect", op.operand))
                continue  # Plain RTS and RTI are normal exits.
            if isinstance(dest, PointerTable):
                if not self._table(site, origin, dest):
                    unresolved.add(Stop(site.pc, "unknown_table_size", dest.low))
                    continue
            else:
                self._schedule(dest, origin, "indirect")
            del self.dispatches[site]
        return unresolved

    def _seed_vectors(self) -> None:
        for name, address in (("reset", 0xFFFC), ("nmi", 0xFFFA), ("irq", 0xFFFE)):
            pc = self._word(address, address + 1)
            self.result.vectors[name] = pc
            if pc is None:
                self.result.stops.add(Stop(address, "unknown_bank", address))
            else:
                self._schedule(pc)

    def run(self, entries: Iterable[int], *, seed_vectors: bool = True) -> Discovery:
        if seed_vectors:
            self._seed_vectors()
        for pc in entries:
            self._schedule(pc)
        unresolved = set()
        while self.queue:
            while self.queue:
                self._visit(self.queue.popleft())
            unresolved = self._recover()
        self.result.stops.update(unresolved)
        return self.result


def discover(
    banks: PrgBanks,
    *,
    selected_bank: int | None = None,
    entries: Iterable[int] = (),
    table_lengths: Mapping[int, int] | None = None,
) -> Discovery:
    """Follow the three vectors and additional CPU entries in one PRG mapping.

    Optional table lengths are entry counts keyed by the dispatch instruction's
    CPU address, or by the calling JSR for an inline jump engine.
    """
    lengths = table_lengths or {}
    for site, count in lengths.items():
        if not isinstance(site, int) or not 0x8000 <= site <= 0xFFFF:
            raise ValueError("expected a PRG dispatch address")
        if not isinstance(count, int) or not 1 <= count <= 256:
            raise ValueError("expected a PRG dispatch address and 1–256 entries")
    return _Scanner(banks, selected_bank, lengths).run(entries)


def discover_trace(rom: Cartridge, source: Iterable[str]) -> dict[BankState, Discovery]:
    """Add verified execution seeds, keeping each distinct PRG mapping separate."""
    groups: defaultdict[BankState, set[Location]] = defaultdict(set)
    for event in read_trace(source, rom):
        groups[event.state].add(Location(event.bank, event.pc))

    baseline = PrgBanks(rom)
    default = BankState(None, baseline.mmc1_mode)
    groups.setdefault(default, set())
    layouts = {baseline.mmc1_mode: baseline}
    graphs = {}
    for state, observed in groups.items():
        if state.mmc1_mode not in layouts:
            layouts[state.mmc1_mode] = PrgBanks(rom, mmc1_mode=state.mmc1_mode)
        scanner = _Scanner(layouts[state.mmc1_mode], state.selected_bank, {})
        # A selected bank seen during execution says nothing about the reset
        # bank. Only the ordinary static analysis starts from the vectors.
        entries = (location.pc for location in sorted(observed))
        graph = scanner.run(entries, seed_vectors=state == default)
        graph.observed = observed
        graphs[state] = graph
    return graphs
