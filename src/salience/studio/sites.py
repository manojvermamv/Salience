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
# These say nothing of who writes there, on any site that is written by one house.
_SAYS_NOTHING = frozenset("www m amp mobile news edition en".split())
# Houses that write all of their own parts, whatever stands before the name.
_ONE_HOUSE = frozenset(
    "indiatimes.com bbc.co.uk bbc.com reuters.com apnews.com nytimes.com washingtonpost.com theguardian.com "
    "ft.com bloomberg.com wsj.com cnbc.com npr.org spiegel.de zeit.de lemonde.fr elpais.com nasa.gov esa.int "
    "europa.eu who.int".split()
)
# Where anybody can write or keep files, by any part of the address: "robots.blogspot.co.uk" is not Blogspot's word.
_ANYBODY = frozenset(
    (
        # Blogs and newsletters
        "blogspot blogger wordpress wpcomstaging medium tumblr substack ghost typepad livejournal over-blog overblog "
        "canalblog skyrock hatenablog hatenadiary hateblo ameblo fc2 seesaa naver tistory daum egloos pixnet hashnode "
        "bearblog beehiiv buttondown mailchimp campaign-archive convertkit revue dreamwidth posterous blogs "
        # Pages and programs
        "google googleapis googleusercontent withgoogle appspot web firebaseapp github gitlab bitbucket codeberg "
        "sourceforge gitbook readthedocs netlify vercel pages workers cloudflare surge render onrender fly glitch "
        "replit repl herokuapp azurewebsites cloudapp windows amazonaws cloudfront digitaloceanspaces deno neocities "
        "geocities angelfire tripod altervista jimdo jimdofree jimdosite wixsite wix weebly squarespace webflow "
        "webnode ucoz strikingly carrd notion framer super site123 webador bravenet yolasite 000webhostapp "
        "infinityfreeapp freehostia tilda "
        # Shops, files and networks
        "myshopify shopify bigcartel etsy ecwid gumroad itch bandcamp dropbox dropboxusercontent box sharepoint "
        "onedrive live yandex scribd issuu slideshare zendesk freshdesk atlassian fandom wikia wikidot wikispaces "
        "forumotion proboards discourse reddit facebook linkedin youtube yahoo quora patreon mystrikingly teachable "
    ).split()
)
# Sold name by name, as if they were countries.
_SOLD = frozenset(
    "uk.com us.com eu.com de.com gb.com gb.net uk.net jp.net se.net br.com cn.com jpn.com ru.com sa.com za.com co.com "
    "in.net za.bz com.de eu.org us.org ae.org".split()
)
_ADDRESS = re.compile(r"(?<![\w@.-])(?:[a-z0-9-]+\.)+[a-z]{2,24}(?![\w.-]*\w)")


def site_of(address: str) -> str:
    """The name of a site, as short as it can be without naming somebody else: "bbc.co.uk" of "news.bbc.co.uk". Where
    it is not known who writes there, all of the address stays: a long name is a smaller fault than a wrong one."""
    bare = address.removeprefix("www.")
    host = bare if "." in bare else address
    labels = host.split(".")
    if _ANYBODY.intersection(labels) or ".".join(labels[-2:]) in _SOLD:
        return host
    for house in _ONE_HOUSE:
        if host.endswith(f".{house}"):
            return house
    own = len(registered_labels(host))
    # A short name before a country can be that of many: "nic.in" has the sites of all of India's offices.
    if own < 2 or (len(labels[-1]) == 2 and own == 2 and len(labels[-2]) <= 3):
        return host
    while len(labels) > own and labels[0] in _SAYS_NOTHING:
        labels = labels[1:]
    return ".".join(labels)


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
