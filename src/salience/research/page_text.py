"""The text of the article on a page, and what the page says about it."""

from __future__ import annotations

import codecs
import json
import logging
import re
from collections import deque
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace

from salience.research.page_credit import credit_of
from salience.research.page_layout import FEWEST_CHARACTERS, Layout, within
from salience.research.page_notices import BLOCKED, NO_ARTICLE, PAID, is_house_note, is_notice, offers_more, why_nothing
from salience.research.page_parser import BROKEN, Element, PageParser, tidy
from salience.research.page_promotion import Promotion, promotion_of_page
from salience.research.proof import main_words

logger = logging.getLogger(__name__)

_MOST_CHARACTERS = 200_000
# A notice such as "subscribe to continue" is on many pages that show the whole article. Below this length the text
# beside it is taken for the first lines only.
_SURELY_WHOLE = 1500
# A list of other stories has a heading for every few lines.
_FEWEST_CHARACTERS_A_HEADING = 250

_FEWEST_HEADLINE_WORDS = 4
_SHARE_OF_HEADLINE = 0.25
_MOST_HOUSE_NOTES = 6
_MOST_LAST_LINES = 2

OTHER_STORY = "The page that opened is not the article with this headline."
_TOO_LONG = "The page is too long to be one article."
_UNKNOWN_LETTERS = "The page's text could not be read, because its character set is not clear."
_WRONG_KIND = "The address does not lead to a page of text."


@dataclass(frozen=True)
class Page:
    # The article's text, or empty with the reason why there is none.
    text: str = ""
    reason: str = ""
    credit: str = ""
    # Whether the page says itself that the article is a press release, or paid for.
    promotion: Promotion = ""
    # What the page says about itself; empty when it says nothing.
    title: str = ""
    publisher: str = ""
    published: str = ""


def read_page(body: bytes, content_type: str) -> Page:
    """As `_taken_apart`, but a page that is built to break it is one page not read, not the end of the run."""
    try:
        return _taken_apart(body, content_type)
    except Exception as fault:
        # The kind only: a fault's own words can hold the page's text.
        logger.warning("a page could not be taken apart: %s", type(fault).__name__)
        return Page(reason=NO_ARTICLE)


def _taken_apart(body: bytes, content_type: str) -> Page:
    kind = content_type.split(";", 1)[0].strip().lower()
    if kind not in ("text/html", "application/xhtml+xml", "text/plain"):
        return Page(reason=_WRONG_KIND)
    source = _decoded(body, content_type, is_html=kind != "text/plain")
    if source is None:
        return Page(reason=_UNKNOWN_LETTERS)
    if kind == "text/plain":
        parts = [tidy(part) for part in re.split(r"\n[^\S\n]*\n", source.replace("\r\n", "\n"))]
        shown = [part for part in parts if part]
        paragraphs = [part for part in shown if not is_notice(part) and BROKEN not in part]
        notices = [part for part in shown if is_notice(part)]
        text, reason = _whole_text(paragraphs, notices, notices, notices)
        if not text:
            return Page(reason=reason)
        page = _with_origin(Page(text=text), paragraphs, shown, ())
        return replace(page, promotion=_promotion_among(paragraphs, shown, ()))
    parser = PageParser()
    try:
        parser.feed(source)
        parser.close()
    except AssertionError:
        # How the parser of the standard library says that it does not understand a declaration.
        return Page(reason=NO_ARTICLE)
    return _article_of(parser)


def _article_of(parser: PageParser) -> Page:
    named = dict(reversed(parser.named))
    facts = _Facts(parser.data)
    about = Page(
        title=tidy(named.get("og:title", "") or parser.title),
        publisher=tidy(named.get("og:site_name", "") or facts.publisher),
        published=named.get("article:published_time", "")
        or facts.published
        or named.get("datepublished", ""),
    )
    layout = Layout(parser)
    # Menus often offer a login on pages that are free.
    in_menu = within(parser.elements, {"nav", "header", "footer"})
    shown = [block for block in parser.blocks if not in_menu[block.element]]
    story = layout.story()
    if story is None:
        return replace(about, reason=why_nothing([block.text for block in shown]))
    paragraphs = layout.of_story(story, layout.paragraphs)
    own = {id(block) for block in paragraphs}
    texts = _without_house_notes([block.text for block in paragraphs])
    notices = [block.text for block in layout.of_story(story, layout.notices)]
    outside = [block for block in shown if id(block) not in own]
    # A list of links offers other pages, not the rest of this one.
    offers = [block.text for block in outside if block.link_characters * 2 <= len(block.text)]
    text, reason = _whole_text(texts, notices, [block.text for block in outside], offers)
    if text and not has_headline(about.title, text):
        text, reason = "", OTHER_STORY
    if text and facts.is_paid:
        text, reason = "", PAID
    if text and len(text) < layout.headings_in(story) * _FEWEST_CHARACTERS_A_HEADING:
        text, reason = "", NO_ARTICLE
    if not text:
        return replace(about, reason=reason)
    # The name under a picture is the photographer's agency, not the text's.
    in_picture = within(parser.elements, {"figure", "figcaption"})
    lines = [block for block in parser.blocks if id(block) in own or not in_picture[block.element]]
    authors = (*facts.authors, tidy(named.get("author", "")))
    page = _with_origin(replace(about, text=text), texts, [block.text for block in lines], authors)
    # A site's menu can offer "Press releases" and "Partner content" over every article.
    of_the_site = _of_the_site(parser.elements)
    is_link_in_a_list = within(parser.elements, {"ul", "ol", "menu"})
    said = [
        block.text for block in lines
        if id(block) in own
        or not (of_the_site[block.element] or (is_link_in_a_list[block.element] and block.link_characters))
    ]
    page = replace(page, promotion=_promotion_among(texts, said, authors))
    return replace(page, promotion="paid") if facts.is_advertising else page


def _of_the_site(elements: Sequence[Element]) -> list[bool]:
    """Which elements are in the page's menu, header or footer. An article can have a header of its own, where its label
    stands."""
    in_article = within(elements, {"article", "main"})
    found: list[bool] = []
    for element in elements:
        is_frame = element.tag in ("header", "footer") and not (found and in_article[element.parent])
        found.append(element.tag == "nav" or is_frame or (bool(found) and found[element.parent]))
    return found


def _with_origin(page: Page, paragraphs: Sequence[str], lines: Sequence[str], authors: Sequence[str]) -> Page:
    """The page with whom it credits."""
    before, among, after = _around(paragraphs, lines)
    return replace(page, credit=credit_of(paragraphs, before=before, among=among, after=after, authors=authors))


def _promotion_among(paragraphs: Sequence[str], lines: Sequence[str], authors: Sequence[str]) -> Promotion:
    before, among, after = _around(paragraphs, lines)
    return promotion_of_page(paragraphs, before=before, among=among, after=after, authors=authors)


def _around(paragraphs: Sequence[str], lines: Sequence[str]) -> tuple[Sequence[str], Sequence[str], Sequence[str]]:
    """The lines before the article's first paragraph, from there to its last, and after it."""
    first = lines.index(paragraphs[0])
    last = max(first, len(lines) - 1 - lines[::-1].index(paragraphs[-1]))
    return lines[:first], lines[first : last + 1], lines[last + 1 :]


def has_headline(title: str, text: str) -> bool:
    """Whether the text is about what its headline says. A page that asks for something first can keep the headline, but
    what it asks speaks of something else, in any language."""
    # Most titles name the site after a bar or a dash.
    headline = max(re.split(r"\s[|–—-]\s", title), key=len)
    wanted = main_words(headline)
    found = wanted & main_words(" ".join(part for part in text.split("\n\n") if tidy(part).rstrip(".") not in title))
    return len(wanted) < _FEWEST_HEADLINE_WORDS or len(found) >= len(wanted) * _SHARE_OF_HEADLINE


def _without_house_notes(paragraphs: Sequence[str]) -> list[str]:
    first_at_the_end = max(1, len(paragraphs) - _MOST_HOUSE_NOTES)
    return [text for number, text in enumerate(paragraphs) if number < first_at_the_end or not is_house_note(text)]


def _whole_text(
    paragraphs: Sequence[str], notices: Sequence[str], outside: Sequence[str], offers: Sequence[str]
) -> tuple[str, str]:
    """The paragraphs as one text, or nothing and the reason when they are not a whole article.

    `outside` are the other lines that the page shows, `offers` those of them that may offer the rest of the text.
    """
    text = "\n\n".join(paragraphs)
    if len(text) > _MOST_CHARACTERS:
        return "", _TOO_LONG
    shown = (*paragraphs, *outside)
    # Not every line of a notice looks like one.
    if len(text) < max(FEWEST_CHARACTERS, sum(map(len, notices))):
        return "", why_nothing(shown)
    if len(text) < _SURELY_WHOLE:
        reason = why_nothing(shown)
        if reason in (BLOCKED, PAID):
            return "", reason
        if offers_more(offers, paragraphs[-_MOST_LAST_LINES:]):
            return "", PAID
    return text, ""


class _Facts:
    """What the page's own data for programs (JSON-LD) says about its article."""

    def __init__(self, scripts: Sequence[str]) -> None:
        self.publisher = ""
        self.published = ""
        self.authors: tuple[str, ...] = ()
        # The reader has to pay for it.
        self.is_paid = False
        # Somebody paid for its being there.
        self.is_advertising = False
        for item in _items(scripts):
            kinds = item.get("@type")
            names = kinds if isinstance(kinds, list) else [kinds]
            if not any(isinstance(name, str) and name.endswith(("Article", "BlogPosting")) for name in names):
                continue
            self.is_advertising |= "AdvertiserContentArticle" in names
            self.publisher = self.publisher or next(iter(_names(item.get("publisher"))), "")
            published = item.get("datePublished")
            self.published = self.published or (published if isinstance(published, str) else "")
            self.authors = self.authors or tuple(_names(item.get("author")))
            self.is_paid |= str(item.get("isAccessibleForFree", True)).strip().lower() == "false"


def _items(scripts: Sequence[str]) -> Iterator[dict[str, object]]:
    for script in scripts:
        try:
            waiting: deque[object] = deque([json.loads(script)])
        except (ValueError, RecursionError):
            continue
        while waiting:
            value = waiting.popleft()
            if isinstance(value, dict):
                yield value
                waiting.append(value.get("@graph"))
                waiting.append(value.get("mainEntity"))
            elif isinstance(value, list):
                waiting.extend(value)


def _names(value: object) -> list[str]:
    values = value if isinstance(value, list) else [value]
    names = [one.get("name") if isinstance(one, dict) else one for one in values]
    return [tidy(name) for name in names if isinstance(name, str)]


# --- The letters of a page -------------------------------------------------------------------------------------------

_MARKS = (
    (codecs.BOM_UTF8, "utf-8"), (codecs.BOM_UTF32_LE, "utf-32-le"), (codecs.BOM_UTF32_BE, "utf-32-be"),
    (codecs.BOM_UTF16_LE, "utf-16-le"), (codecs.BOM_UTF16_BE, "utf-16-be"),
)  # fmt: skip
_CHARSET = re.compile(rb"<meta[^>]{0,200}?charset\s*=\s*[\"']?\s*([\w.:-]{1,40})", re.IGNORECASE)
_CHARSET_WITHIN = 4096
# Browsers read these names as the larger set that pages really use.
_LARGER_SETS = {
    "ascii": "cp1252", "iso8859-1": "cp1252", "iso8859-9": "cp1254", "gb2312": "gb18030", "gbk": "gb18030",
    "shift_jis": "cp932", "euc_kr": "cp949", "big5": "big5hkscs",
}  # fmt: skip
# Python also calls things a character set that no page is written in, and some of them are slow.
_LETTER_SETS = tuple("utf-8 utf-16 utf-32 iso cp koi8 mac gb big5 shift_jis euc johab hz tis".split())
# Text of single bytes below 128 in these is also valid UTF-8, but means something else.
_NOT_LIKE_UTF_8 = ("utf-16", "utf-32", "iso2022", "hz")
_CHARACTERS_A_FAULT = 500


def _decoded(body: bytes, content_type: str, *, is_html: bool) -> str | None:
    """The page as text, or None when it is not clear how its letters are written."""
    for mark, name in _MARKS:
        if body.startswith(mark):
            return _nearly_all(body[len(mark) :], name)
    declared = _character_set(content_type, body[:_CHARSET_WITHIN] if is_html else b"")
    if declared.startswith(_NOT_LIKE_UTF_8):
        return _nearly_all(body, declared)
    try:
        # Other sets do not give valid UTF-8 by chance, and servers often name the wrong one.
        return body.decode("utf-8")
    except UnicodeDecodeError:
        return _nearly_all(body, declared or "utf-8")


def _character_set(content_type: str, start: bytes) -> str:
    in_header = re.search(r"charset\s*=\s*[\"']?\s*([\w.:-]+)", content_type, re.IGNORECASE)
    in_page = _CHARSET.search(start)
    names = [in_header.group(1)] if in_header else []
    names += [in_page.group(1).decode("ascii", "ignore")] if in_page else []
    for name in names:
        try:
            known = codecs.lookup(name).name
        except (LookupError, ValueError):
            continue
        if known.startswith(_LETTER_SETS):
            return _LARGER_SETS.get(known, known)
    return ""


def _nearly_all(body: bytes, name: str) -> str | None:
    """The text, if at most a few letters are broken. A paragraph with one is left out later."""
    try:
        text = body.decode(name, "replace")
    except (LookupError, UnicodeError):
        return None
    faults = text.count(BROKEN)
    return text if faults * _CHARACTERS_A_FAULT <= len(text) else None
