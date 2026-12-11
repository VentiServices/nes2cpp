"""Recognize short 6502 dispatch sequences without executing cartridge code."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from .decoder import Instruction


@dataclass(frozen=True)
class PointerTable:
    low: int
    high: int
    stride: int
    count: int | None
    adjustment: int = 0


def pointer_high(address: int) -> int:
    """NMOS JMP indirect fetches both bytes from the pointer's original page."""
    return (address & 0xFF00) | ((address + 1) & 0xFF)


def _selector_count(prefix: Sequence[Instruction], register: str) -> int | None:
    """Recognize a low-bit mask or an unsigned range check on the next path."""
    if register == "A" and prefix and prefix[-1].opcode == 0x29:  # AND immediate
        mask = prefix[-1].operand
        if mask is not None and (mask & (mask + 1)) == 0:
            return mask + 1
    if len(prefix) >= 2 and prefix[-1].mnemonic == "BCS":
        compare = prefix[-2]
        expected = {"A": "CMP", "X": "CPX", "Y": "CPY"}[register]
        if compare.mnemonic == expected and compare.mode == "immediate":
            return compare.operand or None
    return None


def inline_engine(
    read: Callable[[int], Instruction | None], start: int
) -> int | None:
    """Recognize a JSR callee indexing words immediately after the call.

    The pulled return address points at the last byte of JSR. The routine
    reads offsets 2*A+1 and 2*A+2 through that pointer, then jumps via RAM.
    Return the address of the final JMP so its edges belong to the engine.
    """
    first = read(start)
    if first is None or first.opcode != 0x0A:  # ASL A doubles the selector.
        return None

    # Track byte origins in CPU registers and zero-page cells.
    values: dict[str | int, str] = {"A": "scaled"}
    pulls = iter(("return_lo", "return_hi"))
    increments = {"scaled": "index_lo", "index_lo": "index_hi"}
    loads = {"index_lo": "dest_lo", "index_hi": "dest_hi"}
    pc = start + 1
    for _ in range(24):  # Bound lookahead even for a long sequence of transfers.
        op = read(pc)
        if op is None:
            break
        name, addr = op.mnemonic, op.operand
        if op.mode == "indirect":
            destination = values.get(addr), values.get(pointer_high(addr))
            if destination == ("dest_lo", "dest_hi"):
                return pc
            break
        if name == "PLA":
            values["A"] = next(pulls, "unknown")
        elif name in ("TAX", "TAY", "TXA", "TYA"):
            values[name[2]] = values.get(name[1], "unknown")
        elif name == "INY":
            values["Y"] = increments.get(values.get("Y", ""), "unknown")
        elif name in ("STA", "STX", "STY") and op.mode == "zero_page":
            values[addr] = values.get(name[2], "unknown")
        elif name in ("LDA", "LDX", "LDY") and op.mode == "zero_page":
            values[name[2]] = values.get(addr, "unknown")
        elif name == "LDA" and op.mode == "indirect_indexed":
            pointer = values.get(addr), values.get((addr + 1) & 0xFF)
            if pointer != ("return_lo", "return_hi"):
                break
            values["A"] = loads.get(values.get("Y", ""), "unknown")
        else:
            break
        pc += op.size
    return None


def inline_table(after_call: int, prefix: Sequence[Instruction]) -> PointerTable:
    count = _selector_count(prefix, "A")
    if count:
        count = min(count, 128)
    return PointerTable(after_call, after_call + 1, 2, count)


def dispatch_target(
    end: Instruction, before: Sequence[Instruction]
) -> int | PointerTable | None:
    """Identify paired pointer stores or high/low pushes before a transfer."""
    if end.mnemonic == "RTI":
        if not before or before[-1].mnemonic != "PHP":
            return None
        before = before[:-1]
    if len(before) < 4:
        return None
    first, save1, second, save2 = before[-4:]
    if first.mnemonic != "LDA" or second.mnemonic != "LDA":
        return None
    if end.mnemonic == "JMP":
        pointer = end.operand
        if pointer is None or pointer >= 0x2000:
            return None
        for store in (save1, save2):
            if store.mnemonic != "STA" or store.mode not in ("absolute", "zero_page"):
                return None
        addresses = (save1.operand, save2.operand)
        if addresses == (pointer, pointer_high(pointer)):
            low, high = first, second
        elif addresses == (pointer_high(pointer), pointer):
            low, high = second, first
        else:
            return None
    else:
        if save1.mnemonic != "PHA" or save2.mnemonic != "PHA":
            return None
        high, low = first, second

    adjustment = int(end.mnemonic == "RTS")
    if low.mode == high.mode == "immediate":
        return ((high.operand << 8 | low.operand) + adjustment) & 0xFFFF
    if low.mode != high.mode or low.mode not in ("absolute_x", "absolute_y"):
        return None

    prefix = before[:-4]
    transfer = "TAX" if low.mode == "absolute_x" else "TAY"
    stride, count = 1, None
    if prefix and prefix[-1].mnemonic == transfer:
        prefix = prefix[:-1]
        if prefix and prefix[-1].opcode == 0x0A:  # ASL A
            stride = 2
            prefix = prefix[:-1]
        count = _selector_count(prefix, "A")
        if count:
            count = min(count, 256 // stride)
    else:
        count = _selector_count(prefix, transfer[-1])
    return PointerTable(low.operand, high.operand, stride, count, adjustment)
