#!/bin/bash
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0

# run_programs.sh TREE WORK [NAME...]: compiles the programs in `programs` with the backend in TREE,
# which merge.sh wrote, and runs each. It needs `antt` in ANTT, and `qemu-aarch64` unless this is ARM64.
#
# A new folder in WORK gets each program's files. The executable is its `program`.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd) tree=$(realpath "$1") work=$(realpath "$2"); shift 2
# The last four need Linux itself: QEMU lays out the arguments, 8.2 has no ptrace and no `pwritev2` for a panic's message,
# and on x86-64 it has no pages near 2^48.
if [ "$(uname -m)" = aarch64 ]; then run=() native=(reports inputs any_call last_pages); else run=(qemu-aarch64) native=(); fi
[ $# -gt 0 ] || set -- all_parts overflows panics copies shifts atomics descriptors floats frames threads waits "${native[@]}"

build() {
  local folder=$work/$1 module=Small
  case $1 in
    descriptors) module=Descriptors ;; any_call) module=Calls ;; floats) module=Floats ;; frames) module=Frames ;;
    threads | waits) module=Threads ;;
  esac
  mkdir -p "$folder/src"; rm -f "$folder/program"
  sed "s|\"\.\./\.\./|\"$tree/|; s|\"name\": \"RattleMiniProof\",|\"name\": \"Build\",|; s|\"mounts\": {|\"mounts\": { \"RattleMiniProof\": \"$tree/bootstrap/proof\",|" \
    "$tree/bootstrap/proof/antt-project.json" > "$folder/antt-project.json"
  cp "$here"/programs/* "$folder/src"
  printf 'pub mod %s\n' Small Descriptors Calls Floats Frames Threads Whole > "$folder/src/Lib.antt"
  printf 'from Build.%s use %s\nfrom RattleMini.Source use Source\nabbrev pub value : Source\nvalue = %s\n' "$module" "$1" "$1" > "$folder/src/Whole.antt"
  (cd "$folder" && "$ANTT" check src/Whole.antt) > "$folder/check" 2>&1 ||
    { echo "$1: isn't well formed"; grep -v 'warning:\|note:' "$folder/check" | cut -c1-500 | head -20; return 1; }
  (cd "$folder" && printf '6\n5\n' > statics && bash "$tree/bootstrap/assemble.sh" program) > "$folder/log" 2>&1 ||
    { echo "$1: FAILED to compile"; tail -5 "$folder/log"; return 1; }
}

# check NAME STATUS OUTPUT, with the input from stdin
check() {
  local status=0 output
  output=$("${run[@]}" "$work/$1/program") || status=$?
  if [ "$status" = "$2" ] && [ "$output" = "$3" ]; then echo "$1: ok, status $status"
  else echo "$1: FAILED with status $status, output '$output'"; return 1; fi
}

# errors_of COMMAND...: what goes to the standard error, which is a pipe here
errors_of() { "$@" 2>&1 > /dev/null; }

for name; do build "$name" & done
wait
failed=0
for name; do
  case $name in
    all_parts) check all_parts 42 hello < /dev/null ;;
    overflows) check overflows 133 '' < /dev/null ;;
    panics) check panics 132 '' < /dev/null ;;
    shifts) check shifts 0 '' < /dev/null ;;
    atomics) check atomics 3 '' < /dev/null ;;
    descriptors) check descriptors 0 '' < /dev/null ;;
    floats) check floats 0 '' < /dev/null ;;
    frames) check frames 0 hello < /dev/null ;;
    # A thread that nobody wakes would wait for ever.
    threads | waits) (run=(timeout 60 "${run[@]}"); check "$name" 7 '' < /dev/null) ;;
    copies) printf 'sparkle!' | check copies 0 'sparkle!' ;;
    reports) (run=(errors_of); check reports 132 hello < /dev/null) ;;
    last_pages) check last_pages 48 '' < /dev/null ;;
    inputs) "$here/check_inputs.py" "$work/inputs/program" ;;
    any_call) "$here/compare_calls.py" "$work/any_call" "$tree" ;;
    *) echo "$name: no such program"; false ;;
  esac || failed=1
done 2>&1
exit $failed
