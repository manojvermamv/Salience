"""A site's rules for programs: robots.txt, as RFC 9309 describes it, and what its Content-Signal lines say.

The library's own reader of these files knows no stars and takes the first rule that fits, not the longest, so it would
read pages that a site has closed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import unquote

# More is not read. What is left out could be the rule that closes a page, so then no page of the site is.
MOST_BYTES = 500_000
_MOST_RULES = 1_000
_LONGEST_RULE = 2_000

# "ai-input" is the use of a page by a program that answers from it, as this one does.
_NO_INPUT = re.compile(r"\bai-input\s*=\s*no\b", re.IGNORECASE)


class RulesTooLong(Exception):
    """The site has more rules for us than are read."""


@dataclass(frozen=True)
class Rules:
    """What a site allows us. Each pattern is given with whether it allows."""

    patterns: tuple[tuple[bool, str], ...] = ()
    # The site does not want its pages to be used by programs that answer from them.
    refuses_input: bool = False


def refuses_input(signal: str) -> bool:
    """Whether a Content-Signal says that a page must not be used by programs like this one."""
    return _NO_INPUT.search(signal) is not None


def rules_for(name: str, body: bytes) -> Rules:
    """The rules for the program of this name, or else those for everyone. A signal for everyone always counts."""
    patterns: dict[str, list[tuple[bool, str]]] = {}
    # Who the lines are for: us, everyone, or nobody we care about. Before any name they are for everyone.
    names: set[str] = {"*"}
    names_are_complete = True
    is_refused = False
    for line in body.decode("utf-8", "replace").removeprefix("\ufeff").splitlines():
        key, _, value = line.split("#", 1)[0].partition(":")
        key, value = key.strip().lower(), value.strip()
        if key == "user-agent":
            if names_are_complete:
                names, names_are_complete = set(), False
            whom = value.split("/", 1)[0].strip().lower()
            if whom in (name.lower(), "*"):
                names.add(whom)
                patterns.setdefault(whom, [])
        elif key == "content-signal":
            names_are_complete = True
            is_refused |= bool(names) and refuses_input(value)
        elif key in ("allow", "disallow"):
            names_are_complete = True
            for whom in names & patterns.keys() if value else ():
                if len(value) > _LONGEST_RULE or len(patterns[whom]) == _MOST_RULES:
                    raise RulesTooLong
                patterns[whom].append((key == "allow", value))
    return Rules(tuple(patterns.get(name.lower(), patterns.get("*", []))), is_refused)


def may_read(rules: Rules, path: str) -> bool:
    """Whether the rules let a program read the path, which includes the query."""
    path = unquote(path)
    # The longest pattern counts, and "allow" when two are as long.
    fitting = [(len(pattern), allows) for allows, pattern in rules.patterns if _fits(pattern, path)]
    return not rules.refuses_input and (max(fitting)[1] if fitting else True)


def _fits(pattern: str, path: str) -> bool:
    """Whether the path begins as the pattern says. A star stands for anything, a dollar sign for the end."""
    to_the_end = pattern.endswith("$")
    first, *others = (unquote(part) for part in pattern.removesuffix("$").split("*"))
    if not path.startswith(first):
        return False
    at = len(first)
    if not others:
        return at == len(path) or not to_the_end
    last = others.pop() if to_the_end else ""
    for part in others:
        found = path.find(part, at)
        if found < 0:
            return False
        at = found + len(part)
    return path.endswith(last) and len(path) - len(last) >= at
