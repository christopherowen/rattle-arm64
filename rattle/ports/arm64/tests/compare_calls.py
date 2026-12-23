#!/usr/bin/env python3
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0
"""Makes each of the port's system calls through its compiled code, and compares it with the same call made from C.

usage: compare_calls.py FOLDER [TREE]

FOLDER has `program`, which is `any_call` of programs/Calls.antt, compiled by the backend in TREE. With TREE, this adds
what else it needs: `names`, itself, and `in_c`, a program in C with the numbers from the system's headers. After that
it needs neither TREE nor gcc, but a real ARM64 kernel, which machine/boot.sh can start for FOLDER.

Both programs get the same requests, each in a folder of its own. They have to give the same results, leave the same
bytes in memory, but for those that differ each time, and give Linux the same number and arguments, which `in_c` logs
with ptrace.
"""
import fcntl, itertools, os, pathlib, platform, re, select, shutil, socket, struct, subprocess, sys, tempfile
import termios, time
from errno import *
from socket import AF_INET, AF_INET6, AF_UNIX, SOCK_DGRAM, SOCK_NONBLOCK, SOCK_STREAM

IN_C = '''
#include <errno.h>
#include <fcntl.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <sys/ptrace.h>
#include <sys/syscall.h>
#include <sys/wait.h>
#include <unistd.h>

/* Does what `any_call` does, with its page at this address. */
static int serve(void *start) {
  long numbers[] = { %s };
  long *page = mmap(start, 4096, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_FIXED_NOREPLACE, -1, 0);
  if (page != start) return 1;
  while (read(0, page, 4096) == 4096) {
    long result = syscall(numbers[page[0]], page[1], page[2], page[3], page[4], page[5], page[6]);
    page[0] = result == -1 ? -errno : result;
    write(1, page, 4096);
  }
  return 0;
}

/* Runs a program, and logs the number and the six arguments of each call that Linux gets from it. */
static int watch(char *log, char **command) {
  pid_t child = fork();
  if (!child) {
    if (!ptrace(PTRACE_TRACEME, 0, 0, 0)) execv(command[0], command);
    _exit(127);
  }
  int out = creat(log, 0600), status;
  alarm(100);  /* and again at each stop, as a wrong call may wait for ever */
  waitpid(child, &status, 0);
  ptrace(PTRACE_SETOPTIONS, child, 0, PTRACE_O_TRACESYSGOOD | PTRACE_O_EXITKILL);
  ptrace(PTRACE_SYSCALL, child, 0, 0);
  while (waitpid(child, &status, 0) == child && WIFSTOPPED(status)) {
    struct __ptrace_syscall_info it;
    alarm(100);
    ptrace(PTRACE_GET_SYSCALL_INFO, child, sizeof it, &it);
    if (it.op == PTRACE_SYSCALL_INFO_ENTRY) write(out, &it.entry, 56);
    ptrace(PTRACE_SYSCALL, child, 0, it.op == PTRACE_SYSCALL_INFO_NONE ? WSTOPSIG(status) : 0);
  }
  return WIFEXITED(status) ? WEXITSTATUS(status) : 128 + WTERMSIG(status);
}

int main(int count, char **arguments) {
  return count == 2 ? serve((void *)strtoul(arguments[1], 0, 0)) : watch(arguments[1], arguments + 2);
}
'''

class Long(int):
    """A number of 64 bits. Others have 32, and the program gets junk in the upper half of their registers."""

PAGE, JUNK, NULL = 4096, 0xDEADBEEF << 32, Long(0)
FAR = Long(2 ** 32 + 5)  # an offset, or a size that is too large, which differs from its lower half
HERE = -100  # `AT_FDCWD`

# The flags of `open` that have other bits on x86-64. Rattle's programs use those.
O_LARGEFILE = 0o400000
MOVED = {os.O_DIRECTORY: 0o200000, os.O_NOFOLLOW: 0o400000, os.O_DIRECT: 0o40000, O_LARGEFILE: 0o100000}

def moved(flags):
    """These flags as Rattle's programs have them. An error has all four, so it stays as it is."""
    return flags + sum(other - flag for flag, other in MOVED.items() if flags & flag)

def prepare(folder, tree):
    names = re.findall(r'\("(\w+)",\s+\d+,\s+\d+\)', open(f'{tree}/bootstrap/backend/src/Runtime.antt').read())
    (folder / 'names').write_text(' '.join(names))
    shutil.copy(__file__, folder)
    # In C these have one name, whatever they are asked for.
    in_c = ['SYS_' + re.sub('^(accept4|recvfrom|ioctl|fcntl|[gs]etsockopt)_.*', r'\1', name) for name in names]
    gcc = 'gcc' if platform.machine() == 'aarch64' else 'aarch64-linux-gnu-gcc'
    subprocess.run([gcc, '-static', '-x', 'c', '-', '-o', folder / 'in_c'], input=IN_C % ', '.join(in_c), text=True,
                   check=True)

class Calls:
    """Both programs. Calling this makes a system call in each, and gives the result."""

    def __init__(self, folder, work):
        self.names, self.in_c, self.work = (folder / 'names').read_text().split(), folder / 'in_c', work
        self.asked, self.worked, self.failed = [], set(), set()
        self.ours = self.start('ours', folder / 'program')
        self.page = int.from_bytes(self.ours.stdout.read(PAGE)[:8], 'little')
        self.theirs = self.start('theirs', self.in_c, str(self.page))

    def start(self, name, *command):
        (self.work / name).mkdir()
        return subprocess.Popen([self.in_c, self.work / f'{name}.log', *command], cwd=self.work / name, bufsize=0,
                                umask=0o022, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=os.memfd_create(name, os.MFD_ALLOW_SEALING))  # for `seals`

    def __call__(self, name, *arguments, varies=None):
        """An argument is a number or what a pointer leads to: bytes, a bytearray that the call may change, or a list,
        which is a structure of such words. The bytearray that `varies` isn't compared. The command of `ioctl` and
        `fcntl` comes from the name."""
        memory, buffers, end = bytearray(PAGE), [], 64
        arguments, own = list(arguments), name.partition('_')[2].upper()
        if name.startswith('ioctl_'): arguments.insert(1, getattr(termios, own))
        if name.startswith('fcntl_'): arguments.insert(1, getattr(fcntl, 'F_' + own))

        def word(it):
            nonlocal end
            if isinstance(it, int): return it % 2 ** 64
            data = struct.pack(f'{len(it)}Q', *map(word, it)) if isinstance(it, list) else it
            start, end = end, end + len(data) // 16 * 16 + 16  # so a zero follows
            memory[start:start + len(data)] = data
            if isinstance(it, bytearray): buffers.append((it, start))
            return self.page + start

        narrow = [isinstance(it, int) and not isinstance(it, Long) for it in arguments]
        words = [word(it) % 2 ** (32 if is_narrow else 64) for it, is_narrow in zip(arguments, narrow)]
        ours = [it + JUNK * is_narrow for it, is_narrow in zip(words, narrow)]
        flags = {'openat': 2, 'pipe2': 1}.get(name)
        if flags: ours[flags] = moved(ours[flags])
        replies = []
        for process, registers in (self.ours, ours), (self.theirs, words):
            struct.pack_into(f'{1 + len(words)}Q', memory, 0, self.names.index(name), *registers)
            process.stdin.write(memory)
            replies.append(process.stdout.read(PAGE))
            assert len(replies[-1]) == PAGE, f'{name} ended the program, or waited too long'
        result, in_c = (int.from_bytes(reply[:8], 'little', signed=True) for reply in replies)
        if name == 'fcntl_getfl': in_c = moved(in_c)
        assert result == in_c or name == 'getpid', f'{name} gave {result}, and {in_c} in C'
        after, after_c = map(bytearray, replies)
        for buffer, start in buffers:
            place = slice(start, start + len(buffer))
            buffer[:] = after[place]
            if buffer is varies: after_c[place] = buffer
        assert after[64:] == after_c[64:], f'{name} left other bytes than in C'
        self.asked.append(name)
        (self.failed if result < 0 else self.worked).add(name)
        return result

    def each(self, prefix): return [it for it in self.names if it.startswith(prefix)]

    def finish(self):
        """Ends both, and compares what Linux got. After the first `read`, each third call was asked for."""
        logs = []
        for name, process in ('ours', self.ours), ('theirs', self.theirs):
            process.stdin.close()
            assert process.wait() == 0
            log = list(struct.iter_unpack('7Q', (self.work / f'{name}.log').read_bytes()))
            logs.append(log[[it[0] for it in log].index(63) + 1:-1:3])
        for name, ours, theirs in zip(self.asked, *logs, strict=True):
            assert ours == theirs, f'{name} gave Linux {[*map(hex, ours)]}, and C {[*map(hex, theirs)]}'

# ---- The requests. `here` is the program's folder.

def files(call, here):
    path, data = here / 'file', bytearray(8)
    file = call('openat', HERE, b'file', os.O_RDWR | os.O_CREAT, 0o640)
    assert path.stat().st_mode & 0o777 == 0o640
    assert call('write', file, b'hello', Long(5)) == 5 and path.read_bytes() == b'hello'
    assert call('lseek', file, Long(1), os.SEEK_SET) == 1
    assert call('read', file, data, Long(8)) == 4 and data == b'ello\0\0\0\0'
    assert call('pwrite64', file, b'far', Long(3), FAR) == 3 and path.stat().st_size == FAR + 3
    assert call('pread64', file, data, Long(8), Long(FAR + 1)) == 2 and data[:2] == b'ar'
    assert call('lseek', file, FAR, os.SEEK_CUR) == FAR + 5
    assert call('fallocate', file, 0, FAR, Long(9)) == 0 and path.stat().st_size == FAR + 9
    assert call('ftruncate', file, Long(5)) == 0 and path.read_bytes() == b'hello'
    # Only a crash or a clock could tell what these do.
    assert call('fsync', file) == call('fdatasync', file) == call('sync_file_range', file, FAR, FAR, 7) == 0
    assert call('readahead', file, FAR, FAR) == call('fadvise64', file, FAR, FAR, os.POSIX_FADV_DONTNEED) == 0

    assert call('dup3', file, 20, os.O_CLOEXEC) == 20
    for copy in call('dup', file), 20:
        assert call('lseek', file, Long(copy), os.SEEK_SET) == copy == call('lseek', copy, NULL, os.SEEK_CUR)
        assert call('close', copy) == 0 and call('close', copy) == -EBADF

def folders(call, here):
    path, status, entries = here / 'folder', bytearray(256), bytearray(512)
    assert call('mkdirat', HERE, b'folder', 0o750) == 0 and path.stat().st_mode & 0o777 == 0o750
    top = call('openat', HERE, b'.', os.O_DIRECTORY, 0)
    assert call('statx', top, b'file', 0, 0x7ff, status, varies=status) == 0
    assert struct.unpack_from('QQ', status, 32) == ((here / 'file').stat().st_ino, 5)
    assert call('getdents64', top, entries, 512, varies=entries) > 0 and b'file\0' in entries and b'folder\0' in entries
    assert call('renameat2', top, b'file', HERE, b'folder', 2) == 0 and path.is_file()  # `RENAME_EXCHANGE`
    assert call('unlinkat', top, b'file', 0x200) == 0 and not (here / 'file').exists()  # `AT_REMOVEDIR`

def flags(call, here):
    """The four flags that move, alone and together, beside some that stay."""
    kept, opened, ends = os.O_NONBLOCK | os.O_NOATIME, {}, bytearray(8)
    for folder in here, here.parent / 'theirs': (folder / 'link').symlink_to('folder')
    for some in itertools.product((0, 1), repeat=4):
        flags = sum(itertools.compress(MOVED, some))
        for name in '.', 'folder', 'link':
            opened[name, flags] = file = call('openat', HERE, name.encode(), kept | flags | os.O_CLOEXEC, 0)
            if file < 0: continue
            assert call('fcntl_getfl', file) == moved(kept | flags | O_LARGEFILE)
            call('close', file)
        assert call('pipe2', ends, flags | os.O_CLOEXEC) == (0 if flags in (0, os.O_DIRECT) else -EINVAL)
    assert opened['folder', os.O_DIRECTORY] == -ENOTDIR and opened['.', os.O_DIRECTORY] >= 0  # a file, by now
    assert opened['link', os.O_NOFOLLOW] == -ELOOP and opened['link', 0] >= 0

def pipes(call, here):
    ends = bytearray(8)
    assert call('pipe2', ends, os.O_DIRECT | os.O_CLOEXEC) == 0
    out, into = struct.unpack('ii', ends)
    assert call('fcntl_getfl', into) == moved(os.O_DIRECT | os.O_WRONLY)
    assert call('fcntl_getfd', out) == 1 and call('fcntl_setfd', out, 0) == call('fcntl_getfd', out) == 0
    assert call('fcntl_dupfd', into, 30) == 30 and call('fcntl_getfd', 30) == 0
    assert call('fcntl_dupfd_cloexec', into, 40) == 40 and call('fcntl_getfd', 40) == 1
    assert call('fcntl_setpipe_sz', into, 1 << 17) == call('fcntl_getpipe_sz', out) == 1 << 17

def locks(call, here):
    """Of two descriptors for a file, one has locks of its own, and the other those of the process."""
    def lock(kind, owner=0): return bytearray(struct.pack('hhqqi4x', kind, 0, 0, 0, owner))
    own, other = (call('openat', HERE, b'locks', os.O_RDWR | os.O_CREAT, 0o600) for _ in range(2))
    assert call('fcntl_ofd_setlk', own, lock(fcntl.F_WRLCK)) == 0
    for name in 'fcntl_getlk', 'fcntl_ofd_getlk':
        found = lock(fcntl.F_RDLCK)
        assert call(name, other, found) == 0 and found == lock(fcntl.F_WRLCK, -1)
    assert call('fcntl_setlk', other, lock(fcntl.F_RDLCK)) == -EAGAIN
    assert call('fcntl_ofd_setlkw', own, lock(fcntl.F_UNLCK)) == 0
    assert call('fcntl_setlk', other, lock(fcntl.F_RDLCK)) == 0
    assert call('fcntl_ofd_setlk', own, lock(fcntl.F_WRLCK)) == -EAGAIN
    assert call('fcntl_setlkw', other, lock(fcntl.F_UNLCK)) == 0
    assert call('fcntl_ofd_setlk', own, lock(fcntl.F_WRLCK)) == 0

def seals(call, here):
    assert call('write', 2, b'sealed', Long(6)) == 6  # `start` made this file
    before = call('fcntl_get_seals', 2)
    assert call('fcntl_add_seals', 2, fcntl.F_SEAL_WRITE) == 0
    assert call('fcntl_get_seals', 2) == before | fcntl.F_SEAL_WRITE and call('write', 2, b'more', Long(4)) == -EPERM

def listed(*buffers): return [it for buffer in buffers for it in (buffer, len(buffer))]

def lists(call, here):
    path, front, back, two = here / 'lists', bytearray(3), bytearray(4), Long(2)
    file = call('openat', HERE, b'lists', os.O_RDWR | os.O_CREAT, 0o600)
    assert call('writev', file, listed(b'ab', b'cde'), two) == 5 and path.read_bytes() == b'abcde'
    assert call('pwritev', file, listed(b'X', b'YZ'), two, Long(1)) == 3 and path.read_bytes() == b'aXYZe'
    assert call('pwritev2', file, listed(b'f', b'g'), two, NULL, NULL, 0x10) == 2  # `RWF_APPEND`
    assert path.read_bytes() == b'aXYZefg'
    assert call('preadv', file, listed(front, back), two, Long(1)) == 6 and front + back == b'XYZefg\0'
    assert call('lseek', file, two, os.SEEK_SET) == 2
    assert call('readv', file, listed(front, back), two) == 5 and front == b'YZe' and back[:2] == b'fg'
    assert call('preadv2', file, listed(front, back), two, Long(4), NULL, 0) == 3 and front == b'efg'

def bound(call, kind):
    """Two sockets of this kind, each with its address."""
    for name in 'to', 'from':
        socket, address = call('socket', AF_UNIX, kind, 0), struct.pack('H', AF_UNIX) + name.encode() + b'%d' % kind
        assert call('bind', socket, address, len(address)) == 0
        yield socket, address

def streams(call, here):
    (listener, server), (near, client) = bound(call, SOCK_STREAM)
    peer, size, data = bytearray(16), bytearray(b'\x10\0\0\0'), bytearray(8)
    def is_named(address): return peer[:size[0]] == address + b'\0'
    assert (here / 'to1').is_socket()
    assert call('listen', listener, 2) == call('connect', near, server, len(server)) == 0
    far = call('accept4', listener, peer, size, SOCK_NONBLOCK)
    assert far > 0 and is_named(client)
    assert call('getpeername', near, peer, size) == 0 and is_named(server)
    assert call('getsockname', near, peer, size) == 0 and is_named(client)

    count, unsent = bytearray(4), bytearray(4)
    assert call('sendto', near, b'hello', Long(5), 0, NULL, 0) == 5
    assert call('ioctl_fionread', far, count) == 0 and count == b'\5\0\0\0'
    assert call('ioctl_tiocoutq', near, unsent) == 0 and any(unsent)
    assert call('recvfrom_no_address', far, data, Long(8), socket.MSG_PEEK, NULL) == 5 and data[:5] == b'hello'
    assert call('recvfrom_no_address', far, data, Long(8), 0, NULL) == 5
    assert call('read', far, data, Long(8)) == -EAGAIN  # as `accept4` had `SOCK_NONBLOCK`
    assert call('shutdown', near, socket.SHUT_WR) == 0 and call('read', far, data, Long(8)) == 0

    other = call('socket', AF_UNIX, SOCK_STREAM, 0)
    assert call('connect', other, server, len(server)) == 0
    last = call('accept4_no_address', listener, NULL, NULL, 0)
    assert call('ioctl_fionbio', last, b'\1') == 0 and call('read', last, data, Long(8)) == -EAGAIN

def datagrams(call, here):
    (first, to_first), (second, to_second) = bound(call, SOCK_DGRAM)
    peer, size, data = bytearray(16), bytearray(b'\x10\0\0\0'), bytearray(8)
    waits, soon = bytearray(struct.pack('iHH', first, select.POLLIN, 0)), bytearray(struct.pack('QQ', 0, 1000))
    assert call('ppoll', waits, 1, soon, NULL, NULL) == 0 and not any(soon)
    assert call('sendto', second, b'letter', Long(6), 0, to_first, len(to_first)) == 6
    assert call('ppoll', waits, 1, soon, NULL, NULL) == 1 and waits[6] == select.POLLIN
    assert call('recvfrom', first, data, Long(8), 0, peer, size) == 6 and data[:6] == b'letter'
    assert peer[:size[0]] == to_second + b'\0'

    front, back, peer = bytearray(2), bytearray(4), bytearray(16)
    assert call('sendmsg', second, [to_first, len(to_first), listed(b'abc', b'de'), 2, 0, 0, 0], 0) == 5
    assert call('recvmsg', first, [peer, len(peer), listed(front, back), 2, 0, 0, 0], 0) == 5
    assert front + back == b'abcde\0' and peer.startswith(to_second)

def option(name):
    """The level and the number of the option that a call is for."""
    own = name.split('_', 1)[1].upper()
    full = next(it for it in (own, 'SO_' + own, 'TCP_' + own) if hasattr(socket, it))
    return {'SO': 1, 'TCP': 6, 'IP': 0, 'IPV6': 41}[full.split('_')[0]], getattr(socket, full)

def options(call, here):
    """The routines are alike, so any `getsockopt` can read any option."""
    def held(name, file, *option):
        value, size = bytearray(128), bytearray(b'\x80\0\0\0')
        varies = value if name == 'getsockopt_tcp_info' else None  # it has times
        assert call(name, file, *option, value, size, varies=varies) == 0
        return value[:size[0]]

    tcp = call('socket', AF_INET6, SOCK_STREAM, 0)
    for name in call.each('setsockopt_'):
        before = held('getsockopt_type', tcp, *option(name))
        new = {4: struct.pack('I', int.from_bytes(before, 'little') != 1),
               8: struct.pack('II', 1, 5), 16: struct.pack('QQ', 5, 0)}[len(before)]  # to linger, and a time limit
        assert call(name, tcp, *option(name), new, len(new)) == 0
        assert held('getsockopt_type', tcp, *option(name)) != before, name

    ends = bytearray(8)
    assert call('socketpair', AF_UNIX, SOCK_STREAM, 0, ends) == 0
    broken, other = struct.unpack('ii', ends)
    assert call('write', broken, b'lost', Long(4)) == 4 and call('close', other) == 0  # which nobody has read
    for name in call.each('getsockopt_'):
        assert any(held(name, broken if name == 'getsockopt_error' else tcp, *option(name))), name

def others(call, here):
    data, now, pause = bytearray(8), bytearray(16), 20_000_000
    event = call('eventfd2', 7, os.EFD_NONBLOCK)
    assert call('read', event, data, Long(8)) == 8 and data[0] == 7 and call('read', event, data, Long(8)) == -EAGAIN
    assert call('getrandom', data, Long(8), 0, varies=data) == 8 and any(data[1:])
    process = call('getpid')
    assert open(f'/proc/{process}/stat').read().split()[3] == str(call.ours.pid)  # its parent
    start = time.monotonic_ns()
    assert call('clock_gettime', time.CLOCK_MONOTONIC, now, varies=now) == 0
    seconds, rest = struct.unpack('QQ', now)
    assert start <= seconds * 10 ** 9 + rest <= time.monotonic_ns()
    for name, *more in ['nanosleep'], ['clock_nanosleep', time.CLOCK_MONOTONIC, 0]:
        start = time.monotonic_ns()
        assert call(name, *more, struct.pack('QQ', 0, pause), now) == 0
        assert time.monotonic_ns() >= start + 2 * pause  # one in each program

def refusals(call, here):
    """What fails. 0 and 1 are pipes, one to read from and one to write to, 2 is a file, and 99 isn't open."""
    data, never = bytearray(16), struct.pack('QQ', 0, 10 ** 9)
    refused = {
        EBADF: [['read', 1, data, FAR], ['write', 0, data, FAR], ['dup', 99],
                *([it, 99, NULL] for it in call.each(('ioctl_', 'fcntl_')))],
        ESPIPE: [['lseek', 0, FAR, 0], ['pread64', 0, data, FAR, FAR], ['pwrite64', 1, data, FAR, FAR],
                 ['sync_file_range', 0, FAR, FAR, 7], ['fadvise64', 0, FAR, FAR, 0]],
        EINVAL: [['fsync', 0], ['fdatasync', 0], ['readahead', 0, FAR, FAR], ['fallocate', 2, 0, FAR, Long(-1)],
                 ['ftruncate', 2, Long(-1)], ['dup3', 2, 2, 0], ['readv', 2, data, Long(-1)],
                 ['writev', 2, data, Long(-1)], ['preadv', 2, data, FAR, Long(-1)], ['pwritev', 2, data, FAR, Long(-1)],
                 ['eventfd2', 7, 2], ['getrandom', data, FAR, 1 << 30], ['clock_gettime', 99, data],
                 ['nanosleep', never, data], ['clock_nanosleep', 1, 0, never, data],
                 ['ppoll', data, 1, never, FAR, FAR]],
        EEXIST: [['openat', HERE, b'lists', os.O_CREAT | os.O_EXCL, 0], ['mkdirat', HERE, b'lists', 0],
                 ['renameat2', HERE, b'lists', HERE, b'locks', 1]],  # `RENAME_NOREPLACE`
        ENOTDIR: [['getdents64', 2, data, 16], ['unlinkat', HERE, b'lists', 0x200]],
        ENOENT: [['statx', HERE, b'none', 0, 0x7ff, data]],
        EAFNOSUPPORT: [['socket', 99, SOCK_STREAM, 0]],
        EOPNOTSUPP: [['socketpair', AF_INET, SOCK_STREAM, 0, data],
                     ['preadv2', 2, listed(data), FAR, FAR, FAR, 1 << 30],
                     ['pwritev2', 2, listed(data), FAR, FAR, FAR, 1 << 30]],
        ENOTSOCK: [['bind', 0, data, 16], ['listen', 0, 2], ['connect', 0, data, 16], ['shutdown', 0, 0],
                   ['accept4', 0, data, data, 0], ['accept4_no_address', 0, FAR, FAR, 0],
                   ['getsockname', 0, data, data], ['getpeername', 0, data, data],
                   ['sendto', 0, NULL, FAR, 0, NULL, 0], ['recvfrom', 0, NULL, FAR, 0, data, data],
                   ['recvfrom_no_address', 0, NULL, FAR, 0, FAR], ['sendmsg', 0, data, 0], ['recvmsg', 0, data, 0],
                   *([it, 0, *option(it), data, data] for it in call.each('getsockopt_')),
                   *([it, 0, *option(it), data, 16] for it in call.each('setsockopt_'))],
    }
    for error, requests in refused.items():
        for name, *arguments in requests: assert call(name, *arguments) == -error, name

def main():
    folder = pathlib.Path(sys.argv[1]).resolve()
    if not (folder / 'program').exists(): sys.exit(f'{folder} has no program')
    if len(sys.argv) > 2: prepare(folder, sys.argv[2])
    if platform.machine() != 'aarch64': return print(f'{folder} is ready for a real ARM64 kernel')
    with tempfile.TemporaryDirectory() as work:
        call = Calls(folder, pathlib.Path(work))
        for part in (files, folders, flags, pipes, locks, seals, lists, streams, datagrams, options, others,
                     refusals): part(call, call.work / 'ours')
        call.finish()
    assert call.worked == set(call.names) == call.failed | {'getpid'}, 'a call has no case'
    print(f'PASS: {len(call.names)} system calls, {len(call.asked)} requests, as from C, on Linux {os.uname().release}')

if __name__ == '__main__': main()
