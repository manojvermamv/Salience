"""When an article's words are only true at the time they were written: "this year", "on Monday", "in October".

No list of such words is ever complete. So what one source says is always said with the month and the year of its
article, and the words only decide the rest: a claim that several sources confirm is said with its month when it can go
out of date, and what would be taken for another time is not used at all. What counts in days or weeks, such as
"yesterday", is never used: a video is watched for longer than that.

The words are known for the six languages below. In any other, every claim is said with its month.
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
        r"|(?:end|start|beginning|middle|rest|turn|half) of (?:the )?UNITNO_YEAR|(?:mid-?)?year(?:'s)?[ -]end|mid-?year"
        r"|(?:first|second|third|fourth|final) (?:quarter|half)NO_YEAR|(?<!\d{4} )Q[1-4]NO_YEAR"
        r"|\w+ UNIT (?:earlier|before|later)|(?:in|within) (?:\w+ )?(?:\w+ )?(?:years|months)"
        r"|(?:in|within) a (?:year|month)"
        r"|(?:consecutive|straight) UNIT|UNIT (?:in a row|running)"
        r"|(?:at|over|on) the weekend|(?:at|over|before|after|by|until|for) (?:Christmas|Easter|Thanksgiving)NO_YEAR"
        r"|on the \d{1,2}(?:st|nd|rd|th)(?=[.,;]|$| and\b| in\b)"
    ),
    "de": (
        r"jetzt|nun|heute|heutig\w*|gestern|gestrig\w*|(?-i:morgen)|derzeit\w*|aktuell\w*|zurzeit|momentan\w*"
        r"|gegenwärtig\w*|kürzlich|neulich|jüngst|vor kurzem|bald|bisher\w*|demnächst|inzwischen|heuer|zuletzt"
        r"|(?:mon|diens|donners|frei|sams|sonn)tags?|mittwochs?"
        r"|(?:dies|letzt|vergangen|vorig|kommend|nächst|laufend)e?[mnrs]?(?: \w+)? UNIT|vor (?:\w+ ){1,3}UNIT"
        r"|(?:jahres|monats|quartals)(?:ende|anfang|beginn|mitte|wechsel)\w?NO_YEAR|vorjahr\w*"
        r"|(?:ende|anfang|beginn|mitte|rest) (?:des|dieses) UNITNO_YEAR"
        r"|(?:ersten?|zweiten?|dritten?|vierten?)[ns]? (?:quartals?|halbjahr(?:es)?|jahreshälfte)NO_YEAR"
        r"|(?<!\d{4} )Q[1-4]NO_YEAR|(?:in|innerhalb von|binnen) \w+ (?:jahren|monaten)|UNIT in folge"
        r"|\w+ UNIT (?:zuvor|später|früher)|am wochenende|(?:zu|über|vor|nach|an|bis) (?:weihnachten|ostern)NO_YEAR"
    ),
    "fr": (
        r"maintenant|aujourd'hui|hier|demain|actuel(?:le)?s?|actuellement|récemment|récente?s?|désormais|bientôt"
        r"|en ce moment|à ce jour|jusqu'(?:ici|à présent)|lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche"
        r"|(?:ce|cet|cette|ces) UNIT|UNIT (?:derni(?:er|ère)|prochaine?|passée?|en cours|précédente?)s?"
        r"|(?:derni(?:er|ère)|prochaine?)s?(?: \w+)? UNIT|il y a (?:\w+ ){1,3}UNIT"
        r"|(?:fin|début|milieu|moitié|reste) (?:de l'|de la |du |de |d')UNITNO_YEAR"
        r"|(?:premi(?:er|ère)|deuxième|second|troisième|quatrième) (?:trimestre|semestre)NO_YEAR"
        r"|(?<!\d{4} )T[1-4]NO_YEAR|(?:dans|d'ici) \w+ (?:ans?|mois)|UNIT (?:consécuti(?:f|ve)s?|de suite)"
        r"|\w+ UNIT (?:plus tôt|plus tard|auparavant)|(?:le )?week-end|(?:à|avant|après) (?:noël|pâques)NO_YEAR"
    ),
    "es": (
        r"ahora|hoy|ayer|mañana|actual(?:es|mente)?|recientes?|recientemente|últimamente|hace poco|hasta la fecha"
        r"|próximamente|pronto|lunes|martes|miércoles|jueves|viernes|sábado|domingo"
        r"|est[eao]s?(?: \w+)? UNIT|UNIT (?:pasad[oa]|próxim[oa]|anterior|en curso|que viene)s?"
        r"|(?:pasad|próxim|últim)[oa]s?(?: \w+)? UNIT|hace (?:\w+ ){1,3}UNIT"
        r"|(?:finale?s?|fines|fin|principios|comienzos|mediados|mitad|resto) (?:del? )(?:la |el )?UNITNO_YEAR"
        r"|(?:primer|segundo|tercer|cuarto) (?:trimestre|semestre)NO_YEAR|(?:en|dentro de) \w+ (?:años?|mes(?:es)?)"
        r"|UNIT (?:consecutiv|seguid)[oa]s?|\w+ UNIT (?:antes|después|más tarde)|(?:en|por|antes de) navidadNO_YEAR"
    ),
    "pt": (
        r"agora|hoje|ontem|amanhã|atual|atuais|atualmente|actualmente|recentes?|recentemente|ultimamente|até agora"
        r"|em breve|(?:segunda|terça|quarta|quinta|sexta)-feira|sábado|domingo"
        r"|[nd]?est[ea]s?(?: \w+)? UNIT|UNIT (?:passad[oa]|próxim[oa]|anterior|corrente|que vem)s?"
        r"|(?:passad|próxim|últim)[oa]s?(?: \w+)? UNIT|há (?:\w+ ){1,3}UNIT"
        r"|(?:final|fins|fim|início|começo|meados|metade|resto) (?:d[eoa] )UNITNO_YEAR"
        r"|(?:primeiro|segundo|terceiro|quarto) (?:trimestre|semestre)NO_YEAR"
        r"|(?:em|dentro de) \w+ (?:anos?|m[eê]s(?:es)?)"
        r"|UNIT (?:consecutiv|seguid)[oa]s?|\w+ UNIT (?:antes|depois|mais tarde)|(?:no|antes do) natalNO_YEAR"
    ),
    "it": (
        r"(?<!')ora|adesso|oggi|ieri|domani|attual[ei]|attualmente|recent[ei]|recentemente|finora|prossimamente|presto"
        r"|lunedì|martedì|mercoledì|giovedì|venerdì|sabato|domenica"
        r"|quest(?:[oaei] |')(?:\w+ )?UNIT|UNIT (?:scors|passat|prossim|cors)[oaei]"
        r"|(?:scors|passat|prossim|ultim)[oaei](?: \w+)? UNIT|UNIT fa"
        r"|(?:fine|inizio|metà|resto) (?:dell'|del |della |d')?UNITNO_YEAR"
        r"|(?:primo|secondo|terzo|quarto) (?:trimestre|semestre)NO_YEAR|(?:in|entro|tra|fra) \w+ (?:ann[oi]|mes[ei])"
        r"|UNIT consecutiv[oaei]|\w+ UNIT (?:prima|dopo|più tardi)|(?:nel|fine) ?settimana|(?:a|prima di) nataleNO_YEAR"
    ),
}
# "The third quarter of 2025" stays true.
_NO_YEAR = r"(?!\w|,? (?:of |de |del |des |do |d'|dell')?(?:19|20)\d\d)"
_RELATIVE = {
    language: re.compile(
        rf"(?<!\w)(?:{shape.replace('UNIT', TIME_UNITS[language]).replace('NO_YEAR', _NO_YEAR)})(?!\w)", re.IGNORECASE
    )
    for language, shape in _SHAPES.items()
}
# Plans, and how things stand: true when the article was written, and nobody can hear since when. They cost no claim,
# so a word too many only makes a line longer.
_GOES_ON = {
    language: re.compile(rf"(?<!\w)(?:{shape})(?!\w)", re.IGNORECASE)
    for language, shape in {
        "en": r"will|won't|\w+'ll|plan(?:s|ned|ning)?|expect(?:s|ed)?|scheduled|due to|set to|about to|going to|aims?"
        r"|intends?|newest|latest|new|newly|current|just|still|yet|already|no longer|remains?|continues?",
        "de": r"wird|werden|will|wollen|plan(?:t|en)|soll(?:en|te|ten)?|neu(?:e\w*|erdings)?|noch|schon|bereits|gerade"
        r"|nicht mehr|bleib(?:t|en)|weiterhin|weiter",
        "fr": r"va|vont|prévoi(?:t|ent)|prévue?s?|devrai(?:t|ent)|nouve(?:au|aux|l|lles?)|derni(?:er|ère)s?|encore"
        r"|toujours|déjà|plus|vien(?:t|nent) de|reste(?:nt)?|\w{3,}r(?:a|ont)",
        "es": r"van? a|plane\w+|prev[éè]\w*|nuev[oa]s?|últim[oa]s?|todavía|aún|ya|acaban? de|sigue[n]?|\w{3,}r(?:á|án)",
        "pt": r"vai|vão|planej\w+|prevê\w*|nov[oa]s?|últim[oa]s?|ainda|já|acab(?:a|am|ou) de|continua[m]?"
        r"|\w{3,}r(?:á|ão)",
        "it": r"prevede|prevedono|intende|intendono|nuov[oaei]|ultim[oaei]|ancora|già|sta per|stanno per|appena|più"
        r"|rest(?:a|ano)|continua(?:no)?|\w{3,}r(?:à|anno)",
    }.items()
}
# Which of these count in days or weeks. They are looked for in what one of the shapes above found.
_IN_DAYS_OR_WEEKS = re.compile(
    r"today|tonight|yesterday|tomorrow|(?<!these )\bdays?\b|hours?|minutes?|morning|afternoon|evening|night"
    r"|(?:mon|tues|wednes|thurs|fri|satur|sun)day"
    r"|heut|gest(?:ern|rig)|morgen|abend|nacht|\btag|(?:mon|diens|donners|frei|sams|sonn)tag|mittwoch"
    r"|aujourd'hui|\bhier\b|demain|\bjours?\b|matin|soir|nuit|lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche"
    r"|\bhoy\b|ayer|mañana|\bdías?\b|noche|tarde|lunes|martes|miércoles|jueves|viernes|sábado|domingo"
    r"|\bhoje\b|ontem|amanhã|\bdias?\b|noite|manhã|-feira"
    r"|\boggi\b|\bieri\b|domani|giorn[oi]|notte|\bsera\b|mattina"
    r"|lunedì|martedì|mercoledì|giovedì|venerdì|sabato|domenica"
    r"|\bweek|woche|semaine|semana|settiman|on the \d"
    r"|christmas|easter|thanksgiving|weihnacht|ostern|noël|pâques|navidad|\bnatale?\b",
    re.IGNORECASE,
)

_MONTHS = {
    "en": "January February March April May June July August September October November December",
    "de": "Januar Februar März April Mai Juni Juli August September Oktober November Dezember",
    "fr": "janvier février mars avril mai juin juillet août septembre octobre novembre décembre",
    "es": "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre",
    "pt": "janeiro fevereiro março abril maio junho julho agosto setembro outubro novembro dezembro",
    "it": "gennaio febbraio marzo aprile maggio giugno luglio agosto settembre ottobre novembre dicembre",
}
_DAY_NAMES = (
    r"(?:(?:mon|tues|wednes|thurs|fri|satur|sun)day|(?:mon|tue|wed|thu|fri|sat|sun)\."
    r"|(?:mon|diens|donners|frei|sams|sonn)tag|mittwoch|lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche"
    r"|lunes|martes|miércoles|jueves|viernes|sábado|domingo|(?:segunda|terça|quarta|quinta|sexta)(?:-feira)?"
    r"|lunedì|martedì|mercoledì|giovedì|venerdì|sabato|domenica)"
)
_ANY_MONTH = "|".join(dict.fromkeys(" ".join(_MONTHS.values()).split()))
_SHORT_MONTH = r"(?:jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec)\."
# "Monday, December 14, 2026", "Montag, 14. Dezember 2026" and "lunes 14 de diciembre de 2026".
_FULL_DATE = re.compile(
    rf"(?<!\w){_DAY_NAMES},?\s+(?:(?:the|den|le|el)\s+)?(?:\d{{1,2}}(?:st|nd|rd|th|er|º|\.)?\s+(?:of\s+|de\s+)?)?"
    rf"(?:{_ANY_MONTH}|{_SHORT_MONTH})(?:\s+\d{{1,2}}(?:st|nd|rd|th)?,?)?,?\s+(?:de\s+)?(?:19|20)\d\d(?!\w)",
    re.IGNORECASE,
)
# Names with a day in them. With "Today" inside a sentence, a large letter shows that it is one.
_NAMES = re.compile(
    r"(?<=\w )Today\b|(?:Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day (?:Times|Telegraph|Mail|Mirror|Express|World"
    r"|Herald|Post|Tribune|Independent)\b|\b(?:Black|Good) Friday\b|\bCyber Monday\b|\b[Mm]onday\.com\b"
    r"|\b[Nn]ext[ -]day (?:delivery|shipping)\b"
    r"|\b(?:Mr|Mrs|Ms|Dr|Prof|Sen|Gov|Rep)\.? (?:March|May|April|June|August)\b"
)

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


def utcnow() -> datetime:
    return datetime.now(UTC)


def is_relative(sentence: str, language: str) -> bool:
    """Whether the sentence tells a time by the day it was written on."""
    language, sentence = _code(language), _without_what_is_fixed(sentence)
    shapes = _RELATIVE.get(language)
    return shapes is not None and (shapes.search(sentence) is not None or _names_a_month_alone(sentence, language))


def _without_what_is_fixed(sentence: str) -> str:
    """The sentence without its full dates, whose weekday is only told beside them, and names like "USA Today"."""
    return _NAMES.sub(" - ", _FULL_DATE.sub(" - ", sentence.replace("’", "'")))


def _soon_untrue(sentence: str, language: str) -> bool:
    """Whether the words count in days or weeks."""
    shapes = _RELATIVE.get(_code(language))
    told = shapes.finditer(_without_what_is_fixed(sentence)) if shapes else ()
    return any(_IN_DAYS_OR_WEEKS.search(found.group()) for found in told)


def is_usable(sentence: str, language: str, published: datetime | None, now: datetime) -> bool:
    """Whether the sentence can be a claim, or its time would be taken for another."""
    if not is_relative(sentence, language):
        return True
    is_of_this_year = published is not None and published.astimezone(UTC).year == now.astimezone(UTC).year
    return is_of_this_year and not _soon_untrue(sentence, language)


def month_to_say(
    sentence: str, language: str, published: datetime | None, now: datetime, *, is_confirmed: bool
) -> str:
    """The month and year that have to be said with a claim, such as "March 2025"; empty when none have to be, or when
    nobody knows them."""
    if published is None:
        return ""
    published, now, language = published.astimezone(UTC), now.astimezone(UTC), _code(language)
    if is_confirmed and language in _GOES_ON:
        is_old = (now.year - published.year, now.month, now.day) > (1, published.month, published.day)
        can_go_out_of_date = is_relative(sentence, language) or _GOES_ON[language].search(sentence.replace("’", "'"))
        if not is_old and not can_go_out_of_date:
            return ""
    if language not in _MONTHS:
        # Not an English month among other words.
        return f"{published.month}/{published.year}"
    of = " de " if language in ("es", "pt") else " "
    return f"{_MONTHS[language].split()[published.month - 1]}{of}{published.year}"


def _code(language: str) -> str:
    return re.split(r"[-_]", language)[0].lower() or "en"
