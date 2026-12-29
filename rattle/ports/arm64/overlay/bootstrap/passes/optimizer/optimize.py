# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0

"""Chooses new functions for a program: closed instances, with calls inlined, values propagated and
dead code gone.

Nobody has to trust this. It says what it did in a few hints, and with them AnTT's functions in
`src` make the same new functions, each with the proof that it is right. `evidence.py` writes that
down.
"""

import collections

from mir import inner, rebuild, renamed, size, walk, with_bodies
from promote import Promotion
from propagate import Propagation
from sweep import Sweep

SMALL = 40  # A function of at most so many statements goes into its callers,
ONCE = 1500  # and one of at most so many if there is only one call of it.
LARGEST = 6000  # Nothing goes into a function that would get larger than this.
# Unless it's small, a function whose locals take more bytes than this stays by itself. In its
# caller, they would lie on the stack during the caller's other calls too.
FRAME = 4096
ROUNDS = 3  # How often a function's calls are looked at: what goes in may bring others.


class Function:
    """A function on its way.

    The types of its locals name concrete types by their number in `terms`. The hints are
      calls  each call of the source: its name, and the instance that it calls if that is known
      steps  what was done then, one after another:
               ("cleans", for each variable whether it stays)
               ("grows", for each call None, or the instance that went in, and whether that needed a
                 block)
               ("keeps", the first local that only helps, the new locals' types, and the variables,
                 each with its type and its shape)
    """

    def __init__(self, key):
        self.key = key
        self.terms = []
        self.numbers = {}
        self.types = []
        self.parameters = 0
        self.result = None
        self.body = None
        self.calls = []
        self.steps = []

    def term(self, concrete):
        """The number of a concrete type."""
        if concrete not in self.numbers:
            self.numbers[concrete] = len(self.terms)
            self.terms.append(concrete)
        return self.numbers[concrete]

    def grown(self):
        """The instances that went in, each with whether it needed a block."""
        return [it for name, *hint in self.steps if name == "grows" for it in hint[0] if it]


class Optimizer:
    """Optimizes instances: pairs of a function's id and its concrete arguments."""

    def __init__(self, program):
        self.program = program
        self.done = {}
        self.busy = set()
        self.uses = collections.Counter()

    def count_uses(self, roots):
        """Counts the calls of each instance that these functions reach."""
        seen = set(roots)
        todo = list(roots)
        while todo:
            id_, args = todo.pop()
            env = self.program.environment(id_, args)
            if env is None:
                continue
            for s in walk(self.program.functions[id_]["body"]):
                key = self.callee(s[2], env) if s[0] == "M.call" else None
                if key and key[0] in self.program.functions:
                    self.uses[key] += 1
                    if key not in seen:
                        seen.add(key)
                        todo.append(key)

    def optimize(self, key):
        """The finished function, or None if it can't be closed or is being made."""
        if key in self.done:
            return self.done[key]
        env = self.program.environment(*key)
        if key in self.busy or env is None or None in env:
            return None
        self.busy.add(key)
        function = self.specialize(key, env)
        self.clean(function)
        for _ in range(ROUNDS):
            if not self.inline(function):
                break
            self.clean(function)
        self.busy.discard(key)
        function.size = size(function.body)
        function.frame = self.frame(function)
        function.recurs = any(s[0] == "M.call" and s[2] == ("instance", key)
                              for s in walk(function.body))
        self.done[key] = function
        return function

    def clean(self, function):
        """Propagates and sweeps, and again if variables went to locals."""
        self.sweep(function)
        if Promotion(self.program, function).run():
            self.sweep(function)

    def sweep(self, function):
        Propagation(self.program, function).run()
        function.steps.append(("cleans", Sweep(function).run()))

    def callee(self, name, env):
        """The instance that a name stands for, if that depends on no local."""
        def known(arguments):
            return tuple(env[a[1]] if a[0] == "M.known" else None for a in arguments)

        if name[0] == "M.function":
            args = known(name[2])
            return None if None in args else (name[1], args)
        if name[0] == "M.method" and name[1][0] == "M.known":
            args = known(name[4])
            if None not in args:
                return self.program.method(env[name[1][1]], name[2], name[3], args)
        return None

    def specialize(self, key, env):
        """The function for these arguments, in which each call names an instance if it can."""
        source = self.program.functions[key[0]]
        function = Function(key)

        def index(i):
            return function.term(env[i])

        def operand(a):
            return a if a[0] == "M.copy" else ("M.constant", rebuild(a[1], None, index), a[2])

        def callee(name):
            instance = self.callee(name, env)
            if instance and instance[0] not in self.program.functions:
                instance = None
            function.calls.append((name, instance))
            return ("instance", instance) if instance else rebuild(name, operand, index)

        locals_ = source["parameters"] + source["variables"]
        function.types = [rebuild(t, None, index) for t in locals_]
        function.parameters = len(source["parameters"])
        function.result = rebuild(source["result"], None, index)
        function.body = renamed(source["body"], operand, index, lambda x: x, callee)
        return function

    def frame(self, function):
        """How many bytes its locals and its variables' storages take."""
        storages = {s[1]: s[2] for s in walk(function.body) if s[0] == "M.with_storage"}
        types = [self.program.concrete(ty, function.terms)
                 for ty in [*function.types, *storages.values()]]
        layouts = [self.program.layout(ty) for ty in types if ty is not None]
        return sum(it[0] for it in layouts if it)

    def goes_in(self, key, room):
        """The finished function if it should take the place of a call, with so much room left."""
        function = self.optimize(key)
        if function is None or function.recurs or function.size > room:
            return None
        fits = function.size <= ONCE and function.frame <= FRAME
        if function.size <= SMALL or (fits and self.uses[key] == 1):
            return function
        return None

    def inline(self, function):
        """One round of inlining. Whether any function went in."""
        room = LARGEST - size(function.body)
        choices = []

        def within(body):
            nonlocal room
            out = []
            for s in body:
                if s[0] != "M.call":
                    out.append(with_bodies(s, [within(b) for b in inner(s)]) if inner(s) else s)
                    continue
                callee = self.goes_in(s[2][1], room) if s[2][0] == "instance" else None
                if callee is None:
                    choices.append(None)
                    out.append(s)
                    continue
                room -= callee.size
                new, has_block = self.inlined(function, callee, s[1], s[3])
                choices.append((s[2][1], has_block))
                out += new
            return out

        function.body = within(function.body)
        if any(choices):
            function.steps.append(("grows", choices))
        return any(choices)

    def inlined(self, function, callee, result, arguments):
        """What takes the place of a call, and whether it needs a block to leave."""
        first = len(function.types)

        def index(i):
            return function.term(callee.terms[i])

        def operand(a):
            if a[0] == "M.copy":
                return ("M.copy", a[1] + first)
            return ("M.constant", rebuild(a[1], None, index), a[2])

        function.types += [rebuild(t, None, index) for t in callee.types]
        body = renamed(callee.body, operand, index, lambda x: x + first)
        last = []
        if body and body[-1][0] == "M.return":
            last = [("M.assign", result, ("M.operand", body.pop()[1]))]
        returns = 0

        def leaving(body, depth):
            nonlocal returns
            out = []
            for s in body:
                if s[0] == "M.return":
                    returns += 1
                    out += [("M.assign", result, ("M.operand", s[1])), ("M.exit", depth)]
                elif inner(s):
                    below = depth + (s[0] in ("M.block", "M.loop"))
                    out.append(with_bodies(s, [leaving(b, below) for b in inner(s)]))
                else:
                    out.append(s)
            return out

        body = leaving(body, 0) + last
        passing = [("M.assign", first + i, ("M.operand", a)) for i, a in enumerate(arguments)]
        return passing + ([("M.block", body)] if returns else body), returns > 0


def roots_of(program):
    """The functions that aren't generic."""
    return [(i, ()) for i, f in program.functions.items() if f["generics"]["parameter_count"] == 0]
