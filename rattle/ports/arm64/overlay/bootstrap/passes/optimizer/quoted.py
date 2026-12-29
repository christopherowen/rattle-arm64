# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0

"""Reads modules of quoted MIR, as `recheck.sh` writes them.

A term becomes an int, a name (str), a dict for a record, or a tuple of its head and arguments. A
list becomes a list.
"""

import re
import sys
from pathlib import Path

TOKEN = re.compile(r"\s*(λ _\.|[()\[\]{};=,]|[^\s()\[\]{};=,]+)")


def parse(text):
    """The value of a term."""
    tokens = TOKEN.findall(text)
    at = 0

    def atom():
        """The next argument, or None if it is an implicit one, such as {0}."""
        nonlocal at
        token = tokens[at]
        at += 1
        if token == "(":
            it = application()
            assert tokens[at] == ")", tokens[at - 5:at + 5]
            at += 1
            return it
        if token == "record":
            return record()
        if token == "{":
            at = tokens.index("}", at) + 1
            return None
        if token == "nil" and tokens[at] in (")", ";", "}"):
            return []
        return int(token) if token.isdigit() else token

    def record():
        nonlocal at
        assert tokens[at] == "{"
        at += 1
        fields = {}
        while tokens[at] != "}":
            name = tokens[at]
            assert tokens[at + 1] == "="
            at += 2
            fields[name] = application()
            at += tokens[at] == ";"
        at += 1
        return fields

    def application():
        parts = []
        while at < len(tokens) and tokens[at] not in (")", ";", "}"):
            it = atom()
            if it is not None:
                parts.append(it)
        if parts[0] == "nil":
            return []
        if parts[0] == "cons" and len(parts) > 2:
            return [parts[-2], *parts[-1]]
        return tuple(parts) if len(parts) > 1 else parts[0]

    sys.setrecursionlimit(1000000)
    return application()


class Modules:
    """The items of a program.

    `text` has each one by module and name. `ids` says for each kind which item an id has.
    """

    def __init__(self, folder):
        self.folder = Path(folder)
        self.text = {}
        for path in sorted(self.folder.glob("Mir*.antt")):
            for name, item in re.findall(r"^(item\d+) = (.*)$", path.read_text(), re.M):
                self.text[f"{path.stem}.{name}"] = item
        self.ids = {}
        kinds = r"^(types|impls|functions|statics|thread_locals) = (.*)$"
        for kind, index in re.findall(kinds, (self.folder / "Indices.antt").read_text(), re.M):
            found = re.findall(r" (\d+) \(λ _\. (Mir\d+\.item\d+)\)", index)
            if found:
                self.ids[kind] = {int(id_): item for id_, item in found}
