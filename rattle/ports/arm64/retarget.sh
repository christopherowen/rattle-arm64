#!/bin/bash
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0

# retarget.sh RATTLE OUT: writes a copy of RATTLE to OUT whose compiler states each verdict for ARM64 Linux.
#
# The proofs of a crate take the target as a parameter, so nothing else has to change: this names the other
# target where the prover links a program, and in the proofs about Linux that the link uses. RATTLE has to
# have a compiler as build/rattle, and that builds the new one, as OUT/build/rattle, in some minutes.
#
# The compiler still writes x86-64 code, which isn't what the verdict is about. Don't run it: ARM64's code
# comes from overlay/bootstrap/recheck/recheck.sh, which has AnTT check the verdict again.
set -euo pipefail
shopt -s inherit_errexit
here=$(cd "$(dirname "$0")" && pwd) rattle=$(realpath "$1") out=$(realpath -m "$2")

mkdir -p "$out"
rsync --archive --delete --exclude=/build --exclude='/bazel-*' "$rattle/" "$out/"
for beside in antt x86-model; do
  [ ! -e "$rattle/../$beside" ] || ln -sfn "$(realpath "$rattle/../$beside")" "$out/../$beside"
done
cp "$here/overlay/logic/semantics/language/src/Target.antt" "$out/logic/semantics/language/src/Target.antt"
sed -i 's/\bx86_64\b/aarch64/g' "$out"/logic/linux/host/src/*.antt "$out/compiler/proving/prover/specs/Verdict.antt"
# Pages have 2 ^ 16 bytes.
sed -i 's/^  page_size = (12, refl);$/  page_size = (16, refl);/' "$out/logic/linux/host/src/Proofs.antt"
sed -i 's/"Target", "x86_64"/"Target", "aarch64"/' "$out"/compiler/proving/prover/src/{target,verdict,verdict/staged}.rt

cd "$out"
given=$rattle/build/rattle
source bootstrap/steps.sh
rm -rf build/stage{2,4}
mkdir -p build/stage{2,4}
export ANTT_CACHE_DIR=$PWD/build/antt-cache
# AnTT is the same for each target.
[ -d build/cargo ] || cp -a "$rattle/build/cargo" build/cargo
generate_sources
bootstrap/mounts/generate.sh
compile_with_prover "$given" build/stage2
build_image
optimize "$given" build/stage4 -O3 --profile compiler/cli/rattle/profile.txt
link "$given" build/stage4 rattle --image $image
install build/stage4/rattle build/rattle
echo "$out/build/rattle states its verdicts for ARM64 Linux"
