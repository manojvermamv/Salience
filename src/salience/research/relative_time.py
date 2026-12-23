"""When an article's words are only true at the time they were written: "this year", "on Monday", "recently".

Said later without its date, such a sentence means another year. So it is said with the month it is from, and not used
at all once that is another year's, or when nobody knows the date. In the six languages below; in any other, only the
age of an article can tell.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime

# What a year is divided into, as it stands after "this" or "last".
TIME_UNITS = {
    "en": r"(?:(?:fiscal|financial|calendar|school) )?(?:years?|months?|weeks?|weekends?|days?|quarters?|decades?"
    r"|century|half|morning|afternoon|evening|night|time|season|spring|summer|autumn|fall|winter"
    r"|january|february|march|april|may|june|july|august|september|october|november|december"
    r"|(?:mon|tues|wednes|thurs|fri|satur|sun)day)",
    "de": r"(?:(?:geschäfts|kalender|schul|halb|viertel|früh)?jahr(?:es|en|e|s|zehnts?|hunderts?)?|monat(?:s|es|en|e)?"
    r"|wochen?(?:ende)?|tag(?:es|en|e|s)?|quartals?|sommers?|winters?|herbst(?:es)?|frühlings?|abend|morgen|nacht"
    r"|januar|februar|märz|april|mai|juni|juli|august|september|oktober|november|dezember"
    r"|(?:mon|diens|donners|frei|sams|sonn)tag|mittwoch)",
    "fr": r"(?:an|ans|année?s?|mois|semaines?|week-end|jours?|trimestre|semestre|décennie|siècle|été|hiver|automne"
    r"|printemps|matin|soir|nuit|fois)",
    "es": r"(?:años?|mes|meses|semanas?|días?|trimestre|semestre|década|siglo|verano|invierno|otoño|primavera|noche"
    r"|tarde|vez|lunes|martes|miércoles|jueves|viernes|sábado|domingo)",
    "pt": r"(?:anos?|mês|meses|semanas?|dias?|trimestre|semestre|década|século|verão|inverno|outono|primavera|noite"
    r"|tarde|manhã|vez|(?:segunda|terça|quarta|quinta|sexta)(?:-feira)?|sábado|domingo)",
    "it": r"(?:ann[oi]|mes[ei]|settiman[ae]|giorn[oi]|trimestre|semestre|decennio|secolo|estate|inverno|autunno"
    r"|primavera|notte|sera|mattina|volta|lunedì|martedì|mercoledì|giovedì|venerdì|sabato|domenica)",
}

_SHAPES = {
    "en": (
        r"now|nowadays|currently|recent|recently|lately|presently|today|tonight|yesterday|tomorrow|soon|ago|upcoming"
        r"|so far|to date|these days|at present|at the moment|until now"
        r"|(?:mon|tues|wednes|thurs|fri|satur|sun)days?"
        r"|(?:this|last|past|next|coming|current|previous|following)(?: (?:few|several|couple of|\w+))? UNIT"
    ),
    "de": (
        r"jetzt|nun|heute|heutig\w*|gestern|gestrig\w*|(?-i:morgen)|derzeit\w*|aktuell\w*|zurzeit|momentan\w*"
        r"|gegenwärtig\w*|kürzlich|neulich|jüngst|vor kurzem|bald|bisher\w*|demnächst|inzwischen|heuer|zuletzt"
        r"|(?:mon|diens|donners|frei|sams|sonn)tags?|mittwochs?"
        r"|(?:dies|letzt|vergangen|vorig|kommend|nächst|laufend)e?[mnrs]?(?: \w+)? UNIT|vor (?:\w+ ){1,3}UNIT"
    ),
    "fr": (
        r"maintenant|aujourd'hui|hier|demain|actuel(?:le)?s?|actuellement|récemment|récente?s?|désormais|bientôt"
        r"|en ce moment|à ce jour|jusqu'(?:ici|à présent)|lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche"
        r"|(?:ce|cet|cette|ces) UNIT|UNIT (?:derni(?:er|ère)|prochaine?|passée?|en cours|précédente?)s?"
        r"|(?:derni(?:er|ère)|prochaine?)s?(?: \w+)? UNIT|il y a (?:\w+ ){1,3}UNIT"
    ),
    "es": (
        r"ahora|hoy|ayer|mañana|actual(?:es|mente)?|recientes?|recientemente|últimamente|hace poco|hasta la fecha"
        r"|próximamente|pronto|lunes|martes|miércoles|jueves|viernes|sábado|domingo"
        r"|est[eao]s?(?: \w+)? UNIT|UNIT (?:pasad[oa]|próxim[oa]|anterior|en curso|que viene)s?"
        r"|(?:pasad|próxim|últim)[oa]s?(?: \w+)? UNIT|hace (?:\w+ ){1,3}UNIT"
    ),
    "pt": (
        r"agora|hoje|ontem|amanhã|atual|atuais|atualmente|actualmente|recentes?|recentemente|ultimamente|até agora"
        r"|em breve|(?:segunda|terça|quarta|quinta|sexta)-feira|sábado|domingo"
        r"|[nd]?est[ea]s?(?: \w+)? UNIT|UNIT (?:passad[oa]|próxim[oa]|anterior|corrente|que vem)s?"
        r"|(?:passad|próxim|últim)[oa]s?(?: \w+)? UNIT|há (?:\w+ ){1,3}UNIT"
    ),
    "it": (
        r"(?<!')ora|adesso|oggi|ieri|domani|attual[ei]|attualmente|recent[ei]|recentemente|finora|prossimamente|presto"
        r"|lunedì|martedì|mercoledì|giovedì|venerdì|sabato|domenica"
        r"|quest(?:[oaei] |')(?:\w+ )?UNIT|UNIT (?:scors|passat|prossim|cors)[oaei]"
        r"|(?:scors|passat|prossim|ultim)[oaei](?: \w+)? UNIT|UNIT fa"
    ),
}
_RELATIVE = {
    language: re.compile(rf"(?<!\w)(?:{shape.replace('UNIT', TIME_UNITS[language])})(?!\w)", re.IGNORECASE)
    for language, shape in _SHAPES.items()
}
_MONTHS = {
    "en": "January February March April May June July August September October November December",
    "de": "Januar Februar März April Mai Juni Juli August September Oktober November Dezember",
    "fr": "janvier février mars avril mai juin juillet août septembre octobre novembre décembre",
    "es": "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre",
    "pt": "janeiro fevereiro março abril maio junho julho agosto setembro outubro novembro dezembro",
    "it": "gennaio febbraio marzo aprile maggio giugno luglio agosto settembre ottobre novembre dicembre",
}


def is_relative(sentence: str, language: str) -> bool:
    """Whether the sentence tells a time by the day it was written on."""
    shapes = _RELATIVE.get(_code(language))
    return shapes is not None and shapes.search(sentence.replace("’", "'")) is not None


def said_when(sentence: str, language: str, published: datetime | None, now: datetime) -> str | None:
    """The month that has to be said with the sentence, such as "March" or "March 2025"; empty when none has to be, and
    None when the sentence is not to be used, since its time would be taken for another."""
    now = now.astimezone(UTC)
    published = published.astimezone(UTC) if published else None
    if is_relative(sentence, language):
        if published is None or published.year != now.year:
            return None
        return "" if published.month >= now.month else _month(published, language)
    if published is None:
        return ""
    is_old = (now.year - published.year, now.month, now.day) > (1, published.month, published.day)
    if not is_old:
        return ""
    of = " de " if _code(language) in ("es", "pt") else " "
    return f"{_month(published, language)}{of}{published.year}"


def _month(date: datetime, language: str) -> str:
    return _MONTHS.get(_code(language), _MONTHS["en"]).split()[date.month - 1]


def _code(language: str) -> str:
    return re.split(r"[-_]", language)[0].lower() or "en"
