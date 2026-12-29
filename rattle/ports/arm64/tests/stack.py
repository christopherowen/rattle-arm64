#!/usr/bin/env python3
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0

"""stack.py WORK PROGRAM [NAMES]: how much stack a program can need, from its machine code.

WORK is the folder in which recheck.sh or assemble.sh made PROGRAM: its `Entries*` say where each function lies. NAMES has a line
with an id and a name for each function that should have one in the lists. It prints

- the largest frames, with the 16 bytes for x29 and x30;
- the deepest chain of calls from each function that no other calls, such as `main` and what threads start with. A function that can
  call itself counts for one round;
- how many bytes one more round takes, for each set of functions that can call themselves.

The theorems let a process end when its stack runs out, so they don't say whether it's large enough. This is no part of the proof. It
reads what a function's first instructions do, and follows a call through a register only if the address is a number right there. It
says which functions have others. The port's own routines, such as system calls, need no more than `reserve` in `Runtime.antt`, which
each function leaves free."""
import pathlib
import re
import struct
import sys

work, program = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]).read_bytes()
names = dict(line.split(" ", 1) for line in open(sys.argv[3]).read().splitlines()) if len(sys.argv) > 3 else {}

at, count = struct.unpack_from("<Q", program, 32)[0], struct.unpack_from("<H", program, 56)[0]
segments = [struct.unpack_from("<IIQQQQ", program, at + 56 * i) for i in range(count)]
[(offset, base, size)] = [(offset, start, size) for kind, rights, offset, start, _, size in segments if kind == 1 and rights & 1]
code = struct.unpack_from(f"<{size // 4}I", program, offset)

items, routines = {}, set()
for path in work.glob("Entries*"):
    if not re.fullmatch(r"Entries\d+", path.name):
        continue
    text = path.read_text()
    routines.update(0x400000 + int(place) for place in re.findall(r"\(at \(routine_item (?:\([^()]*\)|[^()]*)\) (\d+)\)", text))
    for found in re.finditer(r"\(at \(function_item ", text):
        depth, to = 1, found.end()
        while depth:
            depth += {"(": 1, ")": -1}.get(text[to], 0)
            to += 1
        place = re.match(r" (\d+)\)", text[to:])
        items[0x400000 + int(place[1])] = text[found.end():to - 1]
starts = sorted(items)
assert starts and all(base <= start < base + size for start in starts), "WORK isn't where this program was made"


def name(start):
    it = items[start].removeprefix("(callee ").removesuffix(")").replace(" C.no_args", "")
    return re.sub(r"\d{6,}", lambda n: names.get(n[0], n[0]), it)[:100]


def reads(start, end):
    """A function's frame, the functions that it calls, and how many of its calls go to a place that isn't known here."""
    frame, calls, unknown, value = None, set(), 0, {}
    for i in range((start - base) // 4, (end - base) // 4):
        word = code[i]
        to = word & 31
        if word & 0xFF800000 == 0xD2800000:  # movz
            value[to] = (word >> 5 & 0xFFFF) << 16 * (word >> 21 & 3)
        elif word & 0xFF800000 == 0xF2800000:  # movk
            value[to] = value.get(to, 0) | (word >> 5 & 0xFFFF) << 16 * (word >> 21 & 3)
        elif frame is None and word & 0xFF8003FF == 0xD10003F0:  # sub x16, sp, #n
            frame = (word >> 10 & 4095) << 12 * (word >> 22 & 1)
        elif frame is None and word == 0xCB100230:  # sub x16, x17, x16
            frame = value[16]
        elif word & 0xFC000000 == 0x94000000:  # bl
            far = word & 0x3FFFFFF
            calls.add(base + 4 * (i + far - (far >> 25 << 26)))
        elif word & 0xFFFFFC1F == 0xD63F0000:  # blr
            target = value.get(word >> 5 & 31)
            if target in items:
                calls.add(target)
            elif target not in routines:
                unknown += 1
            value = {}
    return frame, calls & items.keys(), unknown


found = {start: reads(start, end) for start, end in zip(starts, starts[1:] + [base + size])}
unseen = [start for start, (frame, _, _) in found.items() if frame is None]
frames = {start: frame or 0 for start, (frame, _, _) in found.items()}
calls = {start: called for start, (_, called, _) in found.items()}

print(f"{len(frames)} functions, {len(unseen)} of them with a frame that this can't tell;",
      "calls that this can't follow:", ", ".join(f"{unknown} in {name(start)}" for start, (_, _, unknown) in found.items() if unknown) or "none")
print("\nThe largest frames:")
for start in sorted(frames, key=lambda s: -frames[s])[:20]:
    print(f"{frames[start]:11,}  {name(start)}")

# Tarjan's algorithm: `group[f]` has the functions that call each other with f, and groups are made after those that they call.
index, low, stack, group, order = {}, {}, [], {}, []
for root in calls:
    if root in index:
        continue
    index[root] = low[root] = len(index)
    stack.append(root)
    path = [(root, iter(calls[root]))]
    while path:
        here, rest = path[-1]
        for other in rest:
            if other not in index:
                index[other] = low[other] = len(index)
                stack.append(other)
                path.append((other, iter(calls[other])))
                break
            if other not in group:
                low[here] = min(low[here], index[other])
        else:
            path.pop()
            if path:
                low[path[-1][0]] = min(low[path[-1][0]], low[here])
            if low[here] == index[here]:
                cut = stack.index(here)
                order.append(tuple(stack[cut:]))
                del stack[cut:]
                group.update((one, order[-1]) for one in order[-1])

deepest = {}
for own in order:
    below = max((deepest[group[other]] for one in own for other in calls[one] if group[other] != own), default=(0, ()))
    deepest[own] = (below[0] + sum(frames[one] for one in own), (own, *below[1]))

called = {other for one in calls for other in calls[one] if other != one}
print("\nThe deepest chains, from what no other function calls:")
for start in sorted(calls.keys() - called, key=lambda s: -deepest[group[s]][0])[:8]:
    total, chain = deepest[group[start]]
    print(f"{total:11,}  {name(start)}")
    for own in chain:
        most = max(own, key=frames.get)
        if sum(frames[one] for one in own) >= 4096:
            print(f"{'':13}{sum(frames[one] for one in own):9,}  {name(most)}" + (f" and {len(own) - 1} more" if len(own) > 1 else ""))

print("\nOne more round of what can call itself:")
rounds = [own for own in order if len(own) > 1 or own[0] in calls[own[0]]]
for own in sorted(rounds, key=lambda own: -sum(frames[one] for one in own))[:20]:
    print(f"{sum(frames[one] for one in own):11,}  " + ", ".join(name(one) for one in sorted(own, key=lambda one: -frames[one])[:4])
          + (f" and {len(own) - 4} more" if len(own) > 4 else ""))
