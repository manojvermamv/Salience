"""What a site is called when somebody says who made a claim.

A page can call itself anything, and a script says that name aloud. So its own name is used only when it says nothing
that the site's address does not: "Reuters" is Reuters on reuters.com alone, and no sentence passes for a name.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from salience.research.blame import names_a_wrong
from salience.research.origins import registered_labels

_LONGEST = 40
_LANGUAGES = ("en", "de", "fr", "es", "it", "pt")
# With an accent or in another script it cannot stand in an address as it is, and nothing is guessed.
_PLAIN_NAME = re.compile(r"[A-Za-z0-9 .,'’&!:()+/|–—-]+")


def name_to_say(called: str, address: str) -> str:
    """The name that the page gives itself, if its address bears it out; else the address without "www."."""
    try:
        host = (urlsplit(address).hostname or "").removeprefix("www.")
    except ValueError:
        return ""
    name = " ".join(called.split())
    if not name or len(name) > _LONGEST or not _PLAIN_NAME.fullmatch(name):
        return host
    # Only what the site had to register: anybody can put "reuters." before an address of his own.
    site, *ending = registered_labels(host)
    place = _letters("".join((site, *ending))).find(_letters(name))
    # Marks alone name nothing, and neither does ".com".
    is_borne_out = bool(_letters(name)) and 0 <= place < len(_letters(site))
    if not is_borne_out or any(names_a_wrong(name, language) for language in _LANGUAGES):
        return host
    return name


def _letters(text: str) -> str:
    return "".join(filter(str.isalnum, text.casefold()))
