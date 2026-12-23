"""Whether a statement says that somebody did wrong.

For a claim that does, three things hold wherever claims are used: it is never called confirmed, a goal that runs
unattended never uses it, and it is always said with who says it. A small judge can take an accusation for a fact, so
this bounds what a mistake there can do.

Blame is that a person, firm or group is said to have done something unlawful, dishonest, harmful or shameful, or to be
accused, investigated or punished for it. Prices, launches, forecasts, job cuts told as a plain fact and the dead of a
storm are ordinary news.
"""

from __future__ import annotations

import re
import unicodedata

from salience.research.claim_judge import ClaimJudge, ClaimJudgeUnavailable

# Only what nearly always means a wrong, or being called to account for one. The rest is for the judge to say, so a word
# with a harmless sense stays out: a robot charges, a show is stolen, a model finds attacks.
_WRONGS = {
    "en": r"""brib\w+|fraud(?!\ (?:detection|prevention|checks?|protection))\w*|defraud\w*|embezzl\w+|theft
        |thie(?:f|ves)|st(?:ole|olen|eals?|ealing)|rob(?:bed|bery)|money\ laundering|launder(?:ed|ing)
        |forger(?:s|y|ies)?|falsif\w+|extort\w*|blackmail\w*|murder\w*|rap(?:ed|ist)|molest\w*|assaulted|lied
        |perjur\w+|defam\w+|plagiari\w+|corruption|sued|lawsuits?|indict\w+|convict\w+|sentenced|prosecut\w+
        |charged\ with|accus\w+|alleg\w+|arrested|jailed|imprisoned|fined|guilty
        |den(?:y|ies|ied|ying)\ (?:that|having|any|all|the\ (?:claims?|charges?|allegations?|reports?)|(?!boarding)\w+ing\b)""",
    "de": r"""best[eo]chen|bestach\w*|bestechung\w*|bestechlich\w*|betrug\w*|betrüg\w*|betrogen
        |unterschl(?:agen|agung|ug)\w*|veruntreu\w*|gestohlen|diebst\w+|geraubt|geldwäsche|gefälscht\w*
        |erpress\w*|ermordet\w*|vergewaltig\w*|misshandel\w*|gelogen|belogen|korruption|korrupt\w*
        |verklagt\w*|angeklagt\w*|anklage|verurteilt\w*|beschuldig\w*|vorgeworfen|mutmaßlich\w*
        |festgenommen\w*|verhaftet\w*|geldstrafe\w*|bestreite[nt]|bestritt(?:en)?""",
    "fr": r"""pots?-de-vin|corrup\w+|corromp\w+|fraud(?:e|é|er|uleu\w+)|escro\w+|détournement\ de\ fonds
        |blanchiment|falsifi\w+|chantage|extor\w+|assassin\w*|viol(?:é|ée|eur)|agressé\w*|menti|mensonge\w*
        |accus\w+|inculp\w+|condamné\w*|poursuivie?s?\ (?:en\ justice|pour)|mise?\ en\ examen|soupçonné\w*
        |interpellé\w*|procureur\w*|ni(?:e|ent|é)\ (?:que|avoir|être|toute?)|démen(?:t|tent|ti)""",
    "es": r"""soborn\w+|corrup\w+|fraud(?:e|ulent\w+)|defraud\w+|estaf\w+|rob(?:ó|aron|ado|o)|malvers\w+
        |desfalc\w+|falsific\w+|chantaj\w+|extorsi\w+|asesin\w+|violador\w*|agredi\w+|minti\w+|acusad\w+
        |acus(?:a|ó|an|aron)|imputad\w+|condenad\w+|procesad[oa]s?\ por|detenid[oa]s?|querella\w*|fiscalía|n(?:iega|iegan|egó|egaron)\ (?:que|haber|toda|todas)|desm(?:iente|entido|intió)""",
    "it": r"""corrott\w+|corruzione|tangent[ei]|frod[ei]|truff\w+|rubat\w+|rub(?:ò|arono)
        |appropriazione\ indebita|riciclaggio|falsificat\w+|ricatt\w+|estorsion\w+|assassin\w+|stupr\w+
        |aggredit\w+|mentito|mentì|accus\w+|imputat\w+|condannat\w+|indagat\w+|arrestat\w+|querel\w+|procura|neg(?:a|ano|ò|ato)\ (?:che|di|ogni)|smenti(?:sce|to|ta)""",
    "pt": r"""suborn\w+|corrup\w+|propinas?|fraud(?:e|ulent\w+)|defraud\w+|burl(?:a|ou|ões)|roub(?:ou|aram|ado|o)
        |desfalqu\w+|falsific\w+|chantag\w+|extors\w+|assassin\w+|violador\w*|agredi\w+|mentiu|acusad\w+
        |acus(?:a|ou|am)|condenad\w+|arguid\w+|detid[oa]s?|ministério\ público|lavagem\ de\ dinheiro|neg(?:a|am|ou|aram)\ (?:que|ter|qualquer|todas)|desment(?:e|iu)""",
}
_NAMES_A_WRONG = {
    language: re.compile(rf"(?<!\w)(?:{words})(?!\w)", re.VERBOSE | re.IGNORECASE) for language, words in _WRONGS.items()
}
# Not seen on a page: soft hyphen, zero-width space, word joiner and byte order mark.
_UNSEEN = dict.fromkeys(map(ord, "\u00ad\u200b\u2060\ufeff"))


def names_a_wrong(statement: str, language: str) -> bool:
    """Whether a word in the statement nearly always means a wrong or being called to account for one.

    A yes is sure. A no is not: it says nothing about other words, or about a language that is not in the list.
    """
    wrongs = _NAMES_A_WRONG.get(re.split(r"[-_]", language)[0].casefold())
    text = " ".join(unicodedata.normalize("NFC", statement).translate(_UNSEEN).split())
    return wrongs is not None and wrongs.search(text) is not None


async def blames_someone(statement: str, language: str, judge: ClaimJudge) -> bool:
    """Whether the statement blames somebody, as far as anybody can tell. Only a clear no from the judge is a no."""
    if names_a_wrong(statement, language):
        return True
    try:
        return await judge.blame(statement, language) != "no"
    except ClaimJudgeUnavailable:
        return True
