"""Whether an article says itself that it is a press release, or that somebody paid for it.

Only what the page says of itself counts: a wire's mark, a label over the text, or the address. That a story speaks of a
press release makes it none, and advertising that does not say so is not noticed.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Literal

from salience.research.origins import registered_labels
from salience.research.page_credit import names_a_release_wire
from salience.research.site_name import site_address

Promotion = Literal["", "release", "paid"]

_LINES_BEFORE = 12
_LINES_AFTER = 4
_LONGEST_LABEL = 160


def _whole(*shapes: str) -> re.Pattern[str]:
    return re.compile(rf"\W*(?:{'|'.join(shapes)})\W*", re.IGNORECASE)


_THING = r"(?:content|posts?|articles?|story|stories|features?|partnership|program)"
# A line of its own over the text. "Advertisement" alone is not one: it stands over the boxes of every free page.
_PAID = _whole(
    rf"sponsored(?: {_THING})?(?: (?:by|from) .{{1,80}})?",
    rf"(?:paid|promoted|branded|partner)[ -]{_THING}(?: (?:by|from) .{{1,80}})?|brand ?voice",
    r"advertorials?|(?:paid for|paid for and (?:posted|presented|produced)|presented and paid for) by .{1,80}",
    r"gesponsert(?:e[rsn]?)?(?: \w+)?(?: von .{1,80})?|bezahlte[rs]? (?:inhalt|beitrag|artikel)|sponsored post",
    r"publi-?r[ée]dactionnel|publi-?reportage|(?:contenu|article) (?:sponsorisé|partenaire)(?: par .{1,80})?",
    r"publirreportaje|(?:contenido|artículo) patrocinado(?: por .{1,80})?",
    r"publieditorial|informe publicitário|(?:conteúdo|artigo) patrocinado(?: por .{1,80})?",
    r"publiredazionale|(?:contenuto|articolo) sponsorizzato(?: da .{1,80})?",
)
# A sentence about the text, before or after it.
_PAID_SENTENCE = re.compile(
    rf"\W*(?:this|the (?:above|following)) (?:is an? )?(?:\w+ )?{_THING} (?:is|was|has been )?(?:\w+ )?"
    r"(?:sponsored|paid for|paid) (?:by|for)\b"
    rf"|\W*this is an? (?:sponsored|paid|promoted) {_THING}\b",
    re.IGNORECASE,
)
_RELEASE = _whole(
    r"(?:press|news|media) release(?: (?:by|from) .{1,80})?|news provided by(?: .{1,80})?",
    r"pressemitteilung|presseinformation|communiqué(?: de presse)?|(?:nota|comunicado) de prensa",
    r"(?:comunicado|nota) (?:de|à) imprensa|comunicato stampa",
)
_WIRES = frozenset(
    "prnewswire businesswire globenewswire einpresswire einnews accessnewswire accesswire newsfilecorp prweb".split()
)
_IN_ADDRESS: tuple[tuple[Promotion, re.Pattern[str]], ...] = (
    (
        "paid",
        re.compile(
            r"/(?:sponsored(?:-(?:content|posts?|articles?))?|paid-?(?:content|posts?)|advertorials?|brandvoice"
            r"|partner-?content|branded-?content)(?:/|$)",
            re.IGNORECASE,
        ),
    ),
    ("release", re.compile(r"/(?:(?:press|news)-?releases?|pressemitteilung(?:en)?)(?:/|$)", re.IGNORECASE)),
)


def promotion_of_page(
    paragraphs: Sequence[str],
    *,
    before: Sequence[str],
    among: Sequence[str],
    after: Sequence[str],
    authors: Sequence[str],
) -> Promotion:
    """What the page's lines say. `before`, `among` and `after` are those from before the first paragraph to after the
    last, as for `credit_of`."""
    # Between the paragraphs the same words stand over an advertisement.
    labels = [line for line in before[-_LINES_BEFORE:] if len(line) <= _LONGEST_LABEL]
    edges = [*labels, *paragraphs[:2], *paragraphs[-2:], *after[:_LINES_AFTER]]
    if any(map(_PAID.fullmatch, labels)) or any(map(_PAID_SENTENCE.match, edges)):
        return "paid"
    if any(map(_RELEASE.fullmatch, labels)):
        return "release"
    is_from_a_wire = names_a_release_wire(paragraphs, before=before, among=among, after=after, authors=authors)
    return "release" if is_from_a_wire else ""


def promotion_of_address(address: str) -> Promotion:
    host = site_address(address)
    if host and not _WIRES.isdisjoint(registered_labels(host)):
        return "release"
    path = re.split(r"[?#]", address, maxsplit=1)[0]
    return next((kind for kind, shape in _IN_ADDRESS if shape.search(path)), "")
