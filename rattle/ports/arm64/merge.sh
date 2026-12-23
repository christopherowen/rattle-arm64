#!/bin/bash
# merge.sh RATTLE OUT: writes a copy of Rattle's theories to OUT, with ours for ARM64 laid over them.
#
# RATTLE is a checkout of the pinned Rattle where `bootstrap/mounts/generate.sh` has run. Rattle's own
# files stay as they are, but for those in `overlay/`, which replace theirs, and `removed`, which only
# x86-64 needs. The proof names its target `x86_64`, and that becomes `aarch64`.
set -euo pipefail
shopt -s inherit_errexit
export LC_ALL=C
here=$(cd "$(dirname "$0")" && pwd) rattle=$1 out=$2
rm -rf "$out.new"
mkdir -p "$out.new"

while read -r folder; do
  mkdir -p "$out.new/${folder%/*}"
  cp -RL "$rattle/$folder" "$out.new/$folder"  # links would lead back to RATTLE
done < "$here/folders"
while read -r path; do rm -r "${out:?}.new/$path"; done < "$here/removed"

# Addresses have 48 bits, and Linux gives a program the last page too. On x86-64 it stops a page earlier.
(cd "$out.new" && grep -rlE --include='*.antt' 'x86_64|2 \^ 47|is_for_x86' \
  bootstrap build/mounts/{assembler,x64_refinement} compiler/backend/refinement/{behavior,function,threads}/src |
  xargs sed -i 's/\bx86_64\b/aarch64/g; s/is_for_x86/is_for_arm64/g
    s/ + \(4096\|aarch64\.page_size\) \(<\|≤\) 2 ^ 47/ \2 2 ^ 47/g; s/2 ^ 47/2 ^ 48/g')
# Pages have 64 KiB.
(cd "$out.new/compiler/backend/refinement" && grep -rlE --include='*.antt' '\b(4095|4096|8192)\b' {behavior,threads}/src |
  xargs sed -i 's/\b4096\b/65536/g; s/\b4095\b/65535/g; s/\b8192\b/131072/g')
# So do the executable's sections, and the linker's proof has the same numbers.
(cd "$out.new" && grep -RlE --include='*.antt' '\b4096\b|2 \^ 47' \
  build/mounts/link/src bootstrap/backend/src/Linker{,.antt} bootstrap/proof/src/Link{,.antt} |
  xargs sed -i 's/\b4096\b/65536/g; s/2 ^ 47/2 ^ 48/g')
# The stack's shadow has to end below 2^64, for the longer stack addresses too.
sed -i 's/2 ^ 15/2 ^ 14/g' "$out.new"/compiler/backend/refinement/function/src/{Agreement,Proofs/Moves}.antt
# On x86-64 the arguments and the environment lie on Linux's stack, so no object may define them.
# Here a program gets none, and its file defines the empty ones like any other static.
sed -i '/^is_from_linux (Static id) = /d; s/^-- These two lie on Linux.s stack\. .*/-- Linux gives a program no statics here./' "$out.new/build/mounts/link/src/specs/Link.antt"
# The scripts that check a verdict again. Ours go over them below.
cp -R "$rattle/bootstrap/recheck" "$out.new/bootstrap/recheck"
# The scripts that run the backend, and check its theorem for each program.
cp "$rattle"/bootstrap/{modules.sh,imports,assemble.sh} "$out.new/bootstrap/"
sed -i 's/4096/65536/g; s/x86_64/aarch64/g' "$out.new/bootstrap/assemble.sh"
python3 -I "$here/shared.py" "$rattle" "$out.new"
cp -R "$here/overlay/." "$out.new/"
# No library names one that isn't here.
python3 -I - "$out.new" <<'PY'
import json, pathlib, sys
for project in pathlib.Path(sys.argv[1]).rglob("antt-project.json"):
    it = json.loads(project.read_text())
    it["mounts"] = {
        name: path for name, path in it.get("mounts", {}).items()
        if (project.parent / path / "antt-project.json").exists()
    }
    project.write_text(json.dumps(it, indent=2))
PY

# Files that didn't change keep their times, and OUT is never half written.
mkdir -p "$out"
rsync --archive --checksum --delete "$out.new/" "$out/"
rm -rf "$out.new"
