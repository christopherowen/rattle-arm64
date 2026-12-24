#!/usr/bin/env python3
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0
"""Compares two orders in which Linux may use the bytes of a call, on random programs in herd7 with its aarch64.cat.

In `Parallel.antt` a call loads all its bytes before it stores any. Linux 6.8 stores some earlier, and loads some later.
Where that gives a result that the order of `Parallel.antt` doesn't, `RunsWellOnArm` has to refuse the program, by
`hands_over`, `steers_first` or `is_settled`. "A process on ARM64" in the port's README argues why one of them does.

As a check of the comparison, some program has to get through if `hands_over` leaves out what other threads load, and
some if it leaves out what they store.

usage: compare_orders.py [MOST] [SEED]    MOST (1000) programs of each set

Runs JOBS (6) processes at once. Leaves out a program if herd7 needs more than SECONDS (2) of processor time for one of
the two orders.
"""
import collections, itertools, multiprocessing, os, random, sys, time
here = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, here)
import litmus

SECONDS = int(os.environ.get('SECONDS', '2'))
MOST_OPERATIONS = 10  # of a thread: there are only so many registers

# ## Programs
#
# As in litmus.py, but a value may also be ('from', N), what the thread's operation N gave, and there are three more
# operations:
#
#     ('leave', IF, N)    the thread ends if operation N gave 0 (cbz), or anything else (cbnz)
#     ('steer', N)        cbz on what operation N gave, to the next instruction
#     ('call', STEPS)     a system call: the loads and stores that Linux does, in its order
#
# A call gives what it loaded. The place `linux` is Linux's own. By it, a call waits for what another thread's call did: only
# runs count in which it got the number from there. In Linux's order nothing else waits for that load, which allows more than
# Linux does. No thread leaves ahead of such a call.

GIVE = ('load', 'swap', 'cas', 'call')

def place(op): return op[2] if op[0] in ('load', 'store') else op[1] if op[0] in ('swap', 'cas') else None

class Thread:
    """Draws the operations of one thread. Only it uses the place `own`."""
    def __init__(self, rng, numbers, places, own):
        self.rng, self.numbers, self.places, self.own, self.ops = rng, numbers, places, own, []

    def chance(self, p): return self.rng.random() < p
    def one_of(self, **weights): return self.rng.choices(list(weights), list(weights.values()))[0]
    def add(self, *op): self.ops.append(op); return len(self.ops) - 1
    def load(self, place, plain=.8): return self.add('load', 'ldr' if self.chance(plain) else 'ldapr', place)
    def store(self, place, value=None, plain=.7):
        self.add('store', 'str' if self.chance(plain) else 'stlr', place, value or next(self.numbers))
    def swap(self, place): self.add('swap', place, next(self.numbers))
    def compare(self, place, old=0): self.add('cas', place, old, next(self.numbers))
    def leave(self, n, instruction='cbz'): self.add('leave', instruction, n)
    def call(self, *steps):
        return self.add('call', [('load', 'ldr', it) if kind == 'load' else ('store', 'str', it, next(self.numbers)) for kind, it in steps])

    def anything(self):
        """One operation, perhaps with what an earlier one gave."""
        where, given = self.one_of(**self.places), [n for n, op in enumerate(self.ops) if op[0] in GIVE]
        way = self.one_of(load=6, store=5, swap=1, compare=3, fence=1, **dict(leave=3, steer=1) if given else {})
        n = self.rng.choice(given) if given else None
        if way == 'load': self.load(where, .6)
        if way == 'store': self.store(where, ('from', n) if given and self.chance(.2) else None)
        if way == 'swap': self.swap(where)
        if way == 'compare': self.compare(where, ('from', n) if given and self.chance(.7) else 0)
        if way == 'fence': self.add('fence')
        if way == 'leave': self.leave(n, self.rng.choice(['cbz', 'cbnz']))
        if way == 'steer': self.add('steer', n)

    def find_out(self, place):
        """Loads whether something is over, may pass that through other places, and mostly leaves if it isn't."""
        got, unless = self.load(place), 'cbz'
        for _ in range(self.rng.choice([0, 1, 1, 2])):
            way, by = self.one_of(compare=6, store=2, leave=1, steer=1, fence=1, anything=1), self.own if self.chance(.8) else 'word'
            if way == 'compare':  # if it got 0, that stores a number, and else nothing
                if self.chance(.3): self.add('steer', got)
                self.compare(by, ('from', got)); got, unless = self.load(by), 'cbnz' if unless == 'cbz' else 'cbz'
            if way == 'store': self.store(by, ('from', got)); got = self.load(by)
            if way == 'leave': self.leave(got, unless)
            if way == 'steer': self.add('steer', got)
            if way == 'fence': self.add('fence')
            if way == 'anything': self.anything()
        if self.chance(.9): self.leave(got, unless)
        return got

    def look(self, place, plain=.8):
        got = self.load(place, plain)
        if self.chance(.8): self.leave(got)

    def tell(self, place, call):
        """Says that a call is over: always, only if it loaded something, or by storing that."""
        way = self.rng.choice(['always', 'only if', 'by that'])
        if way == 'only if': self.leave(call)
        self.store(place, ('from', call) if way == 'by that' else None, .5)

def late_load(rng):
    """A call stores to `buf` and then loads `len`. Another thread may find out that it's over, a third one may be between."""
    numbers, places = itertools.count(100), dict(buf=3, len=4, flag=3, word=3)
    caller, user, other = (Thread(rng, numbers, places, own) for own in ('own0', 'own1', 'own2'))
    if caller.chance(.15): caller.store('len')
    if caller.chance(.25): caller.look('word')
    caller.tell('flag', caller.call(('store', 'buf'), ('load', 'len')))
    is_between = other.chance(.2)
    if is_between: got = other.find_out('flag'); other.store('word', ('from', got) if other.chance(.3) else None)
    elif other.chance(.2):
        for _ in range(rng.randint(1, 3)): other.anything()
    if user.chance(.2):
        for _ in range(rng.randint(3, 7)): user.anything()
    else:
        if user.chance(.7): user.find_out('word' if is_between else 'flag')
        way = user.one_of(look=6, store=3, nothing=1)
        if way == 'look': user.look('buf')
        if way == 'store': user.store('buf', plain=.4)
        way = user.one_of(store=8, swap=1, compare=1)
        if way == 'store': user.store('len', plain=.5)
        if way == 'swap': user.swap('len')
        if way == 'compare': user.compare('len')
    return [it.ops for it in (caller, user, other) if it.ops]

def early_store(rng):
    """A call stores to `buf`, waits for another thread's call, and loads `len`. A third thread may look at `buf` before
    the call is over, and may make a call too."""
    numbers, places = itertools.count(100), dict(buf=2, len=3, flag=2, word=2, buf2=2, len2=2, flag2=2)
    caller, user, waker = (Thread(rng, numbers, places, own) for own in ('own0', 'own1', 'own2'))
    if caller.chance(.15): caller.load(rng.choice(['flag2', 'word']))
    caller.tell('flag', caller.call(('store', 'buf'), ('load', 'linux'), ('load', 'len')))
    if user.chance(.6): user.find_out(user.one_of(flag=3, word=1, buf=1))
    if user.chance(.3): user.anything()
    looks = user.chance(.6)
    if looks: user.look('buf', .4); user.load('word', .6)
    calls = user.chance(.3 if looks else .75)
    if calls:
        fills, reads = rng.choice([('buf2', 'len2')] * 3 + [('len', 'buf'), ('len', 'len2'), ('len', 'buf2'), ('buf2', 'buf'), ('buf2', 'len')])
        user.tell(rng.choice(['flag2', 'word']), user.call(('store', fills), ('load', reads)))
    if not calls or user.chance(.35):
        if user.chance(.6): user.look(rng.choice(['buf', 'len2', 'buf2']))
        user.store(user.one_of(len=3, len2=1, buf=1))
    waker.store('word', plain=.3); waker.call(('store', 'linux'))
    return [caller.ops, user.ops, waker.ops]

def draw(rng, program, most):
    """So many programs, each only once."""
    out = {}
    while len(out) < most:
        it = program(rng)
        if max(map(len, it)) <= MOST_OPERATIONS: out[repr(it)] = it
    return list(out.values())

# ## In herd7

def in_parallel(steps):
    """The steps of a call as `Parallel.antt` has them: loads, what it waits for, and stores, with a `dmb ish` between."""
    parts = [[('load', 'ldapr', it[2]) for it in steps if it[0] == 'load' and it[2] != 'linux'],
             [(it[0], dict(load='ldar', store='stlr')[it[0]], *it[2:]) for it in steps if it[2] == 'linux'],
             [('store', 'stlr', *it[2:]) for it in steps if it[0] == 'store' and it[2] != 'linux']]
    out = []
    for part in filter(None, parts): out += [('fence',)] * bool(out) + part
    return out

def test(name, program, order=in_parallel, running=None):
    """The litmus test. The thread `running` ends in its call: without the last fence, and with a `dmb sy` as the first, by
    which fields.cat knows it."""
    steps = [it for ops in program for op in ops for it in (op[1] if op[0] == 'call' else [op])]
    places = sorted({place(it) for it in steps} - {None})
    columns, seen, waits = [], places[:], []
    for t, ops in enumerate(program):
        code = []
        def number(value):
            if type(value) is tuple: return f'W{value[1]}'
            code.append(f'MOV W30,#{value}'); return 'W30'
        def act(op, result):
            at = f'[X{20 + places.index(place(op))}]' if place(op) else None
            if op[0] == 'load': code.append(f'{op[1].upper()} {result},{at}')
            if op[0] == 'store': code.append(f'{op[1].upper()} {number(op[3])},{at}')
            if op[0] == 'swap': code.append(f'SWPAL {number(op[2])},{result},{at}')
            if op[0] == 'cas': code.append(f'MOV {result},{number(op[2])}'); code.append(f'CASAL {result},{number(op[3])},{at}')
            if op[0] == 'fence': code.append('DMB ISH')
        for i, op in enumerate(ops):
            if op[0] in GIVE: seen.append(f'{t}:X{i}')
            if op[0] == 'leave': code.append(f'{op[1].upper()} W{op[2]},E{t}')
            elif op[0] == 'steer': code += [f'CBZ W{op[1]},L{t}{i}', f'L{t}{i}:']
            elif op[0] != 'call': act(op, f'W{i}')
            else:
                code.append('DMB SY' if t == running else 'DMB ISH')
                for it in order(op[1]):
                    is_wait = it[0] == 'load' and it[2] == 'linux'
                    if is_wait: waits += [f'{t}:X{10 + i}={by[3]}' for by in steps if by[0] == 'store' and by[2] == 'linux']
                    act(it, f'W{10 + i}' if is_wait else f'W{i}')
                if t != running: code.append('DMB ISH')
        columns.append(code + [f'E{t}:'])
    start = ' '.join(f'{t}:X{20 + n}={it};' for t in range(len(program)) for n, it in enumerate(places))
    return (f'AArch64 {name}\n{{ {start} }}\n{litmus.table(columns, [f"P{t}" for t in range(len(program))])}\n'
            f'locations [{" ".join(it + ";" for it in seen)}]\n{"".join(f"filter ({it})" for it in waits)}\nexists (0:X30=-1)\n')

def with_ends(program):
    """The program, and for each call that uses the process's bytes the program whose thread is still in it at the end. It has
    waited and stored by then. A run that ends sooner refuses nothing more, as it can go on to there."""
    out = [(program, None)]
    for t, ops in enumerate(program):
        for i, op in enumerate(ops):
            if op[0] == 'call' and any(it[2] != 'linux' for it in op[1]): out.append((program[:t] + [ops[:i + 1]] + program[t + 1:], t))
    return out

def is_steered(ops, given):
    """Whether what each `casal` compares with has steered the thread before, by `sources_after` in `Effects.antt`. `given`
    has what each operation gave, and so says how far the thread went. A call leaves the sources as they are."""
    register, memory, way = collections.defaultdict(set), collections.defaultdict(set), set()
    for i, op in enumerate(ops):
        if op[0] == 'cas' and type(op[2]) is tuple and not register[op[2][1]] <= way: return False
        if op[0] in ('load', 'swap', 'cas'):
            register[i] = memory[place(op)] | {i}
            if op[1] != 'ldr': way |= register[i]
        if op[0] == 'store': memory[op[2]] = register[op[3][1]] if type(op[3]) is tuple else set()
        if op[0] == 'steer': way |= register[op[1]]
        if op[0] == 'leave':
            way |= register[op[2]]
            if (given[op[2]] == 0) == (op[1] == 'cbz'): break
    return True

# ## The comparison

LOADS, STORES = HANDS_OVER = 'hands-over-loads', 'hands-over-stores'

def results(program, found):
    """There has to be one, or the filter is wrong, and no run at all would count as the same and as steered."""
    if not found[1]: raise RuntimeError(f'no run in which each wait is over: {program}')
    return found[1]

def work(programs):
    """For each program whether it is slow, or Linux's order gives the same. If it gives more: what refuses the program, and
    whether all checks of that were quick enough."""
    orders = litmus.in_herd({f'{name}{n}': test(f'{name}{n}', it, order) for n, it in enumerate(programs)
                             for name, order in [('L', list), ('P', in_parallel)]}, '-model', 'aarch64.cat', seconds=SECONDS)
    out, more, late = {}, [], set()
    for n, program in enumerate(programs):
        linux, parallel = ({tuple(it.items()) for it in results(program, orders[name])} if name in orders else None for name in (f'L{n}', f'P{n}'))
        out[n] = 'slow' if linux is None or parallel is None else 'same' if linux <= parallel else set()
        if out[n] == set(): more += [(n, *it) for it in with_ends(program)]
    # A field speaks of every run, so also of one that ends in a call. These get more time: one that takes too long refuses nothing.
    runs = litmus.in_herd({f'T{m}': test(f'T{m}', program, running=t) for m, (_, program, t) in enumerate(more)},
                          '-model', os.path.join(here, 'fields.cat'), seconds=20 * SECONDS)
    for m, (n, program, _) in enumerate(more):
        if f'T{m}' not in runs: late.add(n); continue
        found = results(program, runs[f'T{m}'])
        out[n].update({*HANDS_OVER, 'is_settled'} & set(runs[f'T{m}'][2]))
        steered = (is_steered(ops, [it.get(f'{t}:x{i}') for i in range(len(ops))]) for it in found for t, ops in enumerate(program))
        if not all(steered): out[n].add('steers_first')
    return [(program, out[n], n not in late) for n, program in enumerate(programs)]

def compare(pool, title, programs):
    start = time.time()
    rows = [row for part in pool.imap_unordered(work, [programs[n:n + 25] for n in range(0, len(programs), 25)]) for row in part]
    slow, more = [row for row in rows if row[1] == 'slow'], [row for row in rows if type(row[1]) is set]
    others = collections.Counter(' and '.join(sorted(by)) for _, by, _ in more if by and not by & set(HANDS_OVER))
    left = [row for row in more if not row[1]]
    by_others, count = ', '.join(f'{n} {name}' for name, n in others.most_common()), sum(others.values())
    print(f'{title}: {len(rows) - len(slow)} programs, and {len(slow)} took too long. Linux\'s order can do more in {len(more)}. '
          f'hands_over refuses {len(more) - count - len(left)}, others {count} ({by_others}), and nothing {len(left)} '
          f'({time.time() - start:.0f} s)', flush=True)
    for name, some in [('TOO LONG', slow), ('NOT REFUSED', left)]:
        if some: print(f'  {name}, such as', *min((row[0] for row in some), key=lambda it: len(str(it))), sep='\n    ')
    whole = [by for _, by, is_whole in more if is_whole]
    return len(left), whole.count({LOADS}), whole.count({STORES}), len(more) - len(whole)

if __name__ == '__main__':
    most, seed = (int(sys.argv[n]) if len(sys.argv) > n else default for n, default in [(1, 1000), (2, 1)])
    rng = random.Random(seed)
    with multiprocessing.Pool(int(os.environ.get('JOBS', '6'))) as pool:
        found = [compare(pool, title, draw(rng, program, most)) for title, program in [('Late loads', late_load), ('Early stores', early_store)]]
    left, loads, stores, unknown = map(sum, zip(*found))
    print(f'As a check: if hands_over left out loads, nothing would refuse {loads} of these programs, and if it left out stores, {stores}. '
          f'{unknown} more aren\'t counted, as a check took too long')
    print('PASS' if not left and loads and stores else 'FAIL'); sys.exit(bool(left or not loads or not stores))
