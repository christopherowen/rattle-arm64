# ARM64 port

**Unfinished.** This is a port of Rattle's small, verified backend (`bootstrap/backend` and
`bootstrap/proof`) to ARM64 Linux. It is proved that the code of each function does what the function's
MIR says, that the runtime's routines do what their callers need, that the linker's file is one that
Linux loads where the linker says, and that Rattle's theorem about whole programs holds with ARM64's
pages. It builds whole ARM64 executables, and four small ones run as they should under QEMU. The proof
of a whole executable is still to come: the start code, constants and statics, and the final theorem.

Nothing outside this folder has changed, so Rattle builds and works on x86-64 as before. `merge.sh`
writes a second copy of the theories, with the target changed and `overlay/` laid over it.

## What is proved

Each file below is admitted by AnTT with no holes: 133 files with 1,815 declarations. Some of them are
Rattle's own, which `merge.sh` and `shared.py` change only in their numbers, target or imports; the rest
are in `overlay/`. AnTT took unchanged imports from its cache.

| Part | Where |
|---|---|
| A model of the ARM64 instructions that the backend uses: encoding, decoding and one step | `overlay/build/mounts/assembler/src/specs/Arm64` |
| One processor that does as the model says | `overlay/build/mounts/assembler/src/specs/Arm64/Processor.antt`, `overlay/build/mounts/assembler/src/specs/Lemmas/Chip.antt` |
| The calling convention | `overlay/build/mounts/x64_refinement/src/specs/Convention.antt` |
| The code generator | `overlay/bootstrap/backend/src` |
| Words, operators, division, comparisons, copies and fills, and every kind of command | `overlay/bootstrap/proof/src/Arm64` |
| Passing arguments, calls, returns, loops, and entering a function with its stack check | `overlay/bootstrap/proof/src/Control` |
| Every statement, and calls of the runtime's routines | `overlay/bootstrap/proof/src/Control/{Statements,Routines}` |
| What ARM64 Linux does at each `svc` that the backend uses | `overlay/build/mounts/linux/src/specs` |
| The runtime's routines: overflow, panic, exit, pages, and 11 system calls such as `read`, `write` and `clock_gettime` | `overlay/bootstrap/{backend,proof}/src/Runtime` |
| The linker, with pages of 64 KiB, and the pointers in constants and variables filled in | `overlay/bootstrap/backend/src/Linker` |
| Its file is an ARM64 executable, and Linux maps each item at its place, with its bytes and rights | `overlay/build/mounts/link/src/specs/Lemmas/Mapping.antt`, `overlay/bootstrap/proof/src/{Link,Link.antt}` |

With these, Rattle's own `bootstrap/proof/src/Functions.antt` checks unchanged in the merged copy. Its
`simulates` says that a function's code, wherever it is placed, simulates the function. It assumes what
`Host` states of the executable, and that the runtime's routines do their work.

`runtime_has_stubs`, in `overlay/bootstrap/proof/src/Runtime/Routines.antt`, proves the second. It
assumes `IsBuilt`: that the executable has each routine's code at the routine's address, and that it has
no routine that starts a thread or waits for one. That still has to be proved of the linked file.

Rattle's theorem about whole programs, `compiler/backend/refinement/threads`, needs no new file.
`merge.sh` gives it ARM64's page size and addresses, and all of its 128 files check, with 2,549
declarations. It says what the start code and the data still owe.

## What is not

- That the start code (`start_code` in `overlay/bootstrap/backend/src/Runtime.antt`) does what a program
  needs. It is only tested.
- The proofs for constants, tables and statics (`Data`), and the theorem about an executable (`Theorem`).
  Rattle's files for these are in the merged copy, but they still speak of x86-64 and do not check there.
- Calls that take a list or a header of buffers, such as `readv` and `sendmsg`. They have no routine yet,
  so a function that needs one becomes one that reports a stack overflow.
- Floats, atomics and threads. A function that needs them becomes one that reports a stack overflow,
  which the theorem allows.

## What is trusted

- The model of the processor, as on x86-64. `tests/compare_with_arm.py` compares it with GNU's assembler
  and with QEMU. It has not been run on ARM64 hardware, and it doesn't cover `swpal`, `udf` or `brk`.
- `overlay/build/mounts/linux/src/specs/Kernel.antt`, which says what Linux does at each call: the
  numbers of the calls, how it reads their arguments, and which registers it keeps. The small programs
  use some of these calls under QEMU, but nothing compares this file with a real kernel yet.
- `overlay/build/mounts/link/src/specs/Loading.antt`, which says how Linux loads a static executable with
  fixed addresses. QEMU loads this linker's files, but no real kernel has yet.

## How to check it

You need AnTT and the libraries that `bootstrap/mounts/generate.sh` writes. From this folder:

```bash
./merge.sh ../.. /tmp/rattle-arm64
cd /tmp/rattle-arm64/bootstrap/proof
antt check src/Functions.antt
```

```bash
tests/compare_with_arm.py "$(command -v antt)" /tmp/rattle-arm64
```

```bash
mkdir /tmp/programs && ANTT=$(command -v antt) tests/run_programs.sh /tmp/rattle-arm64 /tmp/programs
```

The second needs an ARM64 machine, or `aarch64-linux-gnu-gcc` and `qemu-aarch64`. The third compiles the
programs in `tests/programs`, which are MIR written by hand, and runs them there. One uses system calls,
recursion, a thread local, a static and pages, one copies its input, one runs out of stack, and one
panics.

## Differences from x86-64

- Pages have 64 KiB, and user addresses have 48 bits. The stack's shadow is `2 ^ 14` times as large as
  the stack, where x86-64 has `2 ^ 15`, so that it still ends below `2 ^ 64`.
- The executable is loaded at a fixed address, `0x400000`, so the linker fills in all pointers, and the
  start code has none to fill in. The file still has Rattle's list of pointers, which nothing reads.
- `x29` is the frame pointer, `x28` the thread pointer and `x27` the stack's limit. The place for a
  result that goes by address is in `x8`.
- The model wants every instruction at a multiple of 4, and `sp` at a multiple of 16 for each access
  through it.
