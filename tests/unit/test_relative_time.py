"""What was true "this year" is said with its month, or not at all."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from salience.research.relative_time import is_relative, is_usable, month_to_say

NOW = datetime(2026, 12, 23, tzinfo=UTC)


def _days_ago(days: int) -> datetime:
    return NOW - timedelta(days=days)


@pytest.mark.parametrize(
    ("language", "sentence"),
    [
        ("en", "Global spending will reach $261 billion this year."),
        ("en", "Acme opened a plant in Ghent last month."),
        ("en", "Acme recently bought Birch."),
        ("en", "According to a recent forecast, sales will double."),
        ("en", "Acme now sells phones."),
        ("en", "Birch currently has 300 people."),
        ("en", "Acme opened a chip plant in Ghent on Monday."),
        ("en-GB", "Two years ago Acme sold nothing."),
        ("en", "Sales rose over the past three years."),
        ("de", "Acme verkauft in diesem Jahr 5 Millionen Chips."),
        ("de", "Acme hat im vergangenen Monat ein Werk eröffnet."),
        ("de", "Derzeit arbeiten 300 Leute bei Acme."),
        ("de", "Vor zwei Jahren kaufte Acme die Firma Birch."),
        ("fr", "Acme a vendu cinq millions de puces cette année."),
        ("fr", "Acme a ouvert une usine le mois dernier."),
        ("fr", "Acme emploie aujourd’hui 300 personnes."),
        ("fr", "Acme a racheté Birch il y a deux ans."),
        ("es", "Acme vendió cinco millones de chips este año."),
        ("es", "Acme abrió una planta el mes pasado."),
        ("es", "Actualmente Acme emplea a 300 personas."),
        ("es", "Acme compró Birch hace dos años."),
        ("pt-BR", "A Acme vendeu cinco milhões de chips neste ano."),
        ("pt", "A Acme abriu uma fábrica no mês passado."),
        ("pt", "A Acme comprou a Birch há dois anos."),
        ("it", "Acme ha venduto cinque milioni di chip quest’anno."),
        ("it", "Acme ha aperto una fabbrica il mese scorso."),
        ("it", "Acme ha comprato Birch due anni fa."),
    ],
)
def test_words_that_tell_a_time_by_the_day_they_were_written_are_seen(language: str, sentence: str) -> None:
    assert is_relative(sentence, language)
    # From another year, or nobody knows from when, it is not used.
    assert not is_usable(sentence, language, datetime(2025, 12, 30, tzinfo=UTC), NOW)
    assert not is_usable(sentence, language, None, NOW)


@pytest.mark.parametrize(
    ("language", "sentence"),
    [
        ("en", "The market, valued at US$21.5 billion in 2025, is projected to reach US$137.7 billion by 2032."),
        ("en", "Acme knows how ServiceNow builds chips."),
        ("de", "Acme eröffnete 2024 ein Werk in Gent und stellte 300 Leute ein."),
        ("de", "Am Morgen des 3. März 2024 brannte das Werk von Acme."),
        ("fr", "Acme a ouvert une usine à Gand en 2024."),
        ("es", "Acme abrió una planta en el este de Gante en 2024."),
        ("pt", "A Acme abriu uma fábrica em Gante em 2024."),
        ("it", "Acme produce 300 chip in un'ora nella fabbrica di Gand."),
    ],
)
def test_a_time_that_stays_true_is_left_alone(language: str, sentence: str) -> None:
    assert not is_relative(sentence, language)
    assert is_usable(sentence, language, None, NOW)


@pytest.mark.parametrize(
    ("language", "published", "said"),
    [
        ("en", datetime(2026, 12, 22, tzinfo=UTC), "December 2026"),
        ("de-DE", datetime(2026, 3, 27, tzinfo=UTC), "März 2026"),
        ("fr", datetime(2025, 3, 27, tzinfo=UTC), "mars 2025"),
        ("es", datetime(2025, 3, 27, tzinfo=UTC), "marzo de 2025"),
        ("pt-BR", datetime(2024, 12, 27, tzinfo=UTC), "dezembro de 2024"),
        ("it", datetime(2025, 3, 27, tzinfo=UTC), "marzo 2025"),
        # An English month in a Dutch script would be wrong, so there it is in figures.
        ("nl", datetime(2025, 3, 27, tzinfo=UTC), "3/2025"),
        ("en", None, ""),
    ],
)
def test_what_one_source_says_is_always_said_with_month_and_year(
    language: str, published: datetime | None, said: str
) -> None:
    assert month_to_say("Acme sells to 300 farms.", language, published, NOW, is_confirmed=False) == said


@pytest.mark.parametrize(
    ("language", "sentence"),
    [
        ("en", "Acme sold 5 million chips this year."),
        ("en", "Acme will open a second plant in Ghent."),
        ("en", "Acme plans to open a second plant in Ghent."),
        ("en", "Acme's newest robot can lift 40 kilograms."),
        ("en", "Acme has just opened a second plant."),
        ("en", "Acme still makes most of its robots in Ghent."),
        ("en", "Acme no longer makes robots in Ghent."),
        ("de", "Acme verkauft das neueste Modell in 40 Länder."),
        ("de", "Acme beschäftigt noch 300 Leute in Gent."),
        ("fr", "Acme vend son nouveau robot dans 40 pays."),
        ("fr", "Acme ouvrira une usine à Gand."),
        ("es", "Acme abrirá otra planta en Gante."),
        ("pt", "A Acme ainda fabrica robôs em Gante."),
        ("it", "Acme aprirà una nuova fabbrica a Gand."),
    ],
)
def test_a_confirmed_claim_is_said_with_its_month_when_it_can_go_out_of_date(language: str, sentence: str) -> None:
    published = datetime(2026, 11, 5, tzinfo=UTC)
    assert month_to_say(sentence, language, published, NOW, is_confirmed=True).endswith("2026")
    assert is_usable(sentence, language, published, NOW)


@pytest.mark.parametrize(
    ("published", "said"),
    [
        (datetime(2026, 1, 5, tzinfo=UTC), ""),
        (datetime(2025, 12, 23, tzinfo=UTC), ""),
        (datetime(2025, 12, 22, tzinfo=UTC), "December 2025"),
        (None, ""),
    ],
)
def test_another_confirmed_claim_is_said_with_its_month_after_a_year(published: datetime | None, said: str) -> None:
    assert month_to_say("Acme sold 300 robots in 2024.", "en", published, NOW, is_confirmed=True) == said
    # Which words go out of date is not known in this language.
    assert bool(month_to_say("Acme 300.", "nl", published, NOW, is_confirmed=True)) == (published is not None)


@pytest.mark.parametrize(
    ("language", "sentence"),
    [
        ("en", "Acme will double its staff by the end of the year."),
        ("en", "Acme has sold 300 robots since the start of the year."),
        ("en", "Acme sold 300 robots in the first half of the year."),
        ("en", "Acme will double its staff by year-end."),
        ("en", "Acme sold 300 robots in the third quarter."),
        ("en", "Acme sold 300 robots in Q3."),
        ("en", "Acme sold more robots than a year earlier."),
        ("en", "Acme will open the plant in two years."),
        ("en", "Acme will open the plant within 18 months."),
        ("en", "Acme lost money for the third year in a row."),
        ("en", "Acme lost money for the third consecutive year."),
        ("de", "Acme verkauft bis Jahresende 300 Roboter."),
        ("de", "Acme macht im dritten Jahr in Folge Verlust."),
        ("de", "Acme verkaufte mehr Roboter als im Vorjahr."),
        ("de", "Acme verkaufte im dritten Quartal 300 Roboter."),
        ("fr", "Acme ouvre une usine d’ici la fin de l’année."),
        ("fr", "Acme a perdu de l’argent pour la troisième année consécutive."),
        ("fr", "Acme a vendu 300 robots au troisième trimestre."),
        ("es", "Acme abre otra planta a finales de año."),
        ("es", "Acme perdió dinero por tercer año consecutivo."),
        ("es", "Acme vendió 300 robots en el tercer trimestre."),
        ("pt", "A Acme abre outra fábrica até o fim do ano."),
        ("pt", "A Acme perdeu dinheiro pelo terceiro ano consecutivo."),
        ("it", "Acme apre una fabbrica entro la fine dell’anno."),
        ("it", "Acme ha perso soldi per il terzo anno consecutivo."),
    ],
)
def test_a_part_of_the_year_and_what_is_counted_from_the_article_are_relative(language: str, sentence: str) -> None:
    assert is_relative(sentence, language)
    assert not is_usable(sentence, language, datetime(2025, 12, 28, tzinfo=UTC), NOW)
    assert is_usable(sentence, language, _days_ago(20), NOW)


@pytest.mark.parametrize(
    ("language", "sentence"),
    [
        ("en", "Acme opened a plant in Ghent on Monday, December 14, 2026."),
        ("en", "Acme opened a plant on Mon., Dec. 14, 2026, in Ghent."),
        ("en", "Acme opened a plant on Monday 14 December 2026."),
        ("de", "Acme eröffnete das Werk am Montag, 14. Dezember 2026."),
        ("fr", "Acme a ouvert l’usine le lundi 14 décembre 2026."),
        ("es", "Acme abrió la planta el lunes 14 de diciembre de 2026."),
        ("pt", "A Acme abriu a fábrica na segunda-feira, 14 de dezembro de 2026."),
        ("it", "Acme ha aperto la fabbrica lunedì 14 dicembre 2026."),
        ("en", "Sales fell 4 percent in 2025, according to USA Today."),
        ("en", "The Sunday Times counted 300 robots in Ghent in 2025."),
        ("en", "Acme sold 300 robots on Black Friday in 2025."),
        ("en", "Acme bought Monday.com for 5 million dollars in 2025."),
        ("en", "Acme offers next-day delivery and next day delivery."),
        ("en", "The company of Mr. March sold robots in 2025."),
        ("en", "Acme sold 300 robots in the third quarter of 2025 and in Q4 2025."),
        ("en", "Acme sold 300 robots by the end of 2025."),
    ],
)
def test_a_full_date_and_a_name_are_no_relative_time(language: str, sentence: str) -> None:
    assert not is_relative(sentence, language)
    assert is_usable(sentence, language, None, NOW)


@pytest.mark.parametrize(
    ("language", "sentence"),
    [
        ("en", "Acme opened a chip plant in Ghent on Monday."),
        ("en", "Acme said today that it bought Birch."),
        ("en", "Acme bought Birch yesterday."),
        ("en", "Acme will buy Birch tomorrow."),
        ("en", "Birch closed its plant this morning."),
        ("en", "Birch closed its plant last night."),
        ("en", "Birch closed its plant three days ago."),
        ("en", "Acme opened a plant this week."),
        ("en", "Acme opened a plant last week."),
        ("en", "Acme opened a plant two weeks ago."),
        ("en", "Acme said on Friday that sales fell last week."),
        ("en", "Acme sold 300 robots at the weekend."),
        ("en", "Acme sold 300 robots over Christmas."),
        ("en", "Acme opened its plant on the 14th."),
        ("en", "Friday, December 11, 2026 was fine, and on Monday Acme closed."),
        ("de", "Acme hat gestern ein Werk eröffnet."),
        ("de", "Acme hat am Montag ein Werk eröffnet."),
        ("de", "Acme hat vergangene Woche ein Werk eröffnet."),
        ("fr", "Acme a ouvert une usine hier."),
        ("fr", "Acme a ouvert une usine la semaine dernière."),
        ("es", "Acme abrió una planta ayer."),
        ("es", "Acme abrió una planta la semana pasada."),
        ("pt", "A Acme abriu uma fábrica ontem."),
        ("pt", "A Acme abriu uma fábrica na semana passada."),
        ("it", "Acme ha aperto una fabbrica ieri."),
        ("it", "Acme ha aperto una fabbrica la settimana scorsa."),
    ],
)
def test_words_that_count_in_days_or_weeks_are_never_taken(language: str, sentence: str) -> None:
    assert is_relative(sentence, language)
    assert not is_usable(sentence, language, NOW, NOW)


def test_longer_times_are_taken_for_the_whole_year() -> None:
    for sentence in ("Acme sold 5 million chips this year.", "Few people buy chips these days."):
        assert is_usable(sentence, "en", _days_ago(20), NOW)
        assert is_usable(sentence, "en", datetime(2026, 1, 5, tzinfo=UTC), NOW)


@pytest.mark.parametrize(
    ("language", "sentence"),
    [
        ("en", "Acme opened a chip plant in October."),
        ("en", "Acme has sold chips in Ghent since March."),
        ("en", "In May Acme opened a chip plant."),
        ("en", "Acme will open a plant by June."),
        ("en", "On December 11, Acme opened a plant."),
        ("en", "Acme opened a plant on Dec. 11."),
        ("en", "Acme opened a plant on 11 May."),
        ("en", "The October report shows that sales fell."),
        ("en", "Acme sold 300 chips in 2024 and closed its plant in early March."),
        ("de", "Acme hat im Oktober ein Werk eröffnet."),
        ("de", "Acme hat am 3. März ein Werk eröffnet."),
        ("de", "Seit August verkauft Acme Chips."),
        ("fr", "Acme a ouvert une usine en octobre."),
        ("fr", "Acme a ouvert une usine le 3 mars."),
        ("es", "Acme abrió una planta en octubre."),
        ("es", "Acme abrió una planta el 3 de mayo."),
        ("pt", "A Acme abriu uma fábrica em outubro."),
        ("pt", "A Acme abriu uma fábrica em Outubro."),
        ("it", "Acme ha aperto una fabbrica in ottobre."),
        ("it", "Acme ha aperto una fabbrica il 3 maggio."),
    ],
)
def test_a_month_without_its_year_is_a_relative_time(language: str, sentence: str) -> None:
    assert not is_usable(sentence, language, datetime(2025, 12, 30, tzinfo=UTC), NOW)
    assert not is_usable(sentence, language, None, NOW)
    assert is_usable(sentence, language, _days_ago(10), NOW)


@pytest.mark.parametrize(
    ("language", "sentence"),
    [
        ("en", "Acme opened a chip plant in October 2025."),
        ("en", "On December 11, 2025, Acme opened a plant."),
        ("en", "Acme closed its plant between March and May 2025."),
        ("en", "Acme closed its plant from March 3 to May 5, 2025."),
        ("en", "Acme closed its plant in March of 2025."),
        ("en", "The chips may cost more in 2027."),
        ("en", "May the chips cost more?"),
        ("en", "Workers march through Ghent for better pay."),
        ("en", "Theresa May opened the plant of Acme."),
        ("en", "The plant was opened by April Jones and June Smith."),
        ("en", "Fredric March and August Wilson worked at Acme."),
        ("de", "Acme hat im Oktober 2025 ein Werk eröffnet."),
        ("de", "August Müller leitet das Werk von Acme."),
        ("fr", "Acme a ouvert une usine en octobre 2025."),
        ("fr", "Acme envoie des puces sur Mars."),
        ("es", "Acme abrió una planta el 3 de octubre de 2025."),
        ("pt", "A Acme abriu uma fábrica em outubro de 2025."),
        ("it", "Acme ha perso il terzo set di Gand contro Birch."),
        ("es", "Acme vende productos de mar en Gante."),
        ("it", "Paola Maggio dirige la fabbrica di Acme."),
        ("it", "Acme ha aperto una fabbrica in ottobre 2025."),
    ],
)
def test_a_month_with_its_year_a_verb_and_a_name_are_not(language: str, sentence: str) -> None:
    assert not is_relative(sentence, language)
