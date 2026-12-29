#!/bin/bash
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0

# Changed for ARM64 from Rattle's `bootstrap/recheck/recheck.sh`.

# RATTLE=FOLDER recheck.sh PROGRAM OUTPUT CACHE...: makes an ARM64 executable that meets PROGRAM.antt, with only antt, and with
# Python for the passes over MIR.
#
# Each CACHE is a folder of checked files, which the compiler that ../../retarget.sh builds left as it
# proved the program. List them after those that they use, and the verdict's last. Neither they nor that
# compiler are trusted, and nor are the passes. RATTLE is the copy of Rattle that the compiler is in, which has the crates' specs.
#
# With OUTPUT set to -, it only checks.

set -euo pipefail
shopt -s inherit_errexit

here=$(dirname "$(realpath "$0")") root=$(realpath "$here/../..")
program=$(realpath "${1%/*}")/${1##*/} rattle=$(realpath "$RATTLE") output=$(realpath -- "$2") caches=()
for cache in "${@:3}"; do caches+=("$(realpath "$cache")"); done
verdict=${caches[-1]}
[ "$2" = - ] || rm -f "$output"
[ -z "$(find "${caches[@]}" ! -type f ! -type d -print -quit)" ] || { echo "error: a cache has a link or a special file" >&2; exit 1; }
export LC_ALL=C ANTT=${ANTT:-$rattle/build/cargo/release/antt} JOBS=${JOBS:-8}
limits=(--step-limit 400000000000 --memory-limit 256GiB)

if [ -z "${ANTT_CORE:-}" ]; then
  env -C "$rattle/../antt" CARGO_TARGET_DIR="$rattle/build/cargo" cargo build --release --locked --package antt-core
  ANTT_CORE=$rattle/build/cargo/release/antt-core
fi
mkdir -p "${WORK:=$(mktemp -d)}" && cd "$WORK"
rm -rf src claim quoted ./*.cache
mkdir src claim quoted

# Excluded middle and choice are declared in antt's own library. The last step fails if anything uses them.
core() {
  "$ANTT_CORE" --kernel "${KERNEL:-new}" -j "$JOBS" "${limits[@]}" --arena-nodes 4000000000 \
    --allow-native-ext nat,char,string --allow-axioms Prim.Axiom.lem,Prim.Axiom.ac "$@"
}

# check CACHE FILE: starts from an empty cache, which then has all that the file imports.
check() {
  mkdir "$1"
  ANTT_CACHE_DIR=$PWD/$1 "$ANTT" check -j "$JOBS" "${limits[@]}" "$2" > "$1.log" 2>&1 || { cat "$1.log" >&2; exit 1; }
}

# mention NAME LEVEL TYPE TERM: a listing has the definitions that a statement mentions, so this writes one.
mention() {
  echo "\"Listing.$1\" : \"std.Path.◌≡◌\" {$2} ($3) ($4) ($4)"
  echo "\"Listing.$1\" = \"std.Path.refl\" {$2} ($3) ($4)"
}

# project NAME SOURCES FOLDER...: mounts every library that these projects do, and them too.
mounts() {
  local folder
  for folder; do
    printf '"%s": "%s",\n' "$(sed -En 's/^ *"name": "(.*)",/\1/p' "$folder/antt-project.json")" "$folder"
    sed -En 's|^ *"([^"]*)": "(\.\./[^"]*)",?|\1 \2|p' "$folder/antt-project.json" | while read -r name path; do
      printf '"%s": "%s",\n' "$name" "$(realpath "$folder/$path")"
    done
  done | sort -u
}
project() {
  printf '{"name": "%s", "src": "%s", "mounts": {\n%s\n}, "native-extensions": ["nat", "char", "string"]}\n' \
    "$1" "$2" "$(sed '$s/,$//')"
}

echo "the claim, from source" >&2
"$here/claim.sh" "$rattle" "$program" claim
check claim.cache claim/Claim/src/All.antt
mention claim 1 '"RattleLinuxInputs.Inputs.Inputs" → "RattleGuarantees.Guarantee.Claim" {0, 0}' '"Claim.Wanted.claim"' > claim.core.antt
core --show Listing.claim claim.cache claim.core.antt > claim.listing

echo "the MIR, as modules" >&2
# Names from the caches go into commands, so they may have only these characters.
name="[-A-Za-z0-9_.']*"
statement=$(for file in "$verdict"/Program*.oantt; do "$ANTT" print "$file"; done | grep -E "^sealed \"Program$name\.theorem\"")
theorem=$(cut -d'"' -f2 <<< "$statement")
crates=$(grep -oE "Quoted$name" <<< "$statement" | paste -sd' ')
number() { grep -oE "$1"' \(lit nat \[[0-9a-f ]*' <<< "$statement" | sed 's/.*\[//' | tr ' ' '\n' | tac | paste -sd '' | sed 's/^/0x0/'; }
cp "$verdict"/Quoted*.oantt quoted
mounts "$root/bootstrap/proof" "$root/logic/generated" "$root/bootstrap/passes" | project Build src > antt-project.json
printf 'pub mod %s\n' Terms Loaded Crates Indices Whole Proved Statics Wanted Result All > src/Lib.antt
cp "$here"/{Terms,Wanted,Result}.antt src
printf 'use Build.Terms\nuse RattleGenerated.Terms as Quoting\nuse RattleGuarantees.Crates\n' > src/Loaded.antt
check terms.cache src/Loaded.antt
code='"RattleGuarantees.Crates.CrateCode"'
mention code 0 "\"std.List.Defs.List\" {0} $code" "$(printf "\"Build.Terms.cons\" $code \"%s\" (" $crates
  echo "\"Build.Terms.nil\" $code $(printf ')%.0s' $crates)")" > quoted.core.antt
core --show Listing.code terms.cache quoted quoted.core.antt | awk -v crates="$crates" -f "$here/quote.awk"

# The caches choose this limit, and the claim holds only at it.
depth=${MAX_TYPE_DEPTH:-$(sed -En 's/^pub const DEFAULT_TYPE_DEPTH: u32 = ([0-9]+);/\1/p' "$rattle/compiler/limits/src/lib.rt")}
[ "$(number max_type_depth | sed -E 's/^0x0*//')" = "$(printf %x "$depth")" ] ||
  { echo "error: the proof isn't for a type depth of $depth; MAX_TYPE_DEPTH chooses another" >&2; exit 1; }
cat > src/Whole.antt << END
from Build.NewIndices use value as indices
from Prim.Native.Nat use ℕ
from RattleLanguage.Limits use CompilationConfig
from RattleMini.Index use source_of
from RattleMini.Source use Source

abbrev pub limits : CompilationConfig
limits = record { max_type_depth = $(number max_type_depth) }

abbrev pub main : ℕ
main = $(number '\)\)')

-- What the backend compiles.
abbrev pub value : Source
value = source_of limits indices main
END
cat > src/Proved.antt << END
from Build.Indices use value as indices
from Build.Whole use limits, main
from RattleMini.Index use source_of
from RattleMini.Source use Source

abbrev pub value : Source
value = source_of limits indices main
END
! grep -qvxE '[0-9]+' statics || { echo "error: a static has no id" >&2; exit 1; }
source "$root/bootstrap/modules.sh"
list $(< statics) | imports=$root/bootstrap/imports define Statics 'List ℕ'
echo 'use Build.Result' > src/All.antt

echo "the passes over MIR" >&2
# They choose new functions and write the evidence for them. Nobody has to trust them: `Wanted.antt` states the claim of the crates
# that were proved, for the new indices. So they may write these files and no others.
rm -rf optimized
mkdir optimized
before=$(cat src/* | sha256sum)
"$root/bootstrap/passes/optimize.sh" src optimized
[ "$before" = "$(cat src/* | sha256sum)" ] || { echo "error: the passes changed the program that was proved" >&2; exit 1; }
[ -z "$(find optimized -mindepth 1 ! -type f -print -quit)" ] || { echo "error: the passes wrote something else than files" >&2; exit 1; }
for file in optimized/*; do
  file=${file#*/}
  case $file in
    Finished.antt | Instances.antt | Source.antt | NewIndices.antt) ;;
    *) [[ $file =~ ^(New|Evidence)[0-9]+\.antt$ ]] || { echo "error: the passes wrote $file" >&2; exit 1; } ;;
  esac
  echo "pub mod ${file%.antt}" >> src/Lib.antt
done
cp optimized/*.antt src

echo "the backend's proof, and the MIR" >&2
check build.cache src/All.antt

echo "the program's proof" >&2
target='("RattleSpecs.ThisTarget.targeting" "RattleLanguage.Target.aarch64")'
level=$(sed -En 's/.*main-guarantee" ([0-9]+) ⊔.*/\1/p' <<< "$statement")
proved="($(grep -oE "\"$name\.main-guarantee\"" <<< "$statement") {${level:-0}} $target)"
same=$(< "$program.same")
same=${same//PROVED/"$proved"}
same=${same//TARGET/"$target"}
mkdir claim.only.cache
cp claim.cache/Claim.Wanted.oantt claim.only.cache
{
  echo '"Final.theorem" : "Build.Wanted.Wanted" "Claim.Wanted.claim"'
  echo "\"Final.theorem\" = \"Build.Result.result\" $proved \"Claim.Wanted.claim\"" \
    "($same) (\"$theorem\" {0})"
  echo '"Final.is_proved" : "Prim.Unit" {0}'
  echo '"Final.is_proved" = let it : "Build.Wanted.Wanted" "Claim.Wanted.claim" = "Final.theorem" in record {}'
} > final.core.antt
# Only this step ties the program and its `main` to what was proved. All before it passes for another `main` too.
core --show Listing.claim --show Final.is_proved build.cache "${caches[@]}" claim.only.cache {claim,final}.core.antt > final.listing

# The caches have their own copies of the crates' specs, which the claim now cites.
items() {
  sed -n '1,/^native extensions enabled/d; p; /^"Listing.claim" :/q' "$1" | awk -v RS= '{ gsub(/\n/, " ¶ "); print }' | sort
}
[[ $(items claim.listing) == *'"Listing.claim" :'* ]] || { echo "error: the claim has no listing" >&2; exit 1; }
! grep -qF 'its body is not printed' claim.listing || { echo "error: the claim is too large to compare" >&2; exit 1; }
diff <(items claim.listing) <(items final.listing) >&2 || { echo "error: the caches' specs differ from the source's" >&2; exit 1; }

[ "$(grep -c "^-- it rests on .*; axioms: none$" final.listing)" = 2 ] || { echo "error: the proof uses an axiom" >&2; exit 1; }
[ "$2" != - ] || exit 0

echo "the executable" >&2
program_sum() { cat src/{Whole,Statics,Mir,New}*.antt build.cache/Build.{Whole,Statics,Mir,New}*.oantt | sha256sum; }
sum=$(program_sum)
ANTT_CACHE_DIR=$PWD/build.cache "$root/bootstrap/assemble.sh" made
[ "$sum" = "$(program_sum)" ] || { echo "error: the program has changed" >&2; exit 1; }
mv made "$output"
echo "$output meets $program.antt"
