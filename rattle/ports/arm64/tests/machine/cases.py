#!/usr/bin/env python3
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0
"""Runs `greets`, `picks`, `calls` and `cat` on fixed inputs, and prints each status with checksums of the output.

usage: cases.py FOLDER

Run it with the x86-64 programs and with the ARM64 ones, each on its own kernel. The two outputs have to be the same.
"""
import hashlib, os, random, subprocess, sys, tempfile

def show(name, program, arguments=(), environment={}, data=b''):
    ran = subprocess.run([program.encode(), *arguments], executable=os.path.join(folder, program), env=environment,
                         input=data, capture_output=True)
    sums = [f'{len(it)} {hashlib.sha256(it).hexdigest()[:16]}' for it in (ran.stdout, ran.stderr)]
    print(name, ran.returncode, *sums, flush=True)

folder = os.path.abspath(sys.argv[1])
for index, (arguments, environment) in enumerate([
    ([], {}),
    ([b'one', b'two words', b'three'], {}),
    ([b'', b'', b'last'], {}),
    ([b'\xff\xc0z'], {}),
    ([b'a'], {'HOME': '/h', 'ANSWER': 'forty-two', 'LAST': '1'}),
    ([b'a', b'b'], {'ANSWER': ''}),
    ([b'a', b'b', b'c'], {'ANSWERS': '7', 'ANSWE': '1'}),
    ([], {'ANSWER': 'a=b=c'}),
    ([], {'ANSWER': '0' * 300}),
    ([b'%d' % n for n in range(2000)], {}),
    ([b'0' * 100000, b'x'], {}),
]): show(f'greets-{index}', 'greets', arguments, environment)
for count in range(6): show(f'picks-{count}', 'picks', [b'%d' % n for n in range(count)])
rng = random.Random(5)
for size in [0, 1, 7, 100, 4095, 4096, 65535, 65536, 65537, 200000] + [rng.randrange(3000) for _ in range(20)]:
    show(f'cat-{size}', 'cat', data=rng.randbytes(size))
with tempfile.TemporaryDirectory() as empty:
    os.chdir(empty)
    show('calls', 'calls')
