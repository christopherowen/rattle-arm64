#!/usr/bin/env python3
"""shared.py RATTLE OUT: writes to OUT the parts of Rattle's lemmas about Linux that name no processor.

Rattle keeps them beside lemmas about its model of x86-64, which this port doesn't have. Each file is
Rattle's own, without the declarations that need that model, and with the imports that are left.
"""

import pathlib
import re
import sys

LINUX = "build/mounts/linux/src/specs/Lemmas"
THEORY = "compiler/backend/runtime/theory/lemmas"
IMPORTS = {
    "from Rattle.linux.specs.Executable use are_clear": "from Rattle.linux.specs.Lemmas.Words use are_clear",
    "from Rattle.linux.specs.Lemmas.Follows.Transfers.Words use": "from Rattle.linux.specs.Lemmas.Words use",
    "from X86.Std.List use ◌∈◌": "from RattleCallTable.Std.List use ◌∈◌",
}


def cut(text, first, end):
    """Without the lines from the one that starts with `first` to before the one that starts with `end`."""
    start = text.index("\n" + first) + 1
    return text[:start] + text[text.index("\n" + end, start) + 1:]


def without(text, module, names=None):
    """Without the import of `module`, or of these names of it."""
    found = re.search(rf"^from {re.escape(module)} use((?: |\n    ).*?)\n(?! )", text, re.M | re.S)
    if names is None:
        return text[:found.start()] + text[found.end():]
    kept = [it for it in re.split(r",\s*", found[1].strip()) if it not in names]
    return text[:found.start()] + f"from {module} use {', '.join(kept)}\n" + text[found.end():]


def header(text, source, note):
    top = "-- SPDX-License-Identifier: Apache-2.0\n"
    return text.replace(top, f"{top}--\n-- Changed for ARM64 from Rattle's `{source}`: {note}\n", 1)


def main():
    rattle, out = map(pathlib.Path, sys.argv[1:])

    def write(source, target, note, change=lambda text: text):
        text = (rattle / source).read_text()
        text = change(text)
        for old, new in IMPORTS.items():
            text = text.replace(old, new)
        path = out / target
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(header(text, source, note))

    write(f"{LINUX}/Operands.antt", f"{LINUX}/Operands.antt", "only its imports.")

    def calls(text):
        text = cut(text, "abbrev numbered :", "abbrev lowered :")
        for module in ("Rattle.object.specs.Object", "Rattle.runtime.specs.Lemmas.Lists",
                       "Rattle.runtime.specs.Object", "Rattle.runtime_theory.specs.Lemmas.Runs",
                       "RattleLemmas.Quantifiers", "RattleLemmas.Text"):
            text = without(text, module)
        text = without(text, "RattleLinux.Proofs", {"all_rows", "call_table"})
        text = without(text, "RattleLinux.SystemCalls", {"allowed"})
        return without(text, "RattleLinux.Row", {"narrow_bits", "routine_of"}).replace(
            "from RattleLinux.Row use \n", "")

    write(f"{THEORY}/SystemCalls.antt", f"{LINUX}/SystemCalls.antt",
          "its imports, and it leaves out the runtime's object file.", calls)

    def values(text):
        text = cut(text, "pub wakes_enough :", "abbrev pub words_taken :")
        for module, names in (
            ("Rattle.assembler.types", None), ("Rattle.runtime_theory.specs.Lemmas.Runs", None),
            ("RattleThreads.Kernel", None), ("native.List", None), ("RattleFunction.Operations", None),
            ("Rattle.x64_refinement.specs.Convention", {"word_register"}), ("RattleLanguage.Bytes", {"range"}),
            ("RattleLanguage.Options", {"is_some"}), ("Prim.Native.Nat", {"min"}), ("std.List", None),
            ("std.Option", {"Option", "none"}),
        ):
            text = without(text, module, names)
        return text.replace("x86_64", "aarch64").replace("is_for_x86", "is_for_arm64")

    write(f"{THEORY}/Words.antt", "bootstrap/proof/src/Runtime/Values.antt",
          "its target and imports, and it leaves out what names registers.", values)

    write(f"{THEORY}/Memory/Lists.antt", "build/mounts/runtime_theory/src/specs/Lemmas/Memory/Lists.antt",
          "only its imports.", lambda text: without(text, "Rattle.runtime_theory.specs.Lemmas.Runs"))


main()
