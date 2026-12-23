"""What was true "this year" is said with its month, or not at all."""

from __future__ import annotations

from datetime import UTC, datetime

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
    now_words = {"de": "heute", "fr": "maintenant", "es": "hoy", "pt": "hoje"}.get(language[:2], "now")
    assert said_when(f"Acme {now_words} 300.", language, published, NOW) == relative
    assert said_when("Acme 300.", language, published, NOW) == plain
