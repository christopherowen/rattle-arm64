#!/usr/bin/env python3
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0
"""Compares the ARM64 model (assembler/src/specs/Arm64) with GNU's assembler and a real or emulated processor.

Every condition on every set of flags, every operator on operands at the edges, and random instructions run
once as AnTT computes `encode`, `execute` and `next`, and once as machine code. Run it on arm64, or with aarch64-linux-gnu-gcc and qemu-aarch64.

usage: compare_with_arm.py ANTT TREE [CASES] [SEED]

TREE is what merge.sh wrote. This adds a module to its backend library, and takes it away again.

With SAVE=FOLDER in the environment it also leaves the machine code there as `cases`, and what the model says
that it prints as `expected`. Then `./cases | tr ' ' '\\n' | cmp - expected` compares any arm64 Linux with the model.
"""
import os, platform, random, re, shutil, subprocess, sys, tempfile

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

ATOMICS = dict(ldar='ldar', swpal='swpal', ldaddal='ldaddal', casal='casal')
WIDTHS = dict(bits8=(1, 'b', 'w'), bits16=(2, 'h', 'w'), bits32=(4, '', 'w'), bits64=(8, '', 'x'))

def atomic(op, size, rs, rt, rn):
    width, suffix, letter = WIDTHS[size]
    names = f'{letter}{rt}' if op == 'ldar' else f'{letter}{rs}, {letter}{rt}'
    return f'atomic {op} {size} {rs} {rt} {rn}', f'{ATOMICS[op]}{suffix} {names}, [x{rn}]'

def at_start(address): return ((address - BUFFER) * 37 + (address - BUFFER) // 256 * 11 + 5) % 256

def reg(r): return 'sp' if r == 31 else f'x{r}'

def make(rng):
    """One case: the AnTT term, the assembly, and the base register that has to be an address."""
    d, n, m, a = (rng.randrange(16) for _ in range(4))
    kind = rng.choice(['three'] * 8 + ['two'] * 3 + 'msub cmp cset movz movk add_imm sub_imm load store load_under store_under jump jump_if cbz cbnz dmb'.split())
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
        under = rng.choice([1, 8, 256, rng.randrange(1, 257)])
        return f'{kind} {d} {n} {under}', f'{"ldur" if kind == "load_under" else "stur"} x{d}, [{reg(n)}, #-{under}]', n
    if kind == 'dmb': return 'dmb', 'dmb ish', None
    if kind == 'jump': return 'jump 2', 'b 1f', None
    if kind == 'jump_if': c = rng.choice(CONDITIONS); return f'jump_if {c} 2', f'b.{c} 1f', None
    return f'{kind} {n} 2', f'{kind} x{n}, 1f', None

# Forms that this harness can't run in place, so only their encodings are compared.
def only_encoded(rng):
    n, k = rng.randrange(31), rng.randrange(1, 0x40000)
    c = rng.choice(CONDITIONS)
    return [(f'jump_to {n}', f'br x{n}'), (f'call_to {n}', f'blr x{n}'), (f'ret {n}', f'ret x{n}'), ('svc', 'svc #0'),
            (f'jump {0x4000000 - k}', f'b .-{4 * k}'), (f'call {0x4000000 - k}', f'bl .-{4 * k}'), (f'call {k}', f'bl .+{4 * k}'),
            (f'jump_if {c} {0x80000 - k}', f'b.{c} .-{4 * k}'), (f'cbz {n} {0x80000 - k}', f'cbz x{n}, .-{4 * k}'), (f'cbnz {n} {0x80000 - k}', f'cbnz x{n}, .-{4 * k}')]

def systematic(rng):
    """Every condition on all flags, and each operator on operands whose sum or difference is at an edge."""
    for c in CONDITIONS:
        for flags in range(16):
            yield f'cset {c} 3', f'cset x3, {c}', {}, flags
            yield f'jump_if {c} 2', f'b.{c} 1f', {}, flags
    for op in THREE:
        for k in range(36):
            x = word(rng)
            y = [-x, x, ~x, x + 1, x - 1, rng.choice(EDGES), 1 - x, rng.randrange(1, 64), word(rng)][k % 9] % 2**64
            yield f'three {op} 1 2 3', f'{THREE[op]} x1, x2, x3', {2: x, 3: y}, rng.randrange(16)
    for op in TWO:
        for x in EDGES + [0x7F, 0xFF, 0x7FFF, 0xFFFF, 0x7FFFFFFF]: yield f'two {op} 1 2', TWO[op].format(1, 2), {2: x}, 0

def word(rng): return rng.choice(EDGES) if rng.random() < .5 else rng.getrandbits(rng.choice([8, 32, 64]))

def main():
    antt, tree = os.path.abspath(sys.argv[1]), os.path.join(sys.argv[2], 'bootstrap', 'backend', 'src')
    count = int(sys.argv[3]) if len(sys.argv) > 3 else 600
    seed = int(sys.argv[4]) if len(sys.argv) > 4 else random.randrange(2**32)
    rng = random.Random(seed)
    cases = []
    for term, asm, some, flags in systematic(rng):
        cases.append((term, asm, [some.get(r, word(rng)) for r in range(16)], MIDDLE, flags))
    for _ in range(count):
        term, asm, base = make(rng)
        regs, flags = [word(rng) for _ in range(16)], rng.randrange(16)
        sp = MIDDLE
        if base == 31: sp += 16 * rng.randrange(8)
        elif base is not None: regs[base] = MIDDLE + rng.randrange(64)
        cases.append((term, asm, regs, sp, flags))
    # Each atomic at each size. Half of the exchanges expect what is there.
    for op in ATOMICS:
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

    # ---- The model
    lines = [f'    {"probe_atomic" if t.startswith("atomic") else "probe"} {i} ({t}) (start {" ".join(map(str, r))} {sp} {f})' for i, (t, _, r, sp, f) in enumerate(cases)]
    chunks = [lines[i:i + 20] for i in range(0, len(lines), 20)]
    text = open(os.path.join(HERE, 'Probe.antt')).read()
    text += '\n'.join(f'part{k} : List ℕ\npart{k} = concat [\n' + ',\n'.join(c) + ' ]\n' for k, c in enumerate(chunks))
    text += '\nencoded : List ℕ\nencoded = [ ' + ', '.join(f'encode ({t})' for t, _ in more) + ' ]\n'
    text += '\nall : List ℕ\nall = encoded ++ concat [ ' + ', '.join(f'part{k}' for k in range(len(chunks))) + ' ]\n'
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
    per = 1 + 16 + 1 + 1 + 1 + 1
    assert len(model) == len(more) + per * len(cases), (len(model), out.stdout[:500])

    # ---- The processor
    asm = ['.text', '.global cases', 'cases:']
    for i, (_, code, *_rest) in enumerate(cases): asm.append(f'  .quad case{i}, word{i}')
    asm += ['.global more', 'more:'] + [f'  .quad more{i}' for i in range(len(more))]
    for i, (_, code) in enumerate(more): asm.append(f'more{i}: {code}')
    for i, (_, code, *_rest) in enumerate(cases):
        asm += [f'case{i}: stp x19, x30, [sp, #-16]!', '  mov x19, sp', '  mov x20, x0', '  ldr x1, [x20, #128]', '  mov sp, x1', '  ldr x1, [x20, #136]', '  msr nzcv, x1',
                *[f'  ldr x{r}, [x20, #{8 * r}]' for r in range(16)], '  mov x21, #1', f'word{i}: {code}', '  mov x21, #0', '1:',
                *[f'  str x{r}, [x20, #{8 * r}]' for r in range(16)], '  mov x1, sp', '  str x1, [x20, #128]', '  mrs x1, nzcv', '  str x1, [x20, #136]',
                '  str x21, [x20, #144]', '  mov sp, x19', '  ldp x19, x30, [sp], #16', '  ret']
    asm.append('.section .note.GNU-stack,"",@progbits')
    data = ',\n'.join('{{' + ', '.join(f'{x}ull' for x in r) + f'}}, {sp}ull, {f << 28}ull, 0}}' for _, _, r, sp, f in cases)
    main_c = f'''
#include <stdio.h>
#include <stdint.h>
#include <sys/mman.h>
struct state {{ uint64_t x[16], sp, flags, taken; }} states[] = {{ {data} }};
extern uint64_t cases[], more[];
static void call(uint64_t f, struct state *s) {{
  register uint64_t x0 asm("x0") = (uint64_t)s; register uint64_t x9 asm("x9") = f;
  asm volatile("blr x9" : "+r"(x0), "+r"(x9) :: "x1","x2","x3","x4","x5","x6","x7","x8","x10","x11","x12","x13","x14","x15","x20","x21","x30","memory","cc");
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
    printf(" %lu %lu %lu %lu\\n", states[i].sp, states[i].flags >> 28, states[i].taken, sum);
  }}
}}'''
    native = platform.machine() in ('aarch64', 'arm64')
    with tempfile.TemporaryDirectory() as t:
        open(f'{t}/cases.S', 'w').write('\n'.join(asm) + '\n'); open(f'{t}/main.c', 'w').write(main_c)
        subprocess.run(['gcc' if native else 'aarch64-linux-gnu-gcc', '-static', '-O1', '-march=armv8.1-a', '-o', f'{t}/cases', f'{t}/main.c', f'{t}/cases.S'], check=True)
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
    names = ['encoding'] + [f'x{r}' for r in range(16)] + ['sp', 'flags', 'taken', 'bytes']
    for i, (t, code, regs, sp, flags) in enumerate(cases):
        a, b = (v[len(more) + per * i:][:per] for v in (model, real))
        if a != b:
            bad += 1
            if bad <= 12: print(f'{t} / {code}:', '; '.join(f'{n}: model {x:#x}, processor {y:#x}' for n, x, y in zip(names, a, b) if x != y))
    kinds = {c[0].split()[0] + (' ' + c[0].split()[1] if c[0].split()[0] in ('three', 'two', 'jump_if', 'cset', 'load', 'store', 'atomic') else '') for c in cases} | {t.split()[0] for t, _ in more}
    print(f'{"FAIL" if bad else "PASS"}: {len(cases)} instructions run and {len(more)} more encodings, of {len(kinds)} forms, seed {seed}, on {"this processor" if native else "qemu"}: {bad} differ')
    sys.exit(bool(bad))

main()
