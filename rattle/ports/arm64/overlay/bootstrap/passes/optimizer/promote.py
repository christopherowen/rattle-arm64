# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0

"""Keeps variables in locals, if their addresses are used for nothing but to load, store and test
whole fields.

A variable's storage stays, so no other address changes. `src/Promoted.antt` makes the same code,
from a list that says which variables, and which of their fields are kept by themselves.
"""

from mir import DESTINATION, inner, reads, walk, with_bodies

MOST = 32  # Nothing is kept in more locals than this.


class Kept:
    """A value that is kept in a local, or each field by itself."""

    def __init__(self, ty):
        self.type = ty
        self.fields = None
        self.local = None
        self.helper = None  # Where code has this value for a moment, if it is a field.

    def count(self):
        """How many locals keep it."""
        return 1 if self.fields is None else sum(field.count() for field in self.fields)


def path_of(place):
    """The local that a place starts from, the fields on the way, and the type there."""
    steps = []
    while place[0] == "M.field_of":
        steps.append(place[2:])
        place = place[1]
    if place[0] != "M.deref" or place[1][0] != "M.copy":
        return None, (), None
    return place[1][1], steps[::-1], place[2]


def accessed(s):
    """The place that a statement loads, tests or stores to."""
    if s[0] == "M.store":
        return s[1]
    if s[0] == "M.assign" and s[2][0] in ("M.load", "M.variant_at"):
        return s[2][1]
    return None


def copy(target, source):
    return ("M.assign", target, ("M.operand", ("M.copy", source)))


class Promotion:
    """Keeps what it can of one function's variables in locals."""

    def __init__(self, program, function):
        self.program = program
        self.function = function
        self.kept = {}

    def run(self):
        """Whether it kept any. Then the hint for it is in `function.steps`."""
        self.kept = self.variables()
        used = set()
        for s in walk(self.function.body):
            place = accessed(s)
            if place is None:
                continue
            x, steps, _ = path_of(place)
            used.add(x)
            if x in self.kept and not self.reach(self.kept[x], steps):
                del self.kept[x]
        for x in list(self.kept):
            if x not in used or not self.fill(self.kept[x]) or self.kept[x].count() > MOST:
                del self.kept[x]
        if not self.kept:
            return False
        before = len(self.function.types)
        for it in self.kept.values():
            self.number(it)
        helpers = len(self.function.types)
        for it in self.kept.values():
            self.number_helpers(it)
        self.function.body = self.body(self.function.body)
        variables = [(x, it.type, self.shape(it)) for x, it in self.kept.items()]
        self.function.steps.append(("keeps", helpers, self.function.types[before:], variables))
        return True

    # ## Which variables

    def concrete(self, ty):
        return self.program.concrete(ty, self.function.terms)

    def variables(self):
        """Each variable whose address is used for nothing else, and its type."""
        types = {}
        others = set()

        def see(body, inside):
            for s in body:
                if s[0] == "M.with_storage":
                    ty = self.concrete(s[2])
                    if ty is None or s[1] in inside or types.setdefault(s[1], ty) != ty:
                        others.add(s[1])
                    see(s[3], inside | {s[1]})
                    continue
                place = accessed(s)
                used = reads(s) if not inner(s) or place else []
                if s[0] in ("M.cond", "M.switch") and s[1][0] == "M.copy":
                    used = [s[1][1]]
                if place:
                    x, _, ty = path_of(place)
                    if x in inside and self.concrete(ty) == types[x]:
                        used.remove(x)
                if s[0] in DESTINATION:
                    used = [*used, s[1]]
                others.update(used)
                for body_ in inner(s):
                    see(body_, inside)

        see(self.function.body, frozenset())
        return {x: Kept(ty) for x, ty in types.items() if x not in others}

    def split(self, it):
        """Keeps each field by itself. Whether that can be done."""
        if it.fields is None:
            is_struct = it.type[0] == "inst" and it.type[1] in self.program.types
            if is_struct and self.program.types[it.type[1]]["repr"]["valid"] != "none":
                return False
            if not is_struct and it.type[0] != "arr":
                return False
            variants = self.program.variants_of(it.type)
            if variants is None or len(variants) != 1 or None in variants[0]:
                return False
            it.fields = [Kept(ty) for ty in variants[0]]
        return True

    def reach(self, it, steps):
        """Splits it so that a local, or some, keep just what is at the end of these steps."""
        for variant, index in steps:
            if not self.split(it) or variant != 0 or index >= len(it.fields):
                return False
            it = it.fields[index]
            if it.count() > MOST:
                return False
        return True

    def is_blank(self, ty):
        """Whether a load from fresh storage gives a value of this type."""
        if ty[0] == "mu" or ty == ("s", "M.unit"):
            return True
        if ty[0] not in ("inst", "arr", "simd"):
            return False
        variants = self.program.variants_of(ty)
        return bool(variants) and len(variants) == 1 and all(map(self.is_blank, variants[0]))

    def fill(self, it):
        """Splits what is loaded from fresh storage, but isn't a single constant."""
        if it.fields is None and it.type[0] in ("inst", "arr") and self.is_blank(it.type):
            if len(self.program.variants_of(it.type)[0]) > MOST or not self.split(it):
                return False
        return all(map(self.fill, it.fields or []))

    # ## Its locals

    def local(self, ty):
        self.function.types.append(("M.generic", self.function.term(ty)))
        return len(self.function.types) - 1

    def number(self, it):
        if it.fields is None:
            it.local = self.local(it.type)
        for field in it.fields or []:
            self.number(field)

    def number_helpers(self, it):
        for field in it.fields or []:
            field.helper = self.local(field.type)
            self.number_helpers(field)

    def shape(self, it):
        """What the hint says: None for one local, or else the type and the fields' shapes."""
        return None if it.fields is None else (it.type, [self.shape(field) for field in it.fields])

    # ## The code

    def gather(self, it, target):
        """Puts the value together in the target."""
        if it.fields is None:
            return [copy(target, it.local)]
        out = [s for field in it.fields for s in self.gather(field, field.helper)]
        fields = [("M.copy", field.helper) for field in it.fields]
        name = ("M.generic", self.function.term(it.type))
        return [*out, ("M.assign", target, ("M.construct", name, 0, fields))]

    def scatter(self, it, source):
        """Takes the source's value apart."""
        if it.fields is None:
            return [("M.assign", it.local, ("M.operand", source))]
        out = []
        for index, field in enumerate(it.fields):
            out.append(("M.assign", field.helper, ("M.extract", source, 0, index)))
            out += self.scatter(field, ("M.copy", field.helper))
        return out

    def begin(self, it):
        """Gives a value to whatever can be loaded before anything is stored."""
        if it.fields is not None:
            return [s for field in it.fields for s in self.begin(field)]
        if not self.is_blank(it.type):
            return []
        name = "M.unit" if it.type == ("s", "M.unit") else self.function.types[it.local]
        return [("M.assign", it.local, ("M.operand", ("M.constant", name, 0)))]

    def body(self, body):
        out = []
        for s in body:
            place = accessed(s)
            x, steps, _ = path_of(place) if place else (None, (), None)
            if x in self.kept:
                it = self.kept[x]
                for _, index in steps:
                    it = it.fields[index]
                out += self.access(s, it)
            elif s[0] == "M.with_storage" and s[1] in self.kept:
                out.append((*s[:3], self.begin(self.kept[s[1]]) + self.body(s[3])))
            else:
                bodies = [self.body(b) for b in inner(s)]
                if s[0] not in ("M.cond", "M.switch") or any(bodies):
                    out.append(with_bodies(s, bodies))
        return out

    def access(self, s, it):
        """What takes the place of a load, a store or a test."""
        if s[0] == "M.store":
            return self.scatter(it, s[2])
        if s[2][0] == "M.load":
            return self.gather(it, s[1])
        return [("M.assign", s[1], ("M.variant_of", ("M.copy", it.local)))]
