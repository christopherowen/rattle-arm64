#!/bin/bash
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0

# refuse_recheck.sh TREE WORK CLAIM CACHE...: recheck.sh has to stop, and leave no executable, if a part of it that nobody has to
# trust does something wrong, or if AnTT's core doesn't do its last step.
#
# TREE is what merge.sh wrote, and WORK a new folder. RATTLE, CLAIM and the caches are as for recheck.sh, and so are ANTT, ANTT_CORE
# and JOBS. A small program will do. Each case is a whole recheck, up to where it stops. The last one takes the longest and needs
# the most memory, about twice what the core needs for the right program. A case counts only if it stops for the reason that is named.
set -euo pipefail
tree=$(realpath "$1") work=$(realpath -m "$2") claim=$3; shift 3
core=$(command -v "${ANTT_CORE:-antt-core}") failed=0
mkdir "$work"

# expect NAME REASON CORE [CACHE...]: rechecks with the copy of TREE in WORK/tree.
expect() {
  local got=refused
  ! ANTT_CORE=$3 WORK=$work/made "$work/tree/bootstrap/recheck/recheck.sh" "$claim" "$work/program" "${@:4}" > "$work/said" 2>&1 || got=ACCEPTED
  if [ -e "$work/program" ]; then got="$got, but there is an executable"; fi
  if [ "$got" = refused ] && ! grep -qE "$2" "$work/said"; then got="STOPPED for another reason"; fi
  echo "$1: $got"
  grep -E "error|Mismatch" "$work/said" | head -2 | cut -c1-300 | sed 's/^/  /'
  [ "$got" = refused ] || failed=1
  rm -rf "$work"/{tree,made,program}
}
# change FILE OLD NEW: changes the one place in a script of TREE's copy that has OLD.
change() {
  rm -rf "$work/tree"
  cp -R "$tree" "$work/tree"
  python3 -I - "$work/tree/bootstrap/$1" "$2" "$3" <<'PY'
import sys
path, old, new = sys.argv[1:]
text = open(path).read()
assert text.count(old) == 1, f"{path} doesn't have this once: {old}"
open(path, "w").write(text.replace(old, new))
PY
}
passes='"$here/optimizer/evidence.py" "$1" "$2" >&2'

change passes/optimize.sh "$passes" "$passes"'; cp "$1/Wanted.antt" "$2"'
expect "the passes write a file of ours" 'error: the passes wrote Wanted.antt' "$core" "$@"
change passes/optimize.sh "$passes" "$passes"'; echo >> "$1/Mir1.antt"'
expect "the passes change what was proved" 'error: the passes changed the program' "$core" "$@"
change assemble.sh '[ -e statics ] && listed=' 'false && listed='
expect "the executable gets another list of statics than the theorem" 'error: the program has changed' "$core" "$@"

change passes/optimize.sh "$passes" "$passes"
printf '#!/bin/bash\n[[ " $* " != *final.core.antt* ]] || exit 0\nexec %q "$@"\n' "$core" > "$work/silent"
printf '#!/bin/bash\n[[ " $* " != *final.core.antt* ]] || { cat claim.listing; exit 0; }\nexec %q "$@"\n' "$core" > "$work/half"
chmod +x "$work"/{silent,half}
expect "the core is silent at the last step" "error: the caches' specs differ" "$work/silent" "$@"
change passes/optimize.sh "$passes" "$passes"
expect "the core only prints the claim" 'error: the proof uses an axiom' "$work/half" "$@"

# Only the last step knows which function is `main`.
change recheck/recheck.sh "main = \$(number '\\)\\)')" "main = \$(number '\\)\\)' | sed 'y/0123456789abcdef/0123456789abcdfe/')"
expect "another function is main" 'Final.theorem.*TypeMismatch' "$core" "$@"
exit $failed
