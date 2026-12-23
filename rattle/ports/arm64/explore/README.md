# Explore: small models, with every state checked in a proof

A model has a first state, and a function that lists the states that can come right after a state. The search collects
all states that can be reached, and AnTT checks by computing that nothing is missing and that each state passes a test.
So "all states pass" is a theorem about the model. It covers the sizes that were run and no others.

```bash
antt check --no-cache src        # 236 declarations, 13 s
```

## What to read

| File | What it has |
|---|---|
| `Model.antt` | `Model`, `IsReachable`, and `MustEnd`: whatever happens, the model comes to a final state |
| `Keys.antt` | How to compare states, and a number for each, for the search |
| `Search.antt` | The search, and the check of what it found |
| `Theorems.antt` | What the check means |
| `Ranks.antt` | The same for a model that has loops, if every run of it still ends |
| `Machines.antt`, `Machines/` | A leader sends numbered commands to some workers, and any machine may stop |
| `Threads.antt`, `Threads/` | Threads with store buffers: the usual shapes, and one thread that starts another and waits |

To trust a result, read its statement, `Model.antt` and the model. The search, the keys and the measure need no trust:
if one is wrong, the check fails. You also trust AnTT, with its native numbers (the extension `nat`), and that
the model is like the real thing. Nothing here ties a model to a program.

## The theorems

| Premise, proved by `refl` | What follows |
|---|---|
| `is_explored model room test ≡ true` | `explored`: every reachable state passes the test |
| `is_not_stuck` is part of the test | `stops_only_if_final`: a state with no next state is final |
| `gets_on` is part of the test too | `ends`: `MustEnd`. You give a number for each state that each step makes less |
| `is_explored_to_the_end model room test is_final ≡ true` | `explored_to_the_end`: both, and the search finds the numbers |
| `is_failure … (failure model room test) ≡ true` | `fails`: a state that can be reached and doesn't pass |

`failure` finds a shortest way to a state that doesn't pass, so it also shows what went wrong. `room` has the depth of
the search's tree and the most states to look at. If there is too little of the second, the check fails.

## The machines

`goes_well` says, for a `Setting` that passes the check:

- each worker has done the leader's first commands, in the leader's order and none twice;
- a worker that says that it is done has done all;
- no machine gives up unless one has stopped;
- whatever happens, each machine is done, has given up or has stopped in the end.

Two of the model's rules are easy to miss. A message is late but never lost, unless a machine stops. And a machine
gives up only if one that it depends on is lost, so a deadline that is too short isn't in the model.

`Checks.antt` has a leader and three workers, at most two unread messages on the fast link, and every order of three
kinds of command:

| Commands | Machines that may stop | States | Result |
|---|---|---|---|
| 3 | any 1 | 36,266 | `goes_well` |
| 2 | all 4 | 9,972 | `goes_well` |
| 3 | none | 6,926 | all machines do all commands |

`Broken.antt` takes out one rule at a time: the marks that tell a worker to wait for the fast link, and the question
that the leader asks after it used the slow one. The check fails for both, and `fails` gives a state in which a worker
did a command out of order.

## The threads

`Shapes.antt` has three of the usual tests. Messages arrive in order, all readers see one order of the stores, and a
store can wait while a later load goes ahead.

`Joining.antt` has a parent that starts a child, sleeps until it is finished, and takes over its stack. No thread reads
a wrong value, and both end (114 states). If the kernel may also wake a thread without a reason, then no thread reads a
wrong value, but that both end isn't proved, because a loop could go on for ever. Three broken designs fail:

- the child wakes the parent before it says that it is finished: the parent can sleep for ever;
- the kernel looks at memory while the caller's stores are still in its queue: the same;
- the child uses its stack after it has offered it: two threads use one stack.

The second means that a call of the kernel has to order the stores before it.

## How large a model can be

These are for the machines with three workers and a window of 2, on one core of a server, each checked alone. Memory
is the most that AnTT used.

| Commands | May stop | States | Steps between them | AnTT's steps | Time | Memory |
|---|---|---|---|---|---|---|
| 2 | 1 | 5,560 | 17,660 | 2.7 million | 1.1 s | 74 MB |
| 3 | 1 | 36,266 | 142,931 | 25.3 million | 8.4 s | 0.6 GB |
| 3 | 4 | 60,700 | 300,327 | 55.2 million | 13 s | 1.1 GB |
| 4 | 1 | 140,989 | 610,705 | 152 million | 44 s | 3.0 GB |
| 4 | 4 | 227,129 | 1,218,508 | 308 million | 96 s | 5.1 GB |
| 5 | 1 | 402,539 | 1,830,178 | 470 million | 139 s | 8.9 GB |

AnTT stops at 50 million steps for one declaration, so from the third row on it needs `--step-limit`, and those sizes
aren't in `Checks.antt`. Time and memory grow with the number of states, at about 0.35 ms and 22 KB each. The states
are what grows too fast: three to four times as many for each command more. Six commands have 947,767, counted by
another program and not run in AnTT.

## How to write a model

1. Write the state as records and lists, and `next`. List every choice that the world has, also the unlucky ones.
2. Give it a key: `by_key` writes your record as pairs, and `refl` proves that nothing is lost.
3. Write the test as a function to `Bool`, and prove what it means for a reader.
4. Prove `is_explored … ≡ true` by `refl`, at a small size first.
5. Put a bug in, and see that the check fails. A model that can't go wrong says nothing.
