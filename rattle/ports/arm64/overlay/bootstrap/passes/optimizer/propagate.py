# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0

"""Uses what is known of a function's locals: copies, constants, the fields of what was built, and
where a pointer points.

`src/Walk.antt` and `src/Propagator.antt` do the same with proofs. So this has to follow them step
by step: if a function comes out in another way here, AnTT refuses its evidence.
"""

from mir import DESTINATION, ENDS, reads, rebuild, walk

UNIT = ("M.constant", "M.unit", 0)


def copied(a):
    """The local that an operand copies, if it does."""
    return a[1] if a[0] == "M.copy" else None


def constant(ty, n):
    return ("M.operand", ("M.constant", ty, n))


def learned(rvalue):
    """What an assignment of this says about its local."""
    if rvalue[0] == "M.operand":
        return [("equals", rvalue[1])]
    if rvalue[0] == "M.address_of":
        return [("points", rvalue[1])]
    if rvalue[0] == "M.construct":
        _, _, variant, fields = rvalue
        return [("variant", variant)] + [("field", variant, i, a) for i, a in enumerate(fields)]
    return []


def named(fact):
    """The locals that a fact is about, beside its own."""
    if fact[0] == "variant":
        return []
    return reads(fact[1]) if fact[0] == "points" else reads(("M.operand", fact[-1]))


class Propagation:
    """Propagates through one function.

    `facts` has what is known of each local, with the time when it was learned, and `last` the time
    when each was assigned. A fact holds until its local or one that it names is assigned.
    """

    def __init__(self, program, function):
        self.program = program
        self.function = function
        self.time = 0
        self.last = {}
        self.facts = {}
        self.targets = {}

    def run(self):
        self.function.body, _ = self.body(self.function.body)

    # ## Facts

    def known(self, x, kind):
        """A local's facts of one kind that still hold."""
        for time, fact in self.facts.get(x, ()):
            if fact[0] == kind and all(self.last.get(y, 0) <= time for y in [x] + named(fact)):
                yield fact

    def assign(self, x, facts=()):
        self.time += 1
        self.last[x] = self.time
        self.facts[x] = [(self.time, fact) for fact in facts if x not in named(fact)]

    def forget(self, bodies):
        """These bodies may have run."""
        self.time += 1
        for body in bodies:
            if id(body) not in self.targets:
                assigned = {s[1] for s in walk(body)
                            if s[0] in DESTINATION or s[0] == "M.with_storage"}
                self.targets[id(body)] = assigned, body
            for x in self.targets[id(body)][0]:
                self.last[x] = self.time

    def saved(self):
        return self.last.copy(), self.facts.copy()

    def restore(self, state):
        self.last, self.facts = state[0].copy(), state[1].copy()

    # ## Expressions

    def concrete(self, ty):
        return self.program.concrete(ty, self.function.terms)

    def operand(self, a):
        """What the operand is known to equal, or the operand itself."""
        x = copied(a)
        if x is None:
            return a
        for fact in self.known(x, "equals"):
            return fact[1]
        return UNIT if self.function.types[x] == "M.unit" else a

    def replaced(self, t):
        return rebuild(t, self.operand, lambda i: i)

    def type_at(self, place):
        """The concrete type of what is at a place."""
        if place[0] == "M.deref":
            return self.concrete(place[2])
        ty = self.type_at(place[1])
        if place[0] == "M.field_of":
            return self.program.field(ty, place[2], place[3])
        if place[0] == "M.element_of":
            return ty[1] if ty and ty[0] in ("arr", "simd") else None
        return ty

    def composed(self, place):
        """The place, found from what its pointer is known to point to."""
        if place[0] == "M.deref":
            x = copied(place[1])
            for _, target in self.known(x, "points"):
                aligned = "M.unaligned" not in str(target)
                if aligned and self.type_at(target) == self.concrete(place[2]):
                    return target
            return place
        base = self.composed(place[1])
        if place[0] == "M.element_of" and place[2][:2] == ("M.constant", "M.usize"):
            return ("M.field_of", base, 0, place[2][2])
        return (place[0], base, *place[2:])

    def simplified(self, rvalue):
        """The rvalue, or a simpler one with the same value."""
        kind = rvalue[0]
        if kind == "M.extract":
            for fact in self.known(copied(rvalue[1]), "field"):
                if fact[1:3] == rvalue[2:4]:
                    return ("M.operand", fact[3])
        elif kind == "M.variant_of":
            for _, variant in self.known(copied(rvalue[1]), "variant"):
                return constant(("M.int", "M.u32"), variant)
        elif kind in ("M.load", "M.address_of", "M.variant_at"):
            return (kind, self.composed(rvalue[1]))
        elif kind in ("M.size_of", "M.align_of"):
            layout = self.program.layout(self.concrete(rvalue[1]))
            if layout:
                return constant("M.usize", layout[kind == "M.align_of"])
        elif kind == "M.const_value":
            value = self.function.terms[rvalue[1]]
            if value and value[0] == "n" and value[1] < 2 ** 64:
                return constant("M.usize", value[1])
        elif kind == "M.binary":
            return self.binary(rvalue)
        elif kind in ("M.unary", "M.cast", "M.truncating_cast") and copied(rvalue[3]) is None:
            return self.of_constant(rvalue)
        return rvalue

    # The next four say what `RattleMirOptimizer.Folding` says.

    def scalar(self, ty):
        """How many bits an integer type or `bool` has, how many values, and its sign's weight."""
        found = self.concrete(ty)
        if found == ("s", "M.bool"):
            return 1, 2, 0
        match = found and found[0] == "s" and str(found[1])
        if match and match[2] in "ui" and match[3:].isdigit() and int(match[3:]) <= 64:
            width = int(match[3:])
            return width, 2 ** width, 2 ** (width - 1) if match[2] == "i" else 0
        return None

    def of_constant(self, rvalue):
        """A unary operation on a constant, or a cast of one."""
        kind, first, ty, (_, _, n) = rvalue
        new = self.scalar(ty)
        if kind == "M.unary":
            if new and first == "M.not":
                return constant(ty, max(new[1] - 1 - n, 0))
            if new and first == "M.neg":
                return constant(ty, max(new[1] - n, 0) % new[1])
            return rvalue
        old = self.scalar(first)
        if old is None or new is None:
            return rvalue
        _, count, sign = old
        return constant(ty, ((n + sign) % count + 2 ** 64 - sign) % new[1])

    def binary(self, rvalue):
        """An operation on two constants, or one that changes nothing."""
        _, op, ty, a, b = rvalue
        scalar = self.scalar(ty)
        if copied(b) is not None or scalar is None:
            return rvalue
        name, overflow = op if isinstance(op, tuple) else (op, None)
        if copied(a) is None:
            compared = self.compared(name, a[2], b[2], *scalar)
            if compared is not None:
                return constant("M.bool", int(compared))
            value = self.computed(name, overflow, a[2], b[2], *scalar)
            if value is not None and value < scalar[1]:
                return constant(ty, value)
        if overflow in ("M.strict", "M.wrapping"):
            if (name, b[2]) in (("M.add", 0), ("M.sub", 0), ("M.mul", 1)):
                return ("M.operand", a)
        return rvalue

    def compared(self, name, n, m, _, count, sign):
        x, y = (n + sign) % count, (m + sign) % count
        return {"M.eq": x == y, "M.ne": x != y, "M.lt": x < y, "M.le": x <= y, "M.gt": x > y,
                "M.ge": x >= y}.get(name)

    def computed(self, name, overflow, n, m, width, count, sign):
        if name in ("M.add", "M.sub", "M.mul") and overflow in ("M.strict", "M.wrapping"):
            return {"M.add": n + m, "M.sub": n + max(count - m, 0), "M.mul": n * m}[name] % count
        if name == "M.shl" and m < width:
            return n * 2 ** m % count
        if name == "M.shr" and m < width and sign == 0:
            return n // 2 ** m
        if name == "M.div" and overflow == "M.strict" and sign == 0:
            return n // m if m else 0
        if name == "M.rem" and overflow == "M.strict" and sign == 0:
            return n % m if m else n
        return {"M.bit_and": n & m, "M.bit_or": n | m, "M.bit_xor": n ^ m}.get(name)

    # ## Statements

    def body(self, body):
        """The new statements, and whether control goes on after them."""
        out = []
        for s in body:
            new, goes_on = self.statement(s)
            out += new
            if not goes_on:
                return out, False
        return out, True

    def statement(self, s):
        """The same for one statement."""
        kind = s[0]
        if kind == "M.assign":
            value = self.simplified(self.replaced(s[2]))
            if value == ("M.operand", ("M.copy", s[1])):
                return [], True
            self.assign(s[1], learned(value))
            return [(kind, s[1], value)], True
        if kind == "M.store":
            _, place, a = self.replaced(s)
            return [(kind, self.composed(place), a)], True
        if kind in DESTINATION:
            new = self.replaced(s)
            self.assign(s[1])
            return [new], True
        if kind == "M.with_storage":
            self.assign(s[1])
            new, goes_on = self.body(s[3])
            return [(*s[:3], new)], goes_on
        if kind == "M.block":
            before = self.saved()
            new, _ = self.body(s[1])
            self.restore(before)
            self.forget([s[1]])
            return [(kind, new)], True
        if kind == "M.loop":
            self.forget([s[1]])
            new, _ = self.body(s[1])
            return [(kind, new)], False
        if kind == "M.cond":
            a = self.operand(s[1])
            if copied(a) is None:
                return self.body(s[2] if a[2] == 1 else s[3])
            new, goes_on = self.arms(a, [([1], s[2]), ([0], s[3])])
            return [(kind, a, *new)] if any(new) else [], goes_on
        if kind == "M.switch":
            a = self.operand(s[1])
            if copied(a) is None:
                return self.body(next((body for keys, body in s[2] if a[2] in keys), s[3]))
            new, goes_on = self.arms(a, s[2] + [(None, s[3])])
            arms = [(keys, body) for (keys, _), body in zip(s[2], new)]
            return [(kind, a, arms, new[-1])] if any(new) else [], goes_on
        if kind == "M.return":
            return [(kind, self.operand(s[1]))], False
        if kind == "M.label":
            return [], True
        if kind in ENDS:
            return [s], False
        raise ValueError(kind)

    def arms(self, a, arms):
        """The new bodies of the arms, and whether control goes on after any.

        In an arm with one key, the operand is known to equal it.
        """
        ty = self.function.types[a[1]]
        has_keys = ty in ("M.bool", "M.usize", "M.isize") or ty[0] == "M.int"
        before = self.saved()
        new = []
        ends = []
        for keys, body in arms:
            self.restore(before)
            if has_keys and keys is not None and len(keys) == 1:
                self.time += 1
                fact = ("equals", ("M.constant", ty, keys[0]))
                self.facts[a[1]] = [(self.time, fact), *self.facts.get(a[1], ())]
            written, goes_on = self.body(body)
            new.append(written)
            if goes_on:
                ends.append(self.saved())
        if len(ends) == 1:
            self.restore(ends[0])
        else:
            self.restore(before)
            self.forget([body for _, body in arms])
        return new, bool(ends) or not any(new)
