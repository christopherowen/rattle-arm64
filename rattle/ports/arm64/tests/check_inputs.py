#!/usr/bin/env python3
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0
"""Compares where Linux puts a program's arguments and environment with `HasInputs`, which the theorem trusts.

usage: check_inputs.py PROGRAM [STARTS] [SEED]

PROGRAM is `inputs` of programs/Small.antt. Run it on an ARM64 kernel, since QEMU lays out the arguments itself.
"""
import itertools, os, random, struct, subprocess, sys, tempfile

def start(program, arguments, environment):
    """The six addresses that the start code found and `argc`, and the memory from `argv` to the strings' end."""
    with tempfile.TemporaryFile() as out:  # it takes a write whole, which a pipe may not
        subprocess.run(arguments, executable=program, env=environment, stdout=out, check=True)
        out.seek(0)
        return struct.unpack('<7Q', out.read(56)), out.read()

def addresses_from(first, texts):
    """The address of each text, and then a null."""
    addresses = list(itertools.accumulate(map(len, texts), initial=first))
    addresses[-1] = 0
    return addresses

def is_as_stated(arguments, environment, found, memory):
    """All of `HasInputs` but `are_low`, which the README says that a few starts don't meet."""
    arguments = [it + b'\0' for it in arguments]
    variables = [name + b'=' + value + b'\0' for name, value in environment.items()]
    strings, argv = found[0], found[3]
    middle = strings + len(b''.join(arguments))
    lists = addresses_from(strings, arguments) + addresses_from(middle, variables)
    texts = b''.join(arguments + variables)
    envp, end = argv + 8 * (len(arguments) + 1), argv + 8 * len(lists)
    return (
        found == (strings, middle, strings + len(texts), argv, envp, end, len(arguments))
        and argv % 16 == 8  # the stack pointer is 8 below
        and end <= strings
        and memory.startswith(struct.pack(f'<{len(lists)}Q', *lists))
        and memory[strings - argv:] == texts
    )

def cases(rng):
    def text(most): return bytes(rng.choices(range(1, 256), k=rng.randrange(most)))
    yield [b'name'], {}
    yield [b'name', b'', b''], {b'EMPTY': b''}
    yield [b'name'] + [b'%d' % n for n in range(20000)], {b'N%d' % n: b'%d' % n for n in range(5000)}
    yield [b'name', b'x' * 131071], {b'LONG': b'y' * 131066}  # the longest, with pages of 4 KiB
    while True:
        yield ([b'name'] + [text(40) for _ in range(rng.randrange(12))],
               {b'N' + text(10).replace(b'=', b'_'): text(60) for _ in range(rng.randrange(12))})

def main():
    program = os.path.abspath(sys.argv[1])
    count = int(sys.argv[2]) if len(sys.argv) > 2 else 500
    seed = int(sys.argv[3]) if len(sys.argv) > 3 else random.randrange(2 ** 32)
    for case in itertools.islice(cases(random.Random(seed)), count):
        if not is_as_stated(*case, *start(program, *case)):
            sys.exit(f'FAIL: not as Inputs.antt says, with seed {seed}: {case}'[:1000])
    print(f'PASS: {count} starts, seed {seed}, on Linux {os.uname().release}')

if __name__ == '__main__': main()
