# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0

"""A program's MIR as Python values, and what its types stand for, as `RattleLanguage.Types` says.

Nobody has to trust this: a mistake makes AnTT refuse the evidence. A body is a list of statements,
and a statement is a tuple that holds its bodies as lists. A `switch` holds a list of pairs, each of
an arm's keys and body, and then the last body.

A concrete type is one of
    ("s", scalar), ("arr", type, length), ("simd", type, lanes), ("mu", type), ("n", number),
    ("inst", id, arguments) for a struct or enum, ("wit", id, arguments) for an impl.
"""

import sys

from layouts import arrange
from quoted import Modules, parse

sys.setrecursionlimit(1000000)

# What the arguments of each constructor are: an Operand, a Type, a Place, a List of operands, the
# Index of a term, a Generic argument, a list of tHem, a Function's name, an iNtrinsic, a Mask, an
# Rvalue, or something else (-).
SHAPE = {}
for entry in """
    copy -, constant T-, deref OT, field_of P--, element_of PO, further PO, unaligned P, known I,
    from_table O, table_part O-, function -H, method G--H, indirect O, indirect_c O,
    wide -T, Intrinsic.select T, repeat T, black_box T, transmute TT, atomic_load -T,
    atomic_store -T, swap -T, compare_exchange -T, fetch --T, system_call -,
    operand O, unary -TO, binary -TOO, mul_add -TOOO, cast TTO, truncating_cast TTO,
    saturating_cast TTO, bit_cast TTO, rounding_cast -TTO, choose_bits -O, construct T-L,
    extract O--, variant_of O, load P, address_of P, variant_at P, size_of T, align_of T,
    size_from G, align_from G, const_value I, is_same GG, function_pointer F,
    c_function_pointer -, table_pointer I, static_pointer -, thread_local_pointer -, intrinsic NL,
    true_lanes O, top_bits O, set_bits O, first_lanes O,
    each_lane R, all_ones_if R, VectorOp.select MOO, fold -OO, get_lane OO, set_lane OOO,
    shuffle OO-, shuffle_by OOO, swizzle -OO, to_bools M, to_bitmask O, from_array O, to_array O,
    reinterpret O, masked_load MOO, gather MOO, masked_store MOO, scatter MOO, sha256_rounds OO,
    sha256_schedule O, array T-, simd T-, maybe_uninit T, generic I,
    assign -R, store PO, vector -V, bulk --L, call -FL, read_constant -G--
""".split(","):
    name, kinds = entry.split()
    SHAPE["M." + name] = kinds

# These statements assign the local that they name first.
DESTINATION = {"M.assign", "M.vector", "M.bulk", "M.call", "M.read_constant"}
# Nothing after these runs.
ENDS = {"M.exit", "M.return", "M.abort", "M.unreachable"}


def rebuild(t, operand, index):
    """The same term with its operands and its indices of terms replaced."""
    if not isinstance(t, tuple) or t[0] not in SHAPE:
        return t
    out = [t[0]]
    for a, kind in zip(t[1:], SHAPE[t[0]]):
        if kind == "O":
            a = operand(a)
        elif kind == "I":
            a = index(a)
        elif kind == "L":
            a = [operand(x) for x in a]
        elif kind == "H":
            a = [rebuild(x, operand, index) for x in a]
        elif kind != "-":
            a = rebuild(a, operand, index)
        out.append(a)
    return tuple(out)


def reads(t):
    """The locals that a term reads."""
    out = []

    def see(a):
        if a[0] == "M.copy":
            out.append(a[1])
        return a

    rebuild(t, see, lambda i: i)
    return out


def inner(s):
    """A statement's bodies."""
    if s[0] in ("M.block", "M.loop"):
        return [s[1]]
    if s[0] == "M.with_storage":
        return [s[3]]
    if s[0] == "M.cond":
        return [s[2], s[3]]
    if s[0] == "M.switch":
        return [body for _, body in s[2]] + [s[3]]
    return []


def with_bodies(s, bodies):
    """A statement with others in the place of its bodies."""
    if s[0] in ("M.block", "M.loop"):
        return (s[0], *bodies)
    if s[0] == "M.with_storage":
        return (*s[:3], *bodies)
    if s[0] == "M.cond":
        return (*s[:2], *bodies)
    if s[0] == "M.switch":
        return (*s[:2], [(keys, body) for (keys, _), body in zip(s[2], bodies)], bodies[-1])
    return s


def renamed(body, operand, index, local, callee=None):
    """A body with other operands, terms, locals, and names of what it calls."""
    if callee is None:
        def callee(name):
            return rebuild(name, operand, index)

    out = []
    for s in body:
        if s[0] == "M.call":
            s = (s[0], local(s[1]), callee(s[2]), [operand(a) for a in s[3]])
        elif s[0] == "M.with_storage":
            s = (s[0], local(s[1]), rebuild(s[2], None, index), s[3])
        elif s[0] in ("M.cond", "M.switch", "M.return"):
            s = (s[0], operand(s[1]), *s[2:])
        elif s[0] in DESTINATION:
            s = (s[0], local(s[1]), *rebuild(s, operand, index)[2:])
        else:
            s = rebuild(s, operand, index)
        if inner(s):
            s = with_bodies(s, [renamed(b, operand, index, local, callee) for b in inner(s)])
        out.append(s)
    return out


def size(body):
    """How many statements a body has, those of its bodies included."""
    return sum(1 + sum(map(size, inner(s))) for s in body)


def walk(body):
    """Every statement of a body, each before those in it."""
    for s in body:
        yield s
        for b in inner(s):
            yield from walk(b)


def body_in(t):
    """The list for a quoted body."""
    out = []
    while isinstance(t, tuple) and t[0] == "M.seq":
        out.append(statement_in(t[1]))
        t = t[2]
    assert t == "M.skip", t
    return out


def statement_in(s):
    """The tuple for a quoted statement."""
    if not isinstance(s, tuple):
        return (s,)
    h = s[0]
    if h in ("M.block", "M.loop"):
        return (h, body_in(s[1]))
    if h == "M.with_storage":
        return (h, s[1], s[2], body_in(s[3]))
    if h in ("M.cond", "M.Statement.cond"):
        return ("M.cond", s[1], body_in(s[2]), body_in(s[3]))
    if h == "M.switch":
        arms = []
        t = s[2]
        while t[0] == "M.arm":
            arms.append((tuple(t[1]), body_in(t[2])))
            t = t[3]
        assert t[0] == "M.otherwise"
        return (h, s[1], arms, body_in(t[1]))
    assert h != "M.with_witness"
    return s


class Program:
    """The functions, types and impls by id."""

    def __init__(self, folder):
        modules = Modules(folder)
        self.functions = {}
        self.types = {}
        self.impls = {}
        for i, item in modules.ids["functions"].items():
            f = parse(modules.text[item])
            f["body"] = body_in(f["body"])
            self.functions[i] = f
        for i, item in modules.ids["types"].items():
            self.types[i] = parse(modules.text[item])
        for i, item in modules.ids["impls"].items():
            self.impls[i] = parse(modules.text[item])
        self.layouts = {}
        self.variants = {}
        self.environments = {}
        self.depth = 128

    def concrete(self, ty, env):
        """What a type of MIR stands for, given what the terms stand for."""
        if isinstance(ty, str):
            return ("s", {"M.usize": "M.u64", "M.isize": "M.i64"}.get(ty, ty))
        h = ty[0]
        if h == "M.generic":
            return env[ty[1]] if ty[1] < len(env) else None
        if h == "M.int":
            return ("s", ty[1])
        if h == "M.named":
            return ("inst", ty[1], ())
        if h in ("M.array", "M.simd"):
            t = self.concrete(ty[1], env)
            return t and ("arr" if h == "M.array" else "simd", t, ty[2])
        if h == "M.maybe_uninit":
            t = self.concrete(ty[1], env)
            return t and ("mu", t)
        return ("s", ty)

    def term(self, t, env, depth):
        """What a term stands for, given those before it."""
        def get(i):
            return env[i] if i < len(env) else None

        h = t[0]
        if h == "M.type_term":
            return self.concrete(t[1], env)
        if h == "M.const_term":
            return ("n", t[1])
        if h in ("M.named_term", "M.impl_term"):
            args = tuple(get(i) for i in t[2])
            return None if None in args else ("inst" if h == "M.named_term" else "wit", t[1], args)
        if h in ("M.array_term", "M.simd_term"):
            element, count = get(t[1]), get(t[2])
            if element and count and count[0] == "n":
                return ("arr" if h == "M.array_term" else "simd", element, count[1])
            return None
        if h == "M.apply_term":
            w, more = get(t[1]), tuple(get(i) for i in t[2])
            if w and w[0] == "wit" and None not in more:
                return ("wit", w[1], w[2] + more)
            return None
        if h == "M.part_term":
            w = get(t[1])
            return w and self.part(w, t[2], depth)
        raise ValueError(t)

    def part(self, w, index, depth):
        """One of the terms of a witness's impl."""
        if depth == 0 or w[0] != "wit" or w[1] not in self.impls:
            return None
        impl = self.impls[w[1]]
        env = self.instantiate(impl["generics"], w[2], depth - 1)
        if env is None or index >= len(impl["parts"]):
            return None
        i = impl["parts"][index]
        return env[i] if i < len(env) else None

    def instantiate(self, generics, args, depth=None):
        """What the terms of generic code stand for with these arguments."""
        if len(args) != generics["parameter_count"]:
            return None
        env = list(args)
        for t in generics["terms"]:
            env.append(self.term(t, env, self.depth if depth is None else depth))
        return env

    def environment(self, id_, args):
        """`instantiate` for a function's id."""
        key = (id_, args)
        if key not in self.environments:
            self.environments[key] = self.instantiate(self.functions[id_]["generics"], args)
        return self.environments[key]

    def method(self, w, trait, index, more):
        """The function, with its arguments, that a witness has for a trait's method."""
        if w is None or w[0] != "wit" or w[1] not in self.impls:
            return None
        impl = self.impls[w[1]]
        env = self.instantiate(impl["generics"], w[2])
        if env is None or index >= len(impl["methods"]) or impl["trait"] != trait:
            return None
        id_, own = impl["methods"][index]["0"], impl["methods"][index]["1"]
        own = tuple(env[i] for i in own)
        return None if None in own else (id_, own + tuple(more))

    def variants_of(self, c):
        """The concrete types of the fields of each variant."""
        if c[0] in ("arr", "simd"):
            return [[c[1]] * c[2]] if c[2] < 100000 else None
        if c[0] != "inst" or c[1] not in self.types:
            return None
        if c not in self.variants:
            d = self.types[c[1]]
            env = self.instantiate(d["generics"], c[2])
            self.variants[c] = None
            if env is not None:
                self.variants[c] = [[self.concrete(t, env) for t in v] for v in d["variants"]]
        return self.variants[c]

    def field(self, c, variant, index):
        """The concrete type of a field."""
        if c is None:
            return None
        if c[0] in ("arr", "simd"):
            return c[1] if variant == 0 and index < c[2] else None
        variants = self.variants_of(c)
        if variants and variant < len(variants) and index < len(variants[variant]):
            return variants[variant][index]
        return None

    def layout(self, c):
        """A type's size, alignment, whether it has values, and its niche.

        This is as `layouts.arrange` gives it, or None if the size isn't known.
        """
        if c not in self.layouts:
            self.layouts[c] = None
            self.layouts[c] = self.layout_of(c)
        return self.layouts[c]

    def layout_of(self, c):
        """`layout`, worked out."""
        none = (0, 0, 0, 0)
        h = c[0]
        if h == "s":
            t = c[1]
            if t == "M.unit":
                return (0, 1, True, none)
            if t == "M.bool":
                return (1, 1, True, (0, 1, 2, 254))
            if t in ("M.raw_pointer", "M.non_null"):
                return (8, 8, True, (0, 8, 0, 0 if t == "M.raw_pointer" else 1))
            if isinstance(t, str) and t[2] in "ui" and t[3:].isdigit():
                n = int(t[3:]) // 8
                return (n, min(n, 16), True, none)
            if isinstance(t, tuple) and t[0] in ("M.float", "M.maybe_nan"):
                n = {"binary32": 4, "binary64": 8}[t[1]]
                return (n, n, True, none)
            return None
        if h == "mu":
            value = self.layout(c[1])
            return value and (value[0], value[1], True, none)
        if h in ("arr", "simd"):
            element = self.layout(c[1])
            if element is None:
                return None
            size, align, inhabited, niche = element
            size *= c[2]
            align = align if h == "arr" else size
            return (size, align, c[2] == 0 or inhabited, niche if c[2] else none)
        if h != "inst":
            return None
        d = self.types[c[1]]
        variants = self.variants_of(c)
        if variants is None:
            return None
        fields = [[f and self.layout(f) for f in v] for v in variants]
        if any(f is None for v in fields for f in v):
            return None
        size, align, inhabited, niche = arrange(d["repr"], fields)
        valid = d["repr"]["valid"]
        if valid != "none":
            first, last = valid[1]["0"], valid[1]["1"]
            count = 256 ** size
            past = min(last + 1, count)
            niche = (0, size, past % count, count - (past - first))
        return (size, align, inhabited, none if d["hides_niche"] == "true" else niche)
