// Copyright 2026 Anthropic PBC
// SPDX-License-Identifier: Apache-2.0

// What `Kernel.antt` says of the calls that threads need, asked of the Linux that runs this.
//
//     aarch64-linux-gnu-gcc -static -O1 -o threads threads.c && ./threads

#include <errno.h>
#include <pthread.h>
#include <signal.h>
#include <stdio.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#define FLAGS 0x50f00
#define SLEEPERS 40

// Loads `x0` to `x30` from the first list and calls Linux. Parent and child each store what they then have, `sp`
// last: the parent under its stack, the child under its own. The child, or whoever else gets 0, then ends with 1.
void forks(const long *asked, long *parent);
asm("forks:\n"
    "  stp x29, x30, [sp, -112]!\n  stp x27, x28, [sp, 16]\n  stp x25, x26, [sp, 32]\n"
    "  stp x23, x24, [sp, 48]\n  stp x21, x22, [sp, 64]\n  stp x19, x20, [sp, 80]\n  str x1, [sp, 96]\n"
    "  mov x30, x0\n"
    "  ldp x0, x1, [x30]\n  ldp x2, x3, [x30, 16]\n  ldp x4, x5, [x30, 32]\n  ldp x6, x7, [x30, 48]\n"
    "  ldp x8, x9, [x30, 64]\n  ldp x10, x11, [x30, 80]\n  ldp x12, x13, [x30, 96]\n"
    "  ldp x14, x15, [x30, 112]\n  ldp x16, x17, [x30, 128]\n  ldp x18, x19, [x30, 144]\n"
    "  ldp x20, x21, [x30, 160]\n  ldp x22, x23, [x30, 176]\n  ldp x24, x25, [x30, 192]\n"
    "  ldp x26, x27, [x30, 208]\n  ldp x28, x29, [x30, 224]\n  ldr x30, [x30, 240]\n"
    "  svc 0\n"
    "  stp x0, x1, [sp, -256]!\n  stp x2, x3, [sp, 16]\n  stp x4, x5, [sp, 32]\n  stp x6, x7, [sp, 48]\n"
    "  stp x8, x9, [sp, 64]\n  stp x10, x11, [sp, 80]\n  stp x12, x13, [sp, 96]\n  stp x14, x15, [sp, 112]\n"
    "  stp x16, x17, [sp, 128]\n  stp x18, x19, [sp, 144]\n  stp x20, x21, [sp, 160]\n  stp x22, x23, [sp, 176]\n"
    "  stp x24, x25, [sp, 192]\n  stp x26, x27, [sp, 208]\n  stp x28, x29, [sp, 224]\n"
    "  add x1, sp, 256\n  stp x30, x1, [sp, 240]\n"
    "  cbnz x0, 1f\n"
    "  mov x2, 1\n  add x1, sp, 256\n  stlr x2, [x1]\n  mov x0, 1\n  mov x8, 93\n  svc 0\n"
    "1: ldr x1, [sp, 256 + 96]\n  mov x2, 0\n"
    "2: ldr x3, [sp, x2]\n  str x3, [x1, x2]\n  add x2, x2, 8\n  cmp x2, 256\n  b.ne 2b\n"
    "  add sp, sp, 256\n"
    "  ldp x27, x28, [sp, 16]\n  ldp x25, x26, [sp, 32]\n  ldp x23, x24, [sp, 48]\n  ldp x21, x22, [sp, 64]\n"
    "  ldp x19, x20, [sp, 80]\n  ldp x29, x30, [sp], 112\n  ret\n");

static int failed;

static void expect(const char *what, long is, long wanted) {
  if (is == wanted) return;
  printf("%s: %ld, not %ld\n", what, is, wanted);
  failed = 1;
}

static long ask(long number, long a, long b, long c, long d) {
  register long x8 asm("x8") = number;
  register long x0 asm("x0") = a, x1 asm("x1") = b, x2 asm("x2") = c, x3 asm("x3") = d;
  asm volatile("svc 0" : "+r"(x0), "+r"(x8) : "r"(x1), "r"(x2), "r"(x3) : "memory");
  return x0;
}

static long stack[128] __attribute__((aligned(16)));

static void check_clone(void) {
  long asked[31], parent[32], *top = stack + 126, *child = top - 32;
  // `x2` to `x4` would be addresses with other flags. None of these is one.
  for (int r = 0; r < 31; r++) asked[r] = 0x1111111111111111UL * (r % 15 + 1) + r;
  asked[0] = FLAGS, asked[1] = (long)top, asked[8] = 220;
  forks(asked, parent);
  if (parent[0] <= 0) {
    printf("clone gave %ld\n", parent[0]), failed = 1;
    return;
  }
  while (!__atomic_load_n(top, __ATOMIC_ACQUIRE)) usleep(100);
  char name[16];
  for (int r = 1; r < 31; r++) {
    snprintf(name, sizeof name, "x%d", r);
    expect(name, parent[r], asked[r]);
    expect(name, child[r], asked[r]);
  }
  expect("the child's x0", child[0], 0);
  expect("the child's sp", child[31], (long)top);
}

static int word = 7, woken;

// A wait with a time that is stopped goes on as `restart_syscall`. Linux writes that number to `x8`, and
// QEMU doesn't, so `x8` isn't looked at.
static void check_stop(void) {
  struct timespec time = {1, 0};
  pid_t child = fork();
  if (child == 0) {
    long asked[31], after[32];
    for (int r = 0; r < 31; r++) asked[r] = 0x1111111111111111UL * (r % 15 + 1) + r;
    asked[0] = (long)&word, asked[1] = 128, asked[2] = 7, asked[3] = (long)&time, asked[8] = 98;
    forks(asked, after);
    char name[32];
    for (int r = 1; r < 31; r++) {
      if (r == 8) continue;
      snprintf(name, sizeof name, "x%d after a stop", r);
      expect(name, after[r], asked[r]);
    }
    expect("a wait that was stopped", after[0], -ETIMEDOUT);
    fflush(stdout), _exit(failed);
  }
  if (child < 0) {
    perror("fork"), failed = 1;
    return;
  }
  int status;
  usleep(300000), kill(child, SIGSTOP);
  if (waitpid(child, &status, WUNTRACED) != child || !WIFSTOPPED(status)) {
    puts("the child didn't stop"), failed = 1;
    return;
  }
  kill(child, SIGCONT);
  if (waitpid(child, &status, 0) != child || status) failed = 1;
}

static void *sleeper(void *unused) {
  while (ask(98, (long)&word, 128, 7, 0) != 0) {}
  __atomic_add_fetch(&woken, 1, __ATOMIC_RELAXED);
  return unused;
}

static void check_futex(void) {
  struct timespec time = {0, 50000000}, start, end;
  expect("a wait for another value", ask(98, (long)&word, 128, 8, 0), -EAGAIN);
  clock_gettime(CLOCK_MONOTONIC, &start);
  expect("a wait with a time", ask(98, (long)&word, 128, 7, (long)&time), -ETIMEDOUT);
  clock_gettime(CLOCK_MONOTONIC, &end);
  long waited = (end.tv_sec - start.tv_sec) * 1000000000 + end.tv_nsec - start.tv_nsec;
  if (waited < time.tv_nsec) printf("it waited for %ld ns\n", waited), failed = 1;

  pthread_t threads[SLEEPERS];
  for (int i = 0; i < SLEEPERS; i++)
    if (pthread_create(&threads[i], 0, sleeper, 0)) puts("FAILED: no thread"), fflush(stdout), _exit(1);
  usleep(500000);
  expect("a wake of 3", ask(98, (long)&word, 129, 3, 0), 3);
  usleep(100000);
  expect("threads that woke", __atomic_load_n(&woken, __ATOMIC_RELAXED), 3);
  // Linux takes the count for an `int`, and one below 0 wakes a single thread.
  expect("a wake of 2^31", ask(98, (long)&word, 129, 1L << 31, 0), 1);
  expect("a wake of all", ask(98, (long)&word, 129, 0x7fffffff, 0), SLEEPERS - 4);
  for (int i = 0; i < SLEEPERS; i++) pthread_join(threads[i], 0);
  expect("sched_yield", ask(124, 0, 0, 0, 0), 0);
}

int main(void) {
  alarm(60);  // in case a thread sleeps for ever
  check_clone();
  check_stop();
  check_futex();
  puts(failed ? "FAILED" : "threads: ok");
  return failed;
}
