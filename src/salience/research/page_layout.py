"""Finds which part of a page is the article: what holds most of the text and is not something else by its name."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence

from salience.research.page_credit import source_line
from salience.research.page_notices import ends_a_sentence, is_for_other_stories, is_notice, reads_as_text
from salience.research.page_parser import BESIDE, BROKEN, FURTHEST_SEARCH, HEADINGS, Block, Element, PageParser

# Less is not an article.
FEWEST_CHARACTERS = 400
_A_PARAGRAPH = 100
_FEW_HEADINGS = 3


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
            beside[number] = beside[element.parent] or element.tag in BESIDE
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
        others = self._under_headings_for_others()
        self.paragraphs = [block for block in self.paragraphs if id(block) not in others]
        self.length = self._lengths()

    def _is_paragraph(self, block: Block) -> bool:
        tag = self.elements[block.element].tag
        if tag in HEADINGS or block.in_doubt:
            return False
        if block.link_characters * 2 > len(block.text):
            # A list of links, unless the link stands in the middle of a paragraph's sentence.
            return tag == "p" and block.has_own_ends and ends_a_sentence(block.text)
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

    def _under_headings_for_others(self) -> set[int]:
        """The blocks under headings such as "Related stories" or "Comments", by their id."""
        # The elements inside one have the numbers that follow it, up to this one.
        last = list(range(len(self.elements)))
        for number in range(len(self.elements) - 1, 0, -1):
            parent = self.elements[number].parent
            last[parent] = max(last[parent], last[number])
        found: set[int] = set()
        boxes: set[int] = set()
        whole = self._own_length()
        until_heading = 0
        for block in self.blocks:
            if self.elements[block.element].tag in HEADINGS:
                until_heading = 0
                if is_for_other_stories(block.text) and not self.dropped[block.element]:
                    box = self._box_of(block.element)
                    if self.length[box] * 2 > whole[self.home[box]]:
                        # The heading stands in the story itself.
                        until_heading = box
                    else:
                        boxes.add(box)
            elif until_heading <= block.element <= last[until_heading] and until_heading:
                found.add(id(block))
        in_box = [False] * len(self.elements)
        for number, element in enumerate(self.elements):
            in_box[number] = number in boxes or (number > 0 and in_box[element.parent])
        return found | {id(block) for block in self.blocks if in_box[block.element]}

    def _box_of(self, heading: int) -> int:
        """The nearest element around the heading that holds text."""
        box = self._around(heading)
        for _ in range(FURTHEST_SEARCH):
            if not box or self.length[box]:
                break
            box = self._around(box)
        return box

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

        It stops at one that has paragraphs of its own beside its parts, or text before the part with most: they are
        often how the story begins.
        """
        if self.length[start] < FEWEST_CHARACTERS:
            return None
        beside_parts = [0] * len(self.elements)
        for block in self.paragraphs:
            beside_parts[block.element] += len(block.text)
            beside_parts[self._around(block.element)] += len(block.text)
        # The characters of all paragraphs before each element.
        before = [0] * (len(self.elements) + 1)
        for block in self.paragraphs:
            before[block.element + 1] += len(block.text)
        for number in range(1, len(before)):
            before[number] += before[number - 1]
        found = start
        # An element always comes after the one it is in, so one pass goes all the way down.
        for number in range(start + 1, len(self.elements)):
            if beside_parts[found] >= _A_PARAGRAPH:
                break
            is_part = self.elements[number].block == number and self._around(number) == found
            is_part = is_part and before[number] - before[found] < _A_PARAGRAPH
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
            inside[block.element] and not self.dropped[block.element] and self.elements[block.element].tag in HEADINGS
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
