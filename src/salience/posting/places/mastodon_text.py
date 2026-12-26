"""How a Mastodon server reads a text: what is a link, a mention or a hashtag, and how long it counts it to be.

A link counts as 23 characters whatever its length, and of a full mention only the name counts. All else is counted as
a person would: an emoji or a letter with its marks is one. Python has no such count, so the common rules of Unicode's
text segmentation (UAX 29) are here.

Versions 4.3 to 4.5 find links by one rule (config/initializers/twitter_regex.rb), and newer code by another (UTS 58).
They differ where a text has no spaces, as in Japanese. What both take for a link counts as one here. Where they
differ, or cannot be followed without a list of all top-level names, the longer count is taken: a post that is said to
be too long can be made shorter, but one that turns out too long after the owner's yes is lost.
"""

from __future__ import annotations

import re
import unicodedata
from html.parser import HTMLParser
from itertools import pairwise

LINK_CHARACTERS = 23  # https://docs.joinmastodon.org/user/posting/#links

_SCHEME = re.compile(r"https?://", re.IGNORECASE)
# Plain letters only. Both rules know others too, but not where such a name ends when words follow without a space.
_HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.){1,4}([a-z]{2,63})(?::(\d{1,5})(?!\d))?", re.IGNORECASE)
# Every name of two letters is taken for a country's. A link with a rarer ending than these counts in full.
_COMMON_ENDINGS = frozenset(
    "academy agency app art biz blog cloud com company design dev digital earth edu education films foundation "
    "gallery global gov info institute int international jobs life live media mil museum music name net network "
    "news online org page photo photography photos press pro science services shop show site social software "
    "solutions space store studio systems tech technology today travel tube university video website wiki work "
    "world xyz zone".split()
)
_SHORTEST_LINK = len("http://a.bc")
_WRITTEN_WITHOUT_SPACES = (
    "CJK UNIFIED IDEOGRAPH", "HIRAGANA LETTER", "KATAKANA LETTER", "HANGUL SYLLABLE", "THAI ", "LAO ", "KHMER ",
    "MYANMAR ",
)
_IN_A_PATH = frozenset("!*';:&=+$/%#-_.,~|@^。、，．！？：；")
_ENDS_A_PATH = frozenset("/#-_")
_BRACKETS = {")": "(", "]": "["}

_MENTION = re.compile(r"@([a-z0-9_]+(?:[.-]+[a-z0-9_]+)*)(?:@[a-z0-9_]+(?:[.-]+[a-z0-9_]+)*)?", re.IGNORECASE)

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
    """How long the server counts a text to be, or a little longer."""
    counted, end = [], 0
    for start, stop, length in sorted(_links(text, link_characters) + _mentions(text)):
        if start >= end:
            counted += [text[end:start], "x" * length]
            end = stop
    counted.append(text[end:])
    return _as_a_person_counts("".join(counted))


def may_name_someone(text: str) -> bool:
    """Whether the server could send the text to somebody it names, wherever the name stands, in a link too.

    By the server's own rule no name begins after a letter, a "/" or a "=", so an email address or the address of a
    channel is none. A name in letters it may not know, or after a wide "＠", is taken for one all the same.
    """
    return any(
        not (found.start() and (_is_wordy(text[found.start() - 1]) or text[found.start() - 1] in "/="))
        for found in re.finditer(r"[@＠]\w", text)
    )


def hashtag(tag: str) -> str | None:
    """A tag as one word the server understands, or None when it has no letter, which a hashtag needs."""
    words = "".join(char if char.isalnum() or char == "_" or _is_mark(char) else " " for char in tag.replace("'", ""))
    joined = "".join(word[0].upper() + word[1:] for word in words.split()) if " " in words.strip() else words.strip()
    return f"#{joined}" if any(char.isalpha() for char in joined) else None


def too_many_hashtags(text: str, name: str, most: int) -> tuple[str, ...]:
    """What to say when a text has more hashtags than a place allows, wherever in it they stand."""
    count = len(re.findall(r"(?<!\w)#\w", text))
    return (f"The text has {count} hashtags; {name} allows {most}.",) if count > most else ()


class _Plain(HTMLParser):
    """Only the words of a post's HTML. The parts of a link that a server hides for show are words too."""

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "br":
            self.parts.append("\n")
        elif tag in ("p", "li", "blockquote", "pre") and self.parts:
            self.parts.append("\n\n" if tag != "li" else "\n")

    def handle_data(self, data: str) -> None:
        if self.parts and self.parts[-1] == "\n":
            data = data.removeprefix("\n")  # a server may begin a new line in its HTML after the tag that says so
        self.parts.append(data)


def plain(html: str) -> str:
    """A post's HTML as the plain text its author wrote."""
    reader = _Plain()
    reader.feed(html)
    reader.close()
    return "".join(reader.parts).strip()


def _links(text: str, link_characters: int) -> list[tuple[int, int, int]]:
    """Where each link begins and ends, and how long it counts."""
    found: list[tuple[int, int, int]] = []
    schemes = [match.span() for match in _SCHEME.finditer(text)]
    for (start, after), (following, _) in pairwise([*schemes, (len(text), len(text))]):
        if found and start < found[-1][1]:
            continue
        host = _HOST.match(text, after, following)
        if host is None:
            name = re.compile(r"[^\s/?#<>\"]*").match(text, after, following)
            if name is not None and re.search(r"\w[.。]\w", name[0]):
                found.append((start, name.end(), _at_most(name.end() - start, _SHORTEST_LINK, link_characters)))
        elif _stands_apart(text, start) and _is_whole_host(text, host):
            found.append((start, _end_of_path(text, host.end()), link_characters))
        else:
            shortest = after - start + len(".".join(host[0].split(".")[:2]))
            found.append((start, host.end(), _at_most(host.end() - start, shortest, link_characters)))
    return found


def _at_most(length: int, shortest: int, link_characters: int) -> int:
    """The most that something counts which may be no link, or hold one that is at least so long."""
    return length + max(0, link_characters - shortest)


def _stands_apart(text: str, start: int) -> bool:
    """Whether what comes before a link lets it be one."""
    before = start
    while before > 0 and unicodedata.name(text[before - 1], "").startswith(_WRITTEN_WITHOUT_SPACES):
        before -= 1
    return before == 0 or not (_is_wordy(text[before - 1]) or text[before - 1] in "-./@＠$#＃")


def _is_whole_host(text: str, host: re.Match[str]) -> bool:
    after = text[host.end() : host.end() + 2]
    goes_on = bool(after) and (_is_wordy(after[0]) or after[0] in "@+-")
    another_label = len(after) == 2 and after[0] in ".。" and _is_wordy(after[1])
    port = host[2] is None or 1 <= int(host[2]) <= 65_535
    known = len(host[1]) == 2 or host[1].lower() in _COMMON_ENDINGS
    return port and known and not goes_on and not another_label


def _end_of_path(text: str, start: int) -> int:
    """Where the path and the query after a host end by both rules."""
    if text[start : start + 1] not in ("/", "?"):
        return start
    opened: list[int] = []
    query = False
    at = start
    while at < len(text):
        char = text[at]
        if char in "([" and len(opened) < 2:
            opened.append(at)
        elif char in _BRACKETS:
            if not opened or text[opened[-1]] != _BRACKETS[char] or opened[-1] == at - 1:
                break
            opened.pop()
        elif opened and char in "/#?=&":  # these begin a new part, in which the bracket cannot be closed
            break
        elif char == "?" and not query:
            if at > start and not _may_end(text[at - 1], query):
                break
            query = True
        elif not (char in _IN_A_PATH or char == "?" or _is_wordy(char)):
            break
        at += 1
    at = min([at, *opened])  # a bracket that is never closed is not part of the link
    query = query and "?" in text[start:at]
    while at > start and not _may_end(text[at - 1], query):
        at -= 1
    return at


def _may_end(char: str, query: bool) -> bool:
    return _is_wordy(char) or char in _ENDS_A_PATH or (char == ")" and not query)


def _mentions(text: str) -> list[tuple[int, int, int]]:
    """Where each mention begins and ends, and how long its name is."""
    found = []
    for match in _MENTION.finditer(text):
        before, after = text[: match.start()][-1:], text[match.end() :][:3]
        named = not (before and (_is_wordy(before) or before in "=/"))
        ended = not (after and (_is_wordy(after[0]) or after[0] in "@＠")) and after != "://"
        if named and ended:
            found.append((match.start(), match.end(), len(match[1]) + 1))
    return found


def _is_wordy(char: str) -> bool:
    """A letter, a digit, a mark or something like an underscore."""
    return char.isalnum() or unicodedata.category(char) in ("Mn", "Mc", "Me", "Pc")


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
