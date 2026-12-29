# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0
"""Small concurrent programs, as litmus tests for ARM64 and x86-64, and on a machine with store buffers.

A program is a list of threads, and a thread a list of operations:

    ('load', KIND, PLACE)         KIND is ldr, ldapr or ldar
    ('store', KIND, PLACE, N)     KIND is str or stlr
    ('fence',)                    dmb ish
    ('swap', PLACE, N)            swpal
    ('add', PLACE, N)             ldaddal
    ('cas', PLACE, OLD, N)        casal
    ('leave', N)                  cbz: the thread ends if its operation N read 0

A load, a swap, an addition and a comparison read a value, into a register of its own. A result is what all of those
read, in the order of the program, and what the places hold in the end. What a thread didn't get to read counts as 0.

usage: litmus.py    writes the tests of `NAMED` to the folder `tests`
"""
import os, re, resource, signal, subprocess, tempfile

PLACES = 'xyzw'
READS = ('load', 'swap', 'add', 'cas')

def places(program): return [p for p in PLACES if any(p in op[1:3] for thread in program for op in thread)]

def reads(program): return [(t, i) for t, thread in enumerate(program) for i, op in enumerate(thread) if op[0] in READS]

def table(columns, heads):
    height = max(map(len, columns)); columns = [c + [''] * (height - len(c)) for c in columns]
    widths = [max(len(it) for it in [head, *c]) for head, c in zip(heads, columns)]
    rows = [heads, *zip(*columns)]
    return '\n'.join(' ' + ' | '.join(it.ljust(w) for it, w in zip(row, widths)) + ' ;' for row in rows)

def register(arch, t, i):
    """Where the result of thread `t`'s operation `i` is."""
    return f'{t}:X{2 * i}' if arch == 'AArch64' else f'{t}:' + ['RBX', 'RCX', 'R8', 'R9', 'R10'][i]

def finish(name, arch, start, columns, program, exists):
    """`exists` is a list of (what is read by the nth read, or a place; its value)."""
    seen = [register(arch, *it) for it in reads(program)]
    at = {**{str(n): r for n, r in enumerate(seen)}, **{p: f'[{p}]' for p in PLACES}}
    condition = ' /\\ '.join(f'{at[str(it)]}={n}' for it, n in exists) or f'[{places(program)[0]}]=-1'
    show = f'locations [{" ".join(it + ";" for it in seen + [p for p in places(program)])}]\n'
    return f'{arch} {name}\n{{ {" ".join(start)} }}\n{table(columns, [f"P{t}" for t in range(len(program))])}\n{show}exists ({condition})\n'

def arm(name, program, exists=()):
    start, columns = [], []
    for t, thread in enumerate(program):
        base = {p: f'X{20 + PLACES.index(p)}' for p in PLACES}
        start += [f'{t}:{base[p]}={p};' for p in places([thread])]
        code = []
        for i, op in enumerate(thread):
            a, b = f'W{2 * i}', f'W{2 * i + 1}'
            if op[0] == 'load': code += [f'{op[1].upper()} {a},[{base[op[2]]}]']
            if op[0] == 'store': code += [f'MOV {b},#{op[3]}', f'{op[1].upper()} {b},[{base[op[2]]}]']
            if op[0] == 'fence': code += ['DMB ISH']
            if op[0] == 'swap': code += [f'MOV {b},#{op[2]}', f'SWPAL {b},{a},[{base[op[1]]}]']
            if op[0] == 'add': code += [f'MOV {b},#{op[2]}', f'LDADDAL {b},{a},[{base[op[1]]}]']
            if op[0] == 'cas': code += [f'MOV {a},#{op[2]}', f'MOV {b},#{op[3]}', f'CASAL {a},{b},[{base[op[1]]}]']
            if op[0] == 'leave': code += [f'CBZ W{2 * op[1]},E{t}']
        columns.append(code + [f'E{t}:'] * any(op[0] == 'leave' for op in thread))
    return finish(name, 'AArch64', start, columns, program, exists)

def x86(name, program, exists=()):
    """Every load and store is a `mov`. There is no `add`, as herd7 7.59 has no `xadd`. It writes `cmpxchg`'s place first."""
    assert 'w' not in places(program)
    start, columns = [f'uint32_t {p};' for p in places(program)], []
    results, values = ['ebx', 'ecx', 'r8d', 'r9d', 'r10d'], ['r11d', 'r12d', 'r13d', 'r14d', 'r15d']
    base = dict(x='rsi', y='rdi', z='rdx')
    for t, thread in enumerate(program):
        start += [f'{t}:{base[p].upper()}={p};' for p in places([thread])]
        code = []
        for i, op in enumerate(thread):
            a, b = results[i], values[i]
            if op[0] == 'load': code += [f'movl (%{base[op[2]]}),%{a}']
            if op[0] == 'store': code += [f'movl ${op[3]},(%{base[op[2]]})']
            if op[0] == 'fence': code += ['mfence']
            if op[0] == 'swap': code += [f'movl ${op[2]},%{a}', f'xchgl %{a},(%{base[op[1]]})']
            if op[0] == 'cas': code += [f'movl ${op[2]},%eax', f'movl ${op[3]},%{b}', f'lock cmpxchgl (%{base[op[1]]}),%{b}', f'movl %eax,%{a}']
        columns.append(code)
    return finish(name, 'X86_64', start, columns, program, exists)

def herd(paths, *options, seconds=None):
    """What herd7 gives for each file: from the test's name to (whether its condition can hold, results, the model's flags).
    A result is from the names of registers and places to numbers. A test that takes more than `seconds` of processor time is
    left out. herd7 has `-timeout` for that, but now and then it ends with an error instead."""
    def limit(): resource.setrlimit(resource.RLIMIT_CPU, (seconds, seconds + 1))
    out, at_once = {}, 1 if seconds else 200
    for start in range(0, len(paths), at_once):
        run = subprocess.run(['herd7', *options, *paths[start:start + at_once]], capture_output=True, text=True,
                             preexec_fn=limit if seconds else None)
        if run.returncode == -signal.SIGXCPU: continue
        noise = [it for it in run.stderr.splitlines() if it.strip()]
        if run.returncode or noise: raise RuntimeError(f'herd7: {noise[:3] or run.returncode}')
        parts = re.split(r'^Test ', run.stdout, flags=re.M)[1:]
        if len(parts) != len(paths[start:start + at_once]): raise RuntimeError(f'herd7: {len(parts)} answers for {paths[start:start + at_once]}')
        for part in parts:
            name, lines = part.split()[0], part.splitlines()
            count = int(next(it for it in lines if it.startswith('States ')).split()[1])
            at = next(i for i, it in enumerate(lines) if it.startswith('States ')) + 1
            results = [{what.strip('[]').lower(): int(n, 0) for what, n in re.findall(r'(\S+)=(-?\w+);', it)} for it in lines[at:at + count]]
            out[name] = (f'Observation {name} Never' not in part, results, re.findall(r'^Flag (\S+)', part, flags=re.M))
    return out

def in_herd(tests, *options, seconds=None):
    """The same for tests by their names."""
    with tempfile.TemporaryDirectory() as folder:
        paths = [os.path.join(folder, f'{name}.litmus') for name in tests]
        for path, text in zip(paths, tests.values()):
            with open(path, 'w') as file: file.write(text)
        return herd(paths, *options, seconds=seconds)

def as_tuples(arch, program, results):
    """herd7's results in the form of `buffered`."""
    names = [register(arch, *it).lower() for it in reads(program)] + places(program)
    return {tuple(it[n] for n in names) for it in results}

def buffered(program):
    """All results on a machine that does as `RattleThreads.Buffers`: each thread has a queue of stores, a load sees its
    own thread's queue and then the memory, and a locked instruction or a fence waits until its thread's queue is empty."""
    where = places(program); every = reads(program)
    first = (tuple(0 for _ in program), tuple(() for _ in program), tuple(0 for _ in where), ())
    seen, todo, results = {first}, [first], set()
    while todo:
        counters, queues, memory, got = todo.pop()
        following = []
        for t, thread in enumerate(program):
            queue = queues[t]
            put = lambda q: queues[:t] + (q,) + queues[t + 1:]
            if queue:
                place, n = queue[0]
                following.append((counters, put(queue[1:]), tuple(n if p == place else old for p, old in zip(where, memory)), got))
            if counters[t] == len(thread): continue
            op = thread[counters[t]]; on = counters[:t] + (counters[t] + 1,) + counters[t + 1:]
            keep = lambda n: tuple(sorted(got + (((t, counters[t]), n),)))
            if op[0] == 'leave': following.append((on if dict(got)[t, op[1]] else counters[:t] + (len(thread),) + counters[t + 1:], queues, memory, got))
            elif op[0] == 'store': following.append((on, put(queue + ((op[2], op[3]),)), memory, got))
            elif op[0] == 'load':
                own = [n for p, n in queue if p == op[2]]
                following.append((on, queues, memory, keep(own[-1] if own else memory[where.index(op[2])])))
            elif not queue:
                if op[0] == 'fence': following.append((on, queues, memory, got)); continue
                at = where.index(op[1]); old = memory[at]
                new = dict(swap=op[2], add=old + op[2], cas=op[-1] if old == op[2] else old)[op[0]]
                following.append((on, queues, memory[:at] + (new,) + memory[at + 1:], keep(old)))
        if not following: results.add(tuple(dict(got).get(it, 0) for it in every) + memory)
        for it in following:
            if it not in seen: seen.add(it); todo.append(it)
    return results

def holds(program, exists, results):
    names = [str(n) for n in range(len(reads(program)))] + places(program)
    return any(all(it[names.index(str(what))] == n for what, n in exists) for it in results)

# ## The named tests

R, W = 'R', 'W'
SHAPES = dict(  # what each thread does, and the result that a sequential machine can't have
    MP=([[(W, 'x', 1), (W, 'y', 1)], [(R, 'y'), (R, 'x')]], [('r', 1), ('r', 0)]),
    SB=([[(W, 'x', 1), (R, 'y')], [(W, 'y', 1), (R, 'x')]], [('r', 0), ('r', 0)]),
    LB=([[(R, 'x'), (W, 'y', 1)], [(R, 'y'), (W, 'x', 1)]], [('r', 1), ('r', 1)]),
    S=([[(W, 'x', 2), (W, 'y', 1)], [(R, 'y'), (W, 'x', 1)]], [('r', 1), ('x', 2)]),
    R=([[(W, 'x', 1), (W, 'y', 1)], [(W, 'y', 2), (R, 'x')]], [('r', 0), ('y', 2)]),
    TwoTwoW=([[(W, 'x', 1), (W, 'y', 2)], [(W, 'y', 1), (W, 'x', 2)]], [('x', 1), ('y', 1)]),
    WRC=([[(W, 'x', 1)], [(R, 'x'), (W, 'y', 1)], [(R, 'y'), (R, 'x')]], [('r', 1), ('r', 1), ('r', 0)]),
    IRIW=([[(W, 'x', 1)], [(W, 'y', 1)], [(R, 'x'), (R, 'y')], [(R, 'y'), (R, 'x')]], [('r', 1), ('r', 0), ('r', 1), ('r', 0)]),
    ISA2=([[(W, 'x', 1), (W, 'y', 1)], [(R, 'y'), (W, 'z', 1)], [(R, 'z'), (R, 'x')]], [('r', 1), ('r', 1), ('r', 0)]),
    CoRR=([[(W, 'x', 1)], [(R, 'x'), (R, 'x')]], [('r', 1), ('r', 0)]),
)
MIXES = [('ldr', 'str'), ('ldapr', 'stlr'), ('ldar', 'stlr'), ('ldapr', 'swpal')]
GIVES = dict(  # how a thread says that something of its own is ready for another
    stlr=lambda p: [('store', 'stlr', p, 1)], swpal=lambda p: [('swap', p, 1)], ldaddal=lambda p: [('add', p, 1)],
    casal=lambda p: [('cas', p, 0, 1)], dmb=lambda p: [('fence',), ('store', 'str', p, 1)])
BETWEEN = ['dmb', 'casal_fails', 'casal', 'swpal', 'ldaddal']  # the last four on a place that no other thread uses

def build(shape, load, store, between=None):
    """The shape with these instructions, and `between` each thread's two accesses."""
    threads, wanted = SHAPES[shape]
    program, order = [], []
    for t, accesses in enumerate(threads):
        thread = []
        for n, it in enumerate(accesses):
            if n and between:
                own = 'zw'[t] if between != 'dmb' else None
                thread.append(dict(dmb=('fence',), casal_fails=('cas', own, 9, 8), casal=('cas', own, 0, 8), swpal=('swap', own, 8), ldaddal=('add', own, 8))[between])
            if it[0] == R: thread.append(('load', load, it[1])); order.append((t, len(thread) - 1))
            elif store == 'swpal': thread.append(('swap', it[1], it[2]))
            else: thread.append(('store', store, it[1], it[2]))
        program.append(thread)
    every, exists, left = reads(program), [], list(order)
    for what, n in wanted: exists.append((every.index(left.pop(0)) if what == 'r' else what, n))
    return program, exists

def named():
    out = {}
    for shape in SHAPES:
        title = shape.replace('TwoTwoW', '2+2W')
        for load, store in MIXES: out[f'{title}+{load}+{store}'] = build(shape, load, store)
        if shape != 'CoRR': out[f'{title}+ldr+str+dmb'] = build(shape, 'ldr', 'str', 'dmb')
    for shape in ('SB', 'R'):
        for load, store in MIXES[:2]:
            for between in BETWEEN: out[f'{shape}+{load}+{store}+{between}'] = build(shape, load, store, between)
    # Only one side is ordered.
    for shape, load, store in [('LB', 'ldapr', 'str'), ('LB', 'ldr', 'stlr'), ('MP', 'ldapr', 'str'), ('MP', 'ldr', 'stlr')]:
        out[f'{shape}+{load}+{store}'] = build(shape, load, store)
    # Each thread reads its own store first, which its queue has.
    own = lambda load, store: ([[('store', store, 'x', 1), ('load', load, 'x'), ('load', load, 'y')],
                                [('store', store, 'y', 1), ('load', load, 'y'), ('load', load, 'x')]], [(0, 1), (1, 0), (2, 1), (3, 0)])
    out['SB+own+ldapr+stlr'], out['SB+own+ldar+stlr'] = own('ldapr', 'stlr'), own('ldar', 'stlr')
    # `x` is stored with `str` and handed over: another thread uses it only once it has found out that it may.
    for by in GIVES:
        give = lambda p: GIVES[by](p)
        out[f'MP+str+{by}+ldapr'] = [[('store', 'str', 'x', 1), *give('y')], [('load', 'ldapr', 'y'), ('leave', 0), ('load', 'ldapr', 'x')]], [(len(reads([give('y')])), 1), (len(reads([give('y')])) + 1, 0)]
        out[f'MP+str+{by}+casal'] = [[('store', 'str', 'x', 1), *give('y')], [('cas', 'y', 1, 2), ('leave', 0), ('load', 'ldapr', 'x')]], [(len(reads([give('y')])), 1), (len(reads([give('y')])) + 1, 0)]
        out[f'S+str+{by}+ldapr'] = [[('store', 'str', 'x', 2), *give('y')], [('load', 'ldapr', 'y'), ('leave', 0), ('store', 'str', 'x', 1)]], [(len(reads([give('y')])), 1), ('x', 2)]
        out[f'ISA2+str+{by}+ldapr'] = [[('store', 'str', 'x', 1), *give('y')], [('load', 'ldapr', 'y'), ('leave', 0), *give('z')], [('load', 'ldapr', 'z'), ('leave', 0), ('load', 'ldapr', 'x')]], [(2 * len(reads([give('y')])) + 1, 1), (2 * len(reads([give('y')])) + 2, 0)]
    return out

if __name__ == '__main__':
    folder = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'tests'); os.makedirs(folder, exist_ok=True)
    for name, (program, exists) in named().items():
        with open(os.path.join(folder, name + '.litmus'), 'w') as file: file.write(arm(name, program, exists))
    print(len(named()), 'tests')
