#!/usr/bin/env python3
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0

"""keep_variables.py TREE WORK: the pass that keeps variables in locals has to do so where it may, and only there.

TREE is what merge.sh wrote, and WORK an empty folder. ANTT names the checker, and JOBS its processes. It needs `qemu-aarch64` unless
this is ARM64.

1. AnTT computes the cases in `Variables.antt`: each says whether `promoted` accepts some code with some list of variables.
2. Two programs go through the passes, AnTT checks the evidence, and they run with the passes and without. In `kept`, no load and no
   store may be left. In `not_kept`, the address of each variable goes elsewhere, and what is stored there changes the variable. So
   the pass must leave them all alone, and the program ends with another status if the code missed a store."""
import os
import pathlib
import platform
import re
import subprocess
import sys

tree, work = (pathlib.Path(it).resolve() for it in sys.argv[1:3])
here = pathlib.Path(__file__).resolve().parent
passes = tree / "bootstrap/passes"
sys.dont_write_bytecode = True
sys.path.insert(0, str(passes / "optimizer"))
from evidence import chain, text  # noqa: E402

antt = os.environ.get("ANTT", "antt")
LIMITS = ["--step-limit", "400000000000", "--memory-limit", "256GiB"]
RIGHT, WRONG = 42, 1

# ## MIR, as `quoted.py` reads it. A body is a list of statements.

WORD, BOOL, BYTE, NUMBER, POINTER = ("M.int", "M.u64"), "M.bool", ("M.int", "M.u8"), ("M.int", "M.u32"), "M.raw_pointer"
PAIR, CHOICE, THREE = ("M.named", 101), ("M.named", 102), ("M.array", WORD, 3)
TYPES = {101: [[WORD, WORD]], 102: [[WORD], []]}


def copy(x):
    return ("M.copy", x)


def number(n, ty=WORD):
    return ("M.constant", ty, n)


def at(pointer, ty=WORD):
    return ("M.deref", copy(pointer), ty)


def field(place, index):
    return ("M.field_of", place, 0, index)


def assign(x, value):
    return ("M.assign", x, value)


def load(x, place):
    return assign(x, ("M.load", place))


def store(place, a):
    return ("M.store", place, a)


def call(x, function, *arguments):
    return ("M.call", x, ("M.function", function, []), list(arguments))


def binary(name, a, b):
    return ("M.binary", name, WORD, a, b)


PLUS, MINUS = ("M.add", "M.wrapping"), ("M.sub", "M.wrapping")


def body(statements):
    return "".join(f"(M.seq {statement(s)} " for s in statements) + "M.skip" + ")" * len(statements)


def statement(s):
    kind, *rest = s
    if kind in ("M.block", "M.loop"):
        return f"({kind} {body(rest[0])})"
    if kind == "M.with_storage":
        return f"(M.with_storage ({rest[0]}) {text(rest[1])} {body(rest[2])})"
    if kind == "M.cond":
        return f"(M.Statement.cond {text(rest[0])} {body(rest[1])} {body(rest[2])})"
    return text(s)


def function(parameters, variables, result, statements):
    types = [chain("M.Ty", [text(ty) for ty in it]) for it in (parameters, variables)]
    return (f"record {{generics = record {{parameter_count = 0; terms = nil M.Term}}; parameters = {types[0]}; result = {text(result)}; "
            f"variables = {types[1]}; body = {body(statements)}}}")


def type_definition(variants):
    variants = chain("(List M.Ty)", [chain("M.Ty", [text(ty) for ty in it]) for it in variants])
    layout = "record {orders = nil (List ℕ); discriminants = nil ℤ; tag = none; align = 1; valid = none}"
    return (f"record {{generics = record {{parameter_count = 0; terms = nil M.Term}}; variants = {variants}; "
            f"repr = {layout}; hides_niche = false}}")


# ## The programs. Local 1 is for tests. The functions besides `main` call themselves, so they don't go into it.

def expect(x, n):
    """Ends the program unless the local is this number."""
    return [assign(1, binary("M.eq", copy(x), number(n))), ("M.cond", copy(1), [], [("M.return", number(WRONG, BYTE))])]


# 1 adds the numbers up to its argument. 2 adds 1 to a word as often as its second argument says.
# 3 stores 9 where the pointer leads to that it finds, and calls itself once.
SUM = function([WORD], [BOOL, WORD, WORD], WORD, [
    assign(1, binary("M.eq", copy(0), number(0))),
    ("M.cond", copy(1), [("M.return", number(0))], []),
    assign(2, binary(MINUS, copy(0), number(1))),
    call(3, 1, copy(2)),
    assign(2, binary(PLUS, copy(0), copy(3))),
    ("M.return", copy(2))])
COUNT = function([POINTER, WORD], [WORD, BOOL], WORD, [
    assign(3, binary("M.eq", copy(1), number(0))),
    ("M.cond", copy(3), [("M.return", number(0))], []),
    load(2, at(0)),
    assign(2, binary(PLUS, copy(2), number(1))),
    store(at(0), copy(2)),
    assign(2, binary(MINUS, copy(1), number(1))),
    call(2, 2, copy(0), copy(2)),
    ("M.return", copy(2))])
THROUGH = function([POINTER, WORD], [WORD, BOOL, POINTER], WORD, [
    load(4, at(0, POINTER)),
    store(at(4), number(9)),
    assign(3, binary("M.eq", copy(1), number(0))),
    ("M.cond", copy(3), [("M.return", number(0))], []),
    call(2, 3, copy(0), number(0)),
    ("M.return", copy(2))])

# Counts a pair's second word down from 3 and its first one up from 55, puts that into an enum, and looks at all of it.
KEPT = function([], [POINTER, BOOL, WORD, PAIR, WORD, POINTER, CHOICE, NUMBER], BYTE, [
    call(2, 1, number(10)),
    ("M.with_storage", 0, PAIR, [
        store(field(at(0, PAIR), 0), copy(2)),
        store(field(at(0, PAIR), 1), number(3)),
        ("M.block", [("M.loop", [
            load(2, field(at(0, PAIR), 1)),
            assign(1, binary("M.eq", copy(2), number(0))),
            ("M.cond", copy(1), [("M.exit", 1)], []),
            assign(2, binary(MINUS, copy(2), number(1))),
            store(field(at(0, PAIR), 1), copy(2)),
            load(2, field(at(0, PAIR), 0)),
            assign(2, binary(PLUS, copy(2), number(1))),
            store(field(at(0, PAIR), 0), copy(2))])]),
        ("M.with_storage", 5, CHOICE, [
            load(3, at(0, PAIR)),
            assign(4, ("M.extract", copy(3), 0, 0)),
            assign(6, ("M.construct", CHOICE, 0, [copy(4)])),
            store(at(5, CHOICE), copy(6)),
            assign(7, ("M.variant_at", at(5, CHOICE))),
            assign(1, ("M.binary", "M.eq", NUMBER, copy(7), number(0, NUMBER))),
            ("M.cond", copy(1), [], [("M.return", number(WRONG, BYTE))]),
            load(6, at(5, CHOICE)),
            assign(4, ("M.extract", copy(6), 0, 0)),
            *expect(4, 58),
            ("M.return", number(RIGHT, BYTE))])])])

# The addresses go into a call, into memory, into a local on one of two ways, to an atomic operation, and to an element that is computed.
# Each variable has a local of its own, so nothing else keeps the pass from it.
NOT_KEPT = function([], [POINTER, BOOL, WORD, POINTER, POINTER, POINTER, POINTER, POINTER, POINTER, POINTER, THREE], BYTE, [
    ("M.with_storage", 0, WORD, [
        store(at(0), number(5)), call(2, 2, copy(0), number(3)), load(2, at(0)), *expect(2, 8)]),
    ("M.with_storage", 3, WORD, [("M.with_storage", 4, POINTER, [
        store(at(3), number(5)), store(at(4, POINTER), copy(3)), call(2, 3, copy(4), number(1)), load(2, at(3)), *expect(2, 9)])]),
    ("M.with_storage", 5, WORD, [("M.with_storage", 6, WORD, [
        store(at(5), number(5)), store(at(6), number(6)),
        call(2, 1, number(1)),
        assign(1, binary("M.eq", copy(2), number(1))),
        ("M.cond", copy(1), [assign(7, ("M.operand", copy(5)))], [assign(7, ("M.operand", copy(6)))]),
        store(at(7), number(7)), load(2, at(5)), *expect(2, 7), load(2, at(6)), *expect(2, 6)])]),
    ("M.with_storage", 8, WORD, [
        store(at(8), number(5)),
        assign(2, ("M.intrinsic", ("M.fetch", PLUS, "M.seq_cst", WORD), [copy(8), number(5)])), *expect(2, 5),
        load(2, at(8)), *expect(2, 10)]),
    ("M.with_storage", 9, THREE, [
        assign(10, ("M.construct", THREE, 0, [number(5), number(6), number(7)])),
        store(at(9, THREE), copy(10)),
        call(2, 1, number(1)),
        store(("M.further", at(9), copy(2)), number(8)),
        load(2, field(at(9, THREE), 1)), *expect(2, 8)]),
    ("M.return", number(RIGHT, BYTE))])

HEAD = """from Build.Terms use cons, nil
from Prim.Native.Nat use ℕ
from RattleIntegers.Integer use ℤ
use RattleLanguage.Syntax as M
from std.Bool use false, true
from std.List use List, [], ◌∷◌
from std.Option use none, some
"""
WHOLE = """from Build.{indices} use value as indices
from Prim.Native.Nat use ℕ
from RattleLanguage.Limits use CompilationConfig
from RattleMini.Index use source_of
from RattleMini.Source use Source

abbrev pub limits : CompilationConfig
limits = record {{ max_type_depth = 0x40 }}

abbrev pub main : ℕ
main = 0x0

abbrev pub value : Source
value = source_of limits indices main
"""
PROVED = """from Build.Indices use value as indices
from Build.Whole use limits, main
from RattleMini.Index use source_of
from RattleMini.Source use Source

abbrev pub value : Source
value = source_of limits indices main
"""
CRATES = """from RattleGuarantees.Crates use CrateCode
from std.List use List, []

abbrev pub value : List CrateCode
value = []
"""


def project(folder, name, *libraries):
    """An empty library that sees these and all that they see."""
    mounts = {}
    for library in libraries:
        said = (library / "antt-project.json").read_text()
        mounts[re.search(r'"name": "(.*?)"', said)[1]] = library
        mounts |= {it: (library / path).resolve() for it, path in re.findall(r'"([\w.]+)": "(\.\./[^"]*)"', said)}
    lines = ",\n".join(f'"{it}": "{path}"' for it, path in sorted(mounts.items()))
    (folder / "src").mkdir(parents=True)
    (folder / "antt-project.json").write_text(
        f'{{"name": "{name}", "src": "src", "mounts": {{\n{lines}\n}}, "native-extensions": ["nat", "char", "string"]}}\n')


def run(folder, what, *command):
    done = subprocess.run(command, cwd=folder, capture_output=True, text=True, env={**os.environ, "ANTT": antt})
    if done.returncode:
        said = [line[:400] for line in (done.stdout + done.stderr).split("\n") if not re.search("note:|warning:", line)]
        sys.exit(f"error: {what}\n" + "\n".join(said[-30:]))


def listing(folder):
    """The library's modules."""
    names = sorted(path.stem for path in (folder / "src").glob("*.antt") if path.stem != "Lib")
    (folder / "src/Lib.antt").write_text("".join(f"pub mod {name}\n" for name in names))


def cases():
    folder = work / "cases"
    project(folder, "Tests", passes)
    said = (here / "Variables.antt").read_text()
    (folder / "src/Variables.antt").write_text(said)
    listing(folder)
    run(folder, "AnTT computes something else for a case", antt, "check", "-j", os.environ.get("JOBS", "8"), "src/Variables.antt")
    count = [len(re.findall(rf"≡ {it}$", said, re.M)) for it in ("true", "false")]
    print(f"cases: ok, {count[0]} are kept and {count[1]} aren't", flush=True)


def program(name, main, with_passes):
    """Compiles it, and gives its folder."""
    folder = work / (name if with_passes else f"{name}-without")
    project(folder, "Build", tree / "bootstrap/proof", tree / "logic/generated", passes)
    source = folder / "src"
    items = [("M.TypeDefinition", type_definition(it)) for it in TYPES.values()]
    items += [("M.Function", it) for it in (main, SUM, COUNT, THROUGH)]
    source.joinpath("Mir1.antt").write_text(
        HEAD + "".join(f"\nabbrev pub item{i} : {ty}\nitem{i} = {it}\n" for i, (ty, it) in enumerate(items)))
    index = "empty"
    for place, id_ in enumerate(TYPES):
        index = f"(node {index} {id_} (λ _. Mir1.item{place}) empty)"
    functions = "empty"
    for id_ in range(4):
        functions = f"(node {functions} {id_} (λ _. Mir1.item{len(TYPES) + id_}) empty)"
    kinds = {"types": ("M.TypeDefinition", index), "impls": ("M.Impl", "empty"), "functions": ("M.Function", functions),
             "statics": ("M.Static", "empty"), "thread_locals": ("M.ThreadLocal", "empty")}
    source.joinpath("Indices.antt").write_text(
        HEAD + "use Build.Mir1\nfrom RattleMini.Index use Index, Indices, empty, node\n"
        + "".join(f"\nabbrev pub {kind} : Index {ty}\n{kind} = {it}\n" for kind, (ty, it) in kinds.items())
        + f"\nabbrev pub value : Indices\nvalue = record {{ {' '.join(f'{kind} = {kind};' for kind in kinds)} }}\n")
    source.joinpath("Whole.antt").write_text(WHOLE.format(indices="NewIndices" if with_passes else "Indices"))
    source.joinpath("Proved.antt").write_text(PROVED)
    source.joinpath("Crates.antt").write_text(CRATES)
    source.joinpath("Terms.antt").write_text((tree / "bootstrap/recheck/Terms.antt").read_text())
    if with_passes:
        (folder / "optimized").mkdir()
        run(folder, f"the passes stopped at {name}", passes / "optimize.sh", "src", "optimized")
        for path in (folder / "optimized").iterdir():
            path.rename(source / path.name)
    listing(folder)
    if with_passes:
        run(folder, f"AnTT refuses the evidence for {name}", antt, "check", "-j", os.environ.get("JOBS", "8"), *LIMITS, "src/Finished.antt")
    (folder / "statics").write_text("")
    run(folder, f"{name} doesn't compile", "bash", tree / "bootstrap/assemble.sh", "program")
    return folder


def main():
    cases()
    emulator = [] if platform.machine() == "aarch64" else ["qemu-aarch64"]
    for name, code in (("kept", KEPT), ("not_kept", NOT_KEPT)):
        for with_passes in (False, True):
            folder = program(name, code, with_passes)
            status = subprocess.run([*emulator, folder / "program"]).returncode
            if status != RIGHT:
                sys.exit(f"error: {name} ends with status {status} {'with' if with_passes else 'without'} the passes")
        lines = (folder / "src/New1.antt").read_text().split("\n")
        [own] = [line for line in lines if "= " + "record" in line and "M.with_storage" in line]
        accesses = len(re.findall(r"M\.(?:load|store|variant_at|further|fetch) ", own))
        steps = len(re.findall(r"\bkeeps \d", (folder / "src/Evidence1.antt").read_text()))
        if name == "kept" and (accesses or not steps):
            sys.exit(f"error: {accesses} loads and stores are left, though each variable can be kept")
        if name == "not_kept" and steps:
            sys.exit("error: the passes keep a variable whose address goes elsewhere")
        print(f"{name}: ok, status {status} with the passes and without, {accesses} loads and stores are left", flush=True)


if __name__ == "__main__":
    main()
