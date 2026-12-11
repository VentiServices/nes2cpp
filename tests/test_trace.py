"""Execution traces and discovery using synthetic cartridges and text streams."""

import hashlib
import json
import unittest
from io import StringIO

from converter.banks import PrgBanks
from converter.discovery import Edge, Location, Stop, discover, discover_trace
from converter.ines import Cartridge, parse_ines
from converter.trace import BankState, Execution, read_trace, write_trace


def image(mapper=2, units=4, *, trainer=b"", tail=b""):
    flags = (mapper << 4) | (4 if trainer else 0)
    header = b"NES\x1a" + bytes([units, 1, flags]) + bytes(9)
    prg = bytearray([0x02]) * (units * 16384)
    for index in range(units):
        start = index * 16384
        prg[start:start + 2] = b"\xEA\x60"  # NOP then RTS at bank start.
        prg[start + 16] = 0x60
    fixed = (units - 1) * 16384
    prg[fixed:fixed + 4] = bytes.fromhex("20 00 80 60")  # JSR $8000 then RTS.
    prg[-6:] = bytes.fromhex("00 C0 " * 3)
    return header + trainer + prg + bytes(8192) + tail


def encode(rom, events=()):
    output = StringIO()
    write_trace(output, rom, events)
    return output.getvalue()


def read(text, rom):
    return list(read_trace(StringIO(text), rom))


class TraceFormatTests(unittest.TestCase):
    def setUp(self):
        self.raw = image()
        self.rom = parse_ines(self.raw)
        self.header = encode(self.rom)
        self.exec_line = '{"type":"exec","pc":32768,"bank":2,"selected_bank":2}'

    def test_wire_format_and_round_trip(self):
        a = Execution(0x8000, 2, 2)
        b = Execution(0xC000, 3, 2)
        text = encode(self.rom, iter([a, b, a]))
        digest = hashlib.sha256(self.raw).hexdigest()
        self.assertEqual(text, '\n'.join([
            f'{{"format":"nes2cpp.trace","version":1,"rom_sha256":"{digest}"}}',
            self.exec_line,
            '{"type":"exec","pc":49152,"bank":3,"selected_bank":2}',
            self.exec_line, "",
        ]))
        self.assertEqual(read(text, self.rom), [a, b, a])
        variant = text.replace(digest, digest.upper()).replace("\n", "\r\n").rstrip()
        self.assertEqual(encode(self.rom, read(variant, self.rom)), text)
        self.assertEqual(read(self.header, self.rom), [])

    def test_digest_covers_the_complete_original_file(self):
        raw = image(trainer=bytes(512), tail=b"tail")
        original = parse_ines(raw)
        header = encode(original)
        expected = hashlib.sha256(raw).hexdigest()
        self.assertEqual(json.loads(header)["rom_sha256"], expected)
        for offset in (10, 16, 528, 528 + 65536, len(raw) - 1):
            edited = bytearray(raw)
            edited[offset] ^= 1
            with self.subTest(offset), self.assertRaisesRegex(ValueError, "mismatch"):
                read(header, parse_ines(bytes(edited)))
        with self.assertRaisesRegex(ValueError, "parse_ines"):
            encode(Cartridge(0, b"", bytes(16384), b""))

    def test_invalid_headers(self):
        header = json.loads(self.header)
        for fields in ({"version": 2}, {"version": True}, {"version": 1.0},
                       {"format": "different"}, {"rom_sha256": "f" * 63},
                       {"rom_sha256": "g" * 64}, {"rom_sha256": None}, {"extra": 1}):
            with self.subTest(fields), self.assertRaisesRegex(ValueError, "line 1:"):
                read(json.dumps(header | fields), self.rom)
        for text in ("", "\n", "{", "[]", "{}", self.exec_line,
                     self.header.replace('"version":1', '"version":1,"version":1')):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, "line 1:"):
                read(text, self.rom)

    def test_invalid_record_shape_and_field_types(self):
        valid = json.loads(self.exec_line)
        bad = [valid | change for change in (
            {"type": "read"}, {"pc": False}, {"pc": 32768.0}, {"pc": "32768"},
            {"bank": True}, {"bank": 2.0}, {"bank": -1}, {"selected_bank": False},
            {"selected_bank": "2"}, {"mmc1_mode": None}, {"unexpected": 0},
        )]
        bad += [{k: v for k, v in valid.items() if k != key} for key in valid]
        bad_lines = [json.dumps(obj) for obj in bad] + [
            "", "not json", "[]", "null", self.header.strip(),
            self.exec_line.replace('"bank":2', '"bank":1,"bank":2'),
        ]
        for line in bad_lines:
            with self.subTest(line), self.assertRaisesRegex(ValueError, "line 3:"):
                read(self.header + self.exec_line + "\n" + line + "\n", self.rom)

    def test_reader_and_writer_reject_impossible_mappings(self):
        for pc, bank, selected in ((0x7FFF, 2, 2), (0x10000, 3, 2), (0xC000, 2, 2),
                                   (0x8000, 3, 2), (0x8000, 2, None), (0xC000, 3, 4),
                                   (0xC000, 3, -1), (0x8000, 4, 1)):
            with self.subTest(pc=pc, bank=bank, selected=selected):
                fields = dict(type="exec", pc=pc, bank=bank, selected_bank=selected)
                with self.assertRaisesRegex(ValueError, "line 2:"):
                    read(self.header + json.dumps(fields), self.rom)
                with self.assertRaisesRegex(ValueError, "line 2:"):
                    encode(self.rom, [Execution(pc, bank, selected)])
        fixed = Execution(0xC000, 3, None)
        self.assertEqual(read(encode(self.rom, [fixed]), self.rom), [fixed])

    def test_records_are_read_on_demand(self):
        def lines():
            yield self.header
            yield self.exec_line
            yield "invalid"

        events = read_trace(lines(), self.rom)
        self.assertEqual(next(events), Execution(0x8000, 2, 2))
        with self.assertRaisesRegex(ValueError, "line 3:"):
            next(events)

    def test_fixed_and_axrom_windows(self):
        for mapper in (0, 3):
            rom = parse_ines(image(mapper=mapper, units=1))
            events = [Execution(0x8000, 0, None), Execution(0xC000, 0, None)]
            self.assertEqual(read(encode(rom, events), rom), events)
        rom = parse_ines(image(mapper=7))
        events = [Execution(0xFFFF, 1, 1), Execution(0x8000, 0, 0)]
        self.assertEqual(read(encode(rom, events), rom), events)
        with self.assertRaisesRegex(ValueError, "line 2:"):
            encode(rom, [Execution(0xFFFF, 1, None)])

    def test_writer_stops_before_a_bad_record(self):
        output = StringIO()
        valid = Execution(0x8000, 2, 2)
        with self.assertRaisesRegex(ValueError, "line 3:"):
            write_trace(output, self.rom, [valid, Execution(0x8000, 3, 2)])
        self.assertEqual(read(output.getvalue(), self.rom), [valid])

    def test_mmc1_mode_is_explicit_and_checked(self):
        rom = parse_ines(image(mapper=1))
        for mode, physical in ((0, 1), (1, 1), (2, 1), (3, 3)):
            event = Execution(0xC000, physical, 1, mode)
            wire = encode(rom, [event])
            self.assertEqual(json.loads(wire.splitlines()[1])["mmc1_mode"], mode)
            self.assertEqual(read(wire, rom), [event])
        base = json.loads(self.exec_line)
        for changes in ({}, {"mmc1_mode": None}, {"mmc1_mode": 4}, {"mmc1_mode": True},
                        {"mmc1_mode": 3.0}, {"mmc1_mode": 2}):
            with self.subTest(changes), self.assertRaisesRegex(ValueError, "line 2:"):
                read(encode(rom) + json.dumps(base | changes), rom)
        with self.assertRaisesRegex(ValueError, "mmc1_mode"):
            encode(self.rom, [Execution(0x8000, 2, 2, 3)])
        with self.assertRaisesRegex(ValueError, "mmc1_mode"):
            encode(rom, [Execution(0x8000, 2, 2)])

    def test_mmc1_outer_region_is_part_of_the_selection(self):
        rom = parse_ines(image(mapper=1, units=32))
        event = Execution(0xC000, 31, 18, 3)
        self.assertEqual(read(encode(rom, [event]), rom), [event])
        for selected in (None, 2):
            with self.assertRaisesRegex(ValueError, "line 2:"):
                encode(rom, [Execution(0xC000, 31, selected, 3)])


class TraceDiscoveryTests(unittest.TestCase):
    def test_seeds_do_not_replay_vectors_or_imply_edges(self):
        rom = parse_ines(image())
        first = Execution(0x8000, 2, 2)
        other = Execution(0x8010, 2, 2)
        graphs = discover_trace(rom, StringIO(encode(rom, [first, other, first])))
        self.assertEqual(set(graphs), {BankState(None), BankState(2)})
        self.assertEqual(graphs[BankState(None)], discover(PrgBanks(rom)))
        baseline = graphs[BankState(None)]
        self.assertIn(Stop(0xC000, "unknown_bank", 0x8000), baseline.stops)
        graph = graphs[BankState(2)]
        self.assertEqual(graph.vectors, {})
        self.assertEqual(graph.observed, {Location(2, 0x8000), Location(2, 0x8010)})
        inferred = graph.instructions.keys() - graph.observed
        self.assertEqual(inferred, {Location(2, 0x8001)})
        expected = Edge(Location(2, 0x8000), Location(2, 0x8001), "next")
        self.assertEqual(graph.edges, {expected})

    def test_fixed_bank_observations_preserve_the_selected_bank(self):
        rom = parse_ines(image())
        events = [Execution(0xC000, 3, selected) for selected in (1, 2)]
        graphs = discover_trace(rom, StringIO(encode(rom, events)))
        for selected in (1, 2):
            graph = graphs[BankState(selected)]
            self.assertEqual(graph.observed, {Location(3, 0xC000)})
            calls = {edge.target for edge in graph.edges if edge.kind == "call"}
            self.assertEqual(calls, {Location(selected, 0x8000)})
            self.assertTrue(calls.isdisjoint(graph.observed))

    def test_same_pc_can_decode_differently_under_two_mmc1_modes(self):
        raw = bytearray(image(mapper=1))
        raw[16 + 0x3FFF] = 0xA9  # Immediate operand falls in the upper window.
        raw[16:18] = bytes.fromhex("42 60")
        raw[16 + 0xC000:16 + 0xC002] = bytes.fromhex("99 60")
        rom = parse_ines(bytes(raw))
        events = [Execution(0xBFFF, 0, 0, mode) for mode in (2, 3)]
        graphs = discover_trace(rom, StringIO(encode(rom, events)))
        for mode, operand in ((2, 0x42), (3, 0x99)):
            graph = graphs[BankState(0, mode)]
            loc = Location(0, 0xBFFF)
            self.assertEqual(graph.observed, {loc})
            self.assertEqual(graph.instructions[loc].operand, operand)

    def test_header_only_and_unknown_selection(self):
        rom = parse_ines(image())
        ordinary = discover(PrgBanks(rom))
        empty = discover_trace(rom, StringIO(encode(rom)))
        self.assertEqual(empty, {BankState(None): ordinary})
        # The executed byte is an undocumented opcode. The observation survives.
        text = encode(rom, [Execution(0xC011, 3, None)])
        graph = discover_trace(rom, StringIO(text))[BankState(None)]
        self.assertEqual(graph.vectors, ordinary.vectors)
        self.assertEqual(graph.observed, {Location(3, 0xC011)})
        self.assertNotIn(Location(3, 0xC011), graph.instructions)
        self.assertIn(Stop(0xC011, "undocumented_opcode"), graph.stops)

    def test_rejects_a_wrong_rom_or_a_late_bad_record(self):
        rom = parse_ines(image())
        good = encode(rom, [Execution(0xC000, 3, 2)])
        with self.assertRaisesRegex(ValueError, "line 1: ROM"):
            discover_trace(parse_ines(image(tail=b"other")), StringIO(good))
        with self.assertRaisesRegex(ValueError, "line 3:"):
            discover_trace(rom, StringIO(good + "{}\n"))
