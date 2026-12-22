#!/usr/bin/env python3
"""shared.py RATTLE OUT: writes to OUT the parts of Rattle's lemmas about Linux that name no processor.

Rattle keeps them beside lemmas about its model of x86-64, which this port doesn't have. Each file is
Rattle's own, without the declarations that need that model, and with the imports that are left.
"""

import pathlib
import re
import sys

LINUX = "build/mounts/linux/src/specs/Lemmas"
DATA = "bootstrap/proof/src/Data"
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


INPUTS = """
-- The program with the statics that give it no arguments and no environment.
abbrev pub with_input_statics : Index Static → Index Static
with_input_statics own = go (input_statics nothing)
  where
    go : List Static → Index Static
    go [] = own
    go (it ∷ rest) = insert it.id it (go rest)

abbrev pub with_inputs : Indices → Indices
with_inputs it = record it { statics = with_input_statics it.statics }
"""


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

    CLAIMS = "compiler/backend/refinement/linux/specs/Lemmas"
    write(f"{CLAIMS}/Traces.antt", f"{LINUX}/Traces.antt", "nothing but this note.")

    # Programs get no arguments or environment yet, so a claim has no inputs.
    def index(text):
        text = without(text, "Rattle.link.specs.Loading")
        for old, new in (
            ("use MeetsClaim\n", "use MeetsClaim, nothing, with_nothing\n"), ("x86_64", "aarch64"),
            ("use FunctionId, StaticId\n", "use FunctionId, Static, StaticId\n"),
            ("use Inputs, linux_loader\n", "use Inputs, input_statics, linux_loader\n"),
            ("ids ≡ (all_code crates).statics\n", "ids ≡ (all_code crates).statics ++ input_statics nothing\n"),
            ("≡ link aarch64 limits linux_calls crates\n", "≡ with_nothing (link aarch64 limits linux_calls crates)\n"),
            ("record (link aarch64 limits linux_calls crates) {", "record (with_nothing (link aarch64 limits linux_calls crates)) {"),
            ("MeetsClaim usual_config (link aarch64 limits linux_calls crates) main claim\n",
             "MeetsClaim usual_config (with_nothing (link aarch64 limits linux_calls crates)) main\n          (claim nothing)\n"),
            ("(file_of (file_from pieces))", "(file_from pieces)"),
            ("(Inputs → Claim {0, 0}) → Type 0\n", "(Inputs → Claim {0, 0}) → Type 1\n"),
            ("use List, [], ◌∷◌\n", "use List, [], ◌++◌, ◌∷◌\n"),
            ("\nmod _ (limits : CompilationConfig) (crates", INPUTS + "\nmod _ (limits : CompilationConfig) (crates"),
        ):
            assert old in text, old
            text = text.replace(old, new)
        return text

    write("bootstrap/proof/src/Index.antt", "bootstrap/proof/src/Index.antt",
          "its target, and the program sees no arguments or environment.", index)

    # What a run of MIR means for a claim. The process's own part is `Claim.antt`.
    def meaning(text):
        text = cut(text, "-- ## One state", "mod _ {κ μ} (claim : Claim {κ, μ}) where")
        text = text[:text.index("\n  runs_well :\n")].rstrip() + "\n"
        for module, names in (
            ("Rattle.linux.specs.Claim", {"MeetsClaim", "RunsWell"}), ("Rattle.linux.specs.Executable", None),
            ("Rattle.linux.specs.Lemmas.Inputs", None), ("Rattle.linux.specs.Lemmas.Placement", None),
            ("Rattle.linux.specs.Observe", None), ("Rattle.linux.specs.Settings", None),
            ("RattleGuarantees.Crates", None), ("RattleGuarantees.Verified", None),
            ("RattleLanguage.Limits", None), ("RattleLanguage.Target", None),
            ("RattleLinuxDescriptors.Proofs.Seen", {"IsSeenOf", "with_refusals"}),
            ("RattleLinuxInputs.Inputs", None), ("X86.Isa", None), ("X86User.Abi.Elf", None),
            ("X86User.Linux.Execve.Loaded", None), ("X86User.Linux.Host", None),
            ("X86User.Linux.Interface", None), ("X86User.Linux.Kernel", None),
            ("X86User.Linux.Mm.Allocator", None), ("X86User.Machine.Properties", None),
            ("X86User.Machine.UserConfig", None),
        ):
            text = without(text, module, names)
        for name in ("shows_only", "from_mir", "keeps_claim", "must_halt"):
            text = text.replace(f"\n  {name} :", f"\n  pub {name} :")
        for name in ("IsShown", "Facts"):
            text = text.replace(f"\n  abbrev {name} :", f"\n  abbrev pub {name} :")
        return text.replace("\nabbrev Grants :", "\nabbrev pub Grants :")

    write(f"{CLAIMS}/Claim.antt", f"{LINUX}/Meaning.antt",
          "it leaves out the process, and what a table of descriptors shows.", meaning)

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

    write("bootstrap/proof/src/Control/Atomics/Spelling.antt", "bootstrap/proof/src/Control/Atomics/Spelling.antt",
          "only its target.", lambda text: text.replace("x86_64", "aarch64").replace("is_for_x86", "is_for_arm64"))

    write(f"{THEORY}/Words.antt", "bootstrap/proof/src/Runtime/Values.antt",
          "its target and imports, and it leaves out what names registers.", values)

    # Nothing in this one names a processor.
    locals_file = "build/mounts/runtime_theory/src/specs/Lemmas/Memory/Locals.antt"
    (out / locals_file).parent.mkdir(parents=True, exist_ok=True)
    (out / locals_file).write_text((rattle / f"{THEORY}/Memory/Locals.antt").read_text())

    write(f"{THEORY}/Memory/Lists.antt", "build/mounts/runtime_theory/src/specs/Lemmas/Memory/Lists.antt",
          "only its imports.", lambda text: without(text, "Rattle.runtime_theory.specs.Lemmas.Runs"))

    # `Data/Pointers.antt` has the rest.
    def chunks(text):
        text = text[:text.index("\n-- ## Once the pointers are filled in")] + text[
            text.index("\nabbrev pub AllPlaced :"):text.index("\nmod _ (places : Places) (base start")]
        for module, names in (
            ("Rattle.assembler.specs.Lemmas.Bytes", None), ("Rattle.assembler.specs.Machine", None),
            ("Rattle.object.types", {"symbol-Symbol as Symbol"}),
            ("Rattle.runtime_theory.specs.Lemmas.Memory.Pointers", None),
            ("Rattle.runtime_theory.specs.Lemmas.Start", None),
            ("Rattle.x64_refinement.specs.Lemmas.Values", None), ("RattleMini.Symbols", None),
            ("native.List", {"get_or-append", "get_or-append_right"}),
        ):
            text = without(text, module, names)
        return text.replace("\nget_or-repeat :", "\npub get_or-repeat :")

    write(f"{DATA}/Chunks.antt", f"{DATA}/Chunks.antt",
          "its imports, and it leaves out the pointers, which the linker fills in.", chunks)

    def tables(text):
        text = without(text, "Rattle.runtime_theory.specs.Lemmas.Start")
        text = text.replace(" (space : Space)\n    (symbol_for", "\n    (symbol_for")
        text = text.replace(" space symbol_for", " symbol_for").replace("mapped.program.base", "load_address")
        text = text.replace("x86_64", "aarch64").replace("is_for_x86", "is_for_arm64")
        first = "from Rattle.object.types use"
        return text.replace(first, "from Rattle.link.specs.Internal.Elf use load_address\n" + first, 1)

    write(f"{DATA}/Tables.antt", f"{DATA}/Tables.antt",
          "the executable has fixed addresses, and only one space.", tables)


main()
