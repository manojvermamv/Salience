"""What a site is called when somebody says who made a claim.

A page can call itself anything, and a script says that name aloud. So its own name is used only when it is the one that
the site registered as its address: "Reuters" is Reuters on reuters.com alone, and no sentence passes for a name.
"""

from __future__ import annotations

import re

import httpx

from salience.research.blame import names_a_wrong
from salience.research.origins import registered_labels

_LONGEST = 40
_LANGUAGES = ("en", "de", "fr", "es", "it", "pt")
# With an accent or in another script it cannot stand in an address as it is, and nothing is guessed.
_PLAIN_NAME = re.compile(r"[A-Za-z0-9 .,'’&!:()+/|–—-]+")


def name_to_say(called: str, address: str) -> str:
    """The name that the page gives itself, if it is the one that the site registered; else `site_address`."""
    host = site_address(address)
    name = " ".join(called.split())
    if not name or len(name) > _LONGEST or not _PLAIN_NAME.fullmatch(name) or accuses(name):
        return host
    site, *ending = registered_labels(host)
    # What stands before a registered address belongs to somebody else: a blog is not the platform it is on.
    is_the_sites_own = host == ".".join((site, *ending))
    registered = {_letters(site), _letters("".join((site, *ending)))}
    if is_the_sites_own and _without_article(_letters(name)) in map(_without_article, registered):
        return name
    return host


def site_address(address: str) -> str:
    """The site's address without "www.", as it can be shown and said; empty when it has none."""
    try:
        # Letters of other scripts can look like plain ones, so they are given as the network has them: "xn--...".
        host = httpx.URL(address).raw_host.decode("ascii")
    except (httpx.InvalidURL, ValueError):
        return ""
    return host.rstrip(".").removeprefix("www.")


def plain_address(address: str) -> str:
    """The address with the letters its site's name really has."""
    try:
        url = httpx.URL(address)
        return address if url.host.isascii() else str(url)
    except (httpx.InvalidURL, ValueError):
        return address


def accuses(said: str) -> bool:
    """Whether a name or an address names a wrong, as "voltway-steals.com" does. In one word it is not noticed."""
    return any(names_a_wrong(said, language) for language in _LANGUAGES)


def _without_article(letters: str) -> str:
    return letters.removeprefix("the") or letters


def _letters(text: str) -> str:
    return "".join(filter(str.isalnum, text.casefold()))
