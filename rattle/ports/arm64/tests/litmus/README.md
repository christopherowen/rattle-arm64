# Litmus tests for ARM64's memory

`run.py` runs 93 small programs in herd7 with Arm's model, `aarch64.cat`, and compares the results with `expected.txt`,
which was written before herd7 was run. It also runs each on store buffers, as x86-64 has them.

`compare.py` goes further: it writes many programs of stage 1's instructions (`ldapr`, `ldar`, `stlr`, `swpal`,
`ldaddal`, `casal` and `dmb ish`), and compares all their results in herd7 with all that store buffers give. It fails if
ARM64 has a result that store buffers don't have. The simulator of store buffers is itself compared with
herd7's model of x86-64. This is a test of small programs and no proof.

MIR's plain stores go with `str`, which ARM64 orders less than store buffers do. So 20 of the 93 programs hand over what an
`str` stored, by each instruction that can. The last set of `compare.py` has random programs of this kind, and there only
those count that `is_settled` of the port's statement lets pass, by its rule in `fields.cat`. The port proves that rule for
what it compiles. As a check, some of the others must have a result that store buffers don't have.

`compare_orders.py` is about system calls. Linux uses the bytes of a call in another order than the port's statement has
them, and "A process on ARM64" in [the port's README](../../README.md) argues why that doesn't matter. The script runs
random programs around a call in both orders. It fails if Linux's gives a new result and none of `hands_over`,
`steers_first` and `is_settled` refuses the program. `fields.cat` has the first and the last of these as rules for
herd7.

You need Python 3 and herd7 (`opam install herdtools7`; version 7.59 was used) on the path.

```bash
./run.py                      # some seconds
JOBS=6 ./compare.py           # at most 1,000 programs of each larger set, chosen with seed 1
JOBS=6 ./compare_orders.py    # 1,000 programs of each of its two sets, with seed 1, some minutes
```

`run_on_arm.py` runs the 93 programs on a real processor instead, with litmus7, which herdtools7 has too. It needs
Linux, gcc, and 4 processors of ARMv8.3 or later.

```bash
./run_on_arm.py          # each program 10 million times, some 5 minutes
```

These runs had 73 programs, all but those that hand over an `str`. On an Apple M5 Max, in a virtual machine with Linux
6.8, each ran 100 million times:

- None of the 57 results that `expected.txt` forbids showed.
- With plain `ldr` and `str`, 8 of the 9 results that it allows showed, from 87,233 times (WRC) to 9,049,373 (SB). LB's
  never did, so the other tests of LB say nothing here. MP's also showed with only one side ordered.
- Allowed but never seen: SB, R and `SB+own` with `ldapr` and `stlr`, and SB and R with a `casal` that fails after a
  plain `str`. So these tests can't tell `ldapr` from `ldar` on this processor, or show that stage 2 needs a `dmb ish`
  after such a `casal`.

In 2 million more runs of each, every result was one that herd7 allows. With only stage 1's instructions, every result
was also one that store buffers give.

On a DGX Spark, with Linux 6.17 and no virtual machine, each program ran 10 million times on all 20 cores, and 2 million
times on the Cortex-X925 and on the Cortex-A725 cores alone:

- None of the 57 forbidden results showed.
- 13 of the 16 allowed ones showed, on each kind of core too. SB, R and `SB+own` with `ldapr` and `stlr` are among them,
  and never showed with `ldar`. So this processor does let an `ldapr` pass an older `stlr`, as the model says.
- LB and the two with a `casal` that fails never showed here either.

`litmus.py` has the programs. Run alone, it writes `tests/` again.

A test's name has the shape, the load, the store, and what is in between: `SB+ldapr+stlr+casal_fails` stores with
`stlr`, does a `casal` that fails, and loads with `ldapr`. In `MP+str+swpal+ldapr`, a thread stores with `str` and says so
with `swpal`, and the other looks for that with `ldapr`, and goes on only if it is there. All accesses have 4 aligned
bytes. Accesses of mixed sizes, and those that aren't aligned, aren't tested.
