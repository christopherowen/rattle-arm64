# A verified ARM64 Linux backend

This is a port of Rattle's small, verified backend (`bootstrap/backend` and `bootstrap/proof`) to ARM64
Linux. **Its theorem covers whole executables:** if Rattle has proved that a program keeps `main`'s
contract, then the process that ARM64 Linux makes of the executable keeps it too, down to the machine
code. AnTT admits all of it, with no holes and no axioms. This theorem has memory ordered as on x86-64, so for a
program that starts threads there is a second one, about ARM64's own memory. That one doesn't promise that the process
ends ("What is proved", below).

It compiles programs written in Rattle: `retarget.sh` has the prover state a program's verdict for ARM64, and
`bootstrap/recheck` compiles the program and has AnTT's core check the whole claim again. Before that, passes inline
functions, keep variables in locals and leave out what nothing needs, and what they do is a part of what is checked ("The
passes over MIR"). The code that comes after them keeps in memory each local that is read more than once, or not right after it's
written, because Rattle's optimizing backend is another program, and that one writes x86-64 only. For what is missing, see "What it can't compile".

Nothing outside this folder has changed, so Rattle builds and works on x86-64 as before. `merge.sh`
writes a second copy of the theories, with the target changed, `overlay/` and `memory/` laid over it, and `apart.patch`,
`aligned.patch` and `waiting.patch` applied.

## What is proved

Both theorems are about Linux with pages of 64 KiB. The runs on the M5 and on the DGX Spark, below, had pages of 4 KiB,
so they are tests that neither theorem covers.

The theorem is `pieces_meet_claim`, in `overlay/bootstrap/proof/src/Theorem.antt`. Its parts:

- `pieces_are_compiled`: the bytes that the backend prints are an executable of the program's MIR.
  `IsExecutableOf`, in `overlay/build/mounts/linux/src/specs/Executable.antt`, says what that means.
- `executable_meets_claim`: with Rattle's own verdict on the MIR (`IsVerified`), the process keeps the
  claim. `MeetsClaim`, in `overlay/build/mounts/linux/src/specs/Claim.antt`, says what that means. The
  process never crashes, never uses memory that it doesn't have, shows only what the contract allows, and
  ends if the contract says so, provided that each thread and each buffered store gets its turn, and that calls return
  and stop where the contract counts on that. It may still stop because its stack or memory runs out. All of this
  holds for every list of arguments and every environment that Linux may start it with (`HasInputs`, in
  `overlay/build/mounts/linux/src/specs/Inputs.antt`), and the claim may speak of them.

`assemble.sh` checks `pieces_are_compiled` for each program, and `recheck.sh` checks its claim too, through
`pieces_meet_claim` and `pieces_run_well_on_arm`. All three hold for the pieces that the backend computes (`AreComputed`).

`pieces_never_clash` stands beside them, for a program whose MIR is safe. In every state that it reaches on store
buffers, until it ends, what a thread may write with `ldr` or `str` is touched by no other thread, and Linux doesn't
look at it for another thread's wait. ARM64's memory needs that ("Threads").

**`pieces_run_well_on_arm` is about ARM64's own memory**, however many threads there are. It has the premises of
`pieces_meet_claim` and no others, and `recheck.sh` states both for the program that it checks (`Wanted`, in
`overlay/bootstrap/recheck/Wanted.antt`). In each finite execution that Arm's rules allow, the process keeps to
`RunsWellOnArm` ("A process on ARM64"). No thread uses memory that it doesn't have, and none traps, but where the
runtime ends the process: with `brk #0` on an overflow, as when the stack or memory runs out, and with `udf #0` on a
panic. The claim holds for the trace and the exit status. It always allows an overflow, and a panic if the contract
does. While the process runs, some run of its MIR explains what shows. The theorem rests on what Arm and Linux are
taken to do ("What is trusted"), and it doesn't promise

- that the process ends when the contract says so. Only `pieces_meet_claim` does, with memory ordered as on x86-64;
- that nobody can tell in which order Linux uses the bytes of a call. The statement leaves it less free than Linux 6.8
  does. "A process on ARM64" argues why that doesn't matter, but that isn't proved;
- one run of the MIR for all that a process does. Each state may have another, and for one that has ended, nothing says
  that a run has both its trace and its exit status. `pieces_meet_claim` has it that way too.

Both theorems pick the machine that they speak of. The statement says that it has no code and no memory that the
process lacks (`IsHostOf`), and not that it has all of the process's. Where it has less, the theorem says that the
process doesn't go there. The proof picks one with each item that the linker put into the file (`host` in
`overlay/bootstrap/proof/src/Theorem/Started.antt`).

| Part | Where |
|---|---|
| A model of the ARM64 instructions that the backend uses, and one processor that does as it says | `overlay/build/mounts/assembler/src/specs/Arm64` |
| Atomics, with `ldar`, `swpal`, `ldaddal`, `casal` and `dmb` | `…/specs/Arm64/Atomics.antt`, `overlay/bootstrap/proof/src/Control/Atomics` |
| The code generator, and that each function's code does what its MIR says | `overlay/bootstrap/backend/src`, `overlay/bootstrap/proof/src/{Arm64,Control}` |
| The runtime's routines: overflow, panic with its message, exit, pages, threads, and 93 system calls (below) | `overlay/bootstrap/{backend,proof}/src/Runtime` |
| The linker: Linux maps each item at its place, with its bytes and rights | `overlay/bootstrap/proof/src/{Link,Link.antt}` |
| Constants, tables and statics are in memory as MIR has them | `overlay/bootstrap/proof/src/Data` |
| The start code: from the first instruction to `main`, with its stack claimed, and the arguments and environment where `std::env` reads them | `overlay/bootstrap/proof/src/{Starting,Data/Given.antt,Theorem/Started.antt}` |
| ARM64's memory with several threads, and that an execution does nothing there that the machine of the proofs doesn't | `memory`, `overlay/build/mounts/linux/src/specs/{Effects,Parallel}.antt`, `…/specs/Lemmas` |
| The theorem about whole programs, with ARM64's pages | Rattle's own `compiler/backend/refinement/threads` |

The seven libraries that `merge.sh` changes have 393 files with 6,713 declarations, the passes have 23 with
469, and Rattle's library about whole programs has 131 with 2,575. Many of them are Rattle's own, which `merge.sh` and
`shared.py` change only in their numbers, target or imports, in a few lines about where a function's frame has its locals
and what it saves, for `pieces_never_clash`, and so that an address keeps the alignment that MIR gives it; 285 files are
in `overlay/`. All of them were checked from nothing, without AnTT's cache.

The system calls are those of Rattle's standard library that mean the same on both processors:

- files: `openat`, `read`, `write`, `pread64`, `pwrite64`, `lseek`, `close`, `dup`, `dup3`, `statx`, `getdents64`,
  `renameat2`, `unlinkat`, `mkdirat`, `ftruncate`, `fallocate`, `fsync`, `fdatasync`, `sync_file_range`, `fadvise64`,
  `readahead`;
- lists of buffers: `readv`, `writev`, `preadv`, `pwritev`, `preadv2`, `pwritev2`, `sendmsg`, `recvmsg`;
- sockets: `socket`, `socketpair`, `bind`, `listen`, `accept4`, `connect`, `shutdown`, `sendto`, `recvfrom`,
  `getsockname`, `getpeername`, and the options that Rattle's table has;
- others: `pipe2`, `ppoll`, `eventfd2`, `clock_gettime`, `nanosleep`, `clock_nanosleep`, `getrandom`, `getpid`, three
  of `ioctl`, and the 15 commands of `fcntl` that Rattle's table has.

## What was run

Under QEMU 8.2, before the port had floats, ordered accesses and threads. The programs written by hand were built and
run again since then, and the others weren't. The first five are written in Rattle and went through the whole route
below, so AnTT's core has checked each one's claim. "The same" means the same bytes and status as the x86-64 executable
that Rattle's own compiler makes of the source. `cat` is Rattle's own, `greets`, `picks` and `calls` are in
`tests/rattle`, each a folder beside a `MODULE.bazel` that has Rattle, and `passes` isn't in this repository.

- Rattle's `cat`: the same on 300 inputs of up to 200,000 bytes.
- `passes`, which reads a list and allocates `Vec`s: the same on 900 inputs. An earlier build also gave the same as a
  C++ program on 2,400.
- `greets`, which prints its arguments and a variable: the same in 12 cases, such as none, empty strings, bytes that
  aren't UTF-8, 2,000 arguments, one of 100 KB, and a closed output. Its claim gives the exit status for every
  list of arguments and environment.
- `picks`, which panics with a message if it has too many arguments: the same statuses in 4 cases. Its message
  is missing here, because this QEMU has no `pwritev2` (number 287) and refuses the call. The registers were right.
- `calls`, which uses files, lists of buffers and a TCP connection to itself: the same. It makes 25 different
  calls.
- 5 small programs, which are MIR written by hand (`tests/programs/Small.antt`). One uses system calls, recursion, a
  thread local, a static and pages; one copies its input; one runs out of stack; one panics;
  one uses atomics. All end as they should.
- `tests/programs/Descriptors.antt`, also by hand: `pipe2` and each command of `fcntl`, which all did what they should.
  It passes on Linux 6.8 and 7.0 too, with pages of 4 and of 64 KiB (`tests/machine`).
- 9,568 instructions, each on random or extreme operands, against the model: no difference
  (`tests/compare_with_arm.py`).

Under QEMU 8.2, with the code as it is now: the 17 programs that `run_programs.sh` runs there, 6,458 instructions against
the model and `tests/threads.c`. All passed. The processors and kernels below had the code as it was before homes were
reached through `sp`, and haven't run it since. One program of the newer code has run on an Apple M2 Max, in a virtual
machine with ARM64 Linux and pages of 4 KiB: parasxos built `tests/programs/Slots.antt` of ec9fd4e37 there, and it printed the
same 816 bytes as under QEMU ([their record](https://github.com/parasxos/rattle-arm64/tree/main/community/stack/owen)).

With the passes, under QEMU 8.2, and built from cached proofs of the crates:

- `passes`: the same as a C++ program on 2,400 inputs.
- A server with 8,060 functions, the engine of [ds41-fast-rattle](https://github.com/christopherowen/ds41-fast-rattle). It
  gave clients what the x86-64 executable gave them, with 1 to 16 streams at once, tool calls and schemas, and with JSON that
  nests as deep as it takes it.

Neither they nor any other program with the passes has run on an ARM64 processor.

On an Apple M5, in a virtual machine with Linux 6.8 and pages of 4 KiB:

- `tests/programs/Floats.antt`, by hand too: each operation on floats that the port has, in both formats. All gave what
  they should, also under QEMU 8.2 and 10.0, and in the x86-64 executable that Rattle's small backend makes of the program.
- `tests/programs/Threads.antt`, by hand too: 2 rounds of 40 threads, more than there are processors. They meet deep in
  a recursion (in the second round with 309 of 320 KiB of stack used), count with atomics and under a lock that sleeps,
  and `main` waits until all have counted. It passed 1,000 times in a row, and 100 times each under QEMU 8.2 and 10.0.
  With one of its three wakes left out it hung, 3 times of 3 for each, and with a thread's stack 64 KiB too low or too
  high, or its parent's, it was killed. A second program waits for 1.2 seconds, by the clock.
- `tests/programs/Crowd.antt`, by hand too: with 64 MiB of memory it starts threads until Linux refuses, three times
  over. Each time, half of the memory can't be had before the threads end, and can be had after. It tries the same where
  Linux refuses each `clone` (`tests/without_threads.py`). It passed 300 times each way on 6 busy cores. Without the
  `munmap` at a thread's end, or the one after a refused start, it waits for ever, which `run_programs.sh` reports after
  60 seconds.
- `tests/threads.c`: a new thread starts with the registers and the stack that `Kernel.antt` says, a wait that is stopped
  keeps those that it should, and waits and wakes answered as expected.
- The same 5 programs, and the first with a stack limit of 512 KiB, where it stops as an overflow does.
- `shifts` in `tests/programs/Small.antt`, which reads, writes and moves words that aren't at a multiple of 8. It passes
  under QEMU 8.2 as a Neoverse N1 too, where each unaligned `ldapr` and `stlr` faults.
- `tests/programs/Frames.antt`, by hand too, which passes arguments on the stack and by address, and reaches storage in
  its frame through pointers. It ends as it should, and under QEMU 8.2 and 10.0 too, also as a Neoverse N1.
- A panic's message, which `pwritev2` prints.
- 15,500 starts with fixed and random arguments and variables. Their count, lists and strings were as `Inputs.antt`
  says (`tests/check_inputs.py`), and so were those of 200 starts on an x86-64 kernel (7.0).
- 6,458 instructions against the model, branches ahead and back, atomics, `ldapr`, `stlr` and floats among them: no
  difference, and none under QEMU 10.0. The floats include signed zeros, subnormals, infinities, NaNs of both kinds, and
  cases halfway between two results.
- `last_pages`, a small program that asks for pages until some lie in the last 64 KiB below `2 ^ 48`, and uses them.
- All 93 system calls, in 360 requests of which some fail (`tests/compare_calls.py`). Linux got the same number and
  arguments as from C, and gave the same results and bytes. Where an answer is different each time, as that of
  `clock_gettime`, the test looks at a part of it instead. The kernels of `tests/machine`, below, gave the same.

On a DGX Spark (Cortex-X925 and A725, Linux 6.17.0-1032-nvidia, pages of 4 KiB), with the code as it was before each
`casal` got its `cbz`: all of `run_programs.sh` but `frames` and `last_pages`, the 6,204 instructions, `threads.c` 20
times, and 15,000 starts. `threads` passed 5,000 times: 1,000 each on all cores, only the big ones, only the small ones,
one of each, and a single one.

On real kernels in an emulated computer, with pages of 64 KiB, which is what the theorem is about, and of 4 KiB
([`tests/machine`](tests/machine/README.md)):

- `greets`, `picks`, `calls` and `cat`, before the port had ordered accesses: the same as on x86-64.
- The same 5 small programs, the first with a stack limit of 512 KiB, a panic's message, and `last_pages`: all as on the
  M5.
- `check_inputs.py`: it passed 500 starts on each of three kernels, and 500 more with the stack at the very top, as when
  Linux doesn't place it at random.
- `threads` of `Threads.antt`, 30 times in a row, `waits`, `threads.c`, and `crowd`, 10 times each way, on each of the
  three.

Not yet run: programs that Rattle's compiler made on an ARM64 processor, and one of those with floats,
threads or `println!` anywhere.

## What the code is like

This is what the backend makes of the MIR that the passes leave. As in Rattle's small backend for x86-64, a local has a
home in the frame, and each statement of MIR loads what it needs
and stores its result. ARM64 has instructions that make this shorter, and these are used:

- A local has no home if it gets a number by plain arithmetic, a comparison, a cast, an address or a field of another local,
  and only what comes right after reads it, once ("Values that wait", below).
- A home is read or written by one `ldr` or `str` through `sp`, if it is at a multiple of the access's size and at most
  2,047 of these above `sp`. From a function's first instructions to its return, `sp` stays as far below `x29` as the
  frame is large. For any other home, `x29` minus its depth goes in a register first.
- Copies of up to 64 bytes need no pointer to a side that is such a home, and test only the other side's. The byte by byte
  way, which needs both, sets the one that is missing.
- Longer copies of a known size move 64 bytes a turn, as eight words, and what is left after the last turn. Arrays that are
  filled with one byte, or with an element whose size is a multiple of 8, go the same way. Homes are always at a multiple of
  8. A pointer to anything else is tested once, and if it isn't at one, all goes byte by byte.
- MIR reads and writes a value only at a multiple of its type's alignment, unless it says `unaligned`. So the code
  doesn't test such a pointer if no single move is wider than that. Up to 32 bytes at a multiple of 4 go in moves of at
  most 4 bytes, and up to 8 bytes at a multiple of 2 in moves of at most 2, so these need no test either. An enum's tag
  is read and written like this too. Still tested are the addresses of tables of methods, and of arguments and results
  that go by address, as nothing that the theorem has from the caller promises a multiple there.
- Numbers below 2,048 are a part of `add` and `sub`.
- The address of an item is a number, as the executable is loaded at a fixed place. It goes in a register at once, also for
  a call. Rattle's backend for x86-64 adds an offset to the image's address, which each function saves in its frame. Here
  that place in the frame stays unused.
- A function computes what `sp` will be once, compares that with the stack's limit, and saves `x29` and `x30` before it
  moves `sp`.
- A parameter that is a whole word goes from its register right to its home, if that is at most 256 bytes below `x29`, as
  far as `stur` reaches. Others are put aside first, as all are on x86-64.
- Of two operands, one is put aside below `sp` only if neither can be computed in a single register. If one can, it goes
  in `x16`, and the other stays in `x0`, where it was computed.
- Where code branches on a comparison of integers with up to 64 bits, that is a `cmp` and its jump, with no 0 or 1 in a
  register in between, and just a `cbz` or `cbnz` for a comparison with 0. MIR's own branches do so also if a `not` turns
  the test around, and so do the choices that a statement's code makes, such as in a sum that stops at the type's largest
  number.

A home is a place in the frame that MIR has no address of (`is_home` in `overlay/bootstrap/backend/src/Arm64/Words.antt`),
so no other thread reaches it. All else is read with ordered accesses, and what MIR stores plainly goes with `str`
("Threads", below).

The theorem would allow a wrong limit here: a function whose offsets don't fit in the instructions would only be left out, as
described next. So `overlay/bootstrap/proof/src/Arm64/Reaching.antt` proves that they do fit, for each size and for copies, and
`tests/programs/Homes.antt` has homes at the last offset in reach and at the first beyond it. Limits that are too large by one, for
any of the four sizes or for copies, fail in both. The same file has the lemmas for what a function does first, and the same
program a frame at the last size that one `sub` takes from `sp`, one at the first beyond it, and parameters 256 and 264 bytes
below `x29`. With 2,048 allowed for that `sub`, the theorem still holds, and the lemma and the program fail.

`Reaching.antt` has the turns of 64 bytes too, for every size and both kinds of sides, with the jumps around them. What they
move is a part of the theorem, so a wrong number there is refused. `tests/programs/Moves.antt` has 414 copies and fills, of
sizes at, next to and between the first multiples of 64. They go from and to addresses at a multiple of 8 and others, within
one buffer where the two ends overlap, and from a home onto itself. After each, `tests/check_moves.py` compares all of the
buffer around it.

`tests/programs/Known.antt` is about the addresses that aren't tested. It loads and stores arrays of `u8` to `u128` at
multiples of their alignment and of nothing larger, constants, tags of 2, 4 and 8 bytes, and one that is a pointer's
null: 540 cases. This and `Moves.antt` run under QEMU as a Neoverse N1, where an `ldapr` faults at an address that isn't
a multiple of its size. An `str` doesn't, so only the proof finds a store that lacks its test.

`tests/programs/Slots.antt` puts guards around such homes. It writes one of 48 words again, 256 and then 264 bytes below `x29`,
and words at the last offset in reach from `sp` and from `x29`, and at the first beyond each. `tests/trace_slots.py` runs it in
QEMU one instruction at a time, compares the whole frame after each, and shows which instruction wrote which word.

`tests/programs/Compared.antt` is about branches on comparisons: all six, of integers with 8, 64 and 128 bits, with and
without a sign, for 25 pairs of numbers each. Both numbers come from homes, or one or both are computed on the way, or the
second is a 0, or a `not` turns the test around. It also has 20 sums and differences at the ends of their types.

### Values that wait

MIR has a statement for each step of `x * 8 + y < z`, and so a local for each result, which one later statement reads.
Such a value isn't stored. The assignment gives no code, the value waits (`overlay/bootstrap/backend/src/Waiting.antt`),
and the statement that reads it computes it, into the register where it's needed. Several can wait at once, also for each
other, until a statement has code. That one takes them all, and nothing waits past it. A load never waits, and neither
does anything that could change what others see. So no instruction runs between the place where MIR computes a value and the
one where the code does. The frame still has room for each of these locals, which stays unused.

What waits is what a home would give back. So a result is cut to its type's bits, unless the words that it comes from show
that it fits (`is_within`), such as the 0 or 1 of a comparison, also with a `not` around it.

`Choice.antt` beside it chooses these locals, with a look at the whole function. **Nothing is proved about the choice**, as
nothing depends on it: for any list of locals without a home, either the function's code does what MIR says, or there is no
code (`compiled_simulates` in `bootstrap/proof/src/Functions.antt`), and then `compiled_in` compiles the
function again with a home for each local. What a frame holds is claimed only of locals that have a home (`has_values`),
and of a value that waits, that its word comes to what the local has (`Waits` in `overlay/bootstrap/proof/src/Waiting.antt`).

If a function had to be compiled again, the choice was wrong. The program is right, but slower than it could be.
`assemble.sh` prints how many these were, and lists them in the file `wrong_choices`, beside `stubs`, with the locals that
were read where their values didn't wait. `tests/run_programs.sh` fails if there is one. `tests/programs/Folded.antt` has
functions in which values have to wait, and ones where they can't: read twice, after a store to what they are computed
from, in another branch, in a loop's next turn, and after a call. The test compares which locals have no home, and runs
the program.

## The passes over MIR

`recheck.sh` doesn't compile the MIR that was proved, but MIR that `overlay/bootstrap/passes` makes of it:

- A generic function that gets known arguments becomes a function of its own, so a call of a trait's method goes straight to
  the code that it means.
- Small functions, and those that are called in one place, go in where they are called, in up to three rounds.
- What is known of a local, such as that it's a constant or a copy of another one, is used in its place.
- A variable is kept in locals if its address is used for nothing but to load, store and test whole fields. A struct's or an
  array's fields then are locals of their own. Its loads and stores become copies, and the rules above see through those.
- What nothing uses goes.

This has two halves. `optimize.sh` chooses. It writes the new functions, and for each of them a recipe: which calls stay, which
functions go in, which locals stay, and which variables are kept in locals. Then AnTT follows the recipe (`made`, in
`src/Chain.antt`). That makes the function again, together with a proof that it is a version of the old one, by the theorems of
Rattle's own passes (`compiler/backend/passes`). The two functions have to be the same. `src/Together.antt` puts all of them
into one program, and `src/Linked.antt` has both theorems of "What is proved" for its pieces, with the claim of the crates that
were proved.

**Nobody has to trust any of this.** `Wanted.antt` in `bootstrap/recheck` has the statement. It speaks of the claim, of the old
crates and of the new functions, and imports nothing that the passes wrote but these. `recheck.sh` takes only files with certain
names from `optimize.sh`, and stops if the old program has changed. AnTT's core then checks the whole proof, as before.

So a mistake in the passes can't give a program that breaks its claim. This is what a bad choice can do:

- Nothing comes out, because AnTT can't follow the recipe or gets another function.
- The program is right, but slow or large, or needs more of the stack. The theorems let a process end when its stack runs out,
  and inlining makes frames larger. `tests/stack.py` lists the largest frames and the deepest chain of calls.

What goes in where it's called depends on three numbers in `optimizer/optimize.py`:

- **40 statements.** A function that has no more goes in at every call. With 20, the server below took 4 % more instructions.
  With 80 and with 150 it took no fewer, and the executable was 1.5 and 1.8 times as large. This was measured before
  variables were kept in locals.
- **1,500 statements.** A function with more than 40, and no more than these, goes in if it has only one call.
- **4,096 bytes.** But such a function stays by itself if its locals and variables take more than this. One that goes in brings them
  along into its caller's frame, and there they take room during all of the caller's other calls too.

Without the last limit, the server's deepest chain of calls takes 946,336 bytes of stack, and with it 472,224. The limit keeps
about 120 functions by themselves, and the server takes no more instructions for it: one call is little beside what a function with
so many locals does. A lower one gains little. By calculation, the chain would be 4 % shorter with 2,048 bytes, and another 3 %
with 1,024, but about twice and four times as many functions would stay by themselves.

For the server under "What was run", with 8,060 functions and the code as it is now:

| | Without the passes | With them |
|---|---|---|
| Functions in the executable | 8,060 | 1,082 |
| Instructions for one step of its work, with 1, 8 and 16 streams | 1.69, 3.29 and 5.77 million | 0.71, 1.24 and 2.13 million |
| Instructions to read a prompt of 112 KB | 261 million | 76 million |
| Bytes of the executable | 4.5 million | 4.0 million |
| The largest frame | 169,104 bytes | 162,096 bytes |
| The deepest chain of calls, with one round of each recursion | 465,920 bytes | 472,224 bytes |
| Processor time of `recheck.sh`, before values waited | 17 minutes | 17 minutes |
| Memory of its largest process | 4.5 GB | 4.7 GB |

`assemble.sh` alone, as `tests/run_programs.sh` uses it, compiles the MIR that it gets, without passes.

## What it can't compile

- The operations on floats that Rattle's small backend lacks on x86-64 too, such as square roots, `min` and conversions
  between floats and integers. The port has `+`, `-`, `*`, `/`, the comparisons, negation, `abs`, and conversions between
  `f32` and `f64`.
- Every `fetch` of an atomic but adding and subtracting, and atomics of 16 bytes, which that backend lacks too. The
  standard library's bounded channel calls `fetch_or` and `fetch_and`.
- A function in which a conditional jump would have to pass 1 MiB or more. On x86-64 that is 2 GiB. Ordered accesses made
  loads about twice as long: a function with 13,000 loads and additions in one branch had 832,212 bytes before, and isn't
  compiled now.
- `epoll_ctl` and `epoll_pwait`. `struct epoll_event` has 12 bytes on x86-64 and 16 on ARM64, so
  Rattle's description of the call isn't true here. `ppoll` is proved.
- `fstat` and `newfstatat`, whose structure differs (`statx` is proved).
- `poll`. ARM64 has only `ppoll`, which reads a timeout and writes the time that is left over it. The theorem doesn't
  let a routine lend the kernel memory of its own for both.
- `mmap` of a file. Rattle has no such thing on x86-64 either: its `mmap` only gets fresh pages. The same goes for
  opening a file with `O_DIRECT`, which Rattle's own rule for `open` forbids.

A function that needs one of these is replaced by one that reports a stack overflow, which the
theorem allows. Neither `assemble.sh` nor `recheck.sh` fails then: both only print how many functions this is, of all that
`main` can reach, and list them in the file `stubs` of the folder that they work in (`WORK` for `recheck.sh`). So look there before
you rely on a program, or have your build fail if that file isn't empty, as `tests/run_programs.sh` does.

`std::env::consts::ARCH` still says `x86_64`.

## What is trusted

A mistake in one of these, or in a definition that they use, could make the theorems say less than they seem to.

- The front end, for the step from the source to its MIR. The theorems and `recheck.sh` start from the MIR, as on x86-64.
- `recheck.sh` and `Wanted.antt` beside it: what AnTT's core is asked, and that the executable is made of the program that it was
  asked about. The passes, their Python and their evidence aren't trusted.
- `overlay/build/mounts/assembler/src/specs/Arm64`, with `Running.antt` and `Words.antt` beside it: what each
  instruction does. Compared with a processor as above, one thread at a time, but only the encodings of `br`, `blr`,
  `ret` and `svc`, and of branches further than two words. Every program needs a processor with FEAT_LRCPC, for `ldapr`:
  ARMv8.3 and later have it, and some older ones, such as the Neoverse N1. Without it a program ends with status 132, as
  after a panic. Atomics, and the runtime when Linux refuses pages or a thread, need FEAT_LSE, and floats need FEAT_FP.
  The rules for floats are those for an `FPCR` of 0, with which Linux starts a program.
- `overlay/build/mounts/linux/src/specs/Kernel.antt`: what Linux does at each call, for pages of 64 KiB.
  Nothing compares this file with a kernel, but for the programs above and `tests/threads.c`. The numbers and the
  flags agree with the header files of Linux 6.8 for both processors. In it:
  - `arm_calls` pairs ARM64's 52 numbers with x86-64's, from Linux 6.8's `include/uapi/asm-generic/unistd.h`. The call
    then does what Rattle's own table says, so each pair also claims that the two processors agree on its arguments,
    structures and results. `tests/compare_headers.py` compares the names, constants and structures in the headers that
    it lists. In those of Linux 6.8 and 6.12, what these calls use differs only in the four flags below. The headers
    don't have the order of the arguments, but in Linux 6.8's source both numbers of a pair lead to one function, except
    for `fadvise64`, whose two functions do the same;
  - `moved_flags` changes the four flags of `open` that have other bits, from `arch/arm64/include/uapi/asm/fcntl.h`.
    `as_usual` does so for `openat` and `pipe2`, and `usual_answer` for what `fcntl` answers to `F_GETFL`;
  - `asked_by` reads lists and headers of buffers with Rattle's `Listed.list_service`, which takes `struct iovec` and
    `struct user_msghdr` to be the same on both. The other calls go through `service_by` and `are_clear`,
    in `Lemmas/{Operands,Words}.antt`;
  - `clone`, `futex`, `exit`, `sched_yield` and what a new thread starts with (`Forked`), from Linux 6.8's
    `kernel/fork.c`, `kernel/exit.c`, `kernel/futex` and `arch/arm64/kernel/process.c`. A call may change `x8`:
    `arch/arm64/kernel/signal.c` does so when a wait with a time is stopped and goes on. That Linux keeps memory in order
    from a `clone` to the new thread, and from a wake to the return of the wait, is assumed, and that no access to a
    page is under way once `munmap` has taken it away;
  - what the start and the end of a process ask for isn't refused: `getrlimit` and `rt_sigaction` succeed,
    `rt_sigprocmask`, which looks at the stack, fails with EINVAL or EFAULT, and `exit_group` ends the process. So the
    theorems say nothing of a process whose seccomp filter refuses one of these, or of one that a signal from outside
    kills. Rattle's [`DETAILS.md`](../../compiler/backend/refinement/DETAILS.md) has more such conditions, for x86-64.
- `overlay/build/mounts/linux/src/specs/Inputs.antt`: where Linux puts the arguments and the environment (`HoldsEach`,
  `addresses_from`, `HasInputs`), from `create_elf_tables` in `fs/binfmt_elf.c` and `copy_strings` in `fs/exec.c`. It
  takes for granted that there is at least one argument, as Linux does since 5.18.
- `overlay/build/mounts/link/src/specs/Loading.antt`: how Linux loads a static executable at a fixed
  address.
- `antt nf` and the end of Rattle's `bootstrap/assemble.sh`, which compute the program's pieces and join them to a file.
- `overlay/build/mounts/linux/src/specs/{Executable,Claim}.antt`: the statement, now for all inputs. It assumes that a
  probe within 8 MiB of the stack pointer grows the stack, or is refused.
- `AreComputed`, `file_from`, `program_of` and `usual_config`, which both theorems speak of, as in Rattle's
  [`BACKEND.md`](../../bootstrap/BACKEND.md).
- For `pieces_run_well_on_arm`, also `RunWellOnArm` in `overlay/bootstrap/proof/src/Theorem.antt` and `RunsWell` in
  `Threads.antt` beside it, `Effects.antt` and `Parallel.antt` beside `Claim.antt`, `memory/src/Arm.antt`, and
  `IsEnd`, `IsSettled`, `AreApart` and `is_plain` in `memory/src/Runs.antt`: what ARM64's memory and Linux do with
  several threads. For `pieces_never_clash`, `Apart` of `RattleThreads`, and `NeverClashes` in
  `overlay/bootstrap/proof/src/Theorem/Executable.antt`.
- `Machine`, `Kernel`, `Buffers`, `Runs` and `Start` of `RattleThreads`, `Behavior`, `Budget` and `Locals` of
  `RattleBehavior`, the semantics of MIR, the claims, and AnTT, as on x86-64, but for the size of pages and where
  addresses end (`overlay/logic/semantics/language/src/Target.antt`). The machine orders memory as x86-64 does. So
  **for a program that starts a thread, rely on `pieces_run_well_on_arm`**, and not on `pieces_meet_claim`. AnTT computes
  with native numbers, characters and strings here, as Rattle's own project files have it.

## A process on ARM64

What `pieces_run_well_on_arm` proves: `RunsWellOnArm`, in `Effects.antt` and `Parallel.antt` of
`overlay/build/mounts/linux/src/specs`.

An execution, as in [`memory`](memory/README.md), is a numbered list of what the threads do to memory. Arm's rules say
which bytes each load may get. The numbers follow each thread, and the `dmb ish` of all threads. They say nothing else
about time, so only the end of a run means something. A run can end anywhere. Then

- no thread may be about to trap, to use memory that it doesn't have, or to race with Linux: to write what a call reads,
  or to use what it writes (`is_sound`). `brk #0` and `udf #0` aren't traps here. They end the process, as an overflow
  and as a panic;
- if a call runs, what other threads did with its bytes has to come before a `dmb ish` that the caller did ahead of it
  (`hands_over`). That leaves out the word of a wait, bytes that both only read, and what a swap writes if it changes
  nothing;
- what a `casal` compares with has to have steered its thread already, by a branch or by an ordered load
  (`steers_first`). The processor of the proofs runs a `casal` only right after a `cbz` on that;
- where an `ldr` or `str` meets an access of another thread, an ordered access or a fence has to come between them
  (`is_settled`);
- the claim has to hold for the trace and the exit status (`keeps`), and while the process runs, some run of its MIR has
  to explain what shows (`may_show`).

`may_show` needn't have the same run for each state, and it says nothing of a process that has ended. `MeetsClaim` has
it that way too. So neither says that a run has both this trace and this exit status, only that the claim holds for the
two.

| What | Where | Taken from |
|---|---|---|
| Which access an instruction is, of which bytes | `Effects.antt`, `Does` | `Processor.antt`, and Arm's manual: an access at a multiple of its size is one access |
| Which loads a store waits for: through registers, flags, branches, addresses, and what the thread stored | `Effects.antt`, `Sources` | `addr`, `data`, `ctrl` and `pick-` in Arm's `aarch64.cat` |
| What Linux does for a call | `Parallel.antt`, `serves` | `RattleThreads.Machine` and `Kernel.antt`, as before, with no store buffers |
| How that comes into the execution | `Parallel.antt`, the other cases of `Step` | Linux 6.8, as follows |

- **Memory of the caller.** Linux loads and stores it byte by byte, as the thread that called, between the two `dmb ish`
  of the call. Each is an `ldapr` or a `stlr`. It has done all loads that matter before the first store. Linux knows no
  other bytes: what it does has to be possible whatever they are.
- **A step of Linux** is one `dmb ish` of that thread. All `dmb ish` are in one order, so each call finds what earlier ones
  did. That gives the order from a `munmap` to an `mmap` of the same pages.
- **New pages.** Linux stores 0 in each byte that the thread will find, before the call returns. The real one does it
  when a page is first used, but nobody can tell. The main stack isn't new. It holds what the process starts with: the
  arguments and the environment, and else any bytes.
- **`clone`.** The new thread begins with the `dmb ish` after the `svc`, which comes after the step that started it.
- **Waits.** Linux loads the word at once, with a `dmb ish` on each side and no other `dmb ish` between them, and then the
  thread sleeps. `futex_wait_setup` does so under a lock that `futex_wake` takes too. Without that, a wake could be lost.
- **Wakes.** A step of the waking thread. The other one returns through a `dmb ish` of its own, which comes later. The real
  `futex_wake` takes no lock if it sees nobody wait. The one that waits says so before it looks at the word, with a full
  barrier between, and `futex_wake` has one too before it looks. So one of them sees the other, as herd7 confirms.

This is assumed of Linux:

- each of its steps is as if at one moment, in an order that agrees with Arm's. Locks do that for pages, futexes and new
  threads;
- it uses the process's memory only in a call, and only what the call is about. No other process, signal or device
  does. Pages keep their bytes when Linux moves them;
- a store of Linux waits, in Arm's order, for each load that it rests on;
- memory is Normal and Write-Back, and an address with a tag in its top byte isn't mapped.

The order in which a call uses its bytes is less free here than in Linux 6.8. `hands_over`, `steers_first` and
`is_settled` are why that doesn't matter. Some calls store first and load after:

- `recvfrom` with an address and `recvmsg` with a name store the data, and then load how long the address may be
  (`move_addr_to_user` in `net/socket.c`);
- a `ppoll` that starts again loads its list and its timeout again.

A call may also send some bytes before it loads the rest, or load what it doesn't use. And some store before the moment of
their reply, as a `recvfrom` does that waits for more.

- **A late load** only matters if it gets what another thread stored, and not before the caller's fence. Take the first
  such store, and all that Arm puts before it or before that fence. By `steers_first` a store waits for all that it rests
  on, so these can happen without the rest. The late load isn't among them, and nothing that the caller did after the call,
  or Arm's order would go in a circle. So some run here ends at that store, with the call still running, and `hands_over`
  refuses it.
- **An early store** only matters if another thread uses that byte, and not after the call. By `is_settled`, what told that
  thread to do so came before it, so it isn't from after the call either. Again some run here ends right there.

That is an argument and no proof, and no kernel was tested for it. herd7 agrees with it, on random programs around a call
(`tests/litmus/compare_orders.py 10000`):

| | Compared | Linux's order can do more | Refused by `hands_over` | The others, all refused by |
|---|---|---|---|---|
| Late loads (631 more took too long) | 9,369 | 1,935 | 1,803 | `steers_first`, 132 |
| Early stores, where the answer waits for another thread's call (80 more) | 9,920 | 3,966 | 3,667 | `is_settled` or `steers_first`, 299 |

If `hands_over` left out what other threads load, nothing would refuse 567 of these programs, and 66 if it left out what
they store.

This is left out:

- runs that never end. So it doesn't say that a process ends, as `MeetsClaim` does;
- `mremap`, and a kernel that runs on its caller's stack. Rattle's machine has both. The port asks for neither, and
  `Lemmas/Covered.antt` proves that. With either, the statement would be wrong.

A statement about all runs is worth nothing if it leaves out runs by mistake. So these are proved in `Lemmas/`:

- **No step is missing** (`Complete.antt`, `Turns.antt`). Let the threads take turns, one instruction or one step of Linux
  at a time, with each store in memory at once. Then all that `RattleThreads.Machine` does is a run here, but for two
  things. A thread doesn't sleep at an address that isn't a multiple of 4, where Linux gives EINVAL. And the main stack
  doesn't change when it is claimed.
- **Nine bad processes are refused** (`Refused.antt`). One traps after a `write`, one writes what its source doesn't, one
  uses a page after `munmap`, one breaks its claim after a `read`, one has a second thread that traps, one stores to a
  buffer from one thread while the other calls `write`, one loads from a buffer while the other calls `read`, one loads
  with `ldrb` what another thread stores, with nothing ordered between, and one compares in a `casal` with what an `ldr`
  just gave.
- **A right one is accepted** (`Accepted.antt`): a `dmb ish` and `exit_group(3)`. That is all of it, so it says nothing of
  calls that return.

## Threads: a design

The port has the ordered accesses and the routines of stage 1, and it is proved that ARM64 then stays within the
machine, in each finite execution. What is said here of ARM's memory model was run in herd7 7.59 with Arm's
`aarch64.cat` (`tests/litmus`), except where it says otherwise. Those are tests of small programs, and no proof.
System calls, and accesses that aren't aligned, weren't run in it.

**Why that has to be proved.** `RattleThreads.Machine` gives each thread a buffer of stores, as x86-64 has. There, only
a load may pass an older store. ARM64 lets other pairs pass each other too, even a store an older load ("load
buffering"). So a theorem about that machine alone says nothing certain about a program with threads on ARM64.

**Stage 1, ordered loads and atomics.** Any memory that another thread can reach is read with `ldapr` (or `ldar`), and
MIR's atomics are `ldar`, `swpal`, `ldaddal` and `casal`; the fence is `dmb ish`. `ldr` stays only for places in the
frame that MIR has no address of. `str` is for these too, and for all that MIR stores plainly. What the runtime
stores outside its own stack goes with `stlr`. Then no thread can tell that anything but a load passed an older
store, as on x86-64, so the machine and its proofs can stay: 41,356 lines in `threads/src/Proofs`.
[`memory`](memory/README.md) proves that for accesses, and `pieces_run_well_on_arm` for whole programs. With `ldar`, not
even that load may pass, so `ldapr` is the weaker of the two.

**Why `str` is enough for MIR's plain stores.** ARM64 lets two `str` pass each other, and lets one pass an older `stlr`.
So another thread could see the later of two stores and not the earlier one. For that it has to look at one of them
while nothing says that it may, and then MIR has a race, which Rattle's verdict on the MIR excludes. The proof has this
in four steps, and they were all there before, for the stores to homes:

1. The processor of the proofs runs an `str` only where the thread may write (`may_write` in `Machine.antt`): on its
   private stack, or where its own MIR has stored since it last synchronized (`is_writable`). It asks the same of a
   `stlr`. MIR's store comes first and its code after, so the bytes of a plain store are in that list when the code
   runs.
2. An atomic of MIR, or a call of the runtime, empties the list (`by_atomic` and `by_routine` in
   `RattleFunction.Simulation`). For the atomic itself, the code has to do an atomic step of the processor, and only
   `ldar`, `swpal`, `ldaddal` and `casal` are one. So the proof about a function fails if an `str` does an atomic store.
3. By `pieces_never_clash`, no other thread is about to touch a byte while it is in that list, in any state of the
   program on store buffers. This is where the race is excluded.
4. So by `is_settled`, an ordered access or a fence comes, in Arm's order, between each `str` and each access of another
   thread that meets it, in every finite execution on ARM64. That one carries the order which the other thread relies
   on: a `swpal`, an `ldaddal` or a `casal` comes after all that its thread did before, and so does the `dmb ish` of a
   call. The `str` itself carries none.

The only older loads that an `str` can pass are those with `ldr`, from the frame, where no other thread stores. An
`ldapr` holds back all that comes after it. Nothing that is trusted had to change for this: `IsSettled` speaks of every
`str`, wherever it goes. MIR's plain loads are another matter. A thread may load what another one stored and handed
over, and there it has no right to write, which the processor of the proofs wants for an `ldr`. So they stay `ldapr`.
Rattle has no volatile accesses, whose order would matter by itself. No other process or device sees the stores:
`Kernel.antt` maps only private memory, and Linux uses it only in a call, between two `dmb ish` ("A process on ARM64",
above).

*Done:* the compiled code and the routines are like this. The check `may_run` wants each access at a multiple of its
size, and `ldr` and `str` only where the thread has the right to write. `RattleThreads.Runs` gives that right for any
byte that is mapped, writable, and in no use by another thread's system call, and to many threads at once. So the
claim would allow `ldr` and `str` at all of these. The proof about each function keeps them to its thread's
private stack, and to what its MIR wrote since it last synchronized (`is_writable` in `RattleFunction.Operations`). That
may be on the heap too. `pieces_never_clash` follows from it for the whole program. The proof about each routine keeps
them below the stack pointer.

`assemble.sh` also runs `tests/plain_accesses.py`, which looks where each `ldr` and `str` of the finished program gets
its address. It fails unless that is the frame, or the access can be a store of MIR's. For the latter it has to be all
of these: an `str` and no load; in the code of a function of MIR, by the program's layout, and in no routine (what the
layout lists has to start as a function does); with one of the four pairs of registers, and the distances for each, that
the code for MIR's stores has; and through an address that isn't known to be `x29` or `sp` and a number, because one
that is has to be right for the frame. The script can't tell a plain store of MIR's from an atomic one that wrongly goes
with `str`, or from one that MIR doesn't have. For that there is only the proof about each function, in the steps above.
Inside the frame, too, only that proof keeps the accesses out of storage that MIR hasn't written since it last
synchronized. The script is a second look, and no part of the proof. For homes above `sp` it learns from a function's
first instructions how far `sp` is below `x29`, and it takes for granted that a call leaves both as they were, and that
code after a jump, where it sees nothing go to, belongs to the same function. The theorem takes neither for granted. In
a loop it follows an address only if it can tell how often the loop turns, from a number that is counted down, and then
it looks at the first turn and at the last.

- `ldapr` and `stlr` may fault at other addresses: FEAT_LSE2 allows some, but not every processor has it. So the code
  tests a pointer first, unless MIR has it at a multiple of the size, and goes byte by byte if it has to. An `str`
  wouldn't fault, but the model takes it for one access only at a multiple of its size, so the code tests for these too.
- The machine wants an empty buffer when a thread starts another, sleeps, wakes or unmaps, but `svc` is no fence, and some
  calls of Linux 6.8 return without one. So a `dmb ish` goes before each `svc`. One goes after it too, or a later `ldapr`
  could pass what Linux reads and writes for the caller. In `Kernel.antt` a call has a service only if the thread did the
  first `dmb ish` right before it, and the second comes next. So the theorem shows that a thread runs the first before
  each call, and the second if the call returns.
- A `casal` that fails lets a later `str` pass the `ldr` of its expected value, which no store buffer does. So a `cbz`
  on that value goes right before it, to the next instruction. herd7 shows both, but `tests/litmus` doesn't have these
  programs. The processor of the proofs runs no `casal` without it, so by the theorem it is there.
- The price, measured before homes were reached through `sp` and with a `stlr` for each of MIR's stores, on an Apple M5:
  programs that sort, sieve, follow pointers, move structs and call themselves took 0.98 to 1.03 times as long as
  before. But a loop that only moves a `[u32; 3]` took 4 times as long if that isn't at a multiple of 8, and one with a
  `[u32; 6]` 8 times, as they went byte by byte. Now they go in moves of 4 bytes. Copies of 32 KiB took 1.7 times as
  long, and 10 times from or to such an address. A function with 100 loads and additions grew from 6,612 to 13,012
  bytes. A move to a higher address that overlaps goes from the end down, so it tests the ends and not the starts:
  32,769 bytes up by 8 took 6 to 9 times as long as 32,768. On a DGX Spark, the programs took 0.8 to 1.2 times as long,
  the copies up to 1.1 times, and those that aren't at a multiple of 8 took 7 to 8 times.

*Proved, for finite executions:*

- such accesses do nothing in ARM64's memory that the machine's store buffers don't. That and a trusted model of this
  memory, for the instructions used, are in [`memory`](memory/README.md). The model has Arm's axioms and no steps. A
  store never comes before an older load here (LB is forbidden, even if only the loads or only the stores are ordered),
  so no thread has to promise a store before it does it, as in Promising-ARM. Stage 2 needs that;
- the step from there to `RattleThreads.Machine`. `is_settled` in that folder is a part of this: each execution has a
  run there, if no two threads clash on store buffers and Arm orders what each store needs. The second is shown for all
  executions of a process that starts as Linux starts one (`IsStart`), across its system calls and with the threads
  that it starts (`Lemmas/Settled.antt`). Between two calls a thread does what its registers say, and in a call what
  Linux did for it in the execution. At a trap, that is only a `dmb ish`. The one that ends a call puts all that the
  thread loaded before it ahead of its later stores (`Lemmas/Called.antt`). A `casal` without its `cbz` ends the walk
  through the thread's instructions, as a call does, so nothing has to be known of it first.
  With such a run, the machine gets to where the threads of the execution are (`gets_to` in `Lemmas/Whole.antt`), if it
  is sound in each state that it reaches (`IsRight`). Memory is then the same, but for new pages whose call hasn't
  returned yet. So all of `RunsWellOnArm` follows from what is proved of the machine (`Lemmas/OnArm.antt`).
  Two things take most of that. Were something not handed over, the machine would get to right before it, and not be
  sound (`Lemmas/HandsOver.antt`). Were two threads about to clash, it would get there too, and `pieces_never_clash`
  excludes that (`never_clash` in `Lemmas/NeverClash.antt`). Both times it does only a part of the execution, and that
  has a run of its own (`ends` in `Lemmas/Partly.antt`).

*Not proved:* anything of executions that never end, and so not that a process with threads ends.

A `casal` that fails needs no fence after it. It changes nothing, but it still reads with acquire, and such a read waits
for an older `stlr`: SB and R are forbidden with it. After an `str` they are allowed, and so a later load can pass one
of MIR's stores there, which it can't on x86-64. But if no two threads clash, none can tell (`is_settled` with
`is_buffered`).

**Stage 2, faster code.** Plain `ldr` for MIR's plain loads as well, because MIR without races can't tell. This
replaces `Buffers.antt` and the program's steps in `Machine.antt`, and most of `Landing` (6,220 lines), `Sharing`
(13,985) and `Steps` (11,214) has to be proved again. Do it only if stage 1 is measured to be too slow.

**The statement** stays `MeetsClaim`, which speaks of processes with many threads, and `RunsWellOnArm` is beside it.

**The routines** are done, and proved on the machine as it is, in
`overlay/bootstrap/proof/src/Runtime/{Waiting,Spawning,Beginning}.antt`. A new thread gets a region of its own, with its
stack below its thread locals, and `x27` and `x28` for them. When its function has returned, it asks Linux to unmap the
region and ends without a stack. A wait may return early in the machine, so the theorem doesn't show how long one with a
time takes. `waits` tests that. The proofs about one function on one thread stayed as they were, `Control/Atomics` among
them: they let other threads write before each step.

**Two checks came first**, because a wrong model or protocol costs far more to find in a proof:

1. *Litmus tests against Arm's published model*, in `tests/litmus`. `run.py` has MP, SB, LB, S, R, 2+2W, WRC, IRIW, ISA2
   and CoRR with plain and ordered accesses, and SB and R with each fence and atomic in between: 73 tests, all as
   `expected.txt` said before they were run. With `ldapr` and `stlr`, only SB and R are allowed. With `ldr` and `str`, all
   but CoRR are, LB too. In 20 more tests a thread stores with `str` and hands that over, by `stlr`, `swpal`, `ldaddal`,
   `casal` or `dmb ish`, and all of them are forbidden. `compare.py` ran 17,768 more
   programs of stage 1's instructions, with two to four threads, and compared every result with what store buffers give.
   ARM64 had no other result in any of them, and the same results in all but 36, where it had fewer. The same with `ldr`
   and `str` does find differences. A trusted model has to pass these tests too. The 73 ran on two processors,
   100 million times each on an Apple M5 Max and 10 million on a DGX Spark, and none of the results that `expected.txt`
   forbids showed.
2. *An explorer of small models, written in AnTT*, in [`explore`](explore). One theorem says: if a list has the first state, has
   every state after each of its states, and each passes a test, then every state that can be reached passes. AnTT
   checks this by computing, so the search needn't be trusted. It covers the sizes that were run and no others. Two
   models pass: a protocol between four machines of which any may stop, and start, slot, wait, wake and exit for
   two threads on store buffers. The second also shows that the design fails if a system call can overtake the caller's
   stores. Three threads weren't tried.

## How to check it

You need AnTT and the libraries that `bootstrap/mounts/generate.sh` writes. From this folder:

```bash
./merge.sh ../.. /tmp/rattle-arm64
(cd /tmp/rattle-arm64/bootstrap/proof && antt check --no-cache src/)
(cd /tmp/rattle-arm64/build/mounts/linux && antt check --no-cache src/)
(cd /tmp/rattle-arm64/ports/arm64/memory && antt check --no-cache src/)
(cd /tmp/rattle-arm64/bootstrap/passes && antt check --no-cache src/)
```

That takes about two minutes. The first check has everything that the theorems rest on. The next two have what stands
beside them: that bad processes are refused and a right one is accepted, and the example and the litmus tests of `memory`.
The last one has the passes, and the theorems for what they make.

```bash
tests/compare_with_arm.py "$(command -v antt)" /tmp/rattle-arm64
tests/check_plain_accesses.py
mkdir /tmp/programs && ANTT=$(command -v antt) tests/run_programs.sh /tmp/rattle-arm64 /tmp/programs
```

These need an ARM64 machine, or `aarch64-linux-gnu-gcc` and `qemu-aarch64`. With the latter, `run_programs.sh` leaves out
five programs, and names them.

```bash
mkdir /tmp/variables && ANTT=$(command -v antt) tests/keep_variables.py /tmp/rattle-arm64 /tmp/variables
```

This one is about variables that the passes keep in locals. AnTT computes the 28 cases in `tests/Variables.antt`: 5 that it has
to accept, and 23 that it must not, because the variable's address goes into a call, into memory, into another local or to an
atomic operation, or because what is said of the new locals is wrong. Then two programs go through the passes and run. In one,
all loads and stores have to disappear. In the other, every address goes somewhere else, so all variables have to stay. It takes
less than a minute.

```bash
ANTT=$(command -v antt) tests/refuse_passes.py WORK
RATTLE=/tmp/for-arm64/rattle tests/refuse_recheck.sh /tmp/rattle-arm64 /tmp/refused CLAIM CACHE...
```

These need a program that `recheck.sh` has made ("How to compile a program"); WORK is the folder that it worked in. The first one
changes one place in what the passes wrote, such as a constant, a call, a local's type or the id of a function, and AnTT has
to refuse it because two things differ, and for no other reason. It does so in 39 ways, which take a minute for a small program.
That is AnTT's own check, which comes before its core's.
The second one runs all of `recheck.sh` with a part of it that does something wrong: passes that change the old program, a core
that skips its last step, another list of statics for the executable, another function as `main`. It takes about ten minutes and 5 GB.

```bash
aarch64-linux-gnu-gcc -static -O1 -o /tmp/threads tests/threads.c && /tmp/threads
```

This asks Linux itself what `Kernel.antt` says of the calls for threads, and prints `threads: ok`. It takes 2 seconds, on
an ARM64 machine.

```bash
tests/compare_headers.py
```

This compares the headers of Linux for both processors, and runs nothing. It needs gcc for both, and `pahole`.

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

`recheck.sh` also needs Python 3, which chooses for the passes. If the variable WORK names a folder, it works there and leaves
everything there. `tests/stack.py WORK OUTPUT` then says how much stack the program can need.

The compiler also writes an x86-64 executable. Don't use that one: its verdict is about ARM64.

## Differences from x86-64

- Pages have 64 KiB, and user addresses have 48 bits. Linux uses the last page below `2 ^ 48` too, for the arguments and
  for `mmap`. On x86-64 it stops a page earlier, so `merge.sh` changes the machine's bounds.
- The stack's shadow is `2 ^ 14` times as large as the stack, where x86-64 has `2 ^ 15`, so that it still ends below
  `2 ^ 64`.
- The executable is loaded at a fixed address, `0x400000`, so the linker fills in all pointers, and the
  start code has none to fill in, and functions have the addresses of items as numbers. The file still has Rattle's list of
  pointers, which nothing reads.
- A program finds its arguments and environment through addresses that the start code stores, as on x86-64.
- `x29` is the frame pointer, `x28` the thread pointer and `x27` the stack's limit. The place for a
  result that goes by address is in `x8`.
- A thread that ends asks Linux to unmap its stack. On x86-64 it can leave the stack for the next thread, which is faster.
- The model wants every instruction at a multiple of 4, each access at a multiple of its size, and `sp` at a
  multiple of 16 for each access through it.
