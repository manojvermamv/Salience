"""Whether a source says itself that a film or picture is of what a sentence speaks of.

An eye that sees a spacecraft cannot know which one it is. Its source does, and says so in the title. So where both name
the same thing, the source's word counts for what is shown. Everything else is still the eye's to say: harm, somebody's
lettering, and whether it is drawn.
"""

from __future__ import annotations

import re

NAMED = "named_by_its_source"  # the name of the check that says so
SOMETHING_REAL = "something real"  # how what an eye is asked then begins; to diagrams and drawings it says no
_WORD = re.compile(r"[^\W_]+(?:[-.][^\W_]+)*")
_OWNED = re.compile(r"['’]s\b")
# They stand in front of names, and say nothing of which thing it is.
_NO_NAMES = frozenset(
    "the a an this that these those its his her their our my in on at of for from with and but or as if when while after "
    "before since nasa esa jaxa jpl "
    # And these in front of amounts: "About 16" is no name.
    "about around nearly almost roughly over under some only just up every each all more most less fewer another between "
    "until by during through no".split()
)
# A day is no thing that a picture can be of: a title with "December 25" in it shows whatever happened on one.
_DAYS = frozenset(
    "monday tuesday wednesday thursday friday saturday sunday january february march april may june july august "
    "september october november december jan feb mar apr jun jul aug sep sept oct nov dec montag dienstag mittwoch "
    "donnerstag freitag samstag sonnabend sonntag januar februar märz mai juni juli oktober dezember".split()
)
_NOT_THE_THING = re.compile(
    r"\b(?:diagrams?|charts?|graphs?|graphics?|maps?|logos?|illustrat\w+|drawings?|sketch\w*|labels?|labell?ed|text|screenshots?"
    r"|infographics?|posters?|orbits?|trajector\w+|blueprints?|render\w*|animat\w+|cartoons?|model of)\b",
    re.IGNORECASE,
)


def names_in(text: str) -> tuple[str, ...]:
    """The names of two words or more in a sentence, such as "Europa Clipper": words with a capital that follow each
    other. A single one can be the first word of the sentence, or anything, and a date names a day and no thing."""
    found = dict[str, None]()
    for part in re.split(r"[^\w\s.'’-]|(?<=[a-z])\.\s", _OWNED.sub("", text)):
        run: list[str] = []
        for word in [*_WORD.findall(part), "."]:
            if word[0].isupper() or (run and word[0].isdigit()):
                run.append(word)
                continue
            while run and run[0].casefold() in _NO_NAMES:
                run.pop(0)
            if len(run) > 1 and not all(one[0].isdigit() or one.casefold() in _DAYS for one in run):
                found.setdefault(" ".join(run))
            run = []
    return tuple(found)


def real(name: str) -> str:
    """What an eye is asked about a film or picture whose source names what is spoken of. It cannot know which
    telescope this is, but it sees that a man at a microphone is none."""
    return f"{SOMETHING_REAL} that can be {name} itself"


def is_real(wanted: str) -> bool:
    """Whether an eye was asked in the words of `real`."""
    return wanted.startswith(SOMETHING_REAL)


def name_in(title: str, text: str) -> str | None:
    """The first name in the text that the title has too, word for word. None when the title says that it is a drawing."""
    if is_not_the_thing(title):
        return None
    has = f" {' '.join(_WORD.findall(_OWNED.sub('', title))).casefold()} "
    return next((name for name in names_in(text) if f" {name.casefold()} " in has), None)


def is_not_the_thing(shown: str) -> bool:
    """Whether what is seen, or a title, is a drawing or lettering about something and not the thing."""
    return _NOT_THE_THING.search(shown) is not None
