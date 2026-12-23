# ARM64's memory with several threads, and Rattle's store buffers

Rattle's proofs about threads give each thread a buffer of stores, as x86-64 has (`RattleThreads.Buffers`). ARM64 allows
more than that. This folder says what ARM64's memory may do, and proves that ordered accesses do nothing there that
store buffers don't. That is stage 1 of "Threads: a design" in the port's README. The port's theorem doesn't use it yet.

```bash
antt check --no-cache src    # 270 declarations, 1 s
./compare.py                 # the model against herd7, 10 minutes
```

## What to read

| File | What it has |
|---|---|
| `Arm.antt` | The model. This is trusted |
| `Runs.antt` | What each instruction does on store buffers, what a run is, and which `ldr` and `str` the theorem allows |
| `Theorem.antt` | `is_buffered`, the theorem |
| `Proofs/` | Its proof, which needs no trust |
| `Litmus/` | All results of a small program in the model, for `compare.py` |

## The model

It has axioms and no steps. An `Execution` says what each instruction read and wrote, which store each byte came from,
and in what order the stores to a byte came. `IsAllowed` has Arm's rules for these, with their names from `aarch64.cat`
beside them, so the two can be read side by side.

- It has only the instructions of stage 1: `ldr`, `ldapr`, `ldar`, `str`, `stlr`, `swpal`, `ldaddal`, `casal` and
  `dmb ish`.
- Some of Arm's rules are left out, and the header says which. They only forbid more, so the theorem holds without them.
- Accesses have bytes. They may overlap and have different sizes.
- A fence is an effect of its own here. In Arm's rule it only stands between two others. The order of the others is the
  same.
- One thing isn't Arm's: `kernel_orders` says which fences of two threads the kernel puts in order.

## The theorem

For every finite execution that the model allows, and in which plain accesses are *settled*, there is a run of
`RattleThreads.Buffers` from the same memory. Each thread does its instructions in the order of its program, each load
gives the same, and memory is the same in the end.

| Instruction | On store buffers |
|---|---|
| `ldr`, `ldapr`, `ldar` | `loads` |
| `str`, `stlr` | `stores`, which never overtake each other |
| `swpal`, `ldaddal`, `casal` | `locks`, so the thread's buffer is empty. A `casal` that fails puts back what it read |
| `dmb ish` | `locks` with no bytes |

An `ldr` or `str` is settled if an ordered access or a fence comes between it and each access of another thread that it
*meets*, in Arm's order. Two accesses meet if one reads what the other stored, or if one is a store that comes after the
other at some byte. Memory of one thread alone is settled (`settled_if_private`), and so is memory that nobody writes.
Memory that is handed over with `stlr` and `ldapr` is settled too.

The proof gives each instruction a time. An ordered one has its place in Arm's order. A plain one comes right after the
last ordered one that must be before it. A store reaches memory at its time. Only a store and a later `ldr` or `ldapr`
of its thread can have their times the other way round, and that is what a store buffer does.

So no store ever comes before an older load, and no thread has to promise one.

## What a program has to do for this

1. It has no other instructions on memory: no pairs, no `ldxr` and `stxr`.
2. Each access has 1, 2, 4 or 8 bytes, at a multiple of its size.
3. `ldar`, `ldapr`, `swpal`, `ldaddal` and `casal` have a real register for what they read. With `xzr`, Arm drops their
   acquire.
4. Its memory is what Linux gives a process: Normal, Inner and Outer Write-Back, and shared by all threads within what
   `ish` reaches.
5. Its `ldr` and `str` are settled.
6. There is a `dmb ish` before and after each `svc`. The kernel orders what a thread did before `clone` before all that
   the child does, and what a thread did before it wakes another before what that one does after its wait. For Linux
   this is an assumption.

## What is still missing

This is a theorem about accesses to memory, and not yet about programs.

- **The steps of `RattleThreads.Machine`.** A run here has only what its threads do to memory. That machine also asks
  for rights, and for what the processor does with its registers, and it has the system calls.
- **That a program's plain accesses are settled.** If each byte of one is a byte that the thread has the plain right to
  write, no other thread has a right to it at that step. Rattle's proof knows that, but neither its machine nor its
  theorem says so, and it is about runs of the store buffers. It has to be shown for each of ARM64's executions. This
  needs Arm's rule that a store waits for the loads that it depends on (`needs`), although the theorem doesn't. Take two
  threads that each load with `ldr`, and store to the other's place only if they got 1. No store buffer ever gives 1.
  Without that rule ARM64 would: each store would be the reason for the other. So `needs` has to come from the program's
  registers. A model that has more in it than Arm's rules give would forbid too much.
- Runs that never end, and the kernel's own accesses.

## How it was checked

The theorem can't show that the model is right. A model that forbids too much would pass it too. So `compare.py`
compares all results of many small programs in the model with those of herd7 7.59, in both directions. It has the 73
tests of `tests/litmus`, sets of programs with two to four threads, and random ones with one and two bytes at a time,
with `ldr` and `str`, and with stores that depend on a load.

These are all sets of `compare.py 12000`, run in two parts, which took hours:

| Programs | Number | Results in herd7 | In the model |
|---|---|---|---|
| The tests of `tests/litmus` | 73 | 335 | 336 |
| LB with `ldr` and `str`, and each two dependencies | 16 | 48 | 48 |
| 2 threads of 2, every operation | 11,472 | 27,423 | 27,423 |
| 2 threads of 3, `ldapr`, `stlr` and a `casal` that fails | 7,339 | 30,761 | 30,761 |
| 2 threads of 3, `ldapr`, `stlr` and `swpal` | 9,926 | 62,338 | 62,338 |
| 3 threads of 2, `ldapr`, `stlr` and `swpal` | 3,528 | 53,036 | 53,036 |
| 4 threads of 1 or 2, `ldapr` and `stlr` | 4,407 | 182,451 | 182,451 |
| Random, 1 and 2 bytes at a time, every operation | 12,000 | 32,487 | 32,487 |
| The same with `ldr` and `str` | 12,000 | 36,566 | 38,685 |
| Random, with `ldr`, `str` and dependencies | 12,000 | 32,089 | 33,478 |

No program lacks a result in the model. Where the model has more, one of the rules that it leaves out applies. The sets
from "2 threads of 2" to "4 threads" have every such program, but for 8,313 of 44,985: 3,890 have four or more atomics,
and 4,423 too many executions.

Rules of Arm's that are left out can only show in programs with `ldr` or `str` on shared memory. Of the 73 tests that is
`CoRR+ldr+str`, which the model allows and Arm doesn't. The other 72 are as `expected.txt` says.

With each of the 19 rules taken out alone, the proof fails for 18, and the comparison for 15. The proof doesn't need the
one on dependencies (`by_need`). The comparison doesn't notice `kernel_orders`, which herd7 knows nothing of, nor
`has_accesses`, `gives` and `one_by_one`, as it only makes executions that keep to these three. Four rules too many were
noticed as well. One of them, an `ldapr` that waits for an older `stlr`, makes the model too strict and leaves the proof
as it is. Only the comparison notices that one.

What isn't covered: programs larger than these, accesses of four and eight bytes, and system calls.
