"""Takes a page of HTML apart, and finds which part of it is the article."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Literal

from salience.research.origins import source_line
from salience.research.page_notices import is_notice, reads_as_text

# Less is not an article.
FEWEST_CHARACTERS = 400
# Stands for a letter that could not be read.
BROKEN = "\ufffd"
_A_PARAGRAPH = 100
_FEW_HEADINGS = 3


@dataclass(slots=True)
class Element:
    tag: str
    parent: int
    # The nearest element, itself included, that starts a new line on the page.
    block: int
    # Not shown to a person at all.
    unseen: bool
    # Inside a link.
    link: bool
    # Its class or id says that it is something else than the article: "surely", "maybe" or "no".
    aside: Literal["no", "maybe", "surely"] = "no"
    is_body: bool = False


@dataclass(slots=True)
class Block:
    """One run of text on the page, up to the next line."""

    text: str
    element: int
    link_characters: int


_VOID = frozenset("area base br col embed hr img input link meta param source track wbr".split())
_INLINE = frozenset(
    "a abbr acronym b bdi bdo big button cite code data del dfn em font i ins kbd label mark output q s samp "
    "small span "
    "strike strong sub sup time tt u var".split()
)
_UNSEEN = frozenset(
    "audio canvas del iframe math noembed noframes noscript object option s script select strike style svg template "
    "textarea video".split()
)
_BESIDE = frozenset("aside dialog figcaption footer header menu nav".split())
# A <figure> with one of these is a picture with its caption. Without, it can be a part of the text.
_PICTURES = frozenset("canvas iframe img picture svg table video".split())
_HEADINGS = frozenset("h1 h2 h3 h4 h5 h6".split())
# An unclosed one of these ends where the next one begins, unless a new list or table has begun.
_ENDS_AT_NEXT = {
    "li": ({"li"}, {"ul", "ol", "menu"}),
    "dt": ({"dt", "dd"}, {"dl"}),
    "dd": ({"dt", "dd"}, {"dl"}),
    "td": ({"td", "th"}, {"tr", "table"}),
    "th": ({"td", "th"}, {"tr", "table"}),
    "tr": ({"tr"}, {"table"}),
}
_FURTHEST_SEARCH = 50

_HIDDEN_NAMES = re.compile(r"\b(?:sr-only|visually-?hidden|screen-reader(?:-text|-only)?)\b", re.IGNORECASE)
_HIDDEN_STYLE = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden", re.IGNORECASE)
_SURELY_ASIDE = frozenset("comment comments disqus cookie cookies consent gdpr newsletter newsletters".split())
_MAYBE_ASIDE = frozenset(
    "ad ads advert advertisement advertising adslot sponsor sponsored promo promos promotion related recommended "
    "recommendations recirc recirculation outbrain taboola trending popular share sharing social sidebar breadcrumb "
    "breadcrumbs menu nav navigation navbar footer caption credit credits byline modal popup overlay banner toolbar "
    "subscribe subscription subscriptions signup tweet twitter instagram copyright".split()
)

_LINE_BREAK = "\x1f"
_RAISED = str.maketrans("0123456789+-−–", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁻⁻")
# Never shown: control characters, soft hyphen, zero-width space, word joiner, byte order mark, half characters, those
# that turn the direction of what follows, and tags, which can hide a whole message.
_NOT_SHOWN = re.compile(
    "[\x00-\x08\x0e-\x1f\x7f\x80-\x84\x86-\x9f\u00ad\u200b\u2060\ufeff\ud800-\udfff"
    "\u202a-\u202e\u2066-\u2069\U000e0000-\U000e007f]"
)


class PageParser(HTMLParser):
    """Collects a page's runs of text and where each stands. It forgives what browsers forgive."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.elements = [Element("html", 0, 0, False, False)]
        self.blocks: list[Block] = []
        self.named: list[tuple[str, str]] = []
        self.data: list[str] = []
        self.title = ""
        self._open = [0]
        self._open_tags: Counter[str] = Counter()
        self._text: list[str] = []
        self._link_characters = 0
        self._data_script: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = {name: value or "" for name, value in reversed(attrs)}
        if tag == "br":
            self._text.append(_LINE_BREAK)
        elif tag == "meta":
            name = attributes.get("property") or attributes.get("name") or attributes.get("itemprop") or ""
            self.named.append((name.lower(), attributes.get("content", "")))
        if tag == "hr":
            self._end_block()
        if tag in _PICTURES and self._open_tags["figure"]:
            self._mark_picture()
        if tag in _VOID:
            return
        # Elements of a page's own making are inline unless its style says otherwise.
        inline = tag in _INLINE or "-" in tag
        if not inline:
            self._end_block()
            if self._open_tags["p"]:
                self._close("p")
        if tag == "a" and self._open_tags["a"]:
            self._close_inline("a")
        if tag in _ENDS_AT_NEXT:
            self._close_previous(*_ENDS_AT_NEXT[tag])
        self._add(tag, attributes, inline=inline)
        if tag == "script" and "ld+json" in attributes.get("type", "").lower():
            self._data_script = []
        elif tag == "q":
            self.handle_data("“")
        elif tag == "time" and "datepublished" in attributes.get("itemprop", "").lower():
            # Any other time can be today's, or another story's.
            self.named.append(("datepublished", attributes.get("datetime", "")))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        # In HTML "<div/>" is an opening tag.
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        inline = tag in _INLINE or "-" in tag
        if not inline:
            self._end_block()
        if tag == "script" and self._data_script is not None:
            self.data.append("".join(self._data_script))
            self._data_script = None
        if not self._open_tags[tag]:
            return
        if tag == "q":
            self.handle_data("”")
        if inline:
            self._close_inline(tag)
        else:
            self._close(tag)

    def handle_data(self, data: str) -> None:
        if self._data_script is not None:
            self._data_script.append(data)
            return
        element = self.elements[self._open[-1]]
        if element.unseen:
            return
        if element.tag == "title":
            self.title += data
            return
        text = _NOT_SHOWN.sub("", data)
        if self._open_tags["sup"]:
            if element.link:
                # The number of a footnote.
                return
            # "5 m2" and "10 to the 6th" must not become other numbers.
            is_number = any(map(str.isdigit, text)) and all(ord(sign) in _RAISED for sign in text.strip())
            text = text.translate(_RAISED) if is_number else "™" if text.strip() == "TM" else text
        self._text.append(text)
        if element.link:
            self._link_characters += len(text.strip())

    def close(self) -> None:
        super().close()
        self._end_block()

    def _add(self, tag: str, attributes: dict[str, str], *, inline: bool) -> None:
        number = len(self.elements)
        parent = self.elements[self._open[-1]]
        element = Element(
            tag=tag,
            parent=self._open[-1],
            block=parent.block if inline else number,
            unseen=parent.unseen or (tag in _UNSEEN) or _is_hidden(attributes),
            link=parent.link or (tag == "a" and "href" in attributes),
            is_body="articlebody" in attributes.get("itemprop", "").lower(),
        )
        in_a_sentence = inline and (tag in _INLINE or self._open_tags["p"] > 0)
        # A word of a sentence is never left out for its class: the sentence would say something else.
        if not in_a_sentence and tag not in ("html", "body", "main"):
            element.aside = _is_aside(tag, attributes)
        if (tag == "button" and not self._open_tags["p"]) or (tag == "dialog" and "open" not in attributes):
            element.unseen = True
        self.elements.append(element)
        self._open.append(number)
        self._open_tags[tag] += 1

    def _pop(self) -> str:
        tag = self.elements[self._open.pop()].tag
        self._open_tags[tag] -= 1
        return tag

    def _close(self, tag: str) -> None:
        while self._pop() != tag:
            pass

    def _close_inline(self, tag: str) -> None:
        """Closes the element unless a line of the page has begun inside it."""
        for depth, number in enumerate(reversed(self._open[-_FURTHEST_SEARCH:])):
            element = self.elements[number]
            if element.tag == tag:
                for _ in range(depth + 1):
                    self._pop()
                return
            if element.block == number:
                return

    def _close_previous(self, same: set[str], limits: set[str]) -> None:
        for depth, number in enumerate(reversed(self._open[-_FURTHEST_SEARCH:])):
            tag = self.elements[number].tag
            if tag in limits:
                return
            if tag in same:
                for _ in range(depth + 1):
                    self._pop()
                return

    def _mark_picture(self) -> None:
        for number in reversed(self._open[-_FURTHEST_SEARCH:]):
            if self.elements[number].tag == "figure":
                self.elements[number].aside = "surely"
                return

    def _end_block(self) -> None:
        if not self._text:
            return
        whole = "".join(self._text)
        parts = [tidy(part) for part in re.split(rf"{_LINE_BREAK}\s*{_LINE_BREAK}", whole)]
        element = self.elements[self._open[-1]].block
        # Links are counted for the whole run. Its parts share them by their length.
        length = max(1, sum(map(len, parts)))
        for part in parts:
            if part:
                self.blocks.append(Block(part, element, round(self._link_characters * len(part) / length)))
        self._text = []
        self._link_characters = 0


def tidy(text: str) -> str:
    """The text with one plain space for every kind and number of spaces, and without what a page does not show."""
    return " ".join(_NOT_SHOWN.sub("", text.replace(_LINE_BREAK, " ")).split())


def _is_hidden(attributes: dict[str, str]) -> bool:
    return (
        "hidden" in attributes
        or attributes.get("aria-hidden", "").lower() == "true"
        or _HIDDEN_STYLE.search(attributes.get("style", "")) is not None
        or _HIDDEN_NAMES.search(attributes.get("class", "")) is not None
    )


def _is_aside(tag: str, attributes: dict[str, str]) -> Literal["no", "maybe", "surely"]:
    names = f"{attributes.get('class', '')} {attributes.get('id', '')}"[:1000]
    words = {word.lower() for word in re.findall(r"[A-Z]?[a-z]+|[A-Z]+", names)}
    if tag == "article":
        # Its class often lists the story's own subjects.
        return "surely" if words & {"comment", "comments"} else "no"
    if words & _SURELY_ASIDE:
        return "surely"
    return "maybe" if words & _MAYBE_ASIDE or tag == "form" else "no"


class Layout:
    """Which parts of a page hold how much text, and which of them are not the article."""

    def __init__(self, parser: PageParser) -> None:
        self.elements = parser.elements
        self.blocks = parser.blocks
        articles = sum(element.tag == "article" for element in self.elements)
        # The innermost <article> of each element, or 0. A single one may hold only the beginning of the story.
        self.home = [0] * len(self.elements)
        beside = [False] * len(self.elements)
        for number, element in enumerate(self.elements[1:], start=1):
            beside[number] = beside[element.parent] or element.tag in _BESIDE
            is_home = element.tag == "article" and articles > 1
            self.home[number] = number if is_home else self.home[element.parent]
        paragraphs = [block for block in self.blocks if not beside[block.element] and self._is_paragraph(block)]
        self.notices = [block for block in paragraphs if is_notice(block.text)]
        self.paragraphs = [block for block in paragraphs if not is_notice(block.text)]
        self.length = self._lengths()
        self.dropped = self._dropped(beside)
        self.notices = [block for block in self.notices if not self.dropped[block.element]]
        self.paragraphs = [block for block in self.paragraphs if not self.dropped[block.element]]
        self.length = self._lengths()

    def _is_paragraph(self, block: Block) -> bool:
        if self.elements[block.element].tag in _HEADINGS or block.link_characters * 2 > len(block.text):
            return False
        return reads_as_text(block.text)

    def _lengths(self) -> list[int]:
        """The characters of paragraphs inside each element."""
        length = [0] * len(self.elements)
        for block in self.paragraphs:
            length[block.element] += len(block.text)
        # An element always comes after the one it is in.
        for number in range(len(self.elements) - 1, 0, -1):
            length[self.elements[number].parent] += length[number]
        return length

    def _dropped(self, beside: list[bool]) -> list[bool]:
        """Elements that are not the article by their name, unless what they hold says otherwise."""
        own = self._own_length()
        holds_story = [False] * len(self.elements)
        for number in range(len(self.elements) - 1, 0, -1):
            element = self.elements[number]
            holds_story[number] |= element.aside == "no" and (
                element.tag in ("h1", "main")
                or element.is_body
                or (element.tag == "article" and (own[number] or self.length[number]) >= FEWEST_CHARACTERS)
            )
            holds_story[element.parent] |= holds_story[number]
        dropped = list(beside)
        for number, element in enumerate(self.elements[1:], start=1):
            is_aside = element.aside == "surely" or (
                # "Share" or "banner" around most of a story's text is around the story.
                element.aside == "maybe" and self.length[number] * 2 <= own[self.home[number]]
            )
            is_story = holds_story[number] and self.length[number] >= FEWEST_CHARACTERS
            dropped[number] |= dropped[element.parent] or (is_aside and not is_story)
        return dropped

    def _own_length(self) -> Counter[int]:
        """The characters of each <article> without the ones inside it."""
        own: Counter[int] = Counter()
        for block in self.paragraphs:
            own[self.home[block.element]] += len(block.text)
        return own

    def story(self) -> int | None:
        """The element that holds the article, or None."""
        for number, element in enumerate(self.elements):
            if element.is_body and self.length[number] >= FEWEST_CHARACTERS:
                return number
        own = self._own_length()
        for number in sorted(own):
            # The first: some pages go on with other stories.
            if number and own[number] >= FEWEST_CHARACTERS:
                return number
        start = 0
        for number, element in enumerate(self.elements):
            is_story = element.tag == "article" and not self.home[number] and self.length[number] * 2 > self.length[0]
            if is_story and self.length[number] >= FEWEST_CHARACTERS:
                return number
            if element.tag == "main" and not start and self.length[number] >= FEWEST_CHARACTERS:
                start = number
        return self._smallest_with_most(start)

    def _smallest_with_most(self, start: int) -> int | None:
        """The smallest element that has most of the text, going down from `start`.

        It stops at one that has paragraphs of its own beside its parts: they are often how the story begins.
        """
        if self.length[start] < FEWEST_CHARACTERS:
            return None
        beside_parts = [0] * len(self.elements)
        for block in self.paragraphs:
            beside_parts[block.element] += len(block.text)
            beside_parts[self._around(block.element)] += len(block.text)
        found = start
        # An element always comes after the one it is in, so one pass goes all the way down.
        for number in range(start + 1, len(self.elements)):
            if beside_parts[found] >= _A_PARAGRAPH:
                break
            is_part = self.elements[number].block == number and self._around(number) == found
            if is_part and self.length[number] * 3 > self.length[found] * 2:
                found = number
        return found

    def _around(self, number: int) -> int:
        """The nearest element around this one that starts a new line."""
        return self.elements[self.elements[number].parent].block

    def of_story(self, story: int, blocks: Sequence[Block]) -> list[Block]:
        """The blocks that belong to the story. One that is there twice, for small and large screens, is taken once."""
        inside = self._inside(story)
        found: dict[str, Block] = {}
        for block in blocks:
            if inside[block.element] and BROKEN not in block.text and not source_line(block.text):
                found.setdefault(block.text, block)
        return list(found.values())

    def headings_in(self, story: int) -> int:
        """How many headings the story has; a few are never counted, as they say nothing."""
        inside = self._inside(story)
        headings = sum(
            inside[block.element] and not self.dropped[block.element] and self.elements[block.element].tag in _HEADINGS
            for block in self.blocks
        )
        return headings if headings > _FEW_HEADINGS else 0

    def _inside(self, story: int) -> list[bool]:
        """Which elements belong to the story, without other stories inside it."""
        inside = [False] * len(self.elements)
        inside[story] = True
        for number in range(story + 1, len(self.elements)):
            inside[number] = inside[self.elements[number].parent]
        return [is_in and self.home[number] == self.home[story] for number, is_in in enumerate(inside)]


def within(elements: Sequence[Element], tags: set[str]) -> list[bool]:
    """Which elements are one of the tags or inside one."""
    found: list[bool] = []
    for element in elements:
        found.append(element.tag in tags or (bool(found) and found[element.parent]))
    return found
