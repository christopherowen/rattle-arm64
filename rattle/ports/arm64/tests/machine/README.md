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
- `cases.py` with what Rattle's compiler and this backend made of `greets`, `picks`, `calls` and `cat`: the same as the
  x86-64 programs on an x86-64 kernel, in all cases. `picks` panics in four of them, and its message was there too.

## Which processor

`CPU` says which one QEMU (8.2.2) emulates, and `neoverse-n2,pauth-impdef=on` is the default. A Spark has Cortex-X925 and
Cortex-A725, which this QEMU doesn't know. Don't take `max`. With it, the Sparks' kernel lost memory: whole pages of 64 KiB
that sleeping programs had filled were suddenly full of zeros, and programs died of it. Three times that was process 1.

A test counted that. 24 small programs fill pages, sleep, and look at them again, while an inference engine starts and stops
beside them. All of it ran on 7.0.0-1019-nvidia-64k with `kho=off`, as on the Sparks:

| Processor | Minutes | Lost pages |
|---|---|---|
| `max` | 11 | 162, the first after 10.5 minutes |
| `max` | 11 | 237, the first after 6.4 minutes |
| `max`, and `arm64.nomops` for the kernel | 32 | none |
| `neoverse-n2` | 33 | none |

- Without `kho=off`, `max` lost pages too, 12 of them after 6.8 minutes. The small programs alone lost none in 8 minutes.
- With one thread for all emulated processors (`thread=single`), programs died as well, after 27 minutes.
- So the cause is very likely how this QEMU does `MOPS`, the instructions that copy and fill memory. The kernel uses them for
  whole pages if the processor has them. Nobody has looked for the mistake in QEMU itself, and we found no report of it.
- The processors of a Spark don't have `MOPS`: there is no `mops` in its `/proc/cpuinfo`.

What ran with `max` and failed without a reason may have failed because of this.

The processor is still emulated. So this tests what `Kernel.antt` and `Inputs.antt` say about Linux, and says nothing new
about the instructions or about the order of memory between threads.
