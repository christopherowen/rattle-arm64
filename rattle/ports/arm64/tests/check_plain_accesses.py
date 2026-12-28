#!/usr/bin/env python3
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0
"""Checks that `plain_accesses.py` passes what it should and fails at the rest, on small pieces of code.

usage: check_plain_accesses.py

It needs gcc on ARM64, or `aarch64-linux-gnu-gcc`. It runs none of the code.
"""
import os, platform, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SPILL, RELOAD = 'sub x9, x29, #64; stur x9, [sp, #-16]; ', '; ldur x9, [sp, #-16]; ldr x0, [x9]'
MINUS_16 = 'movz x10, #0xFFF0; movk x10, #0xFFFF, lsl #16; movk x10, #0xFFFF, lsl #32; movk x10, #0xFFFF, lsl #48; '
LOAD = '0xf9400120'  # ldr x0, [x9]
# `sp` is 65,520 below `x29`.
LARGE = 'add x17, sp, #0; movz x16, #1, lsl #16; sub x16, x17, x16; '
LINK = LARGE + 'stur x29, [sp, #-16]; stur x30, [sp, #-8]; sub x29, sp, #16; add sp, x16, #0; '
SMALL = LINK.replace(LARGE, 'sub x16, sp, #32; ')
HOME = '0xf94003e0'  # ldr x0, [sp]
# A loop of `turns` turns, which moves `x1` from `depth` below `x29` by `step` a turn, and `x4` counts.
def loop(depth, turns, step=64, body='str x3, [x1, #56]; ', count='sub x4, x4, #1; ', rest='nop'):
    return f'sub x1, x29, #{depth}; {turns}; 1: cbz x4, 2f; {body}add x1, x1, #{step}; {count}b 1b; 2: {rest}'
FAR = '0xf9001c23'  # str x3, [x1, #56]
THREE, UNKNOWN = 'movz x4, #3', 'ldar x4, [x4]'
CASES = [  # the code, and what the one line has that says why it fails, or None if it should pass
    ('ldr x0, [x9]', LOAD),
    (SPILL + 'stur x0, [sp, #-24]' + RELOAD, None),
    (SPILL + 'stur w0, [sp, #-16]' + RELOAD, LOAD),  # half of the spilled address is another now
    (SPILL + 'stur w0, [sp, #-12]' + RELOAD, LOAD),
    (SPILL + 'stur x29, [sp, #-16]' + RELOAD, LOAD),
    ('add x17, sp, #0; stur x0, [x17, #-16]', '0xf81f0220'),
    ('stur x0, [sp, #-4]', '0xf81fc3e0'),
    ('movz x10, #0xFFF0; sub x9, x29, x10; ldr x0, [x9]', None),
    (MINUS_16 + 'sub x9, x29, x10; ldr x0, [x9]', LOAD),  # x29 + 16
    (MINUS_16 + 'sub x9, x29, x10; ldur x0, [x9, #-32]', None),
    ('movz x10, #64; sub x9, x29, x10; ldr x0, [x9]', None),
    ('bl 1f; movz x10, #64; 1: sub x9, x29, x10; ldr x0, [x9]', LOAD),
    ('ldr x0, [sp]', HOME),
    (LINK + 'ldr x0, [sp]; str w0, [sp, #16380]; str x0, [sp, #32760]', None),
    (LINK + 'bl 1f; ldr x0, [sp]; b 2f; 1: ret; 2: nop', None),
    (LINK + 'b 2f; 1: ldr x0, [sp]; b 3f; 2: bl 1b; 3: nop', HOME),  # another function
    (LINK + 'b 1f; ldr x1, [sp]; 1: ldr x0, [sp]', None),
    (LINK + '1: ldr x0, [sp]; b 2f; b 1b; 2: nop', None),
    (LINK + 'sub sp, x19, #16; b 1f; ldr x0, [sp]; 1: nop', HOME),
    (LINK + 'cbz x0, 1f; add sp, x29, #16; 1: ldr x0, [sp]', HOME),
    (LINK + 'sub x29, x29, #16; ldr x0, [sp]', HOME),
    (LINK.replace('sub x29, sp, #16', 'sub x29, sp, #32') + 'ldr x0, [sp]', HOME),
    (LINK.replace('stur x30, [sp, #-8]; ', '') + 'ldr x0, [sp]', HOME),
    (LINK.replace('movz x16, #1, lsl #16; ', '') + 'ldr x0, [sp]', HOME),
    (LINK.replace('#1, lsl #16', '#32') + 'ldr x0, [sp, #8]', None),
    (LINK.replace('#1, lsl #16', '#32') + 'ldr x0, [sp, #16]', '0xf9400be0'),  # the caller's `x29`
    (LINK.replace('#1, lsl #16', '#32') + 'ldr x0, [sp, #24]', '0xf9400fe0'),
    (SMALL + 'ldr x0, [sp, #8]', None),
    (SMALL + 'ldr x0, [sp, #16]', '0xf9400be0'),
    (SMALL.replace('sub x16, sp', 'sub x16, x19') + 'ldr x0, [sp, #8]', '0xf94007e0'),
    (SMALL.replace('add sp, x16', 'add sp, x15') + 'ldr x0, [sp, #8]', '0xf94007e0'),
    ('sub x0, x29, #80; add x0, x0, #72; ldr x0, [x0]', None),
    ('sub x0, x29, #80; add x0, x0, #73; ldr x0, [x0]', '0xf9400000'),
    ('sub x0, x29, #80; movz x1, #72; add x0, x0, x1; ldr x0, [x0]', None),
    ('sub x0, x29, #80; movz x1, #80; add x0, x0, x1; ldr x0, [x0]', '0xf9400000'),
    ('add x0, x9, #64; ldr x0, [x0]', '0xf9400000'),
    (loop(192, THREE), None),
    (loop(191, THREE), FAR),  # the last turn stores one byte above `x29`
    (loop(192, 'movz x4, #4'), FAR),
    (loop(192, 'movz x4, #3; movk x4, #1, lsl #16'), FAR),
    (loop(192, 'movz x4, #1; movk x4, #0x400, lsl #48'), FAR),  # 2^58 turns and one more
    (loop(192, UNKNOWN), FAR),
    (loop(192, THREE, step=65), FAR),
    (loop(192, THREE, body='sub x1, x1, #64; str x3, [x1, #56]; '), None),
    (loop(192, 'movz x4, #4', body='str x3, [x1, #56]; sub x1, x1, #64; add x1, x1, #0; '), None),
    (loop(192, THREE, body='str x3, [x1, #56]; add x1, x2, #0; '), FAR),
    (loop(192, THREE, body='str x3, [x1, #56]; add x4, x4, #1; '), FAR),
    (loop(192, THREE, count=''), FAR),
    (loop(192, THREE, count='sub w4, w4, #1; '), FAR),
    (loop(192, THREE, count='sub x4, x4, #2; '), FAR),
    (loop(192, THREE, body='bl 3f; 3: str x3, [x1, #56]; '), FAR),
    (loop(192, THREE, body='cbz x5, 3f; 3: str x3, [x1, #56]; '), FAR),
    ('cbz x5, 3f; ' + loop(192, THREE, body='3: str x3, [x1, #56]; '), FAR),
    ('cbz x5, 1f; ' + loop(192, THREE), FAR),
    (loop(192, THREE).replace('b 1b', 'b 3f; 3: b 1b'), FAR),
    (loop(192, THREE).replace('cbz x4', 'cbz w4'), FAR),
    (loop(192, THREE).replace('cbz x4', 'cbnz x4'), FAR),
    (loop(256, THREE, rest='str x3, [x1, #56]'), None),
    (loop(255, THREE, rest='str x3, [x1, #56]'), FAR),
    (SPILL + loop(192, THREE, body='stur x0, [sp, #-16]; str x3, [x1, #56]; ', rest='nop') + RELOAD, LOAD),
    ('dmb ish; svc #0; dmb ish', None),
    ('svc #0; dmb ish', 'without its two'),
    ('dmb ish; svc #0', 'without its two'),
    ('dmb ish; svc #1', 'without its two'),
    ('b 1f; dmb ish; 1: svc #0; dmb ish', 'past its'),
    ('cbz x0, 1f; dmb ish; 1: svc #0; dmb ish', 'past its'),
    ('tbz x0, #0, 1f; dmb ish; 1: svc #0; dmb ish', 'past its'),
    ('bl 1f; dmb ish; 1: svc #0; dmb ish', 'past its'),
    ('cbz x3, 1f; 1: casalb w3, w2, [x1]', None),
    ('casal w3, w2, [x1]', 'without its cbz'),
    ('cbz w3, 1f; 1: casal x3, x2, [x1]', 'without its cbz'),  # tests half of what is compared
    ('cbz x2, 1f; 1: casal x3, x2, [x1]', 'without its cbz'),
    ('cbz x3, 1f; nop; 1: casal x3, x2, [x1]', 'without its cbz'),
    ('cbz x4, 1f; cbz x3, 1f; 1: casal x3, x2, [x1]', 'past its cbz'),
]

failed = False
with tempfile.TemporaryDirectory() as folder:
    for code, wanted in CASES:
        gcc = 'gcc' if platform.machine() == 'aarch64' else 'aarch64-linux-gnu-gcc'
        subprocess.run([gcc, '-nostdlib', '-static', '-Wl,--build-id=none,-z,separate-code', '-x', 'assembler', '-', '-o', f'{folder}/program'],
                       input=f'.arch armv8.1-a; .globl _start; _start: nop; {code}; ret\n', text=True, check=True)
        run = subprocess.run([f'{HERE}/plain_accesses.py', f'{folder}/program'], capture_output=True, text=True)
        found = [line for line in run.stdout.splitlines() if 'FAILED' in line]
        good = run.returncode == 1 and len(found) == 1 and wanted in found[0] if wanted else run.returncode == 0 and not found
        if not good: failed = True; print(f'WRONG: {code}: {found or "passes"} {run.stderr}')
print('FAIL' if failed else f'PASS: {len(CASES)} pieces of code')
sys.exit(failed)
