#!/usr/bin/env python3
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0

"""refuse_passes.py WORK [COUNT]: AnTT has to refuse what the passes over MIR wrote, if one thing in it is wrong.

WORK is the folder in which recheck.sh made a program. A small one will do: each case takes as long as AnTT needs for it. ANTT
names the checker, and JOBS its processes. This copies WORK's modules and caches to a folder of its own, changes one place,
and checks `Result.antt`, which recheck.sh gives to AnTT's core. COUNT is how many places it tries for each way to change a
function; 1 if it isn't given. The places are the same each time.

A case counts as refused only if AnTT finds that two things differ which have to be the same. If it stops for anything else, such
as a name that isn't there, the case shows nothing, and this ends with an error. So it does if a case is accepted, or the right files aren't."""
import collections
import os
import pathlib
import random
import re
import shutil
import subprocess
import sys
import tempfile

work, count = pathlib.Path(sys.argv[1]).resolve(), int(sys.argv[2]) if len(sys.argv) > 2 else 1
scratch = pathlib.Path(tempfile.mkdtemp(prefix="refuse-"))
right = {path.name: path.read_text() for path in (work / "src").glob("*.antt")}
DIFFERS = {"TypeMismatch", "BoundaryMismatch"}
number = r"\((\d+)\)"

# What the passes wrote.
instances = dict(re.findall(r"\b(\d+) \(λ _\. record \{id = (\d+);", right["Instances.antt"]))
place = {}  # for each id, the number of its modules and that of its function there
for name, text in right.items():
    if part := re.fullmatch(r"Evidence(\d+)\.antt", name):
        for own, id_ in re.findall(r"^done(\d+) = record \{ id = (\d+);", text, re.M):
            place[id_] = (part[1], own)
old = re.findall(r"\b(\d+) \(λ _\. Mir\d+\.item\d+\)", right["Indices.antt"].split("\nfunctions = ")[1].split("\n")[0])
written = [name for name in right if re.fullmatch(r"(New|Evidence)\d+\.antt|(Finished|Instances|NewIndices)\.antt", name)]


class Nothing(Exception):
    """There is no such place in this program."""


def edit(name, pattern, new, rng, within=r"(?s).*"):
    """Changes one of the places in a file that match, and says how."""
    text = right[name]
    part = re.search(within, text, re.M)
    found = [m for m in re.compile(pattern).finditer(text, part.start(), part.end()) if new(m) != m[0]]
    if not found:
        raise Nothing
    one = rng.choice(found)
    (scratch / "src" / name).write_text(text[:one.start()] + new(one) + text[one.end():])
    was, now = (re.sub(r"\s+", " ", it)[:60] for it in (one[0], new(one)))
    return f"{name}:{text.count(chr(10), 0, one.start()) + 1}, {was} becomes {now}"


def body(pattern, new):
    """In the code of a new function."""
    return lambda rng: anywhere("New", pattern, new, rng)


def recipe(pattern, new):
    """In what the passes say of how to make one."""
    return lambda rng: anywhere("Evidence", pattern, new, rng)


def anywhere(kind, pattern, new, rng):
    files = sorted(name for name in right if re.fullmatch(kind + r"\d+\.antt", name))
    rng.shuffle(files)
    for name in files:
        try:
            return edit(name, pattern, new, rng)
        except Nothing:
            pass
    raise Nothing


def whole(name, pattern, new):
    return lambda rng: edit(name, pattern, new, rng)


def end_of(text, at):
    depth = 0
    while True:
        depth += (text[at] == "(") - (text[at] == ")")
        at += 1
        if not depth:
            return at


def left_out(kind):
    """A statement goes."""
    def change(rng):
        files = [name for name in sorted(right) if re.fullmatch(r"New\d+\.antt", name)]
        places = [(name, m.start()) for name in files for m in re.finditer(rf"\(M\.seq \(M\.{kind} ", right[name])]
        if not places:
            raise Nothing
        name, at = rng.choice(places)
        text, end = right[name], end_of(right[name], at)
        rest = end_of(text, at + len("(M.seq ")) + 1
        (scratch / "src" / name).write_text(text[:at] + text[rest:end - 1] + text[end:])
        return f"{name}:{text.count(chr(10), 0, at) + 1}, {text[at + 7:rest - 1][:80]}"
    return change


def exchanged(rng):
    """Two stores, one right after the other, change places."""
    places = []
    for name in sorted(right):
        if re.fullmatch(r"New\d+\.antt", name):
            text = right[name]
            for m in re.finditer(r"\(M\.seq (?=\(M\.store )", text):
                middle = end_of(text, m.end())
                if text.startswith(" (M.seq (M.store ", middle):
                    begin = middle + len(" (M.seq ")
                    end = end_of(text, begin)
                    if text[m.end():middle] != text[begin:end]:
                        places.append((name, m.end(), middle, begin, end))
    if not places:
        raise Nothing
    name, at, middle, begin, end = rng.choice(places)
    text = right[name]
    (scratch / "src" / name).write_text(text[:at] + text[begin:end] + text[middle:begin] + text[at:middle] + text[end:])
    return f"{name}:{text.count(chr(10), 0, at) + 1}, {text[at:middle][:80]} goes behind {text[begin:end][:80]}"


def rename(one, other):
    """The id goes everywhere, so only what the two stand for can be in the way."""
    for name in written:
        (scratch / "src" / name).write_text(re.sub(rf"\b{one}\b", other, right[name]))
    return f"{one} becomes {other}"


def twins(rng):
    of = collections.defaultdict(list)
    for id_, generic in instances.items():
        of[generic].append(id_)
    pairs = [ids for ids in of.values() if len(ids) > 1]
    if not pairs:
        raise Nothing
    return rename(*rng.sample(rng.choice(pairs), 2))


def strangers(rng):
    if len(set(instances.values())) < 2:
        raise Nothing
    one, other = rng.sample(list(instances), 2)
    while instances[one] == instances[other]:
        one, other = rng.sample(list(instances), 2)
    return rename(one, other)


def local_type(rng):
    """The type of a local of an instance."""
    other = {"M.usize": "M.isize", "(M.int M.u8)": "(M.int M.i8)", "(M.int M.u32)": "(M.int M.i32)", "(M.int M.u64)": "(M.int M.i64)",
             "M.bool": "(M.int M.u8)", "M.raw_pointer": "M.usize", "M.non_null": "M.raw_pointer", "M.unit": "M.bool"}
    for id_ in rng.sample(list(instances), len(instances)):
        part, own = place[id_]
        try:
            return edit(f"New{part}.antt", r"(?<=\(cons M\.Ty )(" + "|".join(map(re.escape, other)) + r")(?= )", lambda m: other[m[0]], rng,
                        rf"(?<=^item{own} = ).*variables = .*?; body")
        except (Nothing, AttributeError):
            pass
    raise Nothing


# Without a variable that is kept by its fields there are no locals that only help, and this number says nothing.
HELPERS = r"keeps (\d+)(?= [^\[]*\[[^\]]*\(more )"
first = r"^part1 = \[ Evidence1\.done0, Evidence1\.done1, "
FUNCTIONS = {
    "another constant": body(rf"\(M\.constant M\.usize {number}\)", lambda m: f"(M.constant M.usize ({int(m[1]) + 1}))"),
    "another local": body(rf"\(M\.operand \(M\.copy {number}\)\)", lambda m: f"(M.operand (M.copy ({int(m[1]) + 1})))"),
    "another operator": body(r"M\.add M\.wrapping", lambda m: "M.sub M.wrapping"),
    "another field": body(rf"(\(M\.field_of \(M\.deref \(M\.copy \(\d+\)\) \(M\.generic \(\d+\)\)\) \(\d+\)) {number}\)", lambda m: f"{m[1]} ({int(m[2]) + 1}))"),
    "two arguments change places": body(r"\(cons M\.Operand (\(M\.copy \(\d+\)\)) \(cons M\.Operand (\(M\.copy \(\d+\)\)) ",
                                       lambda m: f"(cons M.Operand {m[2]} (cons M.Operand {m[1]} "),
    "a call of another function": body(rf"\(M\.function {number}", lambda m: f"(M.function ({old[0] if m[1] != old[0] else old[1]})"),
    "a call of a function that isn't there": body(rf"\(M\.function {number}", lambda m: f"(M.function ({int(m[1]) ^ 1})"),
    "an atomic access in another order": body(r"M\.atomic_(load|store) M\.(seq_cst|acquire_release)\b",
                                             lambda m: f"M.atomic_{m[1]} M.{'acquire_release' if m[2] == 'seq_cst' else 'seq_cst'}"),
    "a store is left out": left_out("store"),
    "a call is left out": left_out("call"),
    "two stores change places": exchanged,
    "another type for a local of an instance": local_type,
    "a value that is used counts as dead": recipe(r"(cleans \[[^\]]*?)true", lambda m: m[1] + "false"),
    "a value that is dead counts as used": recipe(r"(cleans \[[^\]]*?)false", lambda m: m[1] + "true"),
    "a variable isn't kept in locals": recipe(r"variable [^,\]]*, ", lambda m: ""),
    "none is": recipe(r"\[ variable [^\]]*\]", lambda m: "[]"),
    "another variable is": recipe(r"variable (\d+)", lambda m: f"variable {int(m[1]) + 1}"),
    "a variable has another type": recipe(r"(variable \d+) (\d+)", lambda m: f"{m[1]} {int(m[2]) + 1}"),
    "a new local has another type": recipe(r"(keeps \d+ .*?\(M\.generic )(\d+)", lambda m: f"{m[1]}{int(m[2]) + 1}"),
    "the locals that only help begin too early": recipe(HELPERS, lambda m: f"keeps {int(m[1]) - 1}"),
    "they begin too late": recipe(HELPERS, lambda m: f"keeps {int(m[1]) + 1}"),
    "a new local is missing": recipe(r"(keeps \d+ )\(cons M\.Ty \(M\.generic \d+\) (.*?)\)(?= \[)", lambda m: m[1] + m[2]),
    "a field isn't kept": recipe(r"\(more in_one no_more\)", lambda m: "no_more"),
    "a field is kept twice": recipe(r"\(more in_one no_more\)", lambda m: "(more in_one (more in_one no_more))"),
    "a field isn't taken apart": recipe(r"(\(more )\(by_field \d+ (?:\(more in_one )+no_more\)+(?= )", lambda m: m[1] + "in_one"),
    "another function goes in at a call": recipe(r"goes_in (\d+)", lambda m: f"goes_in {next(i for i in place if i != m[1])}"),
    "a call names another instance": recipe(r"as_instance (\d+)", lambda m: f"as_instance {next(i for i in instances if i != m[1])}"),
    "other generic arguments for an instance": whole("Instances.antt", r"(?<=generic_args = \[ )c(\d+)", lambda m: f"c{int(m[1]) + 1 if int(m[1]) == 0 else 0}"),
    "another generic function for an instance": whole("Instances.antt", r"(?<=record \{id = )(\d+)", lambda m: old[0]),
    "two instances of one function under one id": twins,
    "instances of two functions under one id": strangers,
    "an instance under the id of an old function": lambda rng: rename(rng.choice(list(instances)), rng.choice([i for i in old if i not in place])),
    "an instance under the id of its generic function": lambda rng: (lambda one: rename(one, instances[one]))(rng.choice(list(instances))),
}
PROGRAMS = {
    "a function that changed isn't in the list": whole("Finished.antt", r"(?m)" + first, lambda m: "part1 = [ Evidence1.done1, "),
    "one is in the list twice, and another isn't": whole("Finished.antt", r"(?m)" + first, lambda m: "part1 = [ Evidence1.done1, Evidence1.done1, "),
    "the old code of a function that changed": whole("NewIndices.antt", r"New1\.item0\b", lambda m: re.search(r"\(λ _\. (Mir\d+\.item\d+)\)", right["Indices.antt"].split("\nfunctions = ")[1])[1]),
    "the code of another new function": whole("NewIndices.antt", r"New1\.item0\b", lambda m: "New1.item1"),
    "the evidence is about the new program": whole("Source.antt", r"Build\.Proved", lambda m: "Build.Whole"),
    "a program that has none of the functions": whole("Source.antt", r"(?s)from RattleLinux\..*functions = whole\.functions",
                                                       lambda m: "from std.Option use none\n" + m[0].replace("whole.functions", "λ _. none")),
}


def fresh():
    for name in ("src", "build.cache"):
        shutil.rmtree(scratch / name, ignore_errors=True)
        shutil.copytree(work / name, scratch / name)


def check():
    # With other limits than recheck.sh's, AnTT finds nothing in its caches.
    run = subprocess.run([os.environ.get("ANTT", "antt"), "check", "-j", os.environ.get("JOBS", "8"), "--step-limit", "400000000000", "--memory-limit", "256GiB",
                          "src/Result.antt"], cwd=scratch, env={**os.environ, "ANTT_CACHE_DIR": str(scratch / "build.cache")}, capture_output=True, text=True)
    said = run.stdout + run.stderr
    found = [f for f in re.findall(r"^\S*?(\w+\.antt):(\d+):\d+: (\w+): (.*)$", said, re.M) if f[2] not in ("warning", "note", "DependsOnUnadmitted")]
    return run.returncode, found, said


try:
    shutil.copy(work / "antt-project.json", scratch)
    fresh()
    code, _, said = check()
    if code:
        sys.exit("error: AnTT refuses the right files, so nothing here would mean anything\n" + said[-2000:])
    print("accepted  the files as they are", flush=True)
    results = collections.Counter()
    for name, change in [*((name, change) for name, change in FUNCTIONS.items() for _ in range(count)), *PROGRAMS.items()]:
        rng = random.Random(f"{name} {results.total()}")
        fresh()
        try:
            how = change(rng)
        except Nothing:
            print(f"no place  {name}", flush=True)
            continue
        code, found, said = check()
        # A name that is spoiled may be missed elsewhere too, so what counts is that all that AnTT finds are differences.
        result = "ACCEPTED" if not code else "refused" if found and all(f[2] in DIFFERS for f in found) else "BROKEN"
        results[result] += 1
        print(f"{result:8}  {name}: {how}", flush=True)
        for file, line, kind, what in found[:1] if result == "refused" else found[:4]:
            print(f"          {file}:{line}: {kind}: {what[:200]}")
        if result == "BROKEN" and not found:
            print(said[-1500:])
    print(", ".join(f"{n} {result}" for result, n in results.items()))
    if results["ACCEPTED"] or results["BROKEN"] or not results["refused"]:
        sys.exit("error: not all were refused as they should be")
finally:
    shutil.rmtree(scratch, ignore_errors=True)
