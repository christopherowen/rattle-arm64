#!/usr/bin/env python3
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0
"""Runs `blocks` of programs/Moves.antt, and compares each buffer that it prints with what a copy or a fill leaves.

usage: check_moves.py COMMAND...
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

def expected():
    """What each case is, and what the buffer has after it."""
    for size, count, overlaps in [(size, 1, OVERLAPS) for size in MOVES] + [(*fill, []) for fill in FILLS]:
        for before, pairs in (BLANK, DISTANCES), (NUMBERS, overlaps):
            for to, start in pairs:
                moved = NUMBERS[start:start + size] * count
                where = 'the numbers' if before is BLANK else 'the same buffer'
                yield (f'{count} times {size} bytes from {start} of {where} to {to}',
                       before[:to] + moved + before[to + len(moved):])

done = subprocess.run(sys.argv[1:], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
found = [done.stdout[at:at + ROOM] for at in range(0, len(done.stdout), ROOM)]
cases = list(expected())
wrong = [(name, next((i for i, (a, b) in enumerate(zip(it, wanted)) if a != b), len(it)))
         for (name, wanted), it in zip(cases, found) if it != wanted]
for name, at in wrong[:20]:
    print(f'blocks: {name}: byte {at} is wrong')
if done.returncode or wrong or len(found) != len(cases):
    sys.exit(f'blocks: FAILED with status {done.returncode}: {len(wrong)} wrong of {len(found)}, and {len(cases)} are expected')
print(f'blocks: ok, status 0, {len(cases)} cases')
