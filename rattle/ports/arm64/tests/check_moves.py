#!/usr/bin/env python3
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0
"""Runs `blocks` of programs/Moves.antt or `known` of programs/Known.antt, and compares each buffer that it prints with
what the copies, fills and stores leave there.

usage: check_moves.py NAME COMMAND...
"""
import subprocess, sys

ROOM = 640
NUMBERS = bytes(i % 251 for i in range(ROOM))
BLANK = b'\xee' * ROOM

# These are the lists of Moves.antt, in its order. A fill has the size of its element and the count.
MOVES = [63, 64, 65, 71, 72, 79, 127, 128, 129, 191, 192, 193, 255, 256, 257]
FILLS = [
    (1, 1), (1, 7), (1, 8), (1, 63), (1, 64), (1, 65), (1, 127), (1, 128), (1, 129), (1, 200),
    (2, 31), (2, 32), (2, 33), (4, 17), (8, 1), (8, 2), (8, 8), (8, 9), (8, 10), (8, 16), (8, 17), (8, 18), (8, 25),
    (24, 3), (56, 4), (64, 2), (64, 3), (72, 2), (72, 3), (136, 2), (5, 13), (8, 9), (63, 2), (65, 3),
]
DISTANCES = [(0, 0), (8, 16), (1, 0), (0, 1), (4, 4), (7, 3)]
OVERLAPS = [(0, 0), (0, 8), (8, 0), (0, 64), (64, 0), (3, 0), (0, 3), (5, 5)]

# These are the lists of Known.antt: by its alignment, how many of an integer a copy moves. Then what a store puts there,
# the sizes of the tags, and what the last function leaves in two words.
COPIES = {
    1: [1, 2, 3, 8, 9, 17, 33], 2: [1, 2, 3, 4, 5, 8, 15, 16, 17, 31, 32, 33], 4: [1, 2, 3, 4, 7, 8, 9, 15, 16, 17],
    8: [1, 2, 3, 4, 7, 8, 9, 16, 17, 25], 16: [1, 2, 3, 4, 5, 8],
}
STORED = {1: 0xf1, 2: 0xf1e2, 4: 0xf1e2d3c4, 8: 0xf1e2d3c4b5a69788, 16: 0xf1e2d3c4b5a69788796a5b4c3d2e1f10}
TAGS = [2, 4, 8]
NULL = bytes([0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0])

def tried(name, distances, overlaps, moved):
    """What each case of a function is, and what the buffer has after it. `moved` is what it writes, by where it reads."""
    for before, pairs in (BLANK, distances), (NUMBERS, overlaps):
        for to, start in pairs:
            new = moved(start)
            where = 'the numbers' if before is BLANK else 'the same buffer'
            yield f'{name} from {start} of {where} to {to}', before[:to] + new + before[to + len(new):]

def blocks():
    for size, count, overlaps in [(size, 1, OVERLAPS) for size in MOVES] + [(*fill, []) for fill in FILLS]:
        yield from tried(f'{count} times {size} bytes', DISTANCES, overlaps, lambda start: NUMBERS[start:start + size] * count)

def known():
    def by(align, name, moved):
        distances = [(0, 0), (align, 0), (0, align), (3 * align, 5 * align), (5 * align, 2 * align)]
        return tried(name, distances, distances, moved)
    for align, counts in COPIES.items():
        for count in counts:
            yield from by(align, f'{count} of {align} bytes', lambda start: NUMBERS[start:start + align * count])
    for size, bits in STORED.items():
        yield from by(size, f'a constant of {size} bytes', lambda start: bits.to_bytes(size, 'little'))
    for size in TAGS:
        yield from by(size, f'a tag of {size} bytes', lambda start: [0, 1, 2, 5].index(start // size).to_bytes(4, 'little'))
    yield from by(8, 'the tag in a pointer', lambda start: NULL)

name = sys.argv[1]
done = subprocess.run(sys.argv[2:], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
found = [done.stdout[at:at + ROOM] for at in range(0, len(done.stdout), ROOM)]
cases = list({'blocks': blocks, 'known': known}[name]())
wrong = [(case, next((i for i, (a, b) in enumerate(zip(it, wanted)) if a != b), len(it)))
         for (case, wanted), it in zip(cases, found) if it != wanted]
for case, at in wrong[:20]:
    print(f'{name}: {case}: byte {at} is wrong')
if done.returncode or wrong or len(found) != len(cases):
    sys.exit(f'{name}: FAILED with status {done.returncode}: {len(wrong)} wrong of {len(found)}, and {len(cases)} are expected')
print(f'{name}: ok, status 0, {len(cases)} cases')
