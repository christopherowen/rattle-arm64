# ARM64's memory with several threads, and Rattle's store buffers

Rattle's proofs about threads give each thread a buffer of stores, as x86-64 has (`RattleThreads.Buffers`). ARM64 allows
more than that. This folder says what ARM64's memory may do, and proves that ordered accesses do nothing there that
store buffers don't. That is stage 1 of "Threads: a design" in the port's README. `pieces_run_well_on_arm`, the port's
theorem about whole programs, rests on it.

```bash
antt check --no-cache src    # 755 declarations, 1 s
./compare.py                 # the model against herd7, 10 minutes
```

## What to read

| File | What it has |
|---|---|
| `Arm.antt` | The model. This is trusted |
| `Runs.antt` | What each instruction does on store buffers, what a run is, and which `ldr` and `str` the theorem allows. `IsEnd`, `IsSettled`, `AreApart` and `is_plain` are trusted too, as the port's theorem speaks of them |
| `Theorem.antt` | `is_buffered`, the theorem |
| `Program.antt` | What a program is, which executions are its own, and when two of its threads clash |
| `Needs.antt` | What an instruction needs of what its thread loaded before, and which stores Arm lets wait for that |
| `Settled.antt` | `is_settled` and `is_settled_if_ordered`: when the plain accesses of a program are settled |
| `Example.antt` | A small program for which all that these ask holds |
| `Proofs/` | The proofs, which need no trust |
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

## When plain accesses are settled

`Settled.antt` gets this from the program. If on store buffers no two threads are ever about to clash, all plain
accesses of the program's executions on ARM64 are settled, as long as Arm orders what each store needs. Two accesses
clash if they are at the same byte, one is plain, and one may store.

- `is_settled` has it for all programs. It needs Arm's rule that a store waits for the loads that it depends on.
- `is_settled_if_ordered` needs nothing on dependencies. It is for programs in which no thread does an `str` after an
  `ldr`, unless a `dmb ish` is between them. So it is if all the program's own loads are `ldapr`, or if all its stores
  are `stlr`, and no system call stores after it loaded.

`is_settled` asks for more:

- `IsEnough`: two ways of a thread that loaded the same wherever its way needs it go on the same way, to the same
  places. What they store is the same too if they loaded the same wherever that needs it. What a `casal` compares with
  is part of the way.
- `HasNeeds`: each `str` comes after the loads that its way and its value need. That is by registers and flags, and also
  by way of what the thread stored and read back. If an ordered load read back what the thread stored, all later `str`
  come after the loads which that store needed, whatever they need themselves.
- Memory holds bytes at first.

So **if a `casal` compares with what an `ldr` gave, something has to keep a later `str` behind that `ldr`.** A `casal`
that fails may have no store that would wait. The port puts a branch right before each `casal`, and a `cbz` that goes to
the next instruction either way is enough. A `dmb ish` before or after the `casal` would do as well. With none of these,
plain accesses can be unsettled on ARM64 though no two threads clash on store buffers.

The port proves `IsEnough` and `HasNeeds` for each execution of a process that starts as Linux starts one, across its
system calls and with the threads that it starts (`Lemmas/Settled.antt`, beside `Parallel.antt`). `HasNeeds` can't be left
out. Take two places that hold 0, and two threads that each load one of them with `ldr`, and store 1 to the other with
`str` only if they got 1. No store buffer ever gives 1. Without `needs` ARM64 would: each store would be the reason for the
other.

What a program is leaves room for the kernel:

- A system call's reads and writes are the thread's own `ldapr` and `stlr`, a byte each, between two `dmb ish`.
  `kernel_orders` has the order in which the kernel starts and wakes threads. It also has to say when a call can only
  answer as it did after another thread's call. So it is if one thread gets memory that another one gave back.
- The word that a `futex` wait looks at is another matter, since other threads store there. A program here has that look
  as one `ldapr`. That this is right is an assumption, and not shown: a wait with a time also reads the time between the
  same two fences, and Linux may look at the word more than once.
- What the kernel answers and what a new thread starts with are part of the program. So `NeverClash` only speaks of
  executions that are a *part* of the one at hand: what comes before a fence is the same there, and nothing is missing
  that the kernel put first.

The proof takes the first two accesses that meet though nothing was handed over between them, and the execution that
stops right before both. In it, an `ldr` may have got too new a value from another thread. Neither access needs that, or
it wouldn't be the first. So the `ldr` reads again, as early as its thread allows, and what comes from it is done again.
The threads still go the same way. This execution is allowed and smaller, so all of it is settled already, and
`is_buffered` gives its run. At the end of the run the two threads clash.

## What a program has to do for this

1. It has no other instructions on memory: no pairs, no `ldxr` and `stxr`.
2. Each access has 1, 2, 4 or 8 bytes, at a multiple of its size.
3. `ldar`, `ldapr`, `swpal`, `ldaddal` and `casal` have a real register for what they read. With `xzr`, Arm drops their
   acquire.
4. Its memory is what Linux gives a process: Normal, Inner and Outer Write-Back, and shared by all threads within what
   `ish` reaches.
5. Its `ldr` and `str` are settled. `is_settled` says what is enough for that: no two threads clash, and each `str`
   comes after the loads that it needs. For the latter, the port has a branch before each `casal`.
6. There is a `dmb ish` before and after each `svc`. The kernel orders what a thread did before `clone` before all that
   the child does, and what a thread did before it wakes another before what that one does after its wait. The same goes
   for memory that one thread gives back and another one gets. For Linux this is an assumption.

## What it leaves to the port

This is a theorem about accesses to memory, and not about whole programs. The port proves the rest for its programs, in
`overlay/build/mounts/linux/src/specs`:

- **The steps of `RattleThreads.Machine`.** A run here has only what its threads do to memory. That machine also asks
  for rights, and for what the processor does with its registers, and it has the system calls. `Parallel.antt` says
  what a run with all of that is, and `Lemmas/Whole.antt` has the machine do the same.
- **That no two threads clash.** `pieces_never_clash` has it for a program whose MIR is safe, in all states of the
  machine until the program ends. `Lemmas/NeverClash.antt` gets `NeverClash` from that.

Nothing is proved of runs that never end, here or there.

## How it was checked

The theorem can't show that the model is right. A model that forbids too much would pass it too. So `compare.py`
compares all results of many small programs in the model with those of herd7 7.59, in both directions. It has the 73
tests of `tests/litmus`, sets of programs with two to four threads, and random ones with one, two and four bytes at
a time, with `ldr` and `str`, and with stores that depend on a load.

These are the sets of `compare.py 12000`, run in two parts, which took hours. The last two are newer and from
`compare.py 2000`:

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
| Random, 1, 2 and 4 bytes at a time, every operation | 2,000 | 6,069 | 6,069 |
| The same with `ldr` and `str` | 2,000 | 6,988 | 7,632 |

No program lacks a result in the model. Where the model has more, one of the rules that it leaves out applies. The sets
from "2 threads of 2" to "4 threads" have every such program with two places, but for 8,313 of 44,985: 3,890 have four or
more atomics, and 4,423 too many executions.

Rules of Arm's that are left out can only show in programs with `ldr` or `str` on shared memory. Of the 73 tests that is
`CoRR+ldr+str`, which the model allows and Arm doesn't. The other 72 are as `expected.txt` says.

With each of the 19 rules taken out alone, the proof of `is_buffered` fails for 18, and the comparison for 15. That
proof doesn't need the one on dependencies (`by_need`), but `is_settled` does. The comparison doesn't notice
`kernel_orders`, which herd7 knows nothing of, nor `has_accesses`, `gives` and `one_by_one`, as it only makes executions
that keep to these three. Four rules too many were noticed as well. One of them, an `ldapr` that waits for an older
`stlr`, makes the model too strict and leaves the proof as it is. Only the comparison notices that one.

What isn't covered: programs larger than these, accesses of eight bytes, and system calls.
