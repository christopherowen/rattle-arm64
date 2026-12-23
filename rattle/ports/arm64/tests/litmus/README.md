# Litmus tests for ARM64's memory

`run.py` runs 73 small programs in herd7 with Arm's model, `aarch64.cat`, and compares the results with `expected.txt`,
which was written before herd7 was run. It also runs each on store buffers, as x86-64 has them.

`compare.py` goes further: it writes many programs of stage 1's instructions (`ldapr`, `ldar`, `stlr`, `swpal`,
`ldaddal`, `casal` and `dmb ish`), and compares all their results in herd7 with all that store buffers give. It fails if
ARM64 has a result that store buffers don't have. The simulator of store buffers is itself compared with
herd7's model of x86-64. This is a test of small programs and no proof.

You need Python 3 and herd7 (`opam install herdtools7`; version 7.59 was used) on the path.

```bash
./run.py                 # some seconds
JOBS=6 ./compare.py      # at most 1,000 programs of each larger set, chosen with seed 1
```

`litmus.py` has the programs. Run alone, it writes `tests/` again.

A test's name has the shape, the load, the store, and what is in between: `SB+ldapr+stlr+casal_fails` stores with
`stlr`, does a `casal` that fails, and loads with `ldapr`. All accesses have 4 aligned bytes. Accesses of mixed sizes,
and those that aren't aligned, aren't tested.
