# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0

"""Where the fields of a struct or enum lie, as `RattleLanguage.Layout` says.

A niche is a tuple of its start, size, first number and how many numbers it has.
"""


def number(z):
    """The value of a quoted integer."""
    return z[1] if z[0] == "pos" else -z[1] - 1


def up(n, a):
    """The next multiple of `a` from `n` on."""
    return n + (a - n % a) % a


def last_best(score, items):
    """The last of the items with the highest score."""
    best = None
    for it in items:
        if best is None or score(it) >= score(best):
            best = it
    return best


def slots(order, start, extents):
    """The offset and the layout of each field, for fields in this order from `start` on."""
    out = [None] * len(extents)
    at = start
    for i in order or range(len(extents)):
        at = up(at, extents[i][1])
        out[i] = (at, extents[i])
        at += extents[i][0]
    return out


def ends(fields):
    """Where the last of the fields ends."""
    return max([o + e[0] for o, e in fields], default=0)


def best_niche(size, niches):
    """The largest niche, and of equal ones the one nearest to an end."""
    most = max([n[3] for n in niches], default=0)
    equal = [n for n in niches if n[3] >= max(1, most)]
    first = last_best(lambda n: size - n[0], equal)
    if first is None:
        return (0, 0, 0, 0)
    last = last_best(lambda n: n[0], equal)
    return last if 0 < first[0] and size - (first[0] + first[1]) < last[0] else first


def arrange(repr_, variants):
    """The size, alignment, whether there are values, and the niche of a type.

    It has these variants, each a list of its fields' layouts.
    """
    cases = []
    for i, extents in enumerate(variants):
        order = repr_["orders"][i] if i < len(repr_["orders"]) else []
        fields = slots(order, 0, extents)
        align = max([1, repr_["align"]] + [e[1] for e in extents])
        size = up(ends(fields), align)
        disc = number(repr_["discriminants"][i]) if i < len(repr_["discriminants"]) else i
        niche = best_niche(size, [(o + e[3][0], *e[3][1:]) for o, e in fields])
        cases.append({"index": i, "disc": disc, "order": order, "extents": extents, "size": size,
                      "align": align, "niche": niche})

    def takes_no_room(e):
        return e[0] == 0 and e[1] == 1

    def empty(c):
        return any(not e[2] for e in c["extents"])

    present = [c for c in cases if not (empty(c) and all(map(takes_no_room, c["extents"])))]
    whole = max([1] + [c["align"] for c in cases])
    live = [c["disc"] for c in cases if not empty(c)]
    inhabited = not all(map(empty, cases))
    if repr_["tag"] != "none":
        t = repr_["tag"][1]
        size, align, niche = in_front(cases, live, whole, int(t[3:]) // 8)
        return (size, align, inhabited, niche)
    if len(present) <= 1:
        return (up(max([c["size"] for c in cases], default=0), whole), whole, inhabited,
                present[0]["niche"] if present else (0, 0, 0, 0))

    def fits(n):
        low = max([-d for d in live if d < 0], default=0)
        limit = 256 ** n // (1 if low == 0 else 2)
        return low <= limit and max([d for d in live if d > 0], default=0) < limit

    def first_field(c):
        for i in c["order"] or range(len(c["extents"])):
            if not takes_no_room(c["extents"][i]):
                return c["extents"][i]
        return None

    room = min([32] + [first_field(c)[1] for c in cases if first_field(c)])
    narrow = min([8] + [n for n in (1, 2, 4) if fits(n)])
    plain = in_front(cases, live, whole, max(narrow, min(room, 8)) if room <= 16 else narrow)
    host = last_best(lambda c: c["size"], cases)
    gap = host["niche"]
    guests = [c["index"] for c in present if c is not host]
    lowest = min([len(cases)] + guests)
    wanted = max(guests, default=0) + 1 - lowest
    left = gap[3] - wanted
    size = up(host["size"], whole)

    def end(c):
        fits_before = c is host or c["size"] <= gap[0]
        return c["size"] + (0 if fits_before else up(gap[0] + gap[1], c["align"]))

    if wanted <= gap[3] and all(end(c) <= size for c in cases):
        niche = (gap[0], gap[1], gap[2] + (0 if at_end(gap, wanted) else wanted), left)
        if size < plain[0] or (size == plain[0] and plain[2][3] < left):
            return (size, whole, inhabited, niche)
    return (plain[0], plain[1], inhabited, plain[2])


def in_front(cases, live, whole, size):
    """The layout with a tag of this size in front of the fields."""
    align = max(min(size, 16), whole)
    last = max([ends(slots(c["order"], size, c["extents"])) for c in cases], default=0)
    count = 256 ** size
    used = [d % count for d in live]
    greatest = max(used, default=0)

    def steps(a, b):
        return (b + count - a - 1) % count

    best = last_best(lambda it: it[1] * count + steps(it[0], greatest),
                     [(n, min([count] + [steps(n, m) for m in used])) for n in used])
    gap = ((best[0] + 1) % count, best[1]) if best else (1, count - 1)
    return (up(max(size, last), align), align, (0, size) + gap)


def at_end(gap, wanted):
    """Whether an enum takes its tag's numbers from the niche's end."""
    count = 256 ** gap[1]
    first = (gap[2] + gap[3]) % count
    last = (gap[2] + count - 1) % count

    def near(n):
        return min(n % count, count - n % count)

    if wanted == 1 and not (first == 0 and last == 1):
        return near(gap[2] + gap[3] - 1) <= near(gap[2])
    if first > last:
        return False
    return wanted <= first if first + last < count else count < last + wanted
