#!/usr/bin/env python3
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0
"""Counts the plain `ldr` and `str` that finished programs have, by the place that they touch.

Only places in the frame that MIR has no address of may have them. All else needs `ldapr`, `ldar`, `stlr`, `swpal`,
`ldaddal` or `casal`, since another thread may reach it. So this follows the addresses that are computed from `sp`
and `x29`, and fails at a plain access through any other, and at an instruction on memory that it doesn't know. How
far `sp` is below `x29` it learns where a function sets both, and it fails at a plain access above `sp` where it
doesn't know that, or that goes past `x29`. It can't see where the locals' homes end in a frame, and takes all that
lies deep enough below `x29` for them. It also fails at an `svc` without a `dmb ish` on both sides, at a `casal`
without a `cbz` to it right before that tests all 64 bits of what it compares, and at a jump past the first `dmb ish`
or the `cbz`. It can't see where `br` and `blr` go, or whether a store through a pointer changes a spilled address.
It is made for what this backend writes, and other code could get past it: it takes `x29` for the frame wherever that
is set, takes it that a call leaves `sp` and `x29` as they were, and that code after a jump, where it sees nothing go
to, has the frame of the function before it. And it doesn't look where the program starts.

usage: plain_accesses.py PROGRAM...
"""
import collections, struct, sys

ORDERED = [(0x3FFFFC00, 0x38BFC000), (0x3FFFFC00, 0x08DFFC00), (0x3FFFFC00, 0x089FFC00),   # ldapr, ldar, stlr
           (0x3FE0FC00, 0x38E08000), (0x3FE0FC00, 0x38E00000), (0x3FE0FC00, 0x08E0FC00)]  # swpal, ldaddal, casal
CASAL = ORDERED[-1]
SCALED, UNDER = (0x3F000000, 0x39000000), (0x3F200C00, 0x38000000)                        # ldr and str, ldur and stur
SPILL, RELOAD = (0xFFE00FE0, 0xF80003E0), (0xFFE00FE0, 0xF84003E0)                        # x0 to x30, through sp
ADD_IMM, SUB_IMM, SUB = (0xFF800000, 0x91000000), (0xFF800000, 0xD1000000), (0xFFE0FC00, 0xCB000000)
JUMPS = [(0xFC000000, 0x14000000), (0xFFFFFC1F, 0xD61F0000), (0xFFFFFC1F, 0xD65F0000)]    # b, br, ret
CALLS = [(0xFC000000, 0x94000000), (0xFFFFFC1F, 0xD63F0000)]                              # bl, blr
MOVZ, MOVK, ARGUMENT = (0xFF800000, 0xD2800000), (0xFF800000, 0xF2800000), (0xFFC003FF, 0xF90003F1)  # the last is str x17
LINKS, UNLINKS = (0xF81F023D, 0xF81F823E), (0xF94003BD, 0xF94007BE)                       # x29 and x30, at x17 and from x29
SET_FP, SET_SP = 0xD100423D, 0x9100021F                                                   # sub x29, x17, #16; add sp, x16, #0
SVC, DMB = (0xFFE0001F, 0xD4000001), 0xD5033BBF
CBZ_NEXT = 0xB4000020                                                                     # of x0, to the next instruction
FP, SP = 29, 31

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

def computed(word, known):
    """What the result is: `(x29, n)` for `x29 - n`, `(sp, n)` for `sp - n`, `(0, n)` for a number, or None for all else."""
    rn, imm = word >> 5 & 31, (word >> 10 & 4095) << 12 * (word >> 22 & 1)
    half, at = word >> 5 & 0xFFFF, 16 * (word >> 21 & 3)
    before, taken = known.get(word & 31), known.get(word >> 16 & 31)
    if is_a(word, MOVZ): return 0, half << at
    if is_a(word, MOVK) and before and before[0] == 0: return 0, before[1] & ~(0xFFFF << at) | half << at
    if is_a(word, SUB_IMM) and rn == FP: return FP, imm
    if is_a(word, SUB) and rn == FP and taken and taken[0] == 0: return FP, taken[1]
    if is_a(word, SUB) and known.get(rn) == (SP, 0) and taken and taken[0] == 0: return SP, taken[1]
    if is_a(word, ADD_IMM) and rn == SP and imm == 0: return SP, 0

def meet(a, b): return dict(a.items() & b.items())

def reach(word):
    """The size of a plain access, and its distance from its register."""
    size = 1 << (word >> 30)
    if is_a(word, UNDER): return size, (word >> 12 & 511) - (word >> 11 & 512)
    return size, (word >> 10 & 4095) * size

def place(word, known):
    """What a plain access touches, or None if another thread may reach it."""
    if not is_a(word, UNDER, SCALED): return None
    rn, (size, distance) = word >> 5 & 31, reach(word)
    if rn == SP and distance + size <= 0: return 'words below sp'
    if rn == SP and is_a(word, ARGUMENT): return 'arguments on the stack'
    if word in LINKS and known.get(17) == (SP, 0) or word in UNLINKS: return 'saved x29 and x30'
    if rn == SP: base, depth = (FP, known['frame']) if 'frame' in known and distance >= 0 else (None, 0)
    else: base, depth = (FP, 0) if rn == FP else known.get(rn) or (None, 0)
    depth = (depth - distance) % (1 << 64)
    if base != FP or not size <= depth < 1 << 48: return None
    return "locals' homes" if depth > 64 else 'slots below x29'

def places(code):
    """Each access that isn't ordered, with its place."""
    arriving = {}  # what `computed` says of registers and spilled words, and `x29 - sp`, where a jump goes to
    while True:    # until what a loop's end knows changes nothing at its start
        found, before, known, own = [], dict(arriving), {}, None  # `known` is None after a jump, `own` what the last frame has
        for i, word in enumerate(code):
            if i in arriving: known = arriving[i] if known is None else meet(known, arriving[i])
            elif known is None and own is not None: known = {'frame': own}  # after a jump, and nothing is seen to go here
            known = dict(known or {})
            if is_a(word, (0x0A000000, 0x08000000)) and not is_a(word, *ORDERED): found.append((i, place(word, known)))
            rd, rn, (size, distance) = word & 31, word >> 5 & 31, reach(word)
            slot = 'sp', distance
            if is_a(word, UNDER, SCALED) and not word >> 22 & 3 and (rn == SP or known.get(rn) == (SP, 0)):
                for of in [of for of in known if type(of) is tuple and of[1] < distance + size and distance < of[1] + 8]:
                    del known[of]  # A store changes each spilled word that it touches.
            if is_a(word, CALLS[0]): arriving[target(i, word)] = {}
            if is_a(word, *CALLS, SVC): known = {'frame': known['frame']} if 'frame' in known else {}
            elif word == SET_FP and code[i - 2:i] == LINKS and known.get(17) == (SP, 0) and (known.get(16) or (0,))[0] == SP:
                known = {'new frame': known[16][1] - 16}
            elif word == SET_SP and code[i - 1] == SET_FP and 'new frame' in known:
                own = known['new frame']; known = {'frame': own}
            elif is_a(word, ADD_IMM, SUB_IMM) and rd in (FP, SP):
                known = {}
                if rn != FP: own = None  # not where a function returns
            elif (to := target(i, word)) is not None: arriving[to] = meet(known, arriving.get(to, known))
            elif is_a(word, SPILL): known[slot] = known.get(rd)
            elif is_a(word, RELOAD): known[rd] = known.get(slot)
            elif is_a(word, CASAL): known[word >> 16 & 31] = None
            else: known[rd] = computed(word, known)
            if is_a(word, *JUMPS): known = None
        if arriving == before: return found

failed = False
for path in sys.argv[1:]:
    code, start = code_of(path)
    found = places(code)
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
