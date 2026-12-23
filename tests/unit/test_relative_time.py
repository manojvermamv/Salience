"""What was true "this year" is said with its month, or not at all."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from salience.research.relative_time import is_relative, said_when

NOW = datetime(2026, 12, 23, tzinfo=UTC)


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
    assert said_when(sentence, language, datetime(2025, 12, 30, tzinfo=UTC), NOW) is None
    assert said_when(sentence, language, None, NOW) is None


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
    assert said_when(sentence, language, None, NOW) == ""


@pytest.mark.parametrize(
    ("language", "published", "relative", "plain"),
    [
        ("en", datetime(2026, 12, 1, tzinfo=UTC), "", ""),
        ("en", datetime(2026, 3, 27, tzinfo=UTC), "March", ""),
        ("de-DE", datetime(2026, 3, 27, tzinfo=UTC), "März", ""),
        ("en", datetime(2025, 12, 23, tzinfo=UTC), None, ""),
        ("en", datetime(2025, 12, 22, tzinfo=UTC), None, "December 2025"),
        ("fr", datetime(2025, 3, 27, tzinfo=UTC), None, "mars 2025"),
        ("es", datetime(2025, 3, 27, tzinfo=UTC), None, "marzo de 2025"),
        ("pt", datetime(2024, 12, 27, tzinfo=UTC), None, "dezembro de 2024"),
        ("nl", datetime(2025, 3, 27, tzinfo=UTC), "March 2025", "March 2025"),
    ],
)
def test_the_month_is_said_when_it_is_needed(
    language: str, published: datetime, relative: str | None, plain: str
) -> None:
    now_words = {"de": "derzeit", "fr": "maintenant", "es": "ahora", "pt": "agora"}.get(language[:2], "now")
    assert said_when(f"Acme {now_words} 300.", language, published, NOW) == relative
    assert said_when("Acme 300.", language, published, NOW) == plain


def _days_ago(days: int) -> datetime:
    return NOW - timedelta(days=days)


@pytest.mark.parametrize(
    ("language", "sentence", "most"),
    [
        ("en", "Acme opened a chip plant in Ghent on Monday.", 2),
        ("en", "Acme said today that it bought Birch.", 2),
        ("en", "Acme bought Birch yesterday.", 2),
        ("en", "Acme will buy Birch tomorrow.", 2),
        ("en", "Birch closed its plant this morning.", 2),
        ("en", "Birch closed its plant last night.", 2),
        ("en", "Birch closed its plant three days ago.", 2),
        ("en", "Acme opened a plant this week.", 7),
        ("en", "Acme opened a plant last week.", 7),
        ("en", "Acme opened a plant two weeks ago.", 7),
        # The shortest time counts.
        ("en", "Acme said on Friday that sales fell last week.", 2),
        ("de", "Acme hat gestern ein Werk eröffnet.", 2),
        ("de", "Acme hat am Montag ein Werk eröffnet.", 2),
        ("de", "Acme hat vergangene Woche ein Werk eröffnet.", 7),
        ("fr", "Acme a ouvert une usine hier.", 2),
        ("fr", "Acme a ouvert une usine la semaine dernière.", 7),
        ("es", "Acme abrió una planta ayer.", 2),
        ("es", "Acme abrió una planta la semana pasada.", 7),
        ("pt", "A Acme abriu uma fábrica ontem.", 2),
        ("pt", "A Acme abriu uma fábrica na semana passada.", 7),
        ("it", "Acme ha aperto una fabbrica ieri.", 2),
        ("it", "Acme ha aperto una fabbrica la settimana scorsa.", 7),
    ],
)
def test_words_that_count_in_days_are_only_taken_while_they_are_fresh(language: str, sentence: str, most: int) -> None:
    assert said_when(sentence, language, _days_ago(most), NOW) == ""
    assert said_when(sentence, language, _days_ago(most + 1), NOW) is None


def test_longer_times_are_taken_for_the_whole_year() -> None:
    for sentence in ("Acme sold 5 million chips this year.", "Few people buy chips these days."):
        assert said_when(sentence, "en", _days_ago(20), NOW) == ""
        assert said_when(sentence, "en", datetime(2026, 1, 5, tzinfo=UTC), NOW) == "January"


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
    assert said_when(sentence, language, datetime(2025, 12, 30, tzinfo=UTC), NOW) is None
    assert said_when(sentence, language, None, NOW) is None
    assert said_when(sentence, language, _days_ago(10), NOW) == ""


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
