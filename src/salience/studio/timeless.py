"""Whether a headline could be from any month. It has no room to say which one, so it may hold no figure, which was only
true then, and no word of time, which would mean the day it is read."""

from __future__ import annotations

import re

from salience.studio.figures import numbers

# Beginnings of words. "|" ends a word that would mean something else if it went on: "now|" is not "nowhere".
_TIMES = {
    "en": "now| nowadays current| currently recent late| lately latest present| presently today tonight yesterday "
    "tomorrow soon ago| upcoming already| still| yet| since| until| till| last| next| previous new| newly "
    "year month week| weeks| weekly weekend day| days| daily hour| hours| hourly minute| minutes| quarter "
    "decade centur season spring summer autumn fall| winter morning afternoon evening night monday tuesday "
    "wednesday thursday friday saturday sunday january february march| april| may| june| july| august| "
    "september october november december",
    "de": "jetzt nun| heut gestern gestrig morgen derzeit aktuell zurzeit momentan gegenwärtig kürzlich neulich "
    "jüngst bald| bisher demnächst inzwischen heuer zuletzt seit| bis| schon| noch| letzte nächste vergangen "
    "vorig kommend neu| neue| neuer| neues| neuen| jahr halbjahr vorjahr frühjahr geschäftsjahr monat woche "
    "tag| tage| tagen| täglich stunde minute quartal sommer winter| herbst frühling abend nacht| montag "
    "dienstag mittwoch donnerstag freitag samstag sonntag januar februar märz april| mai| juni| juli| "
    "august| september oktober november dezember",
    "fr": "maintenant aujourd hier| demain| actuel récent récemment désormais bientôt déjà| encore| depuis| jusqu "
    "dernier dernière prochain nouveau nouvelle an| ans| année mois| semaine jour| jours| journée heure "
    "minute trimestre semestre décennie siècle été| hiver automne printemps matin soir| nuit| lundi mardi "
    "mercredi jeudi vendredi samedi dimanche janvier février mars| avril mai| juin| juillet août septembre "
    "octobre novembre décembre",
    "es": "ahora hoy| ayer| mañana actual reciente últim pronto| próxim ya| todavía aún| desde| hasta| pasad nuev "
    "año mes| meses| semana día hora| horas| minuto trimestre semestre década siglo verano invierno otoño "
    "primavera noche tarde| lunes martes miércoles jueves viernes sábado domingo enero febrero marzo abril "
    "mayo| junio julio agosto septiembre octubre noviembre diciembre",
    "it": "ora| adesso oggi ieri| domani attual recent finora presto| prossim ultim scors passat già| ancora| nuov "
    "anno| anni| annual annat mese| mesi| settiman giorn ore| minut trimestre semestre decenni secol estate "
    "inverno autunno primavera notte sera| mattin lunedì martedì mercoledì giovedì venerdì sabato domenica "
    "gennaio febbraio marzo aprile maggio giugno luglio agosto settembre ottobre novembre dicembre",
    "pt": "agora hoje ontem amanhã atual atuais actual recente últim próxim breve| já| ainda| desde| até| passad "
    "nov ano| anos| anual mês| meses| semana dia| dias| hora| horas| minuto trimestre semestre década século "
    "verão inverno outono primavera noite tarde| manhã segunda| terça| quarta| quinta| sexta| sábado domingo "
    "janeiro fevereiro março abril maio| junho julho agosto setembro outubro novembro dezembro",
}
_HAS_TIME = {
    language: re.compile(
        "|".join(rf"\b{word[:-1]}\b" if word.endswith("|") else rf"\b{word}" for word in words.split()),
        re.IGNORECASE,
    )
    for language, words in _TIMES.items()
}


def is_timeless(text: str, language: str) -> bool:
    """Whether a text has neither a figure nor a word of time. In a language that is not known here, none is."""
    times = _HAS_TIME.get(re.split(r"[-_]", language)[0].casefold())
    if times is None or any(letter.isnumeric() for letter in text) or numbers(text):
        return False
    return times.search(text) is None
