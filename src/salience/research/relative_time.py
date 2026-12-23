"""When an article's words are only true at the time they were written: "this year", "on Monday", "recently".

Said later without its date, such a sentence means another year. So it is said with the month it is from, and not used
at all once that is another year's, or when nobody knows the date. "Yesterday" is only true for days, and "last week"
for a week. In the six languages below; in any other, only the age of an article can tell.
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
        r"(?:\w+ )?(?:UNIT|hours?|minutes?) ago|now|nowadays|currently|recent|recently|lately"
        r"|presently|today|tonight|yesterday|tomorrow|soon|ago|upcoming"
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
# Which of these count in days, and which in weeks. They are looked for in what one of the shapes above found.
_IN_DAYS = re.compile(
    r"today|tonight|yesterday|tomorrow|(?<!these )\bdays?\b|hours?|minutes?|morning|afternoon|evening|night"
    r"|(?:mon|tues|wednes|thurs|fri|satur|sun)day"
    r"|heut|gest(?:ern|rig)|morgen|abend|nacht|\btag|(?:mon|diens|donners|frei|sams|sonn)tag|mittwoch"
    r"|aujourd'hui|\bhier\b|demain|\bjours?\b|matin|soir|nuit|lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche"
    r"|\bhoy\b|ayer|mañana|\bdías?\b|noche|tarde|lunes|martes|miércoles|jueves|viernes|sábado|domingo"
    r"|\bhoje\b|ontem|amanhã|\bdias?\b|noite|manhã|-feira"
    r"|\boggi\b|\bieri\b|domani|giorn[oi]|notte|\bsera\b|mattina"
    r"|lunedì|martedì|mercoledì|giovedì|venerdì|sabato|domenica",
    re.IGNORECASE,
)
_IN_WEEKS = re.compile(r"\bweek|woche|semaine|semana|settiman", re.IGNORECASE)
_MOST_DAYS = 2
_MOST_DAYS_OF_A_WEEK = 7

_MONTHS = {
    "en": "January February March April May June July August September October November December",
    "de": "Januar Februar März April Mai Juni Juli August September Oktober November Dezember",
    "fr": "janvier février mars avril mai juin juillet août septembre octobre novembre décembre",
    "es": "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre",
    "pt": "janeiro fevereiro março abril maio junho julho agosto setembro outubro novembro dezembro",
    "it": "gennaio febbraio marzo aprile maggio giugno luglio agosto settembre ottobre novembre dicembre",
}


# Months that are also names, or verbs at the beginning of a sentence.
_NAMES_TOO = {"en": "March April May June August Jan", "de": "April August"}
# What stands before a month and hardly before a name. After one of `_BEFORE_BOTH` a name can follow: "by April Jones".
_BEFORE_A_MONTH = {
    "en": "in since until till during early late mid last next this",
    "de": "im seit bis ab anfang ende mitte",
    "fr": "en depuis début fin mi dès",
    "es": "en desde hasta de",
    "pt": "em desde até de",
    "it": "in da a dal di",
}
_BEFORE_BOTH = {"en": "by from to before after through between the of and"}
_SHORT_MONTHS = {
    "en": "Jan Feb Mar Apr Jun Jul Aug Sep Sept Oct Nov Dec", "de": "Jan Feb Mär Apr Jun Jul Aug Sep Sept Okt Nov Dez",
    "fr": "janv févr avr juil sept oct nov déc", "es": "ene feb mar abr jun jul ago sept oct nov dic",
    "pt": "jan fev mar abr jun jul ago set out nov dez", "it": "gen feb mar apr mag giu lug ago set ott nov dic",
}  # fmt: skip


def _month_shape(language: str) -> re.Pattern[str]:
    """A month's name with the words around it that tell whether it is one, and its year if that is there."""
    names = _MONTHS[language].split()
    short = _SHORT_MONTHS[language].split()
    any_month = "|".join([*names, *_with_capitals(names), *short, *_with_capitals(short)])
    # "March 3 to May 5, 2025", "octubre de 2025": one year for all.
    joining = "and|or|to|through|until|of|und|bis|et|à|au|y|al?|del?|e|di"
    between = rf"(?:[\s,.–-]|\d{{1,2}}(?:st|nd|rd|th|er|º)?\b|(?:{joining}|{any_month})\b)*"
    no_day = r"(?!\d|[.,]\d| (?:million|billion|percent))"
    return re.compile(
        rf"(?:(?P<word>\w+)[\s-]+)?(?<!\w)(?P<month>{any_month})(?!\w)\.?"
        rf"(?={between}(?P<year>(?:19|20)\d\d)(?!\w))?(?=(?P<day>,? \d{{1,2}}{no_day})?)"
        r"(?=(?: (?P<next>\w+))?)"
    )


def _with_capitals(names: list[str]) -> list[str]:
    return [name.capitalize() for name in names if name[0].islower()]


_MONTH_SHAPES = {language: _month_shape(language) for language in _MONTHS}


def _names_a_month_alone(sentence: str, language: str) -> bool:
    """Whether there is a month without its year: "in October". Not "may" and "march" as verbs, or "April Jones"."""
    for found in _MONTH_SHAPES[language].finditer(sentence):
        if found["year"]:
            continue
        month, before, after = found["month"], (found["word"] or "").lower(), found["next"] or ""
        # "3 mars", "3. März", "3 de mayo" and "May 3".
        near = sentence[max(0, found.start("month") - 12) : found.start("month")]
        if found["day"] or re.search(r"(?<!\d)\d{1,2}(?:st|nd|rd|th|er|º|\.)? (?:de |of )?$", near):
            return True
        is_short = month.lower() in _SHORT_MONTHS[language].lower().split()
        if is_short and language not in ("en", "de"):
            # Without a day it is another word: "mar" is also the sea.
            continue
        if before in _BEFORE_A_MONTH[language].split():
            return True
        if is_short:
            continue
        if month in _NAMES_TOO.get(language, "").split():
            is_of_a_name = after[:1].isupper() or (found["word"] or "")[:1].isupper()
            if before in _BEFORE_BOTH.get(language, "").split() and not after[:1].isupper():
                return True
            if month != "May" and after[:1].islower() and not is_of_a_name:
                return True
            continue
        # In these languages a month has a small letter, and a name a capital.
        if language in ("en", "de") or month.islower():
            return True
    return False


def is_relative(sentence: str, language: str) -> bool:
    """Whether the sentence tells a time by the day it was written on."""
    language, sentence = _code(language), sentence.replace("’", "'")
    shapes = _RELATIVE.get(language)
    return shapes is not None and (shapes.search(sentence) is not None or _names_a_month_alone(sentence, language))


def _most_days(sentence: str, language: str) -> int | None:
    """How many days the words stay true, if they count in days or weeks."""
    shapes = _RELATIVE.get(_code(language))
    told = [found.group() for found in shapes.finditer(sentence.replace("’", "'"))] if shapes else []
    if any(map(_IN_DAYS.search, told)):
        return _MOST_DAYS
    return _MOST_DAYS_OF_A_WEEK if any(map(_IN_WEEKS.search, told)) else None


def said_when(sentence: str, language: str, published: datetime | None, now: datetime) -> str | None:
    """The month that has to be said with the sentence, such as "March" or "March 2025"; empty when none has to be, and
    None when the sentence is not to be used, since its time would be taken for another."""
    now = now.astimezone(UTC)
    published = published.astimezone(UTC) if published else None
    if is_relative(sentence, language):
        if published is None or published.year != now.year:
            return None
        most = _most_days(sentence, language)
        if most is not None and (now.date() - published.date()).days > most:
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
