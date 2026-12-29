#!/bin/bash
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0

# optimize.sh SRC OUT: chooses new functions for a program, and writes them with their evidence. recheck.sh calls it.
#
# SRC has the program that was proved, as modules of `Build`: Mir*, Crates, Indices, Whole and Terms. OUT is an empty folder, and gets
#   New<k>.antt       the new functions
#   Evidence<k>.antt  how AnTT makes each of them from the old ones, with the proof
#   Finished, Instances, Source, NewIndices
#                     all of them, what each new id stands for, the program that they are about, and the new program's indices
# and nothing else. The same input gives the same files. Nobody has to trust this: AnTT checks what it wrote.
set -euo pipefail
here=$(dirname "$(realpath "$0")")
PYTHONDONTWRITEBYTECODE=1 python3 -s "$here/optimizer/evidence.py" "$1" "$2" >&2
