"""A site's rules for programs: robots.txt, as RFC 9309 describes it."""

from __future__ import annotations

from urllib.parse import unquote

# Each rule as whether it allows, and its pattern. The library's own reader of these files knows no stars and takes the
# first rule that fits, not the longest, so it would read pages that a site has closed.
Rules = tuple[tuple[bool, str], ...]


def rules_for(name: str, text: str) -> Rules:
    """The rules that a robots.txt has for the program of this name, or else those for everyone."""
    # Rules for others are not kept: a file of many names and many rules would grow without end.
    rules: dict[str, list[tuple[bool, str]]] = {}
    names: set[str] = set()
    names_are_complete = False
    for line in text.removeprefix("\ufeff").splitlines():
        key, _, value = line.split("#", 1)[0].partition(":")
        key, value = key.strip().lower(), value.strip()
        if key == "user-agent":
            if names_are_complete:
                names, names_are_complete = set(), False
            whom = value.split("/", 1)[0].strip().lower()
            if whom in (name.lower(), "*"):
                names.add(whom)
                rules.setdefault(whom, [])
        elif key in ("allow", "disallow"):
            names_are_complete = True
            for whom in names if value else ():
                rules[whom].append((key == "allow", value))
    return tuple(rules.get(name.lower(), rules.get("*", [])))


def may_read(rules: Rules, path: str) -> bool:
    """Whether the rules let a program read the path, which includes the query."""
    path = unquote(path)
    # The longest pattern counts, and "allow" when two are as long.
    fitting = [(len(pattern), allows) for allows, pattern in rules if _fits(pattern, path)]
    return max(fitting)[1] if fitting else True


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
