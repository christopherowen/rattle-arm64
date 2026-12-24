#!/usr/bin/env python3
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0
"""Runs a program for which Linux refuses every `clone`, as it does when there are too many threads.

usage: without_threads.py COMMAND...
"""
import ctypes, errno, os, struct, sys

NO_NEW_PRIVS, SECCOMP, FILTER = 38, 22, 2
CLONE, ALLOW, REFUSE = 220, 0x7FFF0000, 0x50000 | errno.EAGAIN  # ARM64's number
# Loads the call's number, skips an instruction if it is another one, and refuses or allows the call.
RULES = [(0x20, 0, 0, 0), (0x15, 0, 1, CLONE), (0x06, 0, 0, REFUSE), (0x06, 0, 0, ALLOW)]

def main():
    rules = ctypes.create_string_buffer(b''.join(struct.pack('HBBI', *rule) for rule in RULES))
    wanted = ctypes.create_string_buffer(struct.pack('HP', len(RULES), ctypes.addressof(rules)))
    prctl = ctypes.CDLL(None, use_errno=True).prctl
    prctl.argtypes = [ctypes.c_int] + [ctypes.c_ulong] * 4
    if prctl(NO_NEW_PRIVS, 1, 0, 0, 0) or prctl(SECCOMP, FILTER, ctypes.addressof(wanted), 0, 0):
        sys.exit(f'no filter for system calls: {os.strerror(ctypes.get_errno())}')
    os.execvp(sys.argv[1], sys.argv[1:])

if __name__ == '__main__': main()
