# A verified ARM64 Linux backend

This is a port of Rattle's small, verified backend (`bootstrap/backend` and `bootstrap/proof`) to ARM64
Linux. **Its theorem covers whole executables:** if Rattle has proved that a program keeps `main`'s
contract, then the process that ARM64 Linux makes of the executable keeps it too, down to the machine
code. AnTT admits all of it, with no holes and no axioms.

It compiles programs written in Rattle: `retarget.sh` has the prover state a program's verdict for ARM64, and
`bootstrap/recheck` compiles the program and has AnTT's core check the whole claim again. The code isn't optimized,
because Rattle's optimizing backend is another program, and that one still writes x86-64 only. For what is
missing, see "What it can't compile".

Nothing outside this folder has changed, so Rattle builds and works on x86-64 as before. `merge.sh`
writes a second copy of the theories, with the target changed and `overlay/` laid over it.

## What is proved

The theorem is `pieces_meet_claim`, in `overlay/bootstrap/proof/src/Theorem.antt`. Its parts:

- `pieces_are_compiled`: the bytes that the backend prints are an executable of the program's MIR.
  `IsExecutableOf`, in `overlay/build/mounts/linux/src/specs/Executable.antt`, says what that means.
- `executable_meets_claim`: with Rattle's own verdict on the MIR (`IsVerified`), the process keeps the
  claim. `MeetsClaim`, in `overlay/build/mounts/linux/src/specs/Claim.antt`, says what that means. The
  process never crashes, never uses memory that it doesn't have, shows only what the contract allows, and
  ends if the contract says so. It may still stop because its stack or memory runs out. The process gets no
  arguments and no environment, so it keeps the claim for a run with neither.

`assemble.sh` checks the theorem for each program that it compiles.

| Part | Where |
|---|---|
| A model of the ARM64 instructions that the backend uses, and one processor that does as it says | `overlay/build/mounts/assembler/src/specs/Arm64` |
| Atomics, with `ldar`, `swpal`, `ldaddal`, `casal` and `dmb` | `…/specs/Arm64/Atomics.antt`, `overlay/bootstrap/proof/src/Control/Atomics` |
| The code generator, and that each function's code does what its MIR says | `overlay/bootstrap/backend/src`, `overlay/bootstrap/proof/src/{Arm64,Control}` |
| The runtime's routines: overflow, panic, exit, pages, and 11 system calls such as `read` and `write` | `overlay/bootstrap/{backend,proof}/src/Runtime` |
| The linker: Linux maps each item at its place, with its bytes and rights | `overlay/bootstrap/proof/src/{Link,Link.antt}` |
| Constants, tables and statics are in memory as MIR has them | `overlay/bootstrap/proof/src/Data` |
| The start code: from the first instruction to `main`, with its stack claimed | `overlay/bootstrap/proof/src/{Starting,Theorem/Started.antt}` |
| The theorem about whole programs, with ARM64's pages | Rattle's own `compiler/backend/refinement/threads` |

The seven libraries that `merge.sh` changes have 292 files with 4,210 declarations, and Rattle's library
about whole programs has 128 files with 2,549. Many of them are Rattle's own, which `merge.sh` and
`shared.py` change only in their numbers, target or imports; 149 files are in `overlay/`. All of them
were checked from nothing, without AnTT's cache.

## What was run

On an Apple processor, under Linux 6.18 with pages of 4 KiB, and under QEMU:

- Under QEMU, 2 programs written in Rattle, compiled by the whole route below. One is Rattle's `cat`. The other reads
  a list and allocates `Vec`s, and gives the same bytes as a C++ program on 2,400 random inputs.
- 5 small programs, which are MIR written by hand (`tests/programs`). One uses system calls, recursion, a
  thread local, a static and pages; one copies its input; one runs out of stack; one panics;
  one uses atomics, and has run only under QEMU. All end as they should. With a stack limit of 512 KiB, the first stops as an overflow does.
- 4,856 instructions, each on random or extreme operands, against the model: no difference
  (`tests/compare_with_arm.py`).

Not yet run: a kernel with pages of 64 KiB, which is what the theorem is about.

## What it can't compile

- Floats and threads.
- Calls that take a list or a header of buffers, such as `readv` and `sendmsg`.
- Programs that need arguments or an environment. A program that reads them finds none.

A function that needs one of these is replaced by one that reports a stack overflow, which the
theorem allows. `assemble.sh` lists such functions in `stubs`, so look there before you rely on a program.

## What is trusted

A mistake in one of these could make the theorem say less than it seems to.

- `overlay/build/mounts/assembler/src/specs/Arm64`: what each instruction does. Compared with a processor
  as above, but for the atomics and `dmb`: those were compared with GNU's assembler and QEMU, one thread at a time.
- `overlay/build/mounts/linux/src/specs/Kernel.antt`: what Linux does at each call, for pages of 64 KiB.
  Nothing compares this file with a kernel, but for the programs above.
- `overlay/build/mounts/link/src/specs/Loading.antt`: how Linux loads a static executable at a fixed
  address.
- `overlay/build/mounts/linux/src/specs/{Executable,Claim}.antt`: the statement. It assumes that a probe
  within 8 MiB of the stack pointer grows the stack, or is refused.
- `RattleThreads.Machine`, the semantics of MIR, and AnTT, as on x86-64. The machine orders memory as x86-64 does.
  ARM64 allows more, so this holds only because no program here starts a thread. AnTT computes with native numbers,
  characters and strings here, as Rattle's own project files have it.

## How to check it

You need AnTT and the libraries that `bootstrap/mounts/generate.sh` writes. From this folder:

```bash
./merge.sh ../.. /tmp/rattle-arm64
(cd /tmp/rattle-arm64/bootstrap/proof && antt check --no-cache src/)
```

That takes less than a minute, and checks everything that the theorem rests on.

```bash
tests/compare_with_arm.py "$(command -v antt)" /tmp/rattle-arm64
mkdir /tmp/programs && ANTT=$(command -v antt) tests/run_programs.sh /tmp/rattle-arm64 /tmp/programs
```

These need an ARM64 machine, or `aarch64-linux-gnu-gcc` and `qemu-aarch64`.

## How to compile a program

`RATTLE` is a built checkout of Rattle, on x86-64 Linux. `retarget.sh` takes about 15 minutes, once.

```bash
./retarget.sh RATTLE /tmp/for-arm64/rattle     # a copy whose compiler states verdicts for ARM64
./merge.sh RATTLE /tmp/rattle-arm64
```

Build the program with the new compiler, so that Bazel leaves its caches, and give them to `recheck.sh` in the order
of the dependencies, the program's own last. The claim is written as in Rattle's `bootstrap/recheck`, which explains
its files; a crate that isn't in Rattle's checkout has its folder relative to the claim. If a claim names types of
such a crate, write them out as `CLAIM.types/CRATE-types.antt`.

```bash
RATTLE=/tmp/for-arm64/rattle /tmp/rattle-arm64/bootstrap/recheck/recheck.sh CLAIM OUTPUT CACHE...
```

The compiler also writes an x86-64 executable. Don't use that one: its verdict is about ARM64.

## Differences from x86-64

- Pages have 64 KiB, and user addresses have 48 bits. The stack's shadow is `2 ^ 14` times as large as
  the stack, where x86-64 has `2 ^ 15`, so that it still ends below `2 ^ 64`.
- The executable is loaded at a fixed address, `0x400000`, so the linker fills in all pointers, and the
  start code has none to fill in. The file still has Rattle's list of pointers, which nothing reads.
- `x29` is the frame pointer, `x28` the thread pointer and `x27` the stack's limit. The place for a
  result that goes by address is in `x8`.
- The model wants every instruction at a multiple of 4, and `sp` at a multiple of 16 for each access
  through it.
