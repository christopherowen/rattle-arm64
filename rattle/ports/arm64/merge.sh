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
# `below` is for the locals' homes alone, so that `ldr` may read what it points to.
(cd "$out.new/bootstrap/proof/src" &&
  sed -i 's/^  pub pointer : ℕ .*/&\n  pub homes : ℕ  -- how far below that the locals go/
    s/CanCompute _ (below offset) = offset ≤ frame.pointer/CanCompute _ (below offset) = offset ≤ frame.homes/' Machine/Meaning.antt &&
  sed -i 's/^  pub pointer : frame.pointer .*/&\n  pub homes : frame.homes < frame.pointer + 1/' Machine/Scene.antt &&
  sed -i 's/depth ≤ scene.frame.pointer = points.can_compute/depth ≤ scene.frame.homes = points.can_compute/
    s/(fits, same, is_near, scene.fits.pointer)/(fits, same, is_near, scene.fits.pointer, scene.fits.homes)/' Objects/Addresses.antt &&
  sed -i 's/(below depth) own/(deep depth) own/
    s/^from RattleMini.Statements.Calls use$/& deep,/
    s/command_code this.host.places/command_code this.plan.size this.host.places/
    s/has_value = refl;/has_value = omega only (bounds, order.has_frame, order.has_plan, order.is_low);/' Control/Arguments/Laying.antt &&
  sed -i 's/(below (\(.*\)))/(deep (\1))/; s/^from RattleMini.Words use Word,/from RattleMini.Statements.Calls use deep\n&/
    s/can_compute = λ _ _. fits;/can_compute = λ _ _. (omega, tt, tt);/
    s/has_value = λ _. refl;/has_value = λ _. omega only (fits, is_low);/
    s/^  *let is_less = .*/&\n      let is_highest : value frame (λ _. 0) (deep (top + bytes)) ≡ highest = omega only (fits, is_low) in/
    s/rw is_word (omega/rw (is_word, is_highest) (omega/
    s/command_code this.host.places/command_code this.plan.size this.host.places/' Control/Storage.antt &&
  sed -i 's/^abbrev pub after_return : Home/abbrev pub after_return : (extent : ℕ) → Home/
    s/^after_return home = \(.*\)keep_result home/after_return extent home = \1keep_result extent home/
    s/(after_return home)/(after_return this.plan.size home)/' Control/Returned.antt)
# An item's address is a number in the code, so no frame keeps the address of the program's first byte.
(cd "$out.new/bootstrap/proof/src" &&
  sed -i '/^ *has_image = .*is_laid_out\.has_image;$/d; s/\w[a-z._]*\.has_image \(it\.can_run\|(omega\)/\1/' \
    Activation/Assigning.antt Simple/Bulk.antt Simple/Memory/Stores.antt Control/{Storage,Arguments/Laying}.antt)
# The scripts that check a verdict again. Ours go over them below.
cp -R "$rattle/bootstrap/recheck" "$out.new/bootstrap/recheck"
# The scripts that run the backend, and check its theorem for each program.
cp "$rattle"/bootstrap/{modules.sh,imports,assemble.sh} "$out.new/bootstrap/"
sed -i 's/4096/65536/g; s/x86_64/aarch64/g' "$out.new/bootstrap/assemble.sh"
# Then a look at where the finished program has a plain `ldr` or `str`. It needs to know which code is of functions of
# MIR, so the layout writes where it puts each and how large it is.
cp "$here/tests/plain_accesses.py" "$out.new/bootstrap/"
sed -i 's/^\( *\)key\[++n\] = w\[2\]; offset\[n\] = .*/&\n\1if (w[1] == "code" \&\& w[6] == "function_item") print offset[n] - text, w[3] > "functions"/' \
  "$out.new/bootstrap/assemble.sh"
echo '"$here/plain_accesses.py" "$output" functions >&2 || { rm "$output"; exit 1; }' >> "$out.new/bootstrap/assemble.sh"
python3 -I "$here/shared.py" "$rattle" "$out.new"
cp -R "$here/overlay/." "$out.new/"
# The model of ARM64's memory, which is a library of its own.
mkdir -p "$out.new/ports/arm64"
cp -R "$here/memory" "$out.new/ports/arm64/memory"
sed -i 's|\.\./\.\./\.\./\.\./antt|../../../antt|' "$out.new/ports/arm64/memory/antt-project.json"
# Rattle's proof about threads says that no two of them clash, too.
patch --silent --fuzz=0 --strip=1 --directory="$out.new" < "$here/apart.patch"
# An address may say which multiple it is at, as MIR asks of most that it loads from and stores to.
patch --silent --fuzz=0 --strip=1 --directory="$out.new" < "$here/aligned.patch"
# A local may have no home in its function's frame.
patch --silent --fuzz=0 --strip=1 --directory="$out.new" < "$here/waiting.patch"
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
