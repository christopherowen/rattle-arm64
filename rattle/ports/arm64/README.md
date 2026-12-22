# ARM64 port

**Unfinished.** This is a port of Rattle's small, verified backend (`bootstrap/backend` and
`bootstrap/proof`) to ARM64 Linux. It is proved that the code of each function does what the function's
MIR says, and that Rattle's theorem about whole programs holds with ARM64's pages. It can't build a
program yet: the linker, the runtime's routines and the start code are still to come, and so is the
theorem about a whole executable.

Nothing outside this folder has changed, so Rattle builds and works on x86-64 as before. `merge.sh`
writes a second copy of the theories, with the target changed and `overlay/` laid over it.

## What is proved

Each file below is admitted by AnTT with no holes: 81 files with 1,032 declarations. AnTT took
unchanged imports from its cache.

| Part | Where |
|---|---|
| A model of the ARM64 instructions that the backend uses: encoding, decoding and one step | `overlay/build/mounts/assembler/src/specs/Arm64` |
| One processor that does as the model says | `overlay/build/mounts/assembler/src/specs/Arm64/Processor.antt`, `overlay/build/mounts/assembler/src/specs/Lemmas/Chip.antt` |
| The calling convention | `overlay/build/mounts/x64_refinement/src/specs/Convention.antt` |
| The code generator | `overlay/bootstrap/backend/src` |
| Words, operators, division, comparisons, copies and fills, and every kind of command | `overlay/bootstrap/proof/src/Arm64` |
| Passing arguments, calls, returns, loops, and entering a function with its stack check | `overlay/bootstrap/proof/src/Control` |
| Every statement, and calls of the runtime's routines | `overlay/bootstrap/proof/src/Control/{Statements,Routines}` |

With these, Rattle's own `bootstrap/proof/src/Functions.antt` checks unchanged in the merged copy. Its
`simulates` says that a function's code, wherever it is placed, simulates the function. It assumes what
`Host` states of the executable, and that the runtime's routines do their work.

Rattle's theorem about whole programs, `compiler/backend/refinement/threads`, needs no new file.
`merge.sh` gives it ARM64's page size and addresses, and all of its 128 files check, with 2,549
declarations. It says what a linker, the routines and the start code still owe.

## What is not

- Constants, tables and statics (`Data`), the linker (`Link`), the runtime's routines (`Runtime`), and
  the theorem about an executable (`Theorem`). Rattle's files for these are in the merged copy, but 25
  of them still speak of x86-64 and do not check there.
- Floats, atomics and threads. A function that needs them becomes one that reports a stack overflow,
  which the theorem allows.

## What is trusted

The model of the processor, as on x86-64. `tests/compare_with_arm.py` compares it with GNU's
assembler and with QEMU. It has not been run on ARM64 hardware.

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

The second needs an ARM64 machine, or `aarch64-linux-gnu-gcc` and `qemu-aarch64`.

## Differences from x86-64

- Pages have 64 KiB, and user addresses have 48 bits. The stack's shadow is `2 ^ 14` times as large as
  the stack, where x86-64 has `2 ^ 15`, so that it still ends below `2 ^ 64`.
- The executable is loaded at a fixed address, `0x400000`.
- `x29` is the frame pointer, `x28` the thread pointer and `x27` the stack's limit. The place for a
  result that goes by address is in `x8`.
- The model wants every instruction at a multiple of 4, and `sp` at a multiple of 16 for each access
  through it.
