#!/usr/bin/env python3
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0
"""Runs `tests/*.litmus` in herd7 with its aarch64.cat, and compares with `expected.txt`. Needs herd7 on the path."""
import glob, os, sys
here = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, here)
import litmus

rows = [line.split() for line in open(os.path.join(here, 'expected.txt')) if line.strip() and line[0] != '#']
programs = litmus.named()
paths = sorted(glob.glob(os.path.join(here, 'tests', '*.litmus')))
for path in paths:
    name = os.path.basename(path)[:-7]
    if open(path).read() != litmus.arm(name, *programs[name]): sys.exit(f'{path} is not what litmus.py writes')
results = litmus.herd(paths, '-model', 'aarch64.cat')
if not {it[0] for it in rows} == set(results) == set(programs): sys.exit('expected.txt and tests/ have different names')
word, wrong = {True: 'allowed', False: 'forbidden'}, 0
for name, arm, buffers in rows:
    program, exists = programs[name]
    found = word[results[name][0]], word[litmus.holds(program, exists, litmus.buffered(program))]
    if found != (arm, buffers): wrong += 1
    print(f'{name:28} {found[0]:10} {found[1]:10}' + ('' if found == (arm, buffers) else f'  EXPECTED {arm} {buffers}'))
print(f'{len(rows)} tests, {wrong} not as expected')
sys.exit(wrong > 0)
