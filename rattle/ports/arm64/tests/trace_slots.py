#!/usr/bin/env python3
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0
"""trace_slots.py PROGRAM OUTPUT: runs PROGRAM in QEMU one instruction at a time. OUTPUT gets what it prints.

PROGRAM is what `run_programs.sh TREE WORK slots` leaves in WORK/slots. When a function has checked its room, and before it
writes to its new frame, this fills all of that frame, and the 256 bytes below it, with guards. After each instruction it
compares all of them, and says which one has changed. If an instruction changes more than one, it fails."""
import socket, struct, subprocess, sys, time
LINK = 0xf81f03fd  # stur x29, [sp, #-16]: the first store of each function
program, port = sys.argv[1], 12345
out = open(sys.argv[2], 'wb')
qemu = subprocess.Popen(['qemu-aarch64', '-g', str(port), program], stdout=out)
for _ in range(100):
    try: wire = socket.create_connection(('127.0.0.1', port)); break
    except OSError: time.sleep(.05)
wire.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
held = b''


def ask(text):
    global held
    data = text.encode()
    wire.sendall(b'$' + data + b'#%02x' % (sum(data) % 256))
    while True:
        while b'#' not in held or len(held) < held.index(b'#') + 3:
            more = wire.recv(1 << 20)
            if not more: return ''
            held += more
        end = held.index(b'#')
        reply, held = held[held.index(b'$') + 1:end].decode('latin1'), held[end + 3:]
        wire.sendall(b'+')
        if reply == 'OK' or not reply.startswith('O'): return reply


def read(at, size):
    data = b''
    while len(data) < size: data += bytes.fromhex(ask(f'm{at + len(data):x},{min(size - len(data), 1024):x}'))
    return data


def write(at, data):
    for k in range(0, len(data), 1024): assert ask(f'M{at + k:x},{len(data[k:k + 1024]):x}:{data[k:k + 1024].hex()}') == 'OK'


code, frames, steps, number, lines, wrong, before = {}, [], 0, 0, [], 0, b''
while True:
    raw = bytes.fromhex(ask('g')[:33 * 16])
    if len(raw) < 264: break
    if raw == before:  # An instruction that ends the program leaves it where it is, for as long as it is being traced.
        qemu.kill(); print(f'{number} calls and {steps} instructions, and then it stopped at {before[-8:][::-1].hex()}'); sys.exit(1)
    before = raw
    x = struct.unpack('<33Q', raw); sp, pc = x[31], x[32]
    if pc not in code: code[pc] = struct.unpack('<I', read(pc, 4))[0]
    word = code[pc]
    if word == LINK:
        x29, low = sp - 16, x[16] - 256
        slots = (x29 - low) // 8
        wanted = [0xcafefeed00000000 + k for k in range(slots)]
        write(low, struct.pack(f'<{slots}Q', *wanted))
        number += 1
        frames.append((number, x29, x[16], low, wanted, x[30]))
        lines.append((number, f'call {number}: {slots} slots of 8 bytes with guards, x29 - sp = {x29 - x[16]}'))
    reply = ask('s'); steps += 1
    if not reply or reply[0] in 'WX': break
    if frames:
        here, x29, bottom, low, wanted, back = frames[-1]
        now = struct.unpack(f'<{len(wanted)}Q', read(low, 8 * len(wanted)))
        changed = [k for k in range(len(now)) if now[k] != wanted[k]]
        wrong += len(changed) > 1
        for k in changed:
            at = low + 8 * k
            lines.append((here, f'{pc:#x} {word:08x} | x29-{x29 - at} = sp{at - bottom:+} | {now[k]:016x} | {len(wanted) - len(changed)} others as before'))
        frames[-1] = (here, x29, bottom, low, list(now), back)
        if int.from_bytes(bytes.fromhex(ask('p20')), 'little') == back:
            frames.pop()
            # What the callee wrote there is no store of the caller's.
            if frames:
                here, x29, bottom, low, wanted, back = frames[-1]
                frames[-1] = (here, x29, bottom, low, list(struct.unpack(f'<{len(wanted)}Q', read(low, 8 * len(wanted)))), back)
qemu.wait(10)
for number, line in lines: print(number, line)
print(f'{steps} instructions, {wrong} of them changed more than one slot, exit status {qemu.returncode}')
sys.exit(bool(wrong or qemu.returncode or not number))
