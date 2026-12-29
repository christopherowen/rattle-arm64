#!/usr/bin/env python3
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0
"""Counts the plain `ldr` and `str` that finished programs have, by the place that they touch.

Only places in the frame that MIR has no address of may have them, and what MIR itself stores plainly. All else needs
`ldapr`, `ldar`, `stlr`, `swpal`, `ldaddal` or `casal`, since another thread may reach it. So this follows the
addresses that are computed from `sp` and `x29`, and fails at a plain access through any other, and at an instruction
on memory that it doesn't know.

Through an address that it can't follow to `sp` or `x29`, it lets an `str` pass as a store of MIR's if that is in the
code of one of MIR's functions, which the file FUNCTIONS lists, and has registers and a distance of `STORES`. The
backend uses these for nothing else but homes, whose addresses this can follow. Each listed function has to start as
one. No load passes that way, and nothing in a routine. It can't tell what MIR stores plainly from what MIR stores
atomically, or from what MIR doesn't store at all. The proof about each function does that, as it has a `swpal`,
`ldaddal` or `casal` for each atomic.

How far `sp` is below `x29` it learns where a function sets both, and it fails at a plain access above `sp` where it
doesn't know that, or that goes past `x29`. A loop may move such an address by the same distance each turn, if it
counts a register down to 0 from a number that is known: then an access has to be right in the first turn and in the
last, and so it is in all between them. It can't see where the locals' homes end in a frame, and takes all that lies
deep enough below `x29` for them. It also fails at an `svc` without a `dmb ish` on both sides, at a `casal` without a
`cbz` to it right before that tests all 64 bits of what it compares, and at a jump past the first `dmb ish` or the
`cbz`. It can't see where `br` and `blr` go, or whether a store through a pointer changes a spilled address. It is
made for what this backend writes, and other code could get past it: it takes `x29` for the frame wherever that is
set, takes it that a call leaves `sp` and `x29` as they were, and that code after a jump, where it sees nothing go to,
has the frame of the function before it. And it doesn't look where the program starts.

usage: plain_accesses.py PROGRAM [FUNCTIONS]

A line of FUNCTIONS has where a function starts, in bytes from the start of the code, and its size.
"""
import collections, struct, sys

ORDERED = [(0x3FFFFC00, 0x38BFC000), (0x3FFFFC00, 0x08DFFC00), (0x3FFFFC00, 0x089FFC00),   # ldapr, ldar, stlr
           (0x3FE0FC00, 0x38E08000), (0x3FE0FC00, 0x38E00000), (0x3FE0FC00, 0x08E0FC00)]  # swpal, ldaddal, casal
CASAL = ORDERED[-1]
SCALED, UNDER = (0x3F000000, 0x39000000), (0x3F200C00, 0x38000000)                        # ldr and str, ldur and stur
STR = (0x3FC00000, 0x39000000)                                                            # str alone
SPILL, RELOAD = (0xFFE00FE0, 0xF80003E0), (0xFFE00FE0, 0xF84003E0)                        # x0 to x30, through sp
ADD_IMM, SUB_IMM = (0xFF800000, 0x91000000), (0xFF800000, 0xD1000000)
ADD, SUB = (0xFFE0FC00, 0x8B000000), (0xFFE0FC00, 0xCB000000)
JUMPS = [(0xFC000000, 0x14000000), (0xFFFFFC1F, 0xD61F0000), (0xFFFFFC1F, 0xD65F0000)]    # b, br, ret
CALLS = [(0xFC000000, 0x94000000), (0xFFFFFC1F, 0xD63F0000)]                              # bl, blr
MOVZ, MOVK, ARGUMENT = (0xFF800000, 0xD2800000), (0xFF800000, 0xF2800000), (0xFFC003FF, 0xF90003F1)  # the last is str x17
LINKS, UNLINKS = (0xF81F03FD, 0xF81F83FE), (0xF94003BD, 0xF94007BE)                       # x29 and x30, at sp and from x29
SET_FP, SET_SP = 0xD10043FD, 0x9100021F                                                   # sub x29, sp, #16; add sp, x16, #0
SVC, DMB = (0xFFE0001F, 0xD4000001), 0xD5033BBF
CBZ_NEXT = 0xB4000020                                                                     # of x0, to the next instruction
CBZ = (0xFF000000, 0xB4000000)                                                            # of all 64 bits
FP, SP = 29, 31
# The code for MIR's stores: the register that it stores and the one with the address, and which bytes from there on.
STORES = {(3, 1): (0, 64), (0, 1): (0, 8), (2, 1): (8, 16), (0, 5): (0, 1)}
ENTERS = (0xFFC003FF, 0xD10003F0), (0xFFFFFFFF, 0x910003F1)                               # sub x16, sp, #n; add x17, sp, #0

def is_a(word, *forms): return any(word & mask == bits for mask, bits in forms)

def code_of(path):
    """The instructions of an ELF file's executable segment, and where they start."""
    file = open(path, 'rb').read()
    at, count = struct.unpack_from('<Q', file, 32)[0], struct.unpack_from('<H', file, 56)[0]
    for i in range(count):
        kind, rights, offset, start, _, size = struct.unpack_from('<IIQQQQ', file, at + 56 * i)
        if kind == 1 and rights & 1: return struct.unpack_from(f'<{size // 4}I', file, offset), start
    sys.exit(f'{path} has no code')

def target(i, word):
    """Where a jump with a distance goes."""
    if is_a(word, JUMPS[0], CALLS[0]): bits, distance = 26, word & 0x3FFFFFF
    elif is_a(word, (0x7E000000, 0x34000000), (0xFF000000, 0x54000000)): bits, distance = 19, word >> 5 & 0x7FFFF
    elif is_a(word, (0x7E000000, 0x36000000)): bits, distance = 14, word >> 5 & 0x3FFF
    else: return None
    return i + distance - (distance >> bits - 1 << bits)

def added(word):
    """What an `add` or `sub` of a constant adds."""
    imm = (word >> 10 & 4095) << 12 * (word >> 22 & 1)
    return imm if is_a(word, ADD_IMM) else -imm

def computed(word, known):
    """What the result is: `(x29, n)` for `x29 - n`, `(sp, n)` for `sp - n`, `(0, n)` for a number, or None for all else.

    In a loop, `(x29, n, m)` is `x29 - n` in the first turn and `x29 - m` in the last."""
    rn, imm = word >> 5 & 31, added(word)
    half, at = word >> 5 & 0xFFFF, 16 * (word >> 21 & 3)
    before, first, taken = known.get(word & 31), known.get(rn), known.get(word >> 16 & 31)
    if is_a(word, MOVZ): return 0, half << at
    if is_a(word, MOVK) and before and before[0] == 0: return 0, before[1] & ~(0xFFFF << at) | half << at
    if is_a(word, SUB_IMM) and rn in (FP, SP) or is_a(word, ADD_IMM) and rn == FP: return rn, -imm
    if is_a(word, SUB) and rn == FP and taken and taken[0] == 0: return FP, taken[1]
    if is_a(word, SUB) and known.get(rn) == (SP, 0) and taken and taken[0] == 0: return SP, taken[1]
    if is_a(word, ADD_IMM) and rn == SP and imm == 0: return SP, 0
    if is_a(word, ADD_IMM, SUB_IMM) and first and first[0] == FP: return FP, *[n - imm for n in first[1:]]
    if is_a(word, ADD) and first and first[0] == FP and taken and taken[0] == 0: return FP, *[n - taken[1] for n in first[1:]]

def meet(a, b): return dict(a.items() & b.items())

def counted(i, code, jumps, known):
    """For the loop that starts at this `cbz`: where it ends, how often it turns, and what a turn adds to the registers.

    That is None for a register which it changes in another way. The answer is None unless the loop is known to turn
    that often. So it counts a register down by 1, from a known number to 0, and from the `cbz` to the jump back there
    is no other jump, no call, and nowhere that a jump goes to."""
    if not is_a(code[i], CBZ): return None
    counter, end = code[i] & 31, target(i, code[i])
    kind, turns, *_ = known.get(counter) or (None, 0)
    if kind != 0 or not turns or not i + 1 < end <= len(code): return None
    body = code[i + 1:end - 1]
    if not is_a(code[end - 1], JUMPS[0]) or target(end - 1, code[end - 1]) != i: return None
    if jumps[i] != 1 or any(jumps[at] for at in range(i + 1, end)): return None
    if any(target(0, word) is not None or is_a(word, *JUMPS, *CALLS, SVC, CASAL) for word in body): return None
    if any(is_a(word, ADD_IMM, SUB_IMM) and word & 31 in (FP, SP) for word in body): return None
    steps = {word & 31: 0 for word in body}
    for word in body:
        rd = word & 31
        if rd != word >> 5 & 31 or not is_a(word, ADD_IMM, SUB_IMM): steps[rd] = None
        elif steps[rd] is not None: steps[rd] += added(word)
    return (end, turns, steps) if [word & 31 for word in body].count(counter) == 1 and steps[counter] == -1 else None

def moved(known, steps, *turns):
    """What is known after so many turns of a loop. It may have changed each spilled word."""
    after = {}
    for of, it in known.items():
        if of == 'frame' or type(of) is int and it and of not in steps: after[of] = it
        elif type(of) is int and it and it[0] == FP and steps[of] is not None: after[of] = FP, *[it[1] - steps[of] * n for n in turns]
    return after

def reach(word):
    """The size of a plain access, and its distance from its register."""
    size = 1 << (word >> 30)
    if is_a(word, UNDER): return size, (word >> 12 & 511) - (word >> 11 & 512)
    return size, (word >> 10 & 4095) * size

def is_store(word):
    """Whether this can be a store of MIR's, by its form."""
    low, high = STORES.get((word & 31, word >> 5 & 31), (0, 0))
    size, distance = reach(word)
    return is_a(word, STR) and low <= distance <= high - size

def place(word, known, is_mirs):
    """What a plain access touches, or None if another thread may reach it."""
    if not is_a(word, UNDER, SCALED): return None
    rn, (size, distance) = word >> 5 & 31, reach(word)
    if word in LINKS + UNLINKS: return 'saved x29 and x30'
    if rn == SP and distance + size <= 0: return 'words below sp'
    if rn == SP and is_a(word, ARGUMENT): return 'arguments on the stack'
    if rn == SP: base, *depths = (FP, known['frame']) if 'frame' in known and distance >= 0 else (None, 0)
    else: base, *depths = (FP, 0) if rn == FP else known.get(rn) or (None, 0)
    around = depths[0] - distance >> 64 << 64  # the same for all turns, so that none goes around
    depths = [depth - distance - around for depth in depths]
    if base in (None, 0) and is_mirs and is_store(word): return "MIR's stores"
    if base != FP or not all(size <= depth < 1 << 48 for depth in depths): return None
    return "locals' homes" if min(depths) > 64 else 'slots below x29'

def places(code, functions):
    """Each access that isn't ordered, with its place."""
    mirs = {i for start, size in functions for i in range(start // 4, (start + size) // 4)}
    jumps = collections.Counter(target(i, word) for i, word in enumerate(code))
    arriving = {}  # what `computed` says of registers and spilled words, and `x29 - sp`, where a jump goes to
    while True:    # until what a loop's end knows changes nothing at its start
        found, before, known, own, back = [], dict(arriving), {}, None, set()  # `known` is None after a jump, `own` what the last frame has
        for i, word in enumerate(code):
            if i in arriving: known = arriving[i] if known is None else meet(known, arriving[i])
            elif known is None and own is not None: known = {'frame': own}  # after a jump, and nothing is seen to go here
            known = dict(known or {})
            if is_a(word, (0x0A000000, 0x08000000)) and not is_a(word, *ORDERED): found.append((i, place(word, known, i in mirs)))
            rd, rn, (size, distance) = word & 31, word >> 5 & 31, reach(word)
            slot = 'sp', distance
            if is_a(word, UNDER, SCALED) and not word >> 22 & 3 and rn == SP:
                for of in [of for of in known if type(of) is tuple and of[1] < distance + size and distance < of[1] + 8]:
                    del known[of]  # A store changes each spilled word that it touches.
            if loop := counted(i, code, jumps, known):
                end, turns, steps = loop
                back.add(end - 1)  # Its jump back needs nothing more, as `known` is now what holds in the first turn and the last.
                after = {**moved(known, steps, turns), word & 31: (0, 0)}
                arriving[end] = meet(after, arriving.get(end, after)); known = moved(known, steps, 0, turns - 1)
                continue
            if is_a(word, CALLS[0]): arriving[target(i, word)] = {}
            if is_a(word, *CALLS, SVC): known = {'frame': known['frame']} if 'frame' in known else {}
            elif word == SET_FP and code[i - 2:i] == LINKS and (known.get(16) or (0,))[0] == SP:
                known = {'new frame': known[16][1] - 16}
            elif word == SET_SP and code[i - 1] == SET_FP and 'new frame' in known:
                own = known['new frame']; known = {'frame': own}
            elif is_a(word, ADD_IMM, SUB_IMM) and rd in (FP, SP):
                known = {}
                if rn != FP: own = None  # not where a function returns
            elif i in back: pass
            elif (to := target(i, word)) is not None: arriving[to] = meet(known, arriving.get(to, known))
            elif is_a(word, SPILL): known[slot] = known.get(rd)
            elif is_a(word, RELOAD): known[rd] = known.get(slot)
            elif is_a(word, CASAL): known[word >> 16 & 31] = None
            else: known[rd] = computed(word, known)
            if is_a(word, *JUMPS): known = None
        if arriving == before: return found

failed, path = False, sys.argv[1]
functions = [tuple(map(int, line.split())) for name in sys.argv[2:] for line in open(name)]
code, start = code_of(path)
for at, size in functions:
    if at % 4 or size % 4 or not 0 <= at < at + size <= 4 * len(code) or not is_a(code[at // 4], *ENTERS):
        failed = True; print(f'  FAILED: {start + at:#x} to {start + at + size:#x} is no function')
found = places(code, functions)
print(f'{path}:', ', '.join(f'{n} {what}' for what, n in collections.Counter(what for _, what in found if what).most_common()))
for i, what in found:
    if not what: failed = True; print(f'  FAILED: {code[i]:#010x} at {start + 4 * i:#x} may touch what another thread reaches')
targets = collections.Counter(target(i, word) for i, word in enumerate(code))
for i, word in enumerate(code):
    if is_a(word, CASAL):
        if code[i - 1] != CBZ_NEXT | word >> 16 & 31: failed = True; print(f'  FAILED: casal at {start + 4 * i:#x} without its cbz')
        elif targets[i] > 1: failed = True; print(f'  FAILED: a jump to the casal at {start + 4 * i:#x}, past its cbz')
    if not is_a(word, SVC): continue
    if code[i - 1:i + 2:2] != (DMB, DMB): failed = True; print(f'  FAILED: svc at {start + 4 * i:#x} without its two dmb ish')
    if i in targets: failed = True; print(f'  FAILED: a jump to the svc at {start + 4 * i:#x}, past its dmb ish')
sys.exit(failed)
