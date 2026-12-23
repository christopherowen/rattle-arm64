#!/usr/bin/env python3
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0
"""Compares Linux's headers for ARM64 with those for x86-64, as far as the system calls in `arm_calls` use them.

`Kernel.antt` pairs ARM64's number for a call with x86-64's, and then takes what the call does from Rattle's table for
x86-64. So both numbers must have the same name, and each constant, type and structure must be the same, but for those in
DIFFERENT. `moved_flags` must turn each flag of `open` on ARM64 into the one on x86-64.

It needs `pahole`, and gcc with Linux's headers for both processors: on Debian and Ubuntu, `gcc-aarch64-linux-gnu` or
`gcc-x86-64-linux-gnu` adds the other one.

usage: compare_headers.py
"""
import ast, os, platform, re, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SOURCES = {
    '''asm/ioctls.h asm/socket.h asm/stat.h linux/errno.h linux/eventfd.h linux/eventpoll.h linux/fadvise.h linux/falloc.h
       linux/fcntl.h linux/fs.h linux/in.h linux/in6.h linux/poll.h linux/random.h linux/sockios.h linux/stat.h linux/tcp.h
       linux/time.h linux/uio.h linux/un.h''': '',
    # `MSG_*`, `SOCK_*`, `SOL_*`, `msghdr`, `cmsghdr`, `linger` and `dirent64` are only in the C library's headers. What
    # those have from `sys/types.h` is the library's own.
    'dirent.h netinet/in.h netinet/tcp.h netinet/udp.h sys/socket.h': 'sys/types.h',
}
# What has to differ, and the calls that use it, which can't be in a pair.
DIFFERENT = {
    'epoll_event': 'epoll_ctl epoll_pwait epoll_pwait2', 'EPOLL_PACKED': '',  # only x86-64 packs it
    'stat': 'fstat newfstatat',  # its members have another order, and some another size
    '__old_kernel_stat': '', '__kernel_old_dev_t': '',  # no paired call uses these
    # These are other bits. `openat`, `pipe2` and `fcntl` can be in a pair, as `moved_flags` is for them.
    **dict.fromkeys(['O_DIRECT', 'O_DIRECTORY', 'O_LARGEFILE', 'O_NOFOLLOW'], 'fanotify_init open_by_handle_at openat2'),
}

def names(machine, headers):
    """Each name in the headers with what it is: a constant's value, a type, or a structure with its members' places."""
    gcc = 'gcc' if platform.machine() == machine else f'{machine}-linux-gnu-gcc'
    with tempfile.TemporaryDirectory() as folder:
        # `linux` is the same for all processors, but the two compilers' packages can be of different versions.
        os.symlink('/usr/include/linux', f'{folder}/linux')
        subprocess.run([gcc, '-isystem', '.', '-D_GNU_SOURCE', '-funsigned-char', '-g', '-fno-eliminate-unused-debug-types',
                        '-fdump-go-spec=names', '-xc', '-c', '-o', 'object', '-'], cwd=folder, check=True, text=True,
                       input='int any;  /* pahole wants a type */\n' + ''.join(f'#include <{it}>\n' for it in headers.split()))
        listed = open(f'{folder}/names').read()
        layouts = subprocess.run(['pahole', '-E', 'object'], cwd=folder, check=True, text=True, capture_output=True).stdout
    # gcc lists the constants and types, and pahole the structures.
    yield from re.findall(r'^(?:const _(?!sizeof_)|type _|// unknowndefine )(\w+) (?:= )?(?!struct )(.*)', listed, re.M)
    for name, text in re.findall(r'^(?:struct|union) (\w+)(.*?^}.*?;)$', layouts, re.M | re.S): yield name, ' '.join(text.split())

def facts(machine):
    found = {}
    for headers, others in SOURCES.items():
        skipped = {name for name, _ in names(machine, others)}  # with gcc's own
        for name, fact in names(machine, headers):
            if name not in skipped and name != fact: found.setdefault(name, set()).add(fact)
    return found

def value(found, name):
    """What a flag's definition comes to, or -1 if there is none. gcc puts `_` before the names in it."""
    [text] = found.get(name, ['-1'])
    return eval(re.sub(r'\b(?:_(\w+)|0([0-7]+))\b', lambda it: str(value(found, it[1]) if it[1] else int(it[2], 8)), text))

def calls(machine):
    found = [(re.fullmatch(r'__NR(?:3264)?_(\w+)', name), number) for name, number in names(machine, 'asm/unistd.h')]
    return {int(number): name[1] for name, number in found if name and number.isdigit()}

def main():
    kernel = open(f'{HERE}/../overlay/build/mounts/linux/src/specs/Kernel.antt').read()
    pairs = ast.literal_eval(re.search(r'^arm_calls = (\[.*?\])', kernel, re.M | re.S)[1])
    # Only what means the same in Python, so no `-`, which stops at 0 in AnTT.
    moved = re.search(r'^moved_flags n =([n\d\s%/*^+()]+)^\S', kernel, re.M)[1].replace('^', '**').replace('/', '//')
    bad = []

    arm, x86 = calls('aarch64'), calls('x86_64')
    unpaired = ' '.join(DIFFERENT.values()).split()
    for a, b in pairs:
        if a not in arm or arm[a] != x86.get(b): bad.append(f'pair ({a}, {b}): {arm.get(a)} on ARM64, {x86.get(b)} on x86-64')
        if arm.get(a) in unpaired: bad.append(f'pair ({a}, {b}): {arm[a]} uses what differs')

    arm, x86 = facts('aarch64'), facts('x86_64')
    for name in sorted(arm.keys() | x86.keys() | DIFFERENT.keys()):
        a, b = arm.get(name, set()), x86.get(name, set())
        if (a != b) != (name in DIFFERENT): bad.append(f'{name}: only ARM64 has {a - b or "nothing"}, only x86-64 has {b - a or "nothing"}')
    flags = [name for name in sorted(arm.keys() | x86.keys()) if re.match('_*O_|FASYNC$', name)]
    for name in flags:
        a, b = eval(f'({moved})', dict(n=value(arm, name))), value(x86, name)
        if a != b: bad.append(f'{name}: moved_flags gives {a:#x}, and x86-64 has {b:#x}')

    print(*bad, sep='\n', end='\n' * bool(bad))
    print(f'{"FAIL" if bad else "PASS"}: {len(pairs)} pairs of numbers, {len(flags)} flags of open, {len(arm)} names: {len(bad)} wrong')
    sys.exit(bool(bad))

main()
