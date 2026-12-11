"""Reachability tests using tiny synthetic 6502 instruction streams."""

import unittest

from converter.banks import PrgBanks
from converter.discovery import Edge, Location, Stop, discover
from converter.ines import Cartridge


def image(parts, *, reset=0x8000, nmi=None, irq=None, mapper=0, mode=None):
    """Fill unclaimed bytes with an undocumented opcode to expose stray paths."""
    prg = bytearray([0x02]) * 32768
    for pc, code in parts.items():
        start = pc - 0x8000
        data = bytes.fromhex(code)
        prg[start:start + len(data)] = data
    for offset, target in ((-6, nmi), (-4, reset), (-2, irq)):
        address = reset if target is None else target
        prg[offset], prg[offset + 1] = address & 255, address >> 8
    return PrgBanks(Cartridge(mapper, b"", bytes(prg), b""), mmc1_mode=mode)


def addresses(graph):
    return {loc.pc for loc in graph.instructions}


class DiscoveryTests(unittest.TestCase):
    def test_vectors_branches_calls_jumps_and_exits(self):
        banks = image({
            0x8000: "D0 03 20 10 80 4C 05 80",
            0x8010: "60",
            0x8020: "40",
            0x8030: "00",
        }, nmi=0x8020, irq=0x8030)
        graph = discover(banks)
        self.assertEqual(graph.vectors, {"reset": 0x8000, "nmi": 0x8020, "irq": 0x8030})
        reached = {0x8000, 0x8002, 0x8005, 0x8010, 0x8020, 0x8030}
        self.assertEqual(addresses(graph), reached)
        self.assertEqual(graph.edges, {
            Edge(Location(0, 0x8000), Location(0, 0x8005), "branch"),
            Edge(Location(0, 0x8000), Location(0, 0x8002), "next"),
            Edge(Location(0, 0x8002), Location(0, 0x8010), "call"),
            Edge(Location(0, 0x8002), Location(0, 0x8005), "resume"),
            Edge(Location(0, 0x8005), Location(0, 0x8005), "jump"),
        })
        self.assertFalse(graph.stops)

    def test_long_path_loop_and_duplicate_seeds(self):
        banks = image({0x8000: "EA " * 2048 + "D0 FE 60", 0x9000: "40"})
        graph = discover(banks, entries=[0x8000, 0x9000, 0x9000])
        self.assertEqual(len(graph.instructions), 2051)
        loop = Location(0, 0x8800)
        self.assertIn(Edge(loop, loop, "branch"), graph.edges)
        self.assertFalse(graph.stops)

    def test_unknown_call_can_resume_in_fixed_bank(self):
        banks = image({0xC000: "20 10 80 60", 0x8010: "60", 0xC010: "40"},
                      reset=0xC000, mapper=2)
        graph = discover(banks)
        self.assertEqual(addresses(graph), {0xC000, 0xC003})
        self.assertEqual(graph.stops, {Stop(0xC000, "unknown_bank", 0x8010)})
        for bank, name in ((0, "RTS"), (1, "RTI")):
            known = discover(banks, selected_bank=bank)
            self.assertEqual(known.instructions[Location(bank, 0x8010)].mnemonic, name)
            self.assertFalse(known.stops)
        with self.assertRaises(ValueError):
            discover(banks, selected_bank=2)

    def test_unknown_vectors_and_operand_window(self):
        banks = image({0xBFFF: "A9 42 60"}, mapper=1, mode=2)
        graph = discover(banks, entries=[0xBFFF])
        self.assertEqual(graph.vectors, dict.fromkeys(("reset", "nmi", "irq")))
        self.assertFalse(graph.instructions)
        self.assertIn(Stop(0xBFFF, "unknown_bank", 0xC000), graph.stops)
        known = discover(banks, selected_bank=1, entries=[0xBFFF])
        self.assertEqual(known.instructions[Location(0, 0xBFFF)].operand, 0x42)
        self.assertIn(Location(1, 0xC001), known.instructions)

    def test_axrom_scans_only_the_selected_mapping(self):
        first = image({0x8000: "40"})
        second = image({0x9000: "8D 00 80 60"}, reset=0x9000)
        data = first.rom.prg_rom + second.rom.prg_rom
        banks = PrgBanks(Cartridge(7, b"", data, b""))
        self.assertFalse(discover(banks).instructions)
        self.assertEqual(addresses(discover(banks, selected_bank=0)), {0x8000})
        graph = discover(banks, selected_bank=1)
        self.assertEqual(set(graph.instructions), {Location(1, 0x9000)})
        self.assertEqual(graph.stops, {Stop(0x9000, "mapper_write", 0x8000)})

    def test_bad_paths_do_not_abort_other_entries(self):
        banks = image({0x8000: "4C 34 12", 0x9000: "02", 0xA900: "60"},
                      nmi=0xFFFF, irq=0xA900)
        graph = discover(banks, entries=[0x9000])
        self.assertEqual(addresses(graph), {0x8000, 0xA900})
        self.assertEqual(graph.stops, {
            Stop(0x8000, "outside_prg", 0x1234),
            Stop(0x9000, "undocumented_opcode"),
            Stop(0xFFFF, "truncated_instruction"),
        })

    def test_prg_writes_end_the_path(self):
        for code in ("8D 00 80", "EE FF FF", "9D 01 7F", "91 20"):
            with self.subTest(code=code):
                graph = discover(image({0xC000: code + " 60"}, reset=0xC000, mapper=2))
                self.assertEqual(addresses(graph), {0xC000})
                self.assertEqual({s.reason for s in graph.stops}, {"mapper_write"})
        for mapper in (0, 3):
            graph = discover(image({0x8000: "8D 00 80 60"}, mapper=mapper))
            self.assertEqual(addresses(graph), {0x8000, 0x8003})
        safe = image({0xC000: "9D 00 7F 0A 85 04 60"}, reset=0xC000, mapper=1)
        self.assertIn(0xC006, addresses(discover(safe)))

    def test_rom_indirect_jump_uses_nmos_page_wrap(self):
        graph = discover(image({
            0x8000: "6C FF 90", 0x90FF: "34", 0x9000: "81", 0x9100: "82",
            0x8134: "60", 0x8234: "40",
        }))
        self.assertEqual(addresses(graph), {0x8000, 0x8134})
        self.assertFalse(graph.stops)

    def test_constant_pointer_and_unresolved_indirect(self):
        graph = discover(image({
            0x8000: "A9 82 85 11 A9 00 85 10 6C 10 00",
            0x8200: "6C 00 03",
        }))
        self.assertIn(0x8200, addresses(graph))
        self.assertEqual(graph.stops, {Stop(0x8200, "indirect", 0x0300)})


class DispatchTests(unittest.TestCase):
    def test_guard_on_index_bounds_the_fallthrough_table(self):
        banks = image({
            0x8000: "E0 02 B0 0D BD 00 90 85 00 BD 20 90 85 01 6C 00 00 60",
            0x9000: "10 20 30", 0x9020: "81 81 81",
            0x8110: "60", 0x8120: "60", 0x8130: "60",
        })
        graph = discover(banks)
        targets = {e.target.pc for e in graph.edges if e.kind == "table"}
        self.assertEqual(targets, {0x8110, 0x8120})
        self.assertIn(0x8011, addresses(graph))
        self.assertFalse(graph.stops)

    def test_table_in_unknown_window_stays_unread(self):
        banks = image({
            0xC000: "29 01 AA BD 00 80 85 00 BD 04 80 85 01 6C 00 00",
            0x8000: "00 10 00 00 C1 C1", 0xC100: "60", 0xC110: "60",
        }, reset=0xC000, mapper=2)
        graph = discover(banks)
        self.assertEqual({s.reason for s in graph.stops}, {"unreadable_table"})
        self.assertNotIn(0xC100, addresses(graph))
        resolved = discover(banks, selected_bank=0)
        self.assertTrue({0xC100, 0xC110}.issubset(addresses(resolved)))
        self.assertFalse(resolved.stops)

    def test_split_tables_reach_another_indirect_jump(self):
        banks = image({
            0x8000: "29 01 AA BD 00 90 85 04 BD 10 90 85 05 6C 04 00",
            0x9000: "00 10 30", 0x9010: "81 81 81",
            0x8100: "A9 20 85 08 A9 81 85 09 6C 08 00",
            0x8110: "60", 0x8120: "40", 0x8130: "00",
        })
        graph = discover(banks)
        targets = {e.target.pc for e in graph.edges if e.kind == "table"}
        self.assertEqual(targets, {0x8100, 0x8110})
        self.assertIn(0x8120, addresses(graph))
        self.assertNotIn(0x8130, addresses(graph))
        self.assertFalse(graph.stops)

    def test_interleaved_table_requires_a_bound(self):
        banks = image({
            0x8000: "0A A8 B9 00 90 85 02 B9 01 90 85 03 6C 02 00",
            0x9000: "00 81 10 81 20 81",
            0x8100: "60", 0x8110: "60", 0x8120: "60",
        })
        graph = discover(banks)
        self.assertEqual(graph.stops, {Stop(0x800C, "unknown_table_size", 0x9000)})
        self.assertNotIn(0x8100, addresses(graph))
        bounded = discover(banks, table_lengths={0x800C: 2})
        self.assertEqual({e.target.pc for e in bounded.edges if e.kind == "table"},
                         {0x8100, 0x8110})
        for length in (-1, 0, 129, 257):
            with self.assertRaises(ValueError):
                discover(banks, table_lengths={0x800C: length})

    def test_rts_increments_stacked_pointer_but_rti_does_not(self):
        for end, words in (("60", "FF 80 0F 81"), ("08 40", "00 81 10 81")):
            with self.subTest(end=end):
                graph = discover(image({
                    0x8000: "29 01 0A AA BD 01 90 48 BD 00 90 48 " + end,
                    0x9000: words, 0x8100: "60", 0x8110: "60",
                }))
                targets = {e.target.pc for e in graph.edges if e.kind == "table"}
                self.assertEqual(targets, {0x8100, 0x8110})
                self.assertFalse(graph.stops)

    def test_inline_engine_skips_words_and_follows_handlers(self):
        for engine in (
            "0A A8 68 85 04 68 85 05 C8 B1 04 85 08 C8 B1 04 85 09 6C 08 00",
            "0A A8 C8 68 85 10 68 85 11 B1 10 AA C8 B1 10 85 13 86 12 6C 12 00",
        ):
            with self.subTest(engine=engine):
                banks = image({
                    0x8000: "29 01 20 00 82 00 81 10 81",
                    0x8100: "60", 0x8110: "60", 0x8200: engine,
                })
                graph = discover(banks)
                self.assertFalse(graph.stops)
                self.assertNotIn(0x8005, addresses(graph))
                targets = {e.target.pc for e in graph.edges if e.kind == "table"}
                self.assertEqual(targets, {0x8100, 0x8110})

    def test_unbounded_engine_does_not_decode_inline_data(self):
        banks = image({
            0x8000: "20 00 82 00 81", 0x8100: "60",
            0x8200: "0A A8 68 85 04 68 85 05 C8 B1 04 85 08 C8 B1 04 85 09 6C 08 00",
        })
        graph = discover(banks)
        self.assertEqual(graph.stops, {Stop(0x8000, "unknown_table_size", 0x8003)})
        self.assertNotIn(0x8003, addresses(graph))
        bounded = discover(banks, table_lengths={0x8000: 1})
        self.assertIn(0x8100, addresses(bounded))
        self.assertFalse(bounded.stops)

    def test_ordinary_call_with_stack_pulls_keeps_continuation(self):
        graph = discover(image({0x8000: "20 00 82 60", 0x8200: "0A A8 68 68 60"}))
        self.assertIn(0x8003, addresses(graph))
        self.assertFalse(graph.stops)

    def test_last_inline_index_wraps_relative_to_return_address(self):
        banks = image({
            0x8000: "20 00 84 " + "00 82 " * 127 + "20 83",
            0x8200: "60", 0x8320: "60", 0x8420: "60",
            0x8400: "0A A8 68 85 04 68 85 05 C8 B1 04 85 08 C8 B1 04 85 09 6C 08 00",
        })
        graph = discover(banks, table_lengths={0x8000: 128})
        targets = {e.target.pc for e in graph.edges if e.kind == "table"}
        self.assertEqual(targets, {0x8200, 0x8420})
        self.assertFalse(graph.stops)
