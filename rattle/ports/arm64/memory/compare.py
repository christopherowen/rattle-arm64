#!/usr/bin/env python3
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0
"""Compares all results of many small programs in the model of `src/Arm.antt` with those of herd7's aarch64.cat.

The two must be the same, except where the model leaves out one of Arm's rules on purpose, as `may_have_more` says.
There the model may have more results, but none may be missing. Of the named tests it must have one more for
`CoRR+ldr+str`, and for no other, which shows that the comparison sees a difference. AnTT computes the model's results
from the trusted text itself: `src/Litmus` tries every execution, and what decides whether one is allowed is proved
right.

Needs herd7, and `antt` or its path in ANTT. Each of JOBS (4) processes may take 2 GB. Uses the programs of
`../tests/litmus`, and some of its own: with one, two and four bytes at a time, and with stores that depend on what
was loaded.

usage: compare.py [MOST] [SEED]    at most MOST programs of each larger set, taken at random
"""
import itertools, json, math, multiprocessing, os, random, re, subprocess, sys, tempfile, time
here = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, os.path.join(here, '..', 'tests', 'litmus'))
import compare, litmus

ANTT = os.environ.get('ANTT', 'antt')
LIBRARIES = os.path.join(here, '..', '..', '..', '..', 'antt', 'lib')
MOST_EXECUTIONS = 5000  # of one program: AnTT would need too much memory for a larger one, so it is left out

# ## Programs
#
# As in litmus.py, but a place is (address, size) in `x`, which has four bytes, and `ties` says what depends on a load:
# {(thread, operation): (KIND, load)}, where KIND is data, addr, ctrl, or csel for a value that `csel` picks.

def place(op): return op[2] if op[0] in ('load', 'store') else op[1] if op[0] != 'fence' else None

def on_bytes(program):
    """The program of litmus.py with one byte for each place, and with numbers that fit a byte however they add up."""
    at, adds, out = {p: (n, 1) for n, p in enumerate(litmus.places(program))}, 0, []
    for thread in program:
        out.append([])
        for op in thread:
            if op[0] == 'add': adds += 1; op = op[:2] + (8 * 2 ** adds,)
            if op[0] == 'cas' and op[2] == 999: op = op[:2] + (255, op[3])
            out[-1].append(tuple(at.get(part, part) if type(part) is str else part for part in op))
    return out

def test(name, program, ties):
    """The litmus test, and what it shows: (name, bytes) for each."""
    columns, seen = [], []
    for t, thread in enumerate(program):
        code = []
        for i, op in enumerate(thread):
            kind, load = ties.get((t, i), (None, None))
            if kind == 'ctrl': code += [f'CBNZ W{3 * load},L{t}{i}', f'L{t}{i}:']
            if op[0] == 'fence': code.append('DMB ISH'); continue
            (at, size), result, value, address = place(op), 3 * i, 3 * i + 1, 3 * i + 2
            end = f'{dict([(1, "B"), (2, "H"), (4, "")])[size]} W'
            if kind == 'addr': code += [f'EOR X{address},X{3 * load},X{3 * load}', f'ADD X{address},X20,X{address}', f'ADD X{address},X{address},#{at}']
            else: code.append(f'ADD X{address},X20,#{at}')
            if kind == 'data': code += [f'EOR W{value},W{3 * load},W{3 * load}', f'ADD W{value},W{value},#{op[-1]}']
            elif op[0] != 'load': code += [f'MOV W{value},#{op[-1] % 2 ** 16}'] + [f'MOVK W{value},#{op[-1] >> 16},LSL #16'] * (size == 4)
            if kind == 'csel': code += [f'CMP W{3 * load},#1', f'CSEL W{value},W{value},W{value},EQ']
            if op[0] in ('load', 'store'): code.append(f'{op[1].upper()}{end}{result if op[0] == "load" else value},[X{address}]')
            if op[0] == 'cas': code += [f'MOV W{result},#{op[2]}', f'CASAL{end}{result},W{value},[X{address}]']
            if op[0] in ('swap', 'add'): code.append(f'{dict(swap="SWPAL", add="LDADDAL")[op[0]]}{end}{value},W{result},[X{address}]')
            if op[0] in litmus.READS: seen.append((f'{t}:X{result}', size))
        columns.append(code)
    start = ' '.join(['uint32_t x;'] + [f'{t}:X20=x;' for t in range(len(program))])
    seen.append(('x', 4))
    return (f'AArch64 {name}\n{{ {start} }}\n{litmus.table(columns, [f"P{t}" for t in range(len(program))])}\n'
            f'locations [{" ".join(it + ";" for it, _ in seen)}]\nexists (x=-1)\n', seen)

def executions(program):
    """At most how many the model has to try. A `casal` can go three ways, and stores in two of them."""
    ops = [op for thread in program for op in thread if op[0] != 'fence']
    total = 0
    for does_store in itertools.product(*[dict(load=[0], cas=[1, 1, 0]).get(op[0], [1]) for op in ops]):
        stores = [sum(it for it, op in zip(does_store, ops) if covers(op, b)) for b in range(4)]
        total += math.prod(map(math.factorial, stores)) * math.prod(stores[b] + 1 for op in ops if op[0] in litmus.READS for b in range(4) if covers(op, b))
    return total

def covers(op, b): return place(op)[0] <= b < sum(place(op))

def overlap(p, q): return any(covers(p, b) and covers(q, b) for b in range(4))

def is_small(program): return compare.is_quick(program) and executions(program) <= MOST_EXECUTIONS

def always_stores(program, op):
    """Whether this is a `casal` that wants the 0 that memory has at first, where nothing else stores."""
    return op[0] == 'cas' and op[2] == 0 and not any(
        it is not op and it[0] in ('store', 'swap', 'add', 'cas') and overlap(it, op) for thread in program for it in thread)

def is_ordered(program, ties, t, i, j):
    """Whether the model orders operation `i` of thread `t` before its operation `j`, if need be by way of others. A `casal`
    orders all that is before it only if it stores, so here it has to be one that always does."""
    p, q = program[t][i], program[t][j]
    return ('fence' in (p[0], q[0]) or p[0] in ('swap', 'add', 'cas') or p[1] in ('ldapr', 'ldar') or q[0] in ('swap', 'add') or q[1] == 'stlr'
            or always_stores(program, q) or p[1] == 'stlr' and (q[1] == 'ldar' or q[0] == 'cas') or q[0] == 'store' and i in needs(ties, t, j)
            or any(is_ordered(program, ties, t, i, k) and is_ordered(program, ties, t, k, j) for k in range(i + 1, j)))

def may_have_more(program, ties):
    """Whether one of the rules that the model leaves out orders two operations of a thread, `p` first, that the model
    doesn't. `lmrs` can't matter here: it would need a fourth operation after the load that reads its thread's store."""
    for t, thread in enumerate(program):
        written = [op for s, other in enumerate(program) if s != t for op in other if op[0] in ('store', 'swap', 'add', 'cas')]
        for i, j in itertools.combinations(range(len(thread)), 2):
            p, q = thread[i], thread[j]
            if is_ordered(program, ties, t, i, j): continue
            if q[0] in ('load', 'cas') and ties.get((t, j)) == ('addr', i): return True  # dob
            if not overlap(p, q): continue
            if p[1] == 'ldr' and q[0] in ('load', 'cas') and any(overlap(q, it) for it in written): return True  # Exp-haz-ob
            if q[1] == 'str': return True  # lmws
    return False

def chance(rng, kinds, places, is_tied=False):
    """Two or three threads, of at most 3 and 2."""
    make = dict(dmb=lambda p, n: ('fence',), swpal=lambda p, n: ('swap', p, n), ldaddal=lambda p, n: ('add', p, n),
                casal=lambda p, n: ('cas', p, 0, n), casal_fails=lambda p, n: ('cas', p, 77, n),
                **{it: lambda p, n, it=it: ('load', it, p) for it in ('ldr', 'ldapr', 'ldar')},
                **{it: lambda p, n, it=it: ('store', it, p, n) for it in ('str', 'stlr')})
    while True:
        threads, count, program, ties = rng.choice([2, 2, 3]), 0, [], {}
        for t in range(threads):
            program.append([])
            for i in range(rng.randrange(1, 6 - threads)):
                count += 1; p = rng.choice(places)
                op = make[rng.choice(kinds)](p, sum(count + 16 * b << 8 * b for b in range(p[1]))); program[-1].append(op)
                loads = [n for n, it in enumerate(program[-1][:i]) if it[0] == 'load']
                if is_tied and loads and op[0] != 'fence' and rng.random() < .7:
                    ties[t, i] = (rng.choice(['addr', 'ctrl'] + ['data', 'csel'] * (op[0] == 'store')), rng.choice(loads))
        if is_small(program) and bool(ties) == is_tied: return program, ties

# ## The model

def needs(ties, t, n):
    """The loads that the store of an instruction needs."""
    return sorted({load for (s, i), (kind, load) in ties.items() if s == t and (i == n or i < n and kind in ('addr', 'ctrl'))})

def in_antt(program, ties):
    out, first = [], 0
    for t, thread in enumerate(program):
        for i, op in enumerate(thread):
            if op[0] == 'fence': it = f'fence {t}'
            else:
                where = f'{t} {place(op)[0]} {place(op)[1]}'
                if op[0] == 'load': it = f'load {op[1]} {where}'
                if op[0] == 'store': it = f'store {op[1]} {where} {op[3]}'
                if op[0] == 'swap': it = f'swap (λ _. {op[2]}) {where}'
                if op[0] == 'add': it = f'swap (λ old. old + {op[2]}) {where}'
                if op[0] == 'cas': it = f'casal {where} {op[2]} {op[3]}'
            loads = needs(ties, t, i)
            out.append(f'needing [ {", ".join(str(first + n) for n in loads)} ] ({it})' if loads else it)
        first += len(thread)
    return f'results 4 [ {", ".join(out)} ]'

def in_model(folder, programs):
    """All results of each program, as bytes: what each instruction read, and then what `x` has."""
    os.mkdir(f'{folder}/src')
    mounts = dict(ArmMemory=here, native=f'{LIBRARIES}/native', std=LIBRARIES)
    with open(f'{folder}/antt-project.json', 'w') as file:
        json.dump({'name': 'Programs', 'mounts': {name: os.path.relpath(it, folder) for name, it in mounts.items()}, 'native-extensions': ['nat', 'char', 'string']}, file)
    with open(f'{folder}/src/Lib.antt', 'w') as file:
        file.write('from ArmMemory.Arm use ldapr, ldar, ldr, stlr, str\nfrom ArmMemory.Litmus.Programs use casal, fence, load, needing, results, store, swap\n'
                   'from Prim.Native.Nat use ℕ, ◌+◌\nfrom std.List use List, [], ◌∷◌\n')
        for n, it in enumerate(programs): file.write(f'\nfound_{n} : List (List ℕ)\nfound_{n} = {in_antt(*it)}\n')
    out = []
    for n in range(len(programs)):
        run = subprocess.run([ANTT, 'nf', '--step-limit', '1000000000000', '--memory-limit', '2000MiB', f'{folder}/src/Lib.antt', f'found_{n}'], capture_output=True, text=True)
        if run.returncode: raise RuntimeError(f'antt: {programs[n]}: {run.stderr[-500:]}')
        if not re.fullmatch(r'(\((\d+ ∷ )+\[\]\) ∷ )+\[\]\s*', run.stdout): raise RuntimeError(f'antt gives no list of results: {programs[n]}: {run.stdout[:500]}')
        out.append({tuple(map(int, re.findall(r'\d+', it))) for it in re.findall(r'\(([^()]*)\)', run.stdout)})
    return out

# ## The comparison

def work(programs):
    tests = [test(f'T{n}', *it) for n, it in enumerate(programs)]
    found = litmus.in_herd({f'T{n}': text for n, (text, _) in enumerate(tests)}, '-model', 'aarch64.cat', '-variant', 'mixed')
    with tempfile.TemporaryDirectory() as folder: ours = in_model(folder, programs)
    out = []
    for n, ((_, seen), model) in enumerate(zip(tests, ours, strict=True)):
        arm = {tuple(b for what, size in seen for b in it[what.lower()].to_bytes(size, 'little')) for it in found[f'T{n}'][1]}
        if not arm or {len(it) for it in arm | model} != {sum(size for _, size in seen)}: raise RuntimeError(f'not all results have all bytes: {programs[n]}')
        out.append((programs[n], len(arm), len(model), sorted(arm - model), sorted(model - arm)))
    return out

def check(pool, title, programs, known=None):
    """`known` has each program with more results in the model, and these results."""
    start = time.time()
    rows = [row for part in pool.imap_unordered(work, [programs[n:n + 10] for n in range(0, len(programs), 10)]) for row in part]
    missing, more = [row for row in rows if row[3]], [row for row in rows if row[4]]
    wrong = [row for row in more if not may_have_more(*row[0])]
    print(f'{title}: {len(rows)} programs, {sum(row[1] for row in rows)} results in herd7 and {sum(row[2] for row in rows)} in the model. '
          f'{len(missing)} programs miss one, {len(more)} have more in the model ({len(wrong)} of them may not) ({time.time() - start:.0f} s)', flush=True)
    for name, bad, at in [('MISSING', missing, 3), ('ONE MORE', wrong, 4), ('one more', [] if wrong else more, 4)]:
        if bad: row = min(bad, key=lambda row: len(str(row[0]))); print(f'  {name}, such as', *row[0], row[at][0], flush=True)
    return bool(missing or wrong or not rows or known is not None and [(row[0], row[4]) for row in more] != known)

if __name__ == '__main__':
    most, seed = (int(sys.argv[n]) if len(sys.argv) > n else default for n, default in [(1, 500), (2, 1)])
    rng, ordered, plain = random.Random(seed), compare.STAGE_1, ['ldr', 'str']
    def some(programs):
        programs = [(it, {}) for it in map(on_bytes, filter(litmus.places, programs)) if is_small(it)]
        return programs if len(programs) <= most else rng.sample(programs, most)
    def chances(*how): return [chance(rng, *how) for _ in range(most)]
    named, one, two = litmus.named(), [(n, 1) for n in range(3)], [(0, 1), (1, 1), (2, 1), (0, 2), (0, 2), (2, 2)]
    four = [(0, 4), (0, 4), (0, 2), (2, 2), (0, 1), (3, 1)]
    sets = [
        ('The named tests', [(on_bytes(program), {}) for program, _ in named.values()],
         [((on_bytes(named['CoRR+ldr+str'][0]), {}), [(1, 0, 1, 0, 0, 0)])]),
        ('LB with ldr and str, and each two dependencies', [(on_bytes(litmus.build('LB', 'ldr', 'str')[0]), {(0, 1): (a, 0), (1, 1): (b, 0)})
                                                            for a, b in itertools.product(['data', 'addr', 'ctrl', 'csel'], repeat=2)]),
        ('2 threads of 2, every operation', some(compare.every(ordered, 2, [2]))),
        ('2 threads of 3, ldapr, stlr and a casal that fails', some(compare.every(['ldapr', 'stlr', 'casal_fails'], 2, [3]))),
        ('2 threads of 3, ldapr, stlr and swpal', some(compare.every(['ldapr', 'stlr', 'swpal'], 2, [3]))),
        ('3 threads of 2, ldapr, stlr and swpal', some(compare.every(['ldapr', 'stlr', 'swpal'], 3, [2]))),
        ('4 threads of 1 or 2, ldapr and stlr', some(compare.every(['ldapr', 'stlr'], 4, [1, 2]))),
        ('1 and 2 bytes at a time, every operation', chances(ordered + ['ldapr', 'stlr'] * 2, two)),
        ('The same with ldr and str', chances(ordered + plain * 4, two)),
        ('ldr, str and dependencies', chances(ordered + plain * 4, one, True)),
        ('1, 2 and 4 bytes at a time, every operation', chances(ordered + ['ldapr', 'stlr'] * 2, four)),
        ('The same with ldr and str', chances(ordered + plain * 4, four)),
    ]
    with multiprocessing.Pool(int(os.environ.get('JOBS', '4'))) as pool: bad = [check(pool, *it) for it in sets]
    print('FAIL' if any(bad) else 'PASS'); sys.exit(any(bad))
