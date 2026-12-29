#!/usr/bin/env python3
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0
"""Compares all results of many small programs on ARM64, by herd7's aarch64.cat, with those on a machine with store buffers.

Each access is `ldapr`, `ldar`, `stlr`, `swpal`, `ldaddal` or `casal`, and the fence is `dmb ish`. ARM64 must have no
result that the store buffers don't have. As a check of the comparison, the same with `ldr` and `str` must find some.

What MIR stores plainly goes with `str`, though. So the last set has such stores as well, and threads that wait for each
other's word before they use what another stored. There ARM64 may have no other result where `fields.cat` finds each `str`
settled, as `RunsWellOnArm` has it. As a check, it must have some where it doesn't.

The store buffers here are `litmus.buffered`, which is compared with herd7's own model of x86-64 as well.

herd7 takes long for larger programs. So from the fourth set on, a program has at most 3 operations that read and write,
and from a larger set MOST programs are taken at random.

usage: compare.py [MOST] [SEED] [FROM], where FROM is the number of the set to start at
"""
import itertools, multiprocessing, os, random, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import litmus

def alphabet(kinds, where='xy'):
    """An operation without its number: a write's number says which write it is."""
    every = dict(ldapr=[('load', 'ldapr', p) for p in where], ldar=[('load', 'ldar', p) for p in where], stlr=[('store', 'stlr', p) for p in where],
                 ldr=[('load', 'ldr', p) for p in where], str=[('store', 'str', p) for p in where], dmb=[('fence',)],
                 swpal=[('swap', p) for p in where], ldaddal=[('add', p) for p in where],
                 casal=[('cas', p, 0) for p in where], casal_fails=[('cas', p, 999) for p in where])
    return [op for kind in kinds for op in every[kind]]

def numbered(threads):
    count, out = 0, []
    for thread in threads:
        out.append([])
        for op in thread:
            if op[0] in ('store', 'swap', 'add', 'cas'): count += 1; op = op + (100 * 2 ** count if op[0] == 'add' else count,)
            out[-1].append(op)
    return out

def every(kinds, threads, lengths):
    """Each choice of threads once, whatever their order."""
    ops = alphabet(kinds)
    one = [it for n in lengths for it in itertools.product(ops, repeat=n)]
    # Swapping x and y gives the same test, so keep the lesser.
    turn = {it: tuple(tuple(dict(x='y', y='x').get(part, part) if type(part) is str and len(part) == 1 else part for part in op) for op in it) for it in one}
    at = {it: n for n, it in enumerate(one)}
    for chosen in itertools.combinations_with_replacement(range(len(one)), threads):
        if chosen <= tuple(sorted(at[turn[one[n]]] for n in chosen)): yield numbered([one[n] for n in chosen])

SECONDS = 10  # of processor time for a program of the last set
STAGE_1 = ['ldapr', 'ldar', 'stlr', 'dmb', 'swpal', 'ldaddal', 'casal', 'casal_fails']

def is_quick(threads):
    """herd7 takes minutes for a program with many operations that read and write."""
    return sum(op[0] in ('swap', 'add', 'cas') for it in threads for op in it) <= 3

def chance(rng):
    """Two threads of up to 4, or three of up to 3."""
    ops, threads = alphabet(STAGE_1 + ['ldapr', 'stlr'] * 2, 'xyz'[:rng.choice([2, 3])]), rng.choice([2, 3])
    while True:
        chosen = [[rng.choice(ops) for _ in range(rng.randrange(1, 7 - threads))] for _ in range(threads)]
        if is_quick(chosen): return numbered(chosen)

def work(job):
    arch, programs = job
    write, model = (litmus.arm, 'aarch64.cat') if arch == 'AArch64' else (litmus.x86, 'x86tso-mixed.cat')
    found = litmus.in_herd({f'T{n}': write(f'T{n}', program) for n, program in enumerate(programs)}, '-model', model)
    out = []
    for n, program in enumerate(programs):
        assert found[f'T{n}'][1], program
        real, machine = litmus.as_tuples(arch, program, found[f'T{n}'][1]), litmus.buffered(program)
        out.append((len(real), len(machine), sorted(real - machine)[:1], real == machine, program))
    return out

def handing_over(rng):
    """Threads that store with `str`, say so, and mostly wait for another's word before they use what it stored."""
    uses = [('store', 'str', it) for it in 'xw'] * 3 + [('load', 'ldapr', it) for it in 'xw'] * 2 + [('cas', it, 999) for it in 'yz']
    def use(): return rng.choice(uses)
    def say(p): return rng.choice([[('store', 'stlr', p)], [('swap', p)], [('add', p)], [('cas', p, 0)], [('fence',), ('store', 'str', p)]])
    def wait(p, at): return [rng.choice([('load', 'ldapr', p)] * 4 + [('swap', p), ('cas', p, 0)])] + [('leave', at)] * (rng.random() < .9)
    while True:
        chosen = [[use() for _ in range(rng.randint(1, 2))] + say('y') + [use() for _ in range(rng.random() < .2)],
                  wait('y', 0) + [use() for _ in range(rng.randint(1, 2))]]
        if rng.random() < .5:
            chosen[1] += say('z')
            chosen.append(wait('z', 0) + [use() for _ in range(rng.randint(1, 2))])
        if is_quick(chosen): return numbered(chosen)

def work_settled(programs):
    here = os.path.dirname(os.path.abspath(__file__))
    tests = {f'T{n}': litmus.arm(f'T{n}', program) for n, program in enumerate(programs)}
    found = litmus.in_herd(tests, '-model', os.path.join(here, 'fields.cat'), seconds=SECONDS)
    out = []
    for n, program in enumerate(programs):
        if f'T{n}' not in found: continue
        assert found[f'T{n}'][1], program
        more = litmus.as_tuples('AArch64', program, found[f'T{n}'][1]) - litmus.buffered(program)
        out.append(('is_settled' not in found[f'T{n}'][2], sorted(more)[:1], program))
    return out

def compare_settled(pool, title, programs):
    start = time.time()
    rows = [row for part in pool.imap_unordered(work_settled, [programs[n:n + 25] for n in range(0, len(programs), 25)]) for row in part]
    settled, others = ([row for row in rows if row[0] == it] for it in (True, False))
    more = [row for row in settled if row[1]]
    print(f'{title}: {len(rows)} programs, and {len(programs) - len(rows)} took too long. {len(settled)} are settled, and '
          f'{len(more)} of these have a result that the store buffers don\'t. '
          f'{len(others)} aren\'t, and {sum(bool(row[1]) for row in others)} of these have one ({time.time() - start:.0f} s)', flush=True)
    if more: print('  such as', *min(more, key=lambda row: len(str(row[2])))[1:])
    return len(more), sum(bool(row[1]) for row in others)

def compare(pool, title, arch, programs):
    start, programs = time.time(), [it for it in programs if litmus.places(it)]
    jobs = [(arch, programs[n:n + 25]) for n in range(0, len(programs), 25)]
    rows = [row for part in pool.imap_unordered(work, jobs) for row in part]
    more = [row for row in rows if row[2]]; same = sum(row[3] for row in rows)
    print(f'{title}: {len(rows)} programs, {sum(r[0] for r in rows)} results; {len(more)} programs with a result that the '
          f'store buffers don\'t have, {same} with the same results ({time.time() - start:.0f} s)', flush=True)
    if more: print('  such as', min(more, key=lambda row: len(str(row[4])))[4], min(more, key=lambda row: len(str(row[4])))[2])
    return len(more), len(rows) - same

if __name__ == '__main__':
    most, seed, start = (int(sys.argv[n]) if len(sys.argv) > n else default for n, default in [(1, 1000), (2, 1), (3, 1)])
    rng = random.Random(seed); bad = 0
    def some(programs):
        programs = [it for it in programs if litmus.places(it) and is_quick(it)]
        return programs if len(programs) <= most else rng.sample(programs, most)
    x86 = ['ldr', 'str', 'dmb', 'swpal', 'casal', 'casal_fails']
    sets = [
        ('X86_64', '2 threads of 2', every(x86, 2, [2])),
        ('X86_64', '2 threads of 3, moves', every(['ldr', 'str'], 2, [3])),
        ('AArch64', '2 threads of 2, every operation', every(STAGE_1, 2, [2])),
        ('AArch64', '2 threads of 3, ldapr, stlr and a casal that fails', some(every(['ldapr', 'stlr', 'casal_fails'], 2, [3]))),
        ('AArch64', '2 threads of 3, ldapr, stlr and swpal', some(every(['ldapr', 'stlr', 'swpal'], 2, [3]))),
        ('AArch64', '3 threads of 2, ldapr, stlr and swpal', some(every(['ldapr', 'stlr', 'swpal'], 3, [2]))),
        ('AArch64', '4 threads of 1 or 2, ldapr and stlr', some(every(['ldapr', 'stlr'], 4, [1, 2]))),
        ('AArch64', '2 or 3 threads, every operation', [chance(rng) for _ in range(most)]),
    ]
    with multiprocessing.Pool(int(os.environ.get('JOBS', '6'))) as pool:
        for number, (arch, title, programs) in enumerate(sets, 1):
            if number < start: continue
            more, other = compare(pool, f'{number}. {arch}, {title}', arch, list(programs))
            bad += other if arch == 'X86_64' else more
        plain, unsettled = compare_settled(pool, f'{len(sets) + 1}. AArch64, 2 or 3 threads that hand over what they store with str',
                                           list({repr(it): it for it in (handing_over(rng) for _ in range(most))}.values()))
        control = compare(pool, 'As a check, AArch64 with ldr and str, 2 threads of 2', 'AArch64', list(every(['ldr', 'str'], 2, [2])))[0]
    is_good = not bad and not plain and control and unsettled
    print('PASS' if is_good else 'FAIL'); sys.exit(not is_good)
