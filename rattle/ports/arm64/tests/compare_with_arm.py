#!/usr/bin/env python3
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0
"""Compares the ARM64 model (assembler/src/specs/Arm64) with GNU's assembler and a real or emulated processor.

Every condition on every set of flags, every operator on operands at the edges, NaNs and halfway cases among them, and random
instructions run once as AnTT computes `encode`, `execute` and `next`, and once as machine code. Run it on arm64, or with aarch64-linux-gnu-gcc and qemu-aarch64.
It also checks which loads and stores the model lets run.

usage: compare_with_arm.py ANTT TREE [CASES] [SEED]

TREE is what merge.sh wrote. This adds a module to its backend library, and takes it away again.

With SAVE=FOLDER in the environment it also leaves the machine code there as `cases`, and what the model says
that it prints as `expected`. Then `./cases | tr ' ' '\\n' | cmp - expected` compares any arm64 Linux with the model.
"""
import os, platform, random, re, shutil, struct, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
THREE = dict(add='add', adds='adds', sub='sub', subs='subs', adc='adc', adcs='adcs', sbc='sbc', sbcs='sbcs',
             **{'and': 'and'}, orr='orr', eor='eor', mul='mul', umulh='umulh', udiv='udiv', lsl='lsl', lsr='lsr', asr='asr')
TWO = dict(rbit='rbit x{0}, x{1}', clz='clz x{0}, x{1}', uxtb='ubfx x{0}, x{1}, #0, #8', uxth='ubfx x{0}, x{1}, #0, #16',
           uxtw='ubfx x{0}, x{1}, #0, #32', sxtb='sxtb x{0}, w{1}', sxth='sxth x{0}, w{1}', sxtw='sxtw x{0}, w{1}')
CONDITIONS = 'eq ne hs lo mi pl vs vc hi ls ge lt gt le'.split()
SIZES = dict(bits8=(1, 'ldrb w', 'strb w'), bits16=(2, 'ldrh w', 'strh w'), bits32=(4, 'ldr w', 'str w'), bits64=(8, 'ldr x', 'str x'))
EDGES = [0, 1, 2, 63, 64, 2**31, 2**32 - 1, 2**32, 2**63 - 1, 2**63, 2**63 + 1, 2**64 - 2, 2**64 - 1, 0x80, 0x8000, 0xFF7F]
BUFFER, SPAN = 0x10000000, 0x8000  # the bytes that accesses use
MIDDLE = BUFFER + 0x1000

ATOMICS = 'ldar swpal ldaddal casal'.split()
ORDERED = 'ldapr stlr'.split()
WIDTHS = dict(bits8=(1, 'b', 'w'), bits16=(2, 'h', 'w'), bits32=(4, '', 'w'), bits64=(8, '', 'x'))

def atomic(op, size, rs, rt, rn):
    width, suffix, letter = WIDTHS[size]
    names = f'{letter}{rs}, {letter}{rt}' if op in ATOMICS[1:] else f'{letter}{rt}'
    term = f'{op} {size} {rt} {rn}' if op in ORDERED else f'atomic {op} {size} {rs} {rt} {rn}'
    return term, f'{op}{suffix} {names}, [x{rn}]'

# Each format: its register's letter, the bits of its fraction, and those of its exponent.
FORMATS = dict(Single=('s', 23, 8), Double=('d', 52, 11))
OTHER = dict(Single='Double', Double='Single')

def forms(p, d, n, m):
    """Every float instruction of a format: the operators, `fcmp` and `fcvt`."""
    a, b = FORMATS[p][0], FORMATS[OTHER[p]][0]
    for op in ('fadd', 'fsub', 'fmul', 'fdiv'): yield f'float {op} {p} {d} {n} {m}', f'{op} {a}{d}, {a}{n}, {a}{m}'
    yield f'fcmp {p} {n} {m}', f'fcmp {a}{n}, {a}{m}'
    yield f'fcvt {OTHER[p]} {d} {n}', f'fcvt {b}{d}, {a}{n}'

def moves(d, n): return [(f'fmov_to {d} {n}', f'fmov d{d}, x{n}'), (f'fmov_from {d} {n}', f'fmov x{d}, d{n}')]

def edges(p):
    """A format's magnitudes where something changes, as bits. Pairs of them also give results halfway between two values."""
    _, t, e = FORMATS[p]
    unit, inf, quiet = 1 << t, (1 << e) - 1 << t, 1 << t - 1
    one = inf // 2 // unit * unit
    return [0, 1, 3, unit - 1, unit, one - (t + 1) * unit, one - unit, one, one + 1, one + unit,  # to 2, with 2^-(t+1) and 1/2
            inf - (t + 2) * unit - 1, inf - (t + 2) * unit, inf - 1, inf,                         # half of the largest's last digit
            inf + 1, inf + quiet - 1, inf + quiet, inf + quiet + quiet // 3]                      # NaNs, two of them signaling

def halfway():
    """Doubles halfway between two singles, and their neighbours. Above the largest single lies 2^128."""
    def value(x): return struct.unpack('<f', struct.pack('<I', x))[0]
    for x in edges('Single')[:-5]:
        above = 2.0**128 if x == 0x7F7FFFFF else value(x + 1)
        middle = struct.unpack('<Q', struct.pack('<d', (value(x) + above) / 2))[0]
        yield from (middle - 1, middle, middle + 1)

def at_start(address): return ((address - BUFFER) * 37 + (address - BUFFER) // 256 * 11 + 5) % 256

def reg(r): return 'sp' if r == 31 else f'x{r}'

def branches(c, n):
    """Each branch, two words ahead and two back. A field counts up to its limit and then from below zero."""
    for term, asm, limit in (('jump', 'b', 0x4000000), ('call', 'bl', 0x4000000), (f'jump_if {c}', f'b.{c}', 0x80000),
                             (f'cbz {n}', f'cbz x{n},', 0x80000), (f'cbnz {n}', f'cbnz x{n},', 0x80000)):
        yield f'{term} 2', f'{asm} 1f'
        yield f'{term} {limit - 2}', f'{asm} 2b'

def make(rng):
    """One case: the AnTT term, the assembly, and the base register that has to be an address."""
    d, n, m, a = (rng.randrange(16) for _ in range(4))
    kind = rng.choice(['three'] * 8 + ['two'] * 3 + ['branch'] * 4 + 'msub cmp cset movz movk add_imm sub_imm load store load_under store_under dmb float'.split())
    if kind == 'three':
        op = rng.choice(list(THREE)); return f'three {op} {d} {n} {m}', f'{THREE[op]} x{d}, x{n}, x{m}', None
    if kind == 'two':
        op = rng.choice(list(TWO)); return f'two {op} {d} {n}', TWO[op].format(d, n), None
    if kind == 'msub': return f'msub {d} {n} {m} {a}', f'msub x{d}, x{n}, x{m}, x{a}', None
    if kind == 'cmp': return f'cmp {n} {m}', f'cmp x{n}, x{m}', None
    if kind == 'cset': c = rng.choice(CONDITIONS); return f'cset {c} {d}', f'cset x{d}, {c}', None
    if kind in ('movz', 'movk'):
        imm, at = rng.choice([0, 1, 0xFFFF, rng.randrange(0x10000)]), rng.randrange(4)
        return f'{kind} {d} {imm} {at}', f'{kind} x{d}, #{imm}, lsl #{16 * at}', None
    if kind in ('add_imm', 'sub_imm'):
        imm = rng.choice([0, 1, 2047, rng.randrange(2048)])
        if rng.random() < .3: n = 31
        # `sp` may only become a multiple of 16 in this test, since the harness goes on to use it.
        if n == 31 and rng.random() < .5: d, imm = 31, imm // 16 * 16
        return f'{kind} {d} {n} {imm}', f'{kind[:3]} {reg(d)}, {reg(n)}, #{imm}', 31 if n == 31 else None
    if kind in ('load', 'store'):
        size = rng.choice(list(SIZES)); width, ld, st = SIZES[size]
        if rng.random() < .3: n = 31
        units = rng.choice([0, 1, 2047, rng.randrange(2048)])
        return f'{kind} {size} {d} {n} {units}', f'{ld if kind == "load" else st}{d}, [{reg(n)}, #{units * width}]', n
    if kind in ('load_under', 'store_under'):
        if rng.random() < .3: n = 31
        under = 8 * rng.choice([1, 32, rng.randrange(1, 33)])
        return f'{kind} {d} {n} {under}', f'{"ldur" if kind == "load_under" else "stur"} x{d}, [{reg(n)}, #-{under}]', n
    if kind == 'dmb': return 'dmb', 'dmb ish', None
    if kind == 'float': return *rng.choice([*forms('Single', d, n, m), *forms('Double', d, n, m), *moves(d, n)]), None
    return *rng.choice([*branches(rng.choice(CONDITIONS), n)]), None

# Forms that this harness can't run in place, so only their encodings are compared.
def only_encoded(rng):
    n, k, under = rng.randrange(31), rng.randrange(1, 0x40000), rng.randrange(1, 257)
    c = rng.choice(CONDITIONS)
    return [(f'jump_to {n}', f'br x{n}'), (f'call_to {n}', f'blr x{n}'), (f'ret {n}', f'ret x{n}'), ('svc', 'svc #0'),
            (f'jump {0x4000000 - k}', f'b .-{4 * k}'), (f'call {0x4000000 - k}', f'bl .-{4 * k}'), (f'call {k}', f'bl .+{4 * k}'),
            (f'load_under {n} 16 {under}', f'ldur x{n}, [x16, #-{under}]'), (f'store_under {n} 16 {under}', f'stur x{n}, [x16, #-{under}]'),
            *forms('Single', 31, 16, n), *forms('Double', n, 31, 16), *moves(30, 16),
            (f'jump_if {c} {0x80000 - k}', f'b.{c} .-{4 * k}'), (f'cbz {n} {0x80000 - k}', f'cbz x{n}, .-{4 * k}'), (f'cbnz {n} {0x80000 - k}', f'cbnz x{n}, .-{4 * k}')]

def systematic(rng):
    """Every condition on all flags, each branch on 0 and other numbers, and each operator on operands whose sum or difference is at an edge."""
    for c in CONDITIONS:
        for flags in range(16):
            yield f'cset {c} 3', f'cset x3, {c}', {}, flags
            for term, asm in branches(c, 2):
                if term.startswith('jump_if'): yield term, asm, {}, flags
    for x in (0, 1, 2**63):
        for term, asm in branches('eq', 2): yield term, asm, {2: x}, 0
    for op in THREE:
        for k in range(36):
            x = word(rng)
            y = [-x, x, ~x, x + 1, x - 1, rng.choice(EDGES), 1 - x, rng.randrange(1, 64), word(rng)][k % 9] % 2**64
            yield f'three {op} 1 2 3', f'{THREE[op]} x1, x2, x3', {2: x, 3: y}, rng.randrange(16)
    for op in TWO:
        for x in EDGES + [0x7F, 0xFF, 0x7FFF, 0xFFFF, 0x7FFFFFFF]: yield f'two {op} 1 2', TWO[op].format(1, 2), {2: x}, 0

def floats(rng):
    """Each float instruction on all pairs of edges with random signs, and on values near each other."""
    for p, (_, t, e) in FORMATS.items():
        def signed(x): return x + (rng.getrandbits(1) << t + e)
        def near(): return signed((1 << e - 1) - rng.randrange(4) << t) + rng.getrandbits(t)
        pairs = [(signed(x), signed(y)) for x in edges(p) for y in edges(p)] + [(near(), near()) for _ in range(60)]
        for term, asm in forms(p, 1, 2, 3):
            if term.startswith('fcvt'): some = [(x + sign, 0) for x in [*edges(p), *(halfway() if p == 'Double' else [])] for sign in (0, 1 << t + e)]
            else: some = pairs
            # `d2` and `d3` start with what `x13` and `x12` have. Bits above a single's own mean nothing.
            for x, y in some: yield term, asm, {r: v + (rng.getrandbits(64 - t - e - 1) << t + e + 1) for r, v in ((13, x), (12, y))}, rng.randrange(16)
    for term, asm in moves(1, 2): yield term, asm, {r: 2**63 + r for r in range(16)}, 0

def rights():
    """Accesses whose last byte the thread may read or write or not, at any address, and whether the model has to allow them."""
    forms = [(f'{op} {size} 0 1', width, 0) for op in ORDERED for size, (width, *_) in SIZES.items()]
    for base in (1, 31):
        forms += [(f'{op} {size} 0 {base} 0', width, 0) for op in ('load', 'store') for size, (width, *_) in SIZES.items()]
        forms += [(f'{op} 0 {base} 8', 8, 8) for op in ('load_under', 'store_under')]
    for term, width, under in forms:
        unit = 16 if ' 31 ' in term else width  # `sp` has to be a multiple of 16 for any access
        for at in range(MIDDLE, MIDDLE + 17):
            for reads in (0, 1):
                for writes in (0, 1):
                    end = at - under + width - 1
                    yield (f'({term}) {at} {end + reads} {end + writes}',
                           at % unit == 0 and (reads or term[:2] == 'st') and (writes or term[:5] == 'ldapr'))

def word(rng): return rng.choice(EDGES) if rng.random() < .5 else rng.getrandbits(rng.choice([8, 32, 64]))

def main():
    antt, tree = os.path.abspath(sys.argv[1]), os.path.join(sys.argv[2], 'bootstrap', 'backend', 'src')
    count = int(sys.argv[3]) if len(sys.argv) > 3 else 600
    seed = int(sys.argv[4]) if len(sys.argv) > 4 else random.randrange(2**32)
    rng = random.Random(seed)
    cases = []
    for term, asm, some, flags in [*systematic(rng), *floats(rng)]:
        cases.append((term, asm, [some.get(r, word(rng)) for r in range(16)], MIDDLE, flags))
    for _ in range(count):
        term, asm, base = make(rng)
        regs, flags = [word(rng) for _ in range(16)], rng.randrange(16)
        sp = MIDDLE
        if base == 31: sp += 16 * rng.randrange(8)
        elif base is not None: regs[base] = MIDDLE + 8 * rng.randrange(8)  # the model refuses other addresses
        cases.append((term, asm, regs, sp, flags))
    # Each atomic, `ldapr` and `stlr` at each size and aligned addresses. Half of the exchanges expect what is there.
    for op in ATOMICS + ORDERED:
        for size in SIZES:
            for k in range(16):
                rs, rt, rn = 31 if op == 'ldar' else rng.randrange(16), rng.randrange(16), rng.randrange(16)
                regs, width = [word(rng) for _ in range(16)], SIZES[size][0]
                regs[rn] = MIDDLE + width * rng.randrange(64)
                if op == 'casal' and k % 2 and rs != rn:
                    there = sum(at_start(regs[rn] + b) << 8 * b for b in range(width))
                    regs[rs] = there + (rng.getrandbits(64) >> 8 * width << 8 * width) % 2**64
                term, asm = atomic(op, size, rs, rt, rn)
                cases.append((term, asm, regs, MIDDLE, rng.randrange(16)))
    more = only_encoded(rng)
    rules = list(rights())

    # ---- The model
    lines = [f'    {"probe_atomic" if t.startswith("atomic") else "probe"} {i} ({t}) (start {" ".join(map(str, r))} {sp} {f})' for i, (t, _, r, sp, f) in enumerate(cases)]
    chunks = [lines[i:i + 20] for i in range(0, len(lines), 20)]
    text = open(os.path.join(HERE, 'Probe.antt')).read()
    text += '\n'.join(f'part{k} : List ℕ\npart{k} = concat [\n' + ',\n'.join(c) + ' ]\n' for k, c in enumerate(chunks))
    text += '\nencoded : List ℕ\nencoded = [ ' + ', '.join(f'encode ({t})' for t, _ in more) + ' ]\n'
    text += '\nrules : List ℕ\nrules = [ ' + ', '.join(f'allowed {case}' for case, _ in rules) + ' ]\n'
    text += '\nall : List ℕ\nall = rules ++ encoded ++ concat [ ' + ', '.join(f'part{k}' for k in range(len(chunks))) + ' ]\n'
    path = os.path.join(tree, 'ProbeRun.antt')
    try:
        open(path, 'w').write(text)
        lib = os.path.join(tree, 'Lib.antt'); old = open(lib).read()
        open(lib, 'w').write(old.replace('pub mod', 'pub mod ProbeRun\npub mod', 1))
        try: out = subprocess.run([antt, 'nf', '--whole', path, 'all'], capture_output=True, text=True)
        finally: open(lib, 'w').write(old)
    finally: os.unlink(path)
    if out.returncode: sys.exit(f'antt nf failed: {(out.stdout + out.stderr)[:3000]}')
    body = out.stdout[out.stdout.rindex('='):] if '=' in out.stdout else out.stdout
    model = [int(x) for x in re.findall(r'\d+', body)]
    wrong = [case for (case, allowed), may in zip(rules, model) if may != bool(allowed)]
    if wrong: sys.exit(f'the model has other rules for memory: {wrong[:5]}')
    model = model[len(rules):]
    per = 1 + 16 + 1 + 1 + 1 + 1 + 1 + 16
    assert len(model) == len(more) + per * len(cases), (len(model), out.stdout[:500])

    # ---- The processor
    asm = ['.text', '.global cases', 'cases:']
    for i, (_, code, *_rest) in enumerate(cases): asm.append(f'  .quad case{i}, word{i}')
    asm += ['.global more', 'more:'] + [f'  .quad more{i}' for i in range(len(more))]
    for i, (_, code) in enumerate(more): asm.append(f'more{i}: {code}')
    # `x21` says where it goes on: two words ahead, two back, or right after it.
    for i, (_, code, *_rest) in enumerate(cases):
        asm += [f'case{i}: stp x19, x30, [sp, #-16]!', '  mov x19, sp', '  mov x20, x0', '  ldr x1, [x20, #128]', '  mov sp, x1', '  ldr x1, [x20, #136]', '  msr nzcv, x1',
                *[f'  ldr x{r}, [x20, #{8 * r}]\n  fmov d{15 - r}, x{r}' for r in range(16)], '  mov x30, #1', f'  adr x21, word{i} + 8', f'  b word{i}',
                f'2: adr x21, word{i} - 8', '  b 1f', f'word{i}: {code}', f'  adr x21, word{i} + 4', '1:',
                *[f'  str x{r}, [x20, #{8 * r}]' for r in range(16)], '  mov x1, sp', '  str x1, [x20, #128]', '  mrs x1, nzcv', '  str x1, [x20, #136]',
                '  str x21, [x20, #144]', '  str x30, [x20, #152]', *[f'  str d{r}, [x20, #{160 + 8 * r}]' for r in range(16)], '  mov sp, x19', '  ldp x19, x30, [sp], #16', '  ret']
    asm.append('.section .note.GNU-stack,"",@progbits')
    data = ',\n'.join('{{' + ', '.join(f'{x}ull' for x in r) + f'}}, {sp}ull, {f << 28}ull, 0, 0, {{0}}}}' for _, _, r, sp, f in cases)
    main_c = f'''
#include <stdio.h>
#include <stdint.h>
#include <sys/mman.h>
struct state {{ uint64_t x[16], sp, flags, pc, link, d[16]; }} states[] = {{ {data} }};
extern uint64_t cases[], more[];
#define AT(address) ((address) - cases[2 * i + 1] + 0x40000)  /* where Probe.antt has it */
static void call(uint64_t f, struct state *s) {{
  register uint64_t x0 asm("x0") = (uint64_t)s; register uint64_t x9 asm("x9") = f;
  asm volatile("blr x9" : "+r"(x0), "+r"(x9) :: "x1","x2","x3","x4","x5","x6","x7","x8","x10","x11","x12","x13","x14","x15","x20","x21","x30",{", ".join(f'"v{r}"' for r in range(16))},"memory","cc");
}}
int main(void) {{
  uint8_t *b = mmap((void *){BUFFER}, {SPAN}, 3, MAP_PRIVATE | MAP_ANONYMOUS | MAP_FIXED_NOREPLACE, -1, 0);
  if (b != (uint8_t *){BUFFER}) return 1;
  for (int i = 0; i < {len(more)}; i++) printf("%u\\n", *(uint32_t *)more[i]);
  for (int i = 0; i < {len(cases)}; i++) {{
    for (int a = 0; a < {SPAN}; a++) b[a] = (a * 37 + a / 256 * 11 + 5) % 256;
    call(cases[2 * i], &states[i]);
    uint64_t sum = 0;  /* the buffer, as Probe.antt sums it */
    for (int a = 0; a < {SPAN}; a++) if (b[a] != (a * 37 + a / 256 * 11 + 5) % 256) sum += (uint64_t)(a + 1) * (b[a] + 1);
    printf("%u", *(uint32_t *)cases[2 * i + 1]);
    for (int r = 0; r < 16; r++) printf(" %lu", states[i].x[r]);
    printf(" %lu %lu %lu %lu %lu", states[i].sp, states[i].flags >> 28, AT(states[i].pc), states[i].link == 1 ? 1 : AT(states[i].link), sum);
    for (int r = 0; r < 16; r++) printf(" %lu", states[i].d[r]);
    puts("");
  }}
}}'''
    native = platform.machine() in ('aarch64', 'arm64')
    with tempfile.TemporaryDirectory() as t:
        open(f'{t}/cases.S', 'w').write('\n'.join(asm) + '\n'); open(f'{t}/main.c', 'w').write(main_c)
        subprocess.run(['gcc' if native else 'aarch64-linux-gnu-gcc', '-static', '-O1', '-march=armv8.1-a+rcpc', '-o', f'{t}/cases', f'{t}/main.c', f'{t}/cases.S'], check=True)
        run = subprocess.run(([] if native else ['qemu-aarch64']) + [f'{t}/cases'], capture_output=True, text=True)
        if save := os.environ.get('SAVE'):
            os.makedirs(save, exist_ok=True); shutil.copy(f'{t}/cases', save)
            open(f'{save}/expected', 'w').write(''.join(f'{x}\n' for x in model))
    if run.returncode: sys.exit(f'the cases ended with {run.returncode}: {run.stderr[:500]}')
    real = [int(x) for x in run.stdout.split()]
    assert len(real) == len(model), (len(real), len(model))
    bad = 0
    for i, (t, code) in enumerate(more):
        if model[i] != real[i]: bad += 1; print(f'ENCODING {t} / {code}: model {model[i]:#x}, assembler {real[i]:#x}')
    names = ['encoding'] + [f'x{r}' for r in range(16)] + ['sp', 'flags', 'pc', 'x30', 'bytes'] + [f'd{r}' for r in range(16)]
    for i, (t, code, regs, sp, flags) in enumerate(cases):
        start = len(more) + per * i
        a, b = (v[start:start + per] for v in (model, real))
        if a != b:
            bad += 1
            if bad <= 12: print(f'{t} / {code}:', '; '.join(f'{n}: model {x:#x}, processor {y:#x}' for n, x, y in zip(names, a, b) if x != y))
    kinds = {' '.join(t.split()[:2 if t.split()[0] in ('three', 'two', 'jump_if', 'cset', 'load', 'store', *ORDERED, 'atomic', 'float', 'fcmp', 'fcvt') else 1]) for t, *_ in cases + more}
    print(f'{"FAIL" if bad else "PASS"}: {len(cases)} instructions run and {len(more)} more encodings, of {len(kinds)} forms, seed {seed}, on {"this processor" if native else "qemu"}: {bad} differ')
    sys.exit(bool(bad))

main()
