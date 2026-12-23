#!/usr/bin/env python3
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0
"""Runs `tests/*.litmus` on this ARM64 Linux computer with litmus7, and compares with `expected.txt`.

A result that ARM's model forbids must not show. One that it allows may not show either, as a processor can be stronger
than the model. But some test with plain `ldr` and `str` has to show one, or this setup may hide them all.

usage: run_on_arm.py [MILLIONS]    runs each test so many million times, or 10. Needs litmus7 on the path
"""
import glob, os, re, subprocess, sys
here = os.path.dirname(os.path.abspath(__file__))
millions = int(sys.argv[1]) if len(sys.argv) > 1 else 10

expected = dict(line.split()[:2] for line in open(os.path.join(here, 'expected.txt')) if line.strip() and line[0] != '#')
# With litmus7's defaults instead, an Apple M5 shows some of the results a thousand times less often.
options = ['-barrier', 'userfence', '-mem', 'indirect', '-affinity', 'incr1', '-ccopts', '-O2 -march=armv8.3-a']
command = ['litmus7', *options, '-s', '1k', '-r', f'{millions}k', *sorted(glob.glob(os.path.join(here, 'tests', '*.litmus')))]
seen = {}
with subprocess.Popen(command, stdout=subprocess.PIPE, text=True) as run:
    for line in run.stdout:
        if found := re.match(r'Observation (\S+) \w+ (\d+) (\d+)', line):
            name, count, others = found[1], int(found[2]), int(found[3])
            seen[name] = count
            print(f'{name:28} {expected[name]:10} seen {count:,} times in {count + others:,}', flush=True)
# litmus7 leaves out a test that doesn't compile, or that has more threads than there are processors, and still ends with 0.
missing = sorted(expected.keys() - seen.keys())
if run.returncode or missing: sys.exit(f'FAIL: litmus7 ended with {run.returncode} and did not run {missing}')
wrong = [name for name, count in seen.items() if count and expected[name] == 'forbidden']
if wrong: sys.exit(f'FAIL: forbidden but seen: {wrong}')
if not any(count for name, count in seen.items() if name.endswith('+ldr+str')): sys.exit('FAIL: ldr and str showed nothing either')
print('allowed but not seen:', *(name for name, count in seen.items() if not count and expected[name] == 'allowed'))
print('PASS: nothing that is forbidden was seen')
