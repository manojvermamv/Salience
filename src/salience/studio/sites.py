"""How a source is named that is only known by its address. Nobody says "electronics economictimes indiatimes com"."""

from __future__ import annotations

import re

from salience.research.origins import registered_labels

_THE_SITE = {
    "en": "the website {}",
    "de": "der Website {}",
    "fr": "le site {}",
    "es": "el sitio {}",
    "it": "il sito {}",
    "pt": "o site {}",
}
# Under these the part before belongs to somebody else than the site: "someone.substack.com" is not Substack's word.
_HOSTS_OTHERS = frozenset(
    "substack.com wordpress.com blogspot.com blogger.com tumblr.com medium.com ghost.io github.io gitlab.io "
    "wixsite.com weebly.com squarespace.com webflow.io notion.site beehiiv.com typepad.com livejournal.com "
    "hatenablog.com hashnode.dev readthedocs.io netlify.app vercel.app pages.dev workers.dev web.app firebaseapp.com "
    "herokuapp.com azurewebsites.net amazonaws.com cloudfront.net myshopify.com sites.google.com".split()
)
_ADDRESS = re.compile(r"(?<![\w@.-])(?:[a-z0-9-]+\.)+[a-z]{2,24}(?![\w.-]*\w)")


def site_of(address: str) -> str:
    """The site's own name out of its address: "bbc.co.uk" of "news.bbc.co.uk". It never names another company: where
    it cannot be told whose a name is, more of the address stays."""
    host = address.removeprefix("www.")
    labels = host.split(".")
    own = len(registered_labels(host))
    if own == 1:
        return host
    # A short part before a country can be that of many: "nic.in" has the sites of all of India's offices.
    is_shared = len(labels[-1]) == 2 and own == 2 and len(labels[-2]) <= 3
    if is_shared or ".".join(labels[-own:]) in _HOSTS_OTHERS or ".".join(labels[-3:]) in _HOSTS_OTHERS:
        own += 1
    return ".".join(labels[-own:])


def as_said(said_by: str, language: str) -> str:
    """The name of a source as a person would say it. One that is a name already stays as it is."""
    if _ADDRESS.fullmatch(said_by):
        plain = re.split(r"[-_]", language)[0].casefold()
        return _THE_SITE.get(plain, _THE_SITE["en"]).format(site_of(said_by))
    return _ADDRESS.sub(lambda match: site_of(match[0]), said_by)


def site_named(speaker: str) -> str:
    """The site in a name that `as_said` made of an address, or nothing."""
    for whole in _THE_SITE.values():
        before = whole.format("")
        if speaker.startswith(before) and _ADDRESS.fullmatch(speaker.removeprefix(before)):
            return speaker.removeprefix(before)
    return ""
