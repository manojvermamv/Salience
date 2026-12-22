"""How a Mastodon server reads a text: what is a link, a mention or a hashtag, and how long it counts it to be.

A link counts as 23 characters whatever its length, and of a full mention only the name counts. All else is counted as
a person would: an emoji or a letter with its marks is one. Python has no such count, so the common rules of Unicode's
text segmentation (UAX 29) are here. Where a script has rarer rules, this counts more rather than fewer.
"""

from __future__ import annotations

import re
import unicodedata

LINK_CHARACTERS = 23  # https://docs.joinmastodon.org/user/posting/#links

_LINK = re.compile(r"https?://[^\s<>\"]+", re.IGNORECASE)
_AFTER_A_LINK = ".,;:!?'\"“”‘’»…)]}"
_CLOSING = {")": "(", "]": "[", "}": "{"}
_MENTION = re.compile(r"(?<![=/\w])@([a-z0-9_]+(?:[.-]+[a-z0-9_]+)*)(?:@\w+(?:[.-]+\w+)*)?", re.IGNORECASE | re.ASCII)

_JOINER = "\u200d"
_SKIN_TONES = ("\U0001f3fb", "\U0001f3ff")
_FLAG_LETTERS = ("\U0001f1e6", "\U0001f1ff")
_FLAG_TAGS = ("\U000e0020", "\U000e007f")
# Marks that stand beside their letter, and count for themselves all the same.
_ON_THEIR_OWN = frozenset(
    "\u102b\u102c\u1038\u1062\u1063\u1064\u1067\u1068\u1069\u106a\u106b\u106c\u106d\u1083\u1087\u1088\u1089\u108a"
    "\u108b\u108c\u108f\u109a\u109b\u109c\u1a61\u1a63\u1a64\uaa7b\uaa7d"
)
_LIKE_MARKS = frozenset(_JOINER + "\u200c\u0e33\u0eb3\uff9e\uff9f")


def characters(text: str, link_characters: int = LINK_CHARACTERS) -> int:
    """How long the server counts a text to be."""
    counted, end = [], 0
    for start, stop in _links(text):
        counted += [_without_domains(text[end:start]), "x" * link_characters]
        end = stop
    counted.append(_without_domains(text[end:]))
    return _as_a_person_counts("".join(counted))


def mentions(text: str) -> tuple[str, ...]:
    """Everyone a text names in the way that sends it to them."""
    parts, end = [], 0
    for start, stop in _links(text):
        parts.append(text[end:start])
        end = stop
    parts.append(text[end:])
    return tuple(dict.fromkeys(found[0] for part in parts for found in _MENTION.finditer(part)))


def hashtag(tag: str) -> str | None:
    """A tag as one word the server understands, or None when it has no letter, which a hashtag needs."""
    words = "".join(char if char.isalnum() or char == "_" or _is_mark(char) else " " for char in tag.replace("'", ""))
    joined = "".join(word[0].upper() + word[1:] for word in words.split()) if " " in words.strip() else words.strip()
    return f"#{joined}" if any(char.isalpha() for char in joined) else None


def _links(text: str) -> list[tuple[int, int]]:
    found = []
    for match in _LINK.finditer(text):
        link = match[0]
        while link and link[-1] in _AFTER_A_LINK:
            opening = _CLOSING.get(link[-1])
            if opening is not None and link.count(opening) >= link.count(link[-1]):
                break  # such as the bracket in `Moon_(satellite)`
            link = link[:-1]
        host = re.split(r"[/?#]", link.partition("://")[2], maxsplit=1)[0]
        if "." in host.strip("."):
            found.append((match.start(), match.start() + len(link)))
    return found


def _without_domains(text: str) -> str:
    return _MENTION.sub(lambda found: f"@{found[1]}", text)


def _as_a_person_counts(text: str) -> int:
    count = 0
    before = ""
    picture = False  # what is being counted began with an emoji
    half_a_flag = False  # two letters make one flag
    for char in unicodedata.normalize("NFC", text):
        flag = _FLAG_LETTERS[0] <= char <= _FLAG_LETTERS[1]
        if before == "\r" and char == "\n":
            goes_on = True
        elif not before or unicodedata.category(before) == "Cc":
            goes_on = False
        else:
            goes_on = (
                _is_mark(char) or (flag and half_a_flag) or (before == _JOINER and picture and _is_picture(char))
            )
        if not goes_on:
            count += 1
            picture = _is_picture(char)
        half_a_flag = flag and not (goes_on and half_a_flag)
        before = char
    return count


def _is_mark(char: str) -> bool:
    return (
        char in _LIKE_MARKS
        or (unicodedata.category(char) in ("Mn", "Me", "Mc") and char not in _ON_THEIR_OWN)
        or _SKIN_TONES[0] <= char <= _SKIN_TONES[1]
        or _FLAG_TAGS[0] <= char <= _FLAG_TAGS[1]
    )


def _is_picture(char: str) -> bool:
    return unicodedata.category(char) == "So" or char in "↔‼⁉"
