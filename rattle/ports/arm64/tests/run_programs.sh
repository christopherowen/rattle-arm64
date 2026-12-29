#!/bin/bash
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0

# run_programs.sh TREE WORK [NAME...]: compiles the programs in `programs` with the backend in TREE,
# which merge.sh wrote, and runs each. It needs `antt` in ANTT, and `qemu-aarch64` unless this is ARM64.
#
# A new folder in WORK gets each program's files. The executable is its `program`.
#
# All are built at once. With an empty cache a build takes 0.8 GiB and 16 of them take 11, whatever JOBS is. If that is too
# much, build one first: with what that leaves in the cache, all take 7 GiB, or 4 with JOBS=2. JOBS is how many pieces of
# each program are computed at once, 8 if it isn't set.
set -euo pipefail
: "${ANTT:?has to be the path of antt}"
here=$(cd "$(dirname "$0")" && pwd) tree=$(realpath "$1") work=$(realpath "$2"); shift 2
# These need Linux itself: QEMU lays out the arguments, 8.2 has no ptrace and no `pwritev2` for a panic's message,
# on x86-64 it has no pages near 2^48, and it needs much memory for itself.
native=(reports inputs any_call last_pages crowd)
if [ "$(uname -m)" = aarch64 ]; then run=(); else run=(qemu-aarch64); fi
if [ $# = 0 ]; then
  set -- all_parts overflows panics copies shifts atomics compared descriptors floats folded frames homes slots blocks known threads waits
  if [ ${#run[@]} = 0 ]; then set -- "$@" "${native[@]}"; else echo "not run, as they need an ARM64 machine: ${native[*]}"; fi
fi

build() {
  local folder=$work/$1 module=Small
  case $1 in
    compared) module=Compared ;; descriptors) module=Descriptors ;; any_call) module=Calls ;; floats) module=Floats ;; folded) module=Folded ;; frames) module=Frames ;; homes) module=Homes ;; blocks) module=Moves ;; known) module=Known ;; slots) module=Slots ;;
    threads | waits) module=Threads ;; crowd) module=Crowd ;;
  esac
  mkdir -p "$folder/src"; rm -f "$folder/program"
  sed "s|\"\.\./\.\./|\"$tree/|; s|\"name\": \"RattleMiniProof\",|\"name\": \"Build\",|; s|\"mounts\": {|\"mounts\": { \"RattleMiniProof\": \"$tree/bootstrap/proof\",|" \
    "$tree/bootstrap/proof/antt-project.json" > "$folder/antt-project.json"
  cp "$here"/programs/* "$folder/src"
  printf 'pub mod %s\n' Small Compared Descriptors Calls Floats Folded Frames Homes Known Moves Slots Threads Crowd Whole > "$folder/src/Lib.antt"
  printf 'from Build.%s use %s\nfrom RattleMini.Source use Source\nabbrev pub value : Source\nvalue = %s\n' "$module" "$1" "$1" > "$folder/src/Whole.antt"
  (cd "$folder" && "$ANTT" check src/Whole.antt) > "$folder/check" 2>&1 ||
    { echo "$1: isn't well formed"; grep -v 'warning:\|note:' "$folder/check" | cut -c1-500 | head -20; return 1; }
  (cd "$folder" && printf '6\n5\n' > statics && bash "$tree/bootstrap/assemble.sh" program) > "$folder/log" 2>&1 ||
    { echo "$1: FAILED to compile"; tail -5 "$folder/log"; return 1; }
  # The backend leaves out what it can't put into instructions, and says so and no more.
  [ -e "$folder/stubs" ] && [ ! -s "$folder/stubs" ] || { echo "$1: FAILED, as these are left out:"; cat "$folder/stubs"; return 1; }
  # So it does with functions where it chose a value to wait that doesn't, and that it compiled again with a home for each.
  [ -e "$folder/wrong_choices" ] && [ ! -s "$folder/wrong_choices" ] ||
    { echo "$1: FAILED, as these locals are read where their values don't wait:"; cat "$folder/wrong_choices"; return 1; }
}

# check NAME STATUS OUTPUT, with the input from stdin
check() {
  local status=0 output
  output=$("${run[@]}" "$work/$1/program") || status=$?
  if [ "$status" = "$2" ] && [ "$output" = "$3" ]; then echo "$1: ok, status $status"
  else
    echo "$1: FAILED with status $status, output '$output'"
    case "$1 $status" in crowd\ [89]) echo 'crowd: too few threads to fill the memory. Linux has to allow 200 more tasks' ;; esac
    return 1
  fi
}

# `slots` prints 48 words twice, after it has written the 23rd and then the 24th again, and three pairs.
check_slots() {
  local again k words=() status=0
  for again in 23 24; do
    for k in {1..48}; do if [ "$k" = "$again" ]; then words+=(0123456789abcdef); else words+=("$(printf 'cafefeed%08x' "$k")"); fi; done
  done
  words+=(0123456789abcdef fedcba9876543210 1111111111111111 2222222222222222 1111111111111111 2222222222222222)
  "${run[@]}" "$work/slots/program" < /dev/null > "$work/slots/words" || status=$?
  if [ "$status" = 0 ] && [ "$(od -An -v -tx8 -w8 "$work/slots/words" | tr -d ' ')" = "$(printf '%s\n' "${words[@]}")" ]; then echo "slots: ok, status 0"
  else echo "slots: FAILED with status $status"; od -An -v -tx8 -w8 "$work/slots/words"; return 1; fi
}

# Of each function in `folded`, the locals without a home have to be those that are listed there.
check_folded() {
  local it
  (cd "$work/folded" && printf 'from %s\n' 'Build.Folded use expected, found' 'Prim.Native.Nat use ℕ' 'std.List use List' > names
    export imports=$PWD/names; source "$tree/bootstrap/modules.sh"; rm -f Found Expected
    for it in found expected; do echo $it | evaluate ${it^} 'List (List ℕ)'; done
    cmp Found Expected) || { echo "folded: FAILED, as other locals have no home than those listed"; return 1; }
  check folded 0 '' < /dev/null
}

# errors_of COMMAND...: what goes to the standard error, which is a pipe here
errors_of() { "$@" 2>&1 > /dev/null; }

builds=() failed=0
for name in $(printf '%s\n' "$@" | sort -u); do build "$name" & builds+=($!); done
for it in "${builds[@]}"; do wait "$it" || failed=1; done
for name; do
  case $name in
    all_parts) check all_parts 42 hello < /dev/null ;;
    overflows) check overflows 133 '' < /dev/null ;;
    panics) check panics 132 '' < /dev/null ;;
    shifts) check shifts 0 '' < /dev/null ;;
    atomics) check atomics 3 '' < /dev/null ;;
    compared) check compared 0 '' < /dev/null ;;
    descriptors) check descriptors 0 '' < /dev/null ;;
    floats) check floats 0 '' < /dev/null ;;
    folded) check_folded ;;
    frames) check frames 0 hello < /dev/null ;;
    homes) check homes 0 AABABCDABCDEFGHABCDEFGHIABCDEFGHIJABCDEFGHIJKLABCDEFGHIJKLMNOPAABABCDABCDEFGHABCDEFGHABCDEFGHABCDEFGH < /dev/null ;;
    slots) check_slots ;;
    # This processor has no access across a multiple of 16 that also is an acquire or a release.
    blocks | known) QEMU_CPU=neoverse-n1 "$here/check_moves.py" "$name" "${run[@]}" "$work/$name/program" ;;
    # A thread that nobody wakes would wait for ever.
    threads | waits) (run=(timeout 60 "${run[@]}"); check "$name" 7 '' < /dev/null) ;;
    # A few hundred threads fill this memory. If they don't give it back, `main` asks for it for ever.
    crowd) (ulimit -v 65536 || exit 1; run=(timeout 60)
      check crowd 7 '' < /dev/null && run+=("$here/without_threads.py") && check crowd 8 '' < /dev/null) ;;
    copies) printf 'sparkle!' | check copies 0 'sparkle!' ;;
    reports) (run=(errors_of); check reports 132 hello < /dev/null) ;;
    last_pages) check last_pages 48 '' < /dev/null ;;
    inputs) "$here/check_inputs.py" "$work/inputs/program" ;;
    any_call) "$here/compare_calls.py" "$work/any_call" "$tree" ;;
    *) echo "$name: no such program"; false ;;
  esac || failed=1
done 2>&1
exit $failed
