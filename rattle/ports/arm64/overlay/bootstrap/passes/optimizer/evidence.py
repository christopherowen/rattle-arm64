#!/usr/bin/env python3
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0

"""evidence.py SRC OUT: optimizes a program, and writes the new functions with their evidence.

SRC has the program that was proved, as `recheck.sh` quotes it. The modules in the folder OUT are
  New<k>        the new functions
  NewIndices    the program's indices with the new functions in them
  Instances     the callee that each new id stands for
  Source        the program that was proved, with its indices, so that finding a function is fast
  Evidence<k>   for each new function a recipe, and that `Chain.made` makes this function of it
  Finished      all of them
Nobody has to trust what this writes. AnTT either accepts it or doesn't.
"""

import hashlib
import re
import sys
from pathlib import Path

from mir import SHAPE, Program, walk
from optimize import Optimizer, roots_of

ROOM = 6000  # A module gets no more functions when it has so many statements.
HEAD = "-- Written by evidence.py. AnTT checks it, so nobody has to trust it.\n"
# What a list holds, if not operands, by the constructor that it is an argument of.
ELEMENTS = {
    "M.function": "M.GenericArg", "M.method": "M.GenericArg", "M.shuffle": "ℕ", "string_of": "ℕ",
    "M.named_term": "M.TermIndex", "M.impl_term": "M.TermIndex",
}

SOURCE = f"""{HEAD}
-- The program that was proved. Its functions and types are in indices, where finding one is fast.

from Build.Crates use value as crates
from Build.Proved use value as whole
from Build.Whole use limits
from RattleDenotation.Program use Program
from RattleGuarantees.Crates use link
from RattleLanguage.Target use aarch64
from RattleLinux.SystemCalls use linux_calls

abbrev pub source : Program
source = record (link aarch64 limits linux_calls crates) {{
  declarations = whole.declarations;
  functions = whole.functions;
}}
"""

INSTANCES = f"""{HEAD}
use RattleLanguage.Syntax as M
use RattleLanguage.Types as C
from RattleIeee.Float use binary32, binary64
from RattleLanguage.Syntax use FunctionId
from RattleLanguage.Value use Callee
from RattleMini.Index use Index, empty, find, node
from std.List use [], ◌∷◌
from std.Option use Option
"""

EVIDENCE = """from Build.Instances use instances
from Build.Source use source
from RattleMini.Index use find
from RattleMiniPasses.Chain use IsReady, Recipe, cleans, grows, keeps, made
from RattleMiniPasses.Copier use from_finding
from RattleMiniPasses.Grow use Finished, goes_in, stays
from RattleMiniPasses.Kept use by_field, in_one, more, no_more
from RattleMiniPasses.Promoted use variable
from RattleMiniPasses.Special use as_instance, as_is, directly
from std.Path use refl
"""


def text(t, element="M.Operand"):
    """A term as AnTT reads it."""
    if isinstance(t, int):
        return f"({t})"
    if isinstance(t, str):
        return t
    if isinstance(t, list):
        return chain(element, [text(x) for x in t])
    return f"({' '.join([t[0]] + [text(a, ELEMENTS.get(t[0], 'M.Operand')) for a in t[1:]])})"


def chain(element, items):
    """A list as MIR is quoted."""
    return "".join(f"(cons {element} {x} " for x in items) + f"(nil {element})" + ")" * len(items)


def listed(items):
    return f"[ {', '.join(map(str, items))} ]" if items else "[]"


def bits(items):
    return listed(["true" if it else "false" for it in items])


def tree(rows):
    """An index of these pairs of an id and a value, in the order of their ids."""
    if not rows:
        return "empty"
    middle = len(rows) // 2
    id_, value = rows[middle]
    return f"(node {tree(rows[:middle])} {id_} (λ _. {value}) {tree(rows[middle + 1:])})"


def instances_in(body):
    return [s[2][1] for s in walk(body) if s[0] == "M.call" and s[2][0] == "instance"]


def is_integer(scalar):
    return isinstance(scalar, str) and re.fullmatch(r"M\.[ui][0-9]+", scalar)


class Terms:
    """A closed function's own terms: each concrete type once, after what it is made of."""

    def __init__(self):
        self.numbers = {}
        self.items = []

    def number(self, concrete):
        if concrete not in self.numbers:
            item = self.item(concrete)
            self.numbers[concrete] = len(self.items)
            self.items.append(item)
        return self.numbers[concrete]

    def item(self, concrete):
        kind = concrete[0]
        if kind == "s":
            scalar = ("M.int", concrete[1]) if is_integer(concrete[1]) else concrete[1]
            return f"(M.type_term {text(scalar)})"
        if kind == "n":
            return f"(M.const_term ({concrete[1]}))"
        if kind == "mu":
            return f"(M.type_term (M.maybe_uninit (M.generic ({self.number(concrete[1])}))))"
        if kind in ("arr", "simd"):
            element, count = self.number(concrete[1]), self.number(("n", concrete[2]))
            return f"(M.{'array' if kind == 'arr' else 'simd'}_term ({element}) ({count}))"
        name = "M.named_term" if kind == "inst" else "M.impl_term"
        return text((name, concrete[1], [self.number(a) for a in concrete[2]]))


class Evidence:
    """The text for the functions that are needed: `wanted`, what goes into them, and what they
    call."""

    def __init__(self, program, done, wanted):
        self.program = program
        self.done = done
        needed = set()
        todo = list(wanted)
        while todo:
            key = todo.pop()
            if key not in needed and key in done:
                needed.add(key)
                todo += [callee for callee, _ in done[key].grown()]
                todo += instances_in(done[key].body)
        self.needed = needed
        self.order = [key for key in done if key in needed]
        self.ids = {}
        self.terms = {}
        self.concretes = {}
        self.values = []

    def id_of(self, key):
        """An instance's new id. A function that isn't generic keeps its own."""
        if not key[1]:
            return key[0]
        if key not in self.ids:
            id_ = int.from_bytes(hashlib.sha256(repr(key).encode()).digest()[:8], "big")
            assert id_ not in self.program.functions and id_ not in self.ids.values()
            self.ids[key] = id_
        return self.ids[key]

    # ## The functions

    def is_closed(self, key):
        """Whether calls of it need no arguments."""
        return not key[1] or key in self.needed

    def terms_of(self, key):
        """The terms of a function, with those of all bodies on its way."""
        if key not in self.terms:
            terms = self.terms[key] = Terms()
            function = self.done[key]
            for concrete in function.terms:
                terms.number(concrete)
            names = [callee for _, callee in function.calls if callee]
            names += [callee for grown, _ in function.grown()
                      for callee in instances_in(self.done[grown].body)]
            for name in names:
                if not self.is_closed(name):
                    for a in name[1]:
                        terms.number(a)
        return self.terms[key]

    def name(self, callee, terms):
        if self.is_closed(callee):
            return ("M.function", self.id_of(callee), [])
        return ("M.function", callee[0], [("M.known", terms.number(a)) for a in callee[1]])

    def function(self, key):
        """The new function."""
        function = self.done[key]
        terms = self.terms_of(key)
        count = len(terms.items)

        def mapped(t):
            """The term with this function's numbers for concrete types."""
            if not isinstance(t, tuple) or t[0] not in SHAPE:
                return t
            out = [t[0]]
            for a, kind in zip(t[1:], SHAPE[t[0]]):
                if kind == "I":
                    a = terms.number(function.terms[a])
                elif kind in "LH":
                    a = [mapped(x) for x in a]
                elif kind != "-":
                    a = mapped(a)
                out.append(a)
            return tuple(out)

        def body(statements):
            inside = "".join(f"(M.seq {statement(s)} " for s in statements)
            return inside + "M.skip" + ")" * len(statements)

        def statement(s):
            kind = s[0]
            if kind == "M.call" and s[2][0] == "instance":
                arguments = text([mapped(a) for a in s[3]])
                return f"(M.call ({s[1]}) {text(self.name(s[2][1], terms))} {arguments})"
            if kind in ("M.block", "M.loop"):
                return f"({kind} {body(s[1])})"
            if kind == "M.with_storage":
                return f"(M.with_storage ({s[1]}) {text(mapped(s[2]))} {body(s[3])})"
            if kind == "M.cond":
                return f"(M.Statement.cond {text(mapped(s[1]))} {body(s[2])} {body(s[3])})"
            if kind == "M.switch":
                arms = "".join(f"(M.arm {text(list(keys), 'ℕ')} {body(b)} " for keys, b in s[2])
                rest = f"(M.otherwise {body(s[3])})" + ")" * len(s[2])
                return f"(M.switch {text(mapped(s[1]))} {arms}{rest})"
            if kind == "M.return":
                return f"(M.return {text(mapped(s[1]))})"
            return kind if len(s) == 1 else text(mapped(s))

        types = [text(mapped(t)) for t in function.types]
        parameters = chain("M.Ty", types[:function.parameters])
        variables = chain("M.Ty", types[function.parameters:])
        it = (f"record {{generics = record {{parameter_count = 0; "
              f"terms = {chain('M.Term', terms.items)}}}; parameters = {parameters}; "
              f"result = {text(mapped(function.result))}; variables = {variables}; "
              f"body = {body(function.body)}}}")
        assert len(terms.items) == count
        return it

    # ## Their evidence

    def recipe(self, key):
        """What `Chain.made` has to be told to make the function."""
        function = self.done[key]
        terms = self.terms_of(key)

        def numbers(concretes):
            return listed([terms.numbers.get(it, 0) for it in concretes])

        def naming(name, callee):
            if callee is None:
                return "as_is"
            if callee[1] and self.is_closed(callee):
                return f"as_instance {self.id_of(callee)}"
            if name[0] == "M.function":
                return "as_is"
            return f"directly {text(self.name(callee, terms))}"

        def choice(it):
            if it is None:
                return "stays"
            callee, has_block = it
            has_block = "true" if has_block else "false"
            own = numbers(self.terms_of(callee).numbers)
            return f"goes_in {self.id_of(callee)} {has_block} {own}"

        def shape(it):
            if it is None:
                return "in_one"
            shapes = "".join(f"(more {shape(field)} " for field in it[1])
            return f"(by_field {terms.number(it[0])} {shapes}no_more{')' * len(it[1])})"

        def step(it):
            if it[0] == "cleans":
                return f"cleans {bits(it[1])}"
            if it[0] == "grows":
                return f"grows {listed(map(choice, it[1]))}"
            _, helpers, types, variables = it
            types = [f"(M.generic {terms.number(function.terms[ty[1]])})" for ty in types]
            variables = [f"variable {x} {terms.number(ty)} {shape(own)}"
                         for x, ty, own in variables]
            return f"keeps {helpers} {chain('M.Ty', types)} {listed(variables)}"

        return f"""record {{
  terms = {chain('M.Term', terms.items)};
  same_terms = {numbers(self.program.environment(*key))};
  calls = {listed([naming(*it) for it in function.calls])};
  steps = {listed(map(step, function.steps))};
}}"""

    def concrete(self, it):
        """The name of a definition of a concrete type."""
        if it not in self.concretes:
            kind = it[0]
            if kind == "s":
                value = f"C.scalar {text(('M.int', it[1]) if is_integer(it[1]) else it[1])}"
            elif kind == "n":
                value = f"C.a_const {it[1]}"
            elif kind == "mu":
                value = f"C.maybe_uninit_of {self.concrete(it[1])}"
            elif kind in ("arr", "simd"):
                name = "array_of" if kind == "arr" else "simd_of"
                value = f"C.{name} {self.concrete(it[1])} {it[2]}"
            else:
                name = "instance_of" if kind == "inst" else "witness_of"
                arguments = "".join(f"(C.next_arg {self.concrete(a)} " for a in it[2])
                value = f"C.{name} {it[1]} {arguments}C.no_args{')' * len(it[2])}"
            self.concretes[it] = f"c{len(self.values)}"
            self.values.append(value)
        return self.concretes[it]

    def instances(self):
        """The module `Instances`."""
        rows = []
        for id_, key in sorted((self.id_of(key), key) for key in self.order if key[1]):
            arguments = ", ".join(map(self.concrete, key[1]))
            rows.append((id_, f"record {{id = {key[0]}; generic_args = [ {arguments} ]}}"))
        index = tree(rows)
        values = "".join(f"\nabbrev c{i} : C.Concrete\nc{i} = {value}\n"
                         for i, value in enumerate(self.values))
        return f"""{INSTANCES}{values}
abbrev pub index : Index Callee
index = {index}

-- The callee that each new id stands for.
abbrev pub instances : FunctionId → Option Callee
instances = find index
"""

    def evidence(self, key, module, item, inside):
        """The declarations for one function, given the names of those that went into it."""
        id_ = self.id_of(key)
        new = f"New{module}.item{item}"
        return f"""
-- `{key[0]}`: {self.done[key].size} statements
abbrev recipe{item} : Recipe
recipe{item} = {self.recipe(key)}

pub ready{item} : IsReady source instances {id_} {new}
unfolding find
ready{item} = from_finding (made source instances {listed(inside)} {id_} recipe{item}) {new} refl

abbrev pub done{item} : Finished source instances
done{item} = record {{ id = {id_}; f = {new}; derived = ready{item}.0; starts = ready{item}.1 }}
"""


def with_functions(indices, new):
    """The text of `Indices` with these pairs of an id and an item among its functions. The search
    tree is the one that `RattleMiniProof.Index.insert` makes, from the last pair to the first."""
    start = indices.index("\nfunctions = ") + len("\nfunctions = ")
    end = indices.index("\n", start)
    tokens = iter(re.findall(r"\(λ _\. [^)]*\)|[()]|[^\s()]+", indices[start:end]))

    def read():
        token = next(tokens)
        if token == "empty":
            return None
        assert token == "(" and next(tokens) == "node"
        node = [read(), int(next(tokens)), next(tokens), read()]
        assert next(tokens) == ")"
        return node

    def show(node):
        if node is None:
            return "empty"
        return f"(node {show(node[0])} {node[1]} {node[2]} {show(node[3])})"

    root = read()
    for id_, item in reversed(new):
        node = root
        while node[1] != id_:
            side = 0 if id_ < node[1] else 3
            if node[side] is None:
                node[side] = [None, id_, None, None]
            node = node[side]
        node[2] = f"(λ _. {item})"
    return indices[:start] + show(root) + indices[end:]


def reachable(program, optimizer, folder, main):
    """The instances that code from `main` on can reach, and whether each was optimized."""
    seen = {}
    todo = [(main, ())]
    witnesses = set()

    def table(witness):
        """Whatever the table of an impl holds counts as reached."""
        if witness is None or witness[0] != "wit" or witness in witnesses:
            return
        if witness[1] not in program.impls:
            return
        witnesses.add(witness)
        impl = program.impls[witness[1]]
        for i in range(len(impl["methods"])):
            method = program.method(witness, impl["trait"], i, ())
            if method:
                todo.append(method)
        for it in program.instantiate(impl["generics"], witness[2]) or []:
            table(it)

    # And whatever a static names.
    for path in sorted(folder.glob("Mir*.antt")):
        for line in path.read_text().split("\n"):
            if line.startswith("item") and "initial = " in line:
                for id_ in re.findall(r"M\.function_constant \((\d+)\)", line):
                    todo.append((int(id_), ()))
                for id_ in re.findall(r"M\.impl_term \((\d+)\) \(nil", line):
                    table(("wit", int(id_), ()))
    while todo:
        key = todo.pop()
        if key in seen or key[0] not in program.functions:
            continue
        function = optimizer.done.get(key)
        seen[key] = function is not None
        body = function.body if function else program.functions[key[0]]["body"]
        env = function.terms if function else program.environment(*key)
        if env is None:
            continue
        for it in env:
            table(it)
        for s in walk(body):
            name = None
            if s[0] == "M.call":
                name = s[2]
            elif s[0] == "M.assign" and s[2][0] == "M.function_pointer":
                name = s[2][1]
            elif s[0] == "M.assign" and s[2][0] == "M.c_function_pointer":
                todo.append((s[2][1], ()))
            if name:
                callee = name[1] if name[0] == "instance" else optimizer.callee(name, env)
                if callee:
                    todo.append(callee)
    return seen


def main():
    folder, out = map(Path, sys.argv[1:])
    program = Program(folder)
    optimizer = Optimizer(program)
    roots = roots_of(program)
    optimizer.count_uses(roots)
    for key in roots:
        optimizer.optimize(key)
    start = re.search(r"^main = (\w+)", (folder / "Whole.antt").read_text(), re.M)[1]
    reached = reachable(program, optimizer, folder, int(start, 0))
    it = Evidence(program, optimizer.done, [key for key, is_new in reached.items() if is_new])

    modules = [[]]
    room = ROOM
    for key in it.order:
        if room < 0:
            modules.append([])
            room = ROOM
        modules[-1].append(key)
        room -= it.done[key].size
    where = {key: (n, i) for n, keys in enumerate(modules, 1) for i, key in enumerate(keys)}

    imports = (folder / "Mir1.antt").read_text()
    imports = imports[:imports.index("\nabbrev pub ")]
    for n, keys in enumerate(modules, 1):
        items = "".join(f"\nabbrev pub item{i} : M.Function\nitem{i} = {it.function(key)}\n"
                        for i, key in enumerate(keys))
        (out / f"New{n}.antt").write_text(f"{imports}\n{items}")
        others = set()
        evidence = []
        for i, key in enumerate(keys):
            inside = sorted({where[callee] for callee, _ in it.done[key].grown()})
            others |= {m for m, _ in inside if m != n}
            names = [f"done{j}" if m == n else f"Evidence{m}.done{j}" for m, j in inside]
            evidence.append(it.evidence(key, n, i, names))
        uses = "".join(f"use Build.Evidence{m}\n" for m in sorted(others))
        (out / f"Evidence{n}.antt").write_text(
            f"{HEAD}{imports.rstrip()}\n{uses}use Build.New{n}\n{EVIDENCE}{''.join(evidence)}")

    count = len(modules)
    parts = "".join(f"\nabbrev part{n} : List (Finished source instances)\npart{n} = "
                    f"{listed([f'Evidence{n}.done{i}' for i in range(len(keys))])}\n"
                    for n, keys in enumerate(modules, 1))
    uses = "".join(f"use Build.Evidence{n}\n" for n in range(1, count + 1))
    (out / "Finished.antt").write_text(f"""{HEAD}from Build.Instances use instances
from Build.Source use source
{uses}from RattleMiniPasses.Grow use Finished
from std.List use List, [], ◌++◌, ◌∷◌
{parts}
-- Every function that changed, those that go into others included.
abbrev pub finished : List (Finished source instances)
finished = {' ++ ('.join(f'part{n}' for n in range(1, count + 1))}{')' * (count - 1)}
""")
    new = [(it.id_of(key), f"New{n}.item{i}") for key, (n, i) in where.items()]
    indices = with_functions((folder / "Indices.antt").read_text(), new)
    uses = "".join(f"use Build.New{n}\n" for n in range(1, count + 1))
    (out / "NewIndices.antt").write_text(
        indices.replace("\nuse Build.Mir1\n", f"\n{uses}use Build.Mir1\n", 1))
    (out / "Instances.antt").write_text(it.instances())
    (out / "Source.antt").write_text(SOURCE)
    print(len(it.order), "functions in", count, "modules,",
          sum(it.done[key].size for key in it.order), "statements,",
          sum(1 for key in it.order if key[1]), "instances")


if __name__ == "__main__":
    main()
