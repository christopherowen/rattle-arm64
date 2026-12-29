# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0

"""Finds what is dead, takes it out, and gives the locals that stay new numbers.

`src/Clone.antt` and `src/Names.antt` do the same with proofs, once they are told which locals stay.
"""

import collections

from mir import DESTINATION, inner, reads, renamed, walk, with_bodies

PURE_INTRINSICS = {
    "M.wide", "M.funnel_shl", "M.funnel_shr", "M.Intrinsic.select", "M.repeat", "M.transmute",
    "M.offset", "M.distance", "M.addr", "M.with_addr",
}
IMPURE = {"M.size_from", "M.align_from", "M.is_same", "M.thread_local_pointer"}
IMPURE_VECTOR = {"M.masked_store", "M.scatter"}


def head(t):
    return t if isinstance(t, str) else t[0]


def is_pure(rvalue):
    """Whether it only gives a value."""
    if rvalue[0] == "M.intrinsic":
        return head(rvalue[1]) in PURE_INTRINSICS
    if rvalue[0] == "M.function_pointer":
        return rvalue[1][0] == "M.function"
    return rvalue[0] not in IMPURE


def may_drop(s):
    """Whether a statement does nothing but assign its local."""
    if s[0] == "M.vector":
        return head(s[2]) not in IMPURE_VECTOR
    return s[0] == "M.assign" and is_pure(s[2])


def assigns(s):
    return s[0] in DESTINATION or s[0] == "M.with_storage"


def read_by(s):
    """The locals that a statement reads itself, not in its bodies."""
    if s[0] in ("M.cond", "M.switch", "M.return"):
        return [s[1][1]] if s[1][0] == "M.copy" else []
    return [] if inner(s) else reads(s)


def passed_on(body):
    """Each statement whose local the next one copies to another, with the next one."""
    for s, after in zip(body, body[1:]):
        if s[0] in ("M.assign", "M.call", "M.vector") and after[0] == "M.assign":
            if after[2] == ("M.operand", ("M.copy", s[1])):
                yield s, after


class Sweep:
    def __init__(self, function):
        self.function = function
        self.reads = collections.Counter()

    def run(self):
        """Sweeps the function, and says of each variable whether it stays."""
        function = self.function
        before = function.body
        body = before
        while True:
            dead = self.dead(body)
            body, asks_less = self.dropped(body, dead)
            if not asks_less:
                break
        dead |= self.passing(before, dead)
        body = self.swept(before, dead)
        stays = [x not in dead for x in range(len(function.types))]
        assert all(stays[:function.parameters])
        names = {}
        for x in range(len(stays)):
            if stays[x]:
                names[x] = len(names)

        def operand(a):
            return ("M.copy", names[a[1]]) if a[0] == "M.copy" else a

        function.types = [function.types[x] for x in names]
        function.body = renamed(body, operand, lambda i: i, names.get)
        return stays[function.parameters:]

    def dead(self, body):
        """The locals that nothing live reads, and that only statements that may go assign."""
        needs = collections.defaultdict(list)
        live = set(range(self.function.parameters))
        todo = list(live)
        self.reads.clear()

        def see(locals_):
            for x in locals_:
                if x not in live:
                    live.add(x)
                    todo.append(x)

        for s in walk(body):
            if may_drop(s):
                needs[s[1]].append(reads(s[2]))
                continue
            self.reads.update(read_by(s))
            see(read_by(s) + ([s[1]] if assigns(s) else []))
        while todo:
            for locals_ in needs.pop(todo.pop(), ()):
                self.reads.update(locals_)
                see(locals_)
        return set(range(len(self.function.types))) - live

    def dropped(self, body, dead):
        """The body without what is dead, and whether a branch went.

        What it asked may be dead now.
        """
        out = []
        asks_less = False
        for s in body:
            if may_drop(s) and s[1] in dead:
                continue
            if inner(s):
                new = [self.dropped(b, dead) for b in inner(s)]
                bodies = [b for b, _ in new]
                asks_less |= any(less for _, less in new)
                if s[0] in ("M.cond", "M.switch") and not any(bodies):
                    asks_less = True
                    continue
                s = with_bodies(s, bodies)
            out.append(s)
        return out, asks_less

    def fits(self, s, after):
        """Whether a value may go to the next statement's local at once."""
        types = self.function.types
        return s[0] == "M.assign" or types[s[1]] == types[after[1]]

    def passing(self, body, dead):
        """The locals that only pass a value on: whatever assigns one stands before its only use."""
        found = collections.Counter()
        others = collections.Counter()
        to = collections.defaultdict(set)
        for b in [body] + [b for s in walk(body) for b in inner(s)]:
            for s, after in passed_on(b):
                x, y = s[1], after[1]
                is_variable = x >= self.function.parameters
                if is_variable and y not in dead and x != y and self.fits(s, after):
                    found[x] += 1
                    to[x].add(y)
                    others[x] -= not may_drop(s)
        for s in walk(body):
            if assigns(s) and not may_drop(s):
                others[s[1]] += 1
        passing = {x for x in found if found[x] == self.reads[x] and others[x] == 0}
        for x in sorted(passing):
            if x in passing:
                passing -= to[x]
        return passing

    def swept(self, body, dead):
        """The body without what is dead, and with each value that is passed on where it goes."""
        out = []
        i = 0
        while i < len(body):
            s = body[i]
            i += 1
            pair = next(passed_on(body[i - 1:i + 1]), None)
            if pair and s[1] in dead and pair[1][1] not in dead and self.fits(*pair):
                out.append((s[0], pair[1][1], *s[2:]))
                i += 1
                continue
            if s[0] in ("M.assign", "M.vector") and s[1] in dead:
                assert may_drop(s)
                continue
            if inner(s):
                bodies = [self.swept(b, dead) for b in inner(s)]
                if s[0] in ("M.cond", "M.switch") and not any(bodies):
                    continue
                s = with_bodies(s, bodies)
            out.append(s)
        return out
