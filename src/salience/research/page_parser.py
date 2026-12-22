"""Takes a page of HTML apart into its lines, each with the element it stands in.

Words that were not one sentence on the page must never become one: half a sentence can say the opposite of the whole.
So a line that begins while the one before it is unfinished is in doubt, and its first sentence is left out.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Literal

from salience.research.page_notices import ends_a_sentence, is_for_other_stories
from salience.research.proof import after_first_sentence, ends_in_a_short_form

# Stands for a letter or a word that could not be read. A paragraph with one is left out.
BROKEN = "\ufffd"


@dataclass(slots=True)
class Element:
    tag: str
    parent: int
    # The nearest element, itself included, that starts a new line on the page.
    block: int
    # Not shown to a person at all.
    unseen: bool
    # Shown, but kept from screen readers: an icon's name, or one of two forms of a number.
    unsure: bool
    # Inside a link.
    link: bool
    # Its class or id says that it is something else than the article: "surely", "maybe" or "no".
    aside: Literal["no", "maybe", "surely"] = "no"
    # Inside such an element, or one that stands beside the article.
    apart: bool = False
    is_body: bool = False


@dataclass(slots=True)
class Block:
    """One run of text on the page, up to the next line."""

    text: str
    element: int
    link_characters: int
    # Its first and last words are not in a link.
    has_own_ends: bool = False
    # It may be the second half of a sentence.
    in_doubt: bool = False


_VOID = frozenset("area base br col embed hr img input link meta param source track wbr".split())
_INLINE = frozenset(
    "a abbr acronym b bdi bdo big button cite code data del dfn em font i ins kbd label mark output q s samp "
    "small span strike strong sub sup time tt u var ruby rb nobr picture".split()
)
_UNSEEN = frozenset(
    "audio canvas del iframe math noembed noframes noscript object option rp rt s script select strike "
    "style svg template "
    "textarea video".split()
)
# In a paragraph they stand among the words. Elsewhere they part what is before from what is after.
_EMBEDDED = frozenset("audio canvas iframe object video".split())
BESIDE = frozenset("aside dialog figcaption footer header menu nav".split())
# A <figure> with one of these is a picture with its caption. Without, it can be a part of the text.
_PICTURES = frozenset("canvas iframe img picture table video".split())
HEADINGS = frozenset("h1 h2 h3 h4 h5 h6".split())
# An unclosed one of these ends where the next one begins, unless a new list or table has begun.
_ENDS_AT_NEXT = {
    "li": ({"li"}, {"ul", "ol", "menu"}),
    "dt": ({"dt", "dd"}, {"dl"}),
    "dd": ({"dt", "dd"}, {"dl"}),
    "td": ({"td", "th"}, {"tr", "table"}),
    "th": ({"td", "th"}, {"tr", "table"}),
    "tr": ({"tr"}, {"table"}),
}
FURTHEST_SEARCH = 50

_HIDDEN_NAMES = re.compile(r"\b(?:sr-only|visually-?hidden|screen-reader(?:-text|-only)?)\b", re.IGNORECASE)
_HIDDEN_STYLE = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden", re.IGNORECASE)
_SURELY_ASIDE = frozenset("comment comments disqus cookie cookies consent gdpr newsletter newsletters".split())
_MAYBE_ASIDE = frozenset(
    "ad ads advert advertisement advertising adslot sponsor sponsored promo promos promotion related "
    "recommended recommendation recommendations recirc recirculation outbrain taboola trending popular "
    "share sharing social sidebar breadcrumb breadcrumbs menu nav navigation navbar footer caption credit "
    "credits byline modal popup overlay banner toolbar subscribe subscription subscriptions signup tweet "
    "twitter instagram copyright teaser teasers discussion replies responses bio legend latest disclaimer "
    "legal privacy cmp poll regwall piano citation citations references bibliography".split()
)
# The same, where one word alone says too little: "story-body" is the story, "story-card" another one.
_MAYBE_ASIDE_TOGETHER = re.compile(
    r"\b(?:more-(?:stories|story|news|on|from|articles|posts)|most-(?:read|viewed|shared)|read-(?:more|next"
    r"|also)|up-next"
    r"|also-(?:read|like)|(?:story|article|news|post)-cards?|cards?-(?:list|grid)|inline-(?:story|article)|see-also"
    r"|further-reading|user-(?:posts|comments)|(?:may|might)-(?:also-)?like"
    r"|about-(?:the-)?authors?|author-(?:info|box|card|description)"
    r"|(?:image|img|photo|picture)-(?:description|desc|text|info))\b"
)

_LINE_BREAK = "\x1f"
_RAISED = str.maketrans("0123456789+-−–", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁻⁻")
# After one of these, or a comma, a sentence goes on, even in a new paragraph. In small letters only: "11 PM IST".
_GOES_ON = re.compile(
    r"(?:[,;–—(]|(?<![\w.])(?:an|and|are|as|because|but|by|for|from|if|is|not|of|or|than|that|the|to|was|were|with"
    r"|aber|dass|das|dem|den|der|die|ein|eine|einen|ist|mit|nicht|oder|und|von|weil|wenn|zu"
    r"|avec|dans|de|des|du|est|et|le|les|la|ou|par|pas|pour|que|qui|sur|un|une"
    r"|con|del|el|en|es|las|los|para|por|una|y|com|em|não|os|se|um|uma|che|di|il|non|per|è|é))$"
)
# Stands for every <p>: many pages put each in a box of its own.
_ANY_PARAGRAPH = -1
# Fewer are a label: "Sort by".
_FEWEST_WORDS_THAT_GO_ON = 3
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
        self.elements = [Element("html", 0, 0, False, False, False)]
        self.blocks: list[Block] = []
        self.named: list[tuple[str, str]] = []
        self.data: list[str] = []
        self.title = ""
        self._open = [0]
        self._open_tags: Counter[str] = Counter()
        self._text: list[str] = []
        self._link_characters = 0
        # Whether the first and the last words of the line are in a link.
        self._link_ends: list[bool] = []
        # A tag has come since the last words.
        self._after_tag = False
        # The elements whose last line did not end its sentence.
        self._unfinished: set[int] = set()
        # By element, a last line that ends in "U.S.": if more follows, it may be the first half of a sentence.
        self._maybe_cut: dict[int, Block] = {}
        # Where the last line stood, if it ended in the middle of a sentence: its element and the one around. Kept once
        # for the lines of the text and once for those that stand apart: an advertisement between the two halves does
        # not end the sentence.
        self._goes_on: dict[bool, set[int]] = {False: set(), True: set()}
        # Since the last words, an element of words has ended (1), and another has begun (2).
        self._seam = 0
        # A picture has come since the last words.
        self._after_picture = False
        self._data_script: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = {name: value or "" for name, value in reversed(attrs)}
        if tag == "br":
            self._text.append(_LINE_BREAK)
        elif tag == "meta":
            name = attributes.get("property") or attributes.get("name") or attributes.get("itemprop") or ""
            self.named.append((name.lower(), attributes.get("content", "")))
        if tag in _PICTURES and self._open_tags["figure"]:
            self._mark_picture()
        self._after_tag = True
        self._after_picture |= tag in ("img", "picture", "svg")
        if tag == "hr":
            self._end_line()
        if tag in _VOID:
            return
        is_unseen = tag in _UNSEEN or self.elements[self._open[-1]].unseen
        # A page's own elements can be lines or parts of one.
        inline = is_unseen or tag in _INLINE or "-" in tag
        if not inline or (not self._open_tags["p"] and ("-" in tag or tag in _EMBEDDED)):
            self._end_line()
        if not inline and self._open_tags["p"]:
            self._close_paragraph(is_next=tag == "p")
        if not is_unseen:
            if tag == "a" and self._open_tags["a"]:
                self._close_inline("a")
            if tag in _ENDS_AT_NEXT:
                self._close_previous(*_ENDS_AT_NEXT[tag])
        self._seam = 2 if inline and not is_unseen and self._seam else self._seam
        if tag == "math" and self._text:
            # It is seen, but not read.
            self._text.append(BROKEN)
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
        self._after_tag = True
        if tag == "script" and self._data_script is not None:
            self.data.append("".join(self._data_script))
            self._data_script = None
        inline = tag in _INLINE or tag in _UNSEEN or "-" in tag or self._is_open_unseen(tag)
        if not inline or (not self._open_tags["p"] and ("-" in tag or tag in _EMBEDDED)):
            self._end_line()
        if not self._open_tags[tag]:
            return
        if tag == "q":
            self.handle_data("”")
        self._seam = max(self._seam, int(inline and not self.elements[self._open[-1]].unseen))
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
        if element.unsure:
            # An arrow says nothing; a word may or may not be the sentence's.
            text = BROKEN if any(map(str.isalnum, text)) else ""
        if self._open_tags["sup"]:
            if element.link:
                # The number of a footnote.
                return
            # "5 m2" and "10 to the 6th" must not become other numbers.
            is_number = any(map(str.isdigit, text)) and all(ord(sign) in _RAISED for sign in text.strip())
            text = text.translate(_RAISED) if is_number else "™" if text.strip() == "TM" else text
        words = text.strip()
        if self._seam == 2 and not self._open_tags["p"] and words[:1].isupper() and self._ends_in_a_word():
            # Outside a paragraph, "<span>Not true</span> <span>Nvidia" can be two lines or one.
            self._text.append(BROKEN)
        if words:
            self._seam = 0
        if self._after_tag and text and self._text:
            before = self._text[-1][-1:]
            if self._after_picture and before.isalnum() and text[0].isalnum():
                self._text.append(" ")
            elif before in ".!?" and text[0].isupper():
                # "research.Acme": two parts of the page, which its style shows apart.
                self._text.append(_LINE_BREAK)
            elif before.islower() and text[0].isupper():
                # "trueNvidia": the style of the page parts them, and it is not known how.
                self._text.append(BROKEN)
        self._after_tag = self._after_picture = False
        self._text.append(text)
        if any(map(str.isalnum, text)):
            self._link_ends.append(element.link)
        if element.link:
            self._link_characters += len(text.strip())

    def _ends_in_a_word(self) -> bool:
        last = next((part.rstrip() for part in reversed(self._text) if part.strip()), "")
        return last[-1:].isalnum()

    def close(self) -> None:
        super().close()
        self._end_line()

    def _add(self, tag: str, attributes: dict[str, str], *, inline: bool) -> None:
        number = len(self.elements)
        parent = self.elements[self._open[-1]]
        element = Element(
            tag=tag,
            parent=self._open[-1],
            block=parent.block if inline else number,
            unseen=parent.unseen or (tag in _UNSEEN) or _is_hidden(attributes, inline=inline),
            unsure=parent.unsure or (inline and _is_kept_from_readers(attributes)),
            link=parent.link or (tag == "a" and "href" in attributes),
            is_body="articlebody" in attributes.get("itemprop", "").lower(),
        )
        in_a_sentence = inline and (tag in _INLINE or self._open_tags["p"] > 0)
        # A word of a sentence is never left out for its class: the sentence would say something else.
        if not in_a_sentence and not element.unseen and tag not in ("html", "body", "main"):
            element.aside = _is_aside(tag, attributes)
        element.apart = parent.apart or element.aside != "no" or tag in BESIDE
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

    def _close_paragraph(self, *, is_next: bool) -> None:
        """Ends a <p> that another element ends. What follows that element may go on with the paragraph's sentence."""
        paragraph = next(number for number in reversed(self._open) if self.elements[number].tag == "p")
        self._close("p")
        if paragraph in self._unfinished and not is_next:
            self._unfinished.add(self.elements[self._open[-1]].block)

    def _is_open_unseen(self, tag: str) -> bool:
        """Whether the element that this tag closes is not shown, as a paragraph inside a <template>."""
        if not self.elements[self._open[-1]].unseen:
            return False
        for number in reversed(self._open[-FURTHEST_SEARCH:]):
            if self.elements[number].tag == tag:
                return self.elements[number].unseen
        return False

    def _close_inline(self, tag: str) -> None:
        """Closes the element unless a line of the page has begun inside it."""
        for depth, number in enumerate(reversed(self._open[-FURTHEST_SEARCH:])):
            element = self.elements[number]
            if element.tag == tag:
                for _ in range(depth + 1):
                    self._pop()
                return
            if element.block == number:
                return

    def _close_previous(self, same: set[str], limits: set[str]) -> None:
        for depth, number in enumerate(reversed(self._open[-FURTHEST_SEARCH:])):
            tag = self.elements[number].tag
            if tag in limits:
                return
            if tag in same:
                for _ in range(depth + 1):
                    self._pop()
                return

    def _mark_picture(self) -> None:
        for number in reversed(self._open[-FURTHEST_SEARCH:]):
            if self.elements[number].tag == "figure":
                self.elements[number].aside = "surely"
                return

    def _end_line(self) -> None:
        """Keeps the words since the last line ended, as one or more lines of the element they stand in."""
        if not self._text:
            return
        element = self.elements[self._open[-1]].block
        # Links are counted for all the lines together. Each has its share by its length.
        length = max(1, sum(map(len, self._text)))
        ends = self._link_ends
        has_own_ends = bool(ends) and not ends[0] and not ends[-1]
        lines = re.split(rf"({_LINE_BREAK}(?:\s*{_LINE_BREAK})*)", "".join(self._text))
        for line, breaks in zip(lines[::2], [*lines[1::2], ""], strict=True):
            text = tidy(line)
            if text:
                self._keep(text, element, round(self._link_characters * len(line) / length), has_own_ends)
            if breaks.count(_LINE_BREAK) > 1:
                # An empty line is seen as the end of a paragraph.
                self._unfinished.discard(element)
                self._maybe_cut.pop(element, None)
        self._text, self._link_ends = [], []
        self._link_characters = 0

    def _keep(self, text: str, element: int, link_characters: int, has_own_ends: bool) -> None:
        apart = self.elements[element].apart
        around = self.elements[self.elements[element].parent].block
        is_paragraph = self.elements[element].tag == "p"
        place = {element, around} | ({_ANY_PARAGRAPH} if is_paragraph else set())
        in_doubt = element in self._unfinished or not place.isdisjoint(self._goes_on[apart])
        is_finished = ends_a_sentence(text)
        if cut := self._maybe_cut.pop(element, None):
            cut.in_doubt = True
        if is_finished:
            self._unfinished.discard(element)
        else:
            self._unfinished.add(element)
        if in_doubt and is_finished:
            rest = after_first_sentence(text)
            self.blocks.append(Block(text.removesuffix(rest).rstrip(), element, 0, in_doubt=True))
            text = rest
        if text:
            self.blocks.append(Block(text, element, link_characters, has_own_ends, in_doubt and not is_finished))
            if ends_in_a_short_form(text):
                self._maybe_cut[element] = self.blocks[-1]
        if is_finished or self.elements[element].tag in HEADINGS:
            self._goes_on[apart] = set()
        elif len(text.split()) >= _FEWEST_WORDS_THAT_GO_ON and _GOES_ON.search(text):
            self._goes_on[apart] = place


def tidy(text: str) -> str:
    """The text with one plain space for every kind and number of spaces, and without what a page does not show."""
    return " ".join(_NOT_SHOWN.sub("", text.replace(_LINE_BREAK, " ")).split())


def _is_kept_from_readers(attributes: dict[str, str]) -> bool:
    return attributes.get("aria-hidden", "").lower() == "true"


def _is_hidden(attributes: dict[str, str], *, inline: bool) -> bool:
    return (
        "hidden" in attributes
        or (_is_kept_from_readers(attributes) and not inline)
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
    is_maybe = (
        words & _MAYBE_ASIDE
        or tag == "form"
        or _MAYBE_ASIDE_TOGETHER.search("-".join(re.findall(r"[A-Z]?[a-z]+|[A-Z]+", names)).lower())
        or is_for_other_stories(attributes.get("aria-label", ""))
    )
    return "maybe" if is_maybe else "no"
