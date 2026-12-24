# Programs on a real ARM64 kernel, without an ARM64 computer

`boot.sh` starts a whole emulated computer with one of Ubuntu's ARM64 kernels and runs a command in it. The user-mode
QEMU of `run_programs.sh` is no kernel: it lays out the arguments itself, its pages have 4 KiB here, and some calls are
missing. The theorem is about pages of 64 KiB, which two of these three kernels have. One of them is the kernel of a DGX
Spark.

```bash
docker build -t arm64-machine .
docker run --rm --network none -v "$PROGRAMS:/programs:ro" arm64-machine boot.sh 1019-nvidia-64k /programs 'python3 cases.py .'
```

What ran so far, with 4 KiB on 6.8.0-163-generic and with 64 KiB on 7.0.0-1019-nvidia-64k:

- The small programs `all_parts`, `overflows`, `panics`, `atomics` and `copies` ended as `run_programs.sh` expects.
- `python3 compare_calls.py .` in the folder that `run_programs.sh TREE WORK any_call` makes: all 93 system calls did
  the same as from C.
- `cases.py` with what Rattle's compiler and this backend made of `greets`, `picks`, `calls` and `cat`: the same as the
  x86-64 programs on an x86-64 kernel, in all cases. `picks` panics in four of them, and its message was there too.
- `reports` printed its line, `all_parts` with `ulimit -s 512` ended with status 133, and `check_inputs.py` passed with
  500 starts. `last_pages` got pages in the last 64 KiB below `2 ^ 48`. These and the small programs also ran on
  6.8.0-163-generic-64k. On x86-64, `run_programs.sh TREE WORK reports inputs last_pages` leaves the executables in WORK,
  though its own checks of them fail there.

The last item ran on an ARM64 computer, with the image built there.

Since the port has ordered accesses and threads, all 15 programs of `run_programs.sh` and `../threads.c` ran on both
kinds of 6.8.0-163-generic and on 7.0.0-1019-nvidia-64k, `threads` 30 times in a row, with the checks above, and ended as
they should. `cases.py` wasn't run again. The 16th program, `crowd`, ran there later, 10 times by itself and 10 times under
`../without_threads.py`.

The processor is still emulated. So this tests what `Kernel.antt` and `Inputs.antt` say about Linux, and says nothing new
about the instructions or about the order of memory between threads.
