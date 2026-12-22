from __future__ import annotations

import time

import pytest

from salience.research.proof import closest, find, sentences, stands_alone


def split(text: str) -> list[str]:
    pieces = sentences(text)
    at = 0
    for piece in pieces:
        # Every piece is the text's own characters, in the text's order.
        at = text.index(piece, at) + len(piece)
    return list(pieces)


@pytest.mark.parametrize(
    "expected",
    [
        ["Acme sold 5 million chips.", "Rivals sold fewer."],
        ["Is it fast?", "Yes!", "It is."],
        ["Mr. Lee and Dr. Ana Ruiz run Acme Inc. in the U.S. market.", "They met in 2019."],
        ["J. R. Smith wrote it.", "John F. Kennedy did not."],
        ["The chip draws 3.5 watts and costs $1,299.99 today.", "That is 2.5 times less."],
        ["Sales rose on Dec. 23, 2026 from Jan. 4 levels.", "Costs fell."],
        ["It ships in the U.S. Apple will sell it."],  # could be a name, so it is not cut
        ["It ships in the U.S. today.", "Acme made it in the U.S.", "The price is $5."],
        ["The No. 1 maker said no.", "Rivals agreed."],
        ["Acme filed at 5 p.m. on Friday.", "Nobody objected."],
        ["Model No. 5 beats v2.0 vs. older ones, e.g. Alpha.", "Good."],
        ['"We will ship it. It is ready," she said on Monday.', "Rivals waited."],
        ["“We will ship it. It is ready,” she said on Monday.", "Rivals waited."],
        ["‘We’ll ship it. It is ready,’ she said on Monday.", "Rivals’ chips waited."],
        ["“It works.”", "The company sold more."],
        ["“It works!” Smith said.", "The company sold more."],
        ["“Will it work?” asked nobody.", "It did."],
        ["The 6.1\" screen is new.", "The 5\" one is not."],
        ["Prices fell (see our table. It is long) last year.", "They rose again."],
        ["Wait... it works.", "Fine…", "Yes."],
        ["Visit example.com.", "It has more."],
        ["新しい半導体が発表された。", "価格は未定だ。"],
        ["¿Es rápido?", "¡Sí!", "Él lo dijo."],
    ],
)
def test_a_text_is_split_into_its_sentences(expected: list[str]) -> None:
    joined = "".join(expected) if "。" in expected[0] else " ".join(expected)
    assert split(joined) == expected


def test_a_sentence_never_crosses_a_paragraph() -> None:
    assert split("A heading without a stop\n\nThe text begins here.\nAnd goes on.") == [
        "A heading without a stop", "The text begins here.", "And goes on.",
    ]


def test_a_quotation_left_open_keeps_its_paragraph_whole() -> None:
    text = "“We are ready. We will ship.\n\n“We will sell it,” he said. Others will not."
    assert split(text) == ["“We are ready. We will ship.", "“We will sell it,” he said.", "Others will not."]


def test_nothing_gives_no_sentences() -> None:
    assert sentences("") == () == sentences(" \n\n \t")


@pytest.mark.parametrize(
    "sentence",
    [
        "Acme sold 5 million chips in the third quarter.",
        "The new model runs on a phone without a connection.",
        "“Small models are ready for phones,” Ana Ruiz, the chief executive, said on Monday.",
        "Apple and Google plan to ship smaller models next year.",
        "Revenue rose 12% to $3.4 billion in the quarter.",
        "Phones that run models locally keep the data on the device.",
        "The European Union fined Acme 20 million euros on Tuesday.",
        "iPhone sales rose in China for the first time in 2 years.",
        "The 6.1\" screen is brighter than the last one.",
        "Acme isn’t planning a new phone this year.",
        "China accounts for more than 20 percent of the revenue.",
        "The largest image contains more than 10 billion pixels.",
        "The legislation seeks to stop the sale of chips.",
        "The mayor called for a new plant in Ohio.",
        "There’s another way to run small models on phones.",
    ],
)
def test_a_full_statement_stands_alone(sentence: str) -> None:
    assert stands_alone(sentence)


@pytest.mark.parametrize(
    "sentence",
    [
        "Acme sold more chips.",  # too short
        "Acme sold " + "very " * 45 + "many chips.",  # too long
        "New chips for phones, laptops and cars in 2026.",  # no verb
        "A report on the use of small models in phones.",  # nouns that look like verbs
        "Five ways to run small models on a phone.",  # only "to run"
        "Download the new app from the shop on your phone.",  # tells the reader what to do
        "It sold 5 million chips in the third quarter.",
        "This makes the chip faster than any rival.",
        "He said the chip was ready for new phones.",
        "But the chip was not ready for new phones.",
        "However, the chip was not ready for new phones.",
        "“It is the fastest chip on the market,” Ruiz said.",
        "They said the chip was ready for new phones.",
        "Its chips were not ready for the new phones.",
        "Meanwhile, the chip was not ready for new phones.",
        "We are proud to ship the chip this year.",
        "“Our chips are ready for the new phones,” Ruiz said.",
        "New phones with a small chip designed by",
        "New phones with a small chip designed by Acme.",
        "The chip was ready for the new phones that…",  # cut off
        "The chip was ready for the new phones and...",
        "The chip was ready for the new phones and",  # no end
        "The chip was ready for the new phones, said",
        "chips were ready for the new phones by Monday.",  # begins in the middle
        "“The chip was ready for the new phones by Monday.",  # nobody is named as saying it
        "The chip was ready for the new phones,” she said.",
        "",
    ],
)
def test_a_fragment_or_a_sentence_that_points_back_does_not_stand_alone(sentence: str) -> None:
    assert not stands_alone(sentence)


@pytest.mark.parametrize(
    ("language", "sentence"),
    [
        ("es", "Acme vendió 5 millones de chips en el tercer trimestre."),
        ("es", "El nuevo modelo funciona en un teléfono sin conexión."),
        ("es", "Sin conexión, el modelo funciona igual de rápido."),
        ("es", "Por primera vez, Acme vende sus chips en Japón."),
        ("fr", "Acme a vendu 5 millions de puces au troisième trimestre."),
        ("fr", "L’entreprise construit une deuxième usine dans l’Ohio."),
        ("fr", "En 2026, Acme ouvrira une usine près de Lyon."),
        ("de", "Acme verkaufte im dritten Quartal 5 Millionen Chips."),
        ("de", "Das neue Modell läuft ohne Verbindung auf dem Telefon."),
        ("de", "Die Firma baut ein zweites Werk in Ohio."),
        ("pt", "A Acme vendeu 5 milhões de chips no terceiro trimestre."),
        ("pt-BR", "O novo modelo funciona no telefone sem conexão."),
        ("it", "Acme ha venduto 5 milioni di chip nel terzo trimestre."),
        ("IT", "La nuova fabbrica apre in Ohio a maggio."),
        # No first words are known for this one, and no verb is asked for.
        ("nl", "Acme verkocht 5 miljoen chips in het derde kwartaal."),
    ],
)
def test_a_full_statement_in_another_language_stands_alone(language: str, sentence: str) -> None:
    assert stands_alone(sentence, language=language)
    assert not stands_alone(sentence)


@pytest.mark.parametrize(
    ("language", "sentence"),
    [
        ("es", "Ella dijo que el chip estaba listo para los teléfonos."),
        ("es", "Esto hace que el chip sea más rápido que otros."),
        ("es", "Pero el chip no estaba listo para los teléfonos."),
        ("es", "Sin embargo, el chip no estaba listo para los teléfonos."),
        ("es", "¿Su chip estaba listo para los nuevos teléfonos?"),
        ("es", "Por eso el chip no estaba listo para los teléfonos."),
        ("fr", "Il a dit que la puce était prête pour les téléphones."),
        ("fr", "C’est la puce la plus rapide du marché cette année."),
        ("fr", "Cette puce est la plus rapide du marché cette année."),
        ("fr", "Mais la puce n’était pas prête pour les téléphones."),
        ("fr", "« Nous avons vendu 5 millions de puces », dit Ana Ruiz."),
        ("fr", "En revanche, la puce n’était pas prête pour les téléphones."),
        ("de", "Sie sagte, der Chip sei bereit für die Telefone."),
        ("de", "Das ist der schnellste Chip auf dem Markt."),
        ("de", "Aber der Chip war nicht bereit für die Telefone."),
        ("de", "„Wir haben 5 Millionen Chips verkauft“, sagte Ana Ruiz."),
        ("de", "Dieser Chip ist der schnellste auf dem Markt."),
        ("pt", "Ela disse que o chip estava pronto para os telefones."),
        ("pt", "Mas o chip não estava pronto para os telefones."),
        ("pt", "No entanto, o chip não estava pronto para os telefones."),
        ("pt", "Isso torna o chip mais rápido do que os outros."),
        ("it", "Questo rende il chip più veloce di tutti gli altri."),
        ("it", "Ma il chip non era pronto per i telefoni."),
        ("it", "Tuttavia, il chip non era pronto per i telefoni."),
        # The other rules are the same in every language.
        ("es", "Acme vendió más chips."),
        ("fr", "Acme a vendu " + "très " * 45 + "peu de puces."),
        ("de", "Acme verkaufte im dritten Quartal 5 Millionen Chips und"),
        ("de", "Acme verkaufte im dritten Quartal 5 Millionen Chips…"),
        ("it", "chip erano pronti per i nuovi telefoni a maggio."),
        ("es", "“Acme vendió 5 millones de chips en el trimestre."),
    ],
)
def test_a_fragment_or_a_sentence_that_points_back_does_not_stand_alone_in_other_languages(
    language: str, sentence: str
) -> None:
    assert not stands_alone(sentence, language=language)


@pytest.mark.parametrize("language", ["en", "EN", "en-US", "en_GB", ""])
def test_english_is_known_by_its_code_and_taken_when_none_is_given(language: str) -> None:
    assert stands_alone("Acme sold 5 million chips in 2025.", language=language)
    assert not stands_alone("New chips for phones, laptops and cars in 2026.", language=language)


def test_short_forms_of_other_languages_do_not_end_a_sentence() -> None:
    for text in (
        "Acme vende chips en EE. UU. desde mayo.",
        "La Sra. Ruiz dirige la firma.",
        "Der Umsatz stieg auf 5 Mio. Euro am 23. Dezember.",
        "Die Nr. 2 am Markt ist z. B. Beta.",
        "Il Sig. Rossi vende i chip.",
    ):
        assert sentences(text) == (text,)


def test_the_limits_are_6_and_45_words() -> None:
    assert stands_alone("Acme sold " + "many " * 3 + "chips.")
    assert not stands_alone("Acme sold " + "many " * 2 + "chips.")
    assert stands_alone("Acme sold " + "many " * 42 + "chips.")
    assert not stands_alone("Acme sold " + "many " * 43 + "chips.")


@pytest.mark.parametrize(
    ("quote", "text"),
    [
        ("sold 5 million chips", "Acme sold 5 million chips."),
        ("sold 5 million chips", "Acme sold 5\u00a0million\u202f chips."),
        ("sold 5\u00a0million chips", "Acme sold 5 million\nchips."),
        ('said "it\'s ready" twice', "Ruiz said “it’s ready” twice."),
        ("said “it’s ready” twice", 'Ruiz said "it\'s ready" twice.'),
        ("said «ready» twice", "Ruiz said „ready“ twice."),
        ("a state-of-the-art chip", "It is a state‑of–the—art chip."),
        ("a semiconductor plant", "It is a semi\u00adconductor plant."),
        ("a semi\u00adconductor plant", "It is a semi\u200bconductor plant."),
        ("  sold 5 million  ", "Acme sold 5 million."),
        ("costs $1,299.99", "It costs $1,299.99."),
    ],
)
def test_exact_words_are_found_whatever_the_spaces_quotation_marks_and_hyphens(quote: str, text: str) -> None:
    found = find(quote, text)
    assert found is not None
    start, end = found
    assert find(text[start:end], quote) is not None
    assert text[start:end] == text[start:end].strip()


def test_the_place_found_is_in_the_text_as_it_was_given() -> None:
    text = "\u00a0 In  2026\u00a0Acme\u00ad sold “5\u202fmillion” chips – all of them."
    found = find('Acme sold "5 million" chips - all', text)
    assert found is not None
    assert text[found[0] : found[1]] == "Acme\u00ad sold “5\u202fmillion” chips – all"


@pytest.mark.parametrize(
    ("quote", "text"),
    [
        ("sold 6 million chips", "Acme sold 5 million chips."),
        ("Sold 5 million chips", "Acme sold 5 million chips."),
        ("sold 5 million chips", "Acme sold about 5 million chips."),
        ("5 million chips", "Acme sold 15 million chips."),
        ("5 million chips", "Acme sold 1.5 million chips."),
        ("000 chips", "Acme sold 5,000 chips."),
        ("sold 5", "Acme sold 5.5 million chips."),
        ("sold 5", "Acme sold 5,000 chips."),
        ("sold 5", "Acme sold 50 chips."),
        ("grew 5", "Sales grew 5% last year."),
        ("5 percent growth", "It had −5 percent growth."),
        ("able to ship", "Acme was unable to ship."),
        ("the art", "It opened the artists' hall."),
        ("bought the firm", "Acme bought the firm’s plant."),
        ("5 percent more", "It sold 2–5 percent more."),
        ("lasts 5", "It lasts 5-10 years."),
        ("", "Acme sold 5 million chips."),
        ("\u00ad \u00a0", "Acme sold 5 million chips."),
        ("anything", ""),
    ],
)
def test_other_words_other_numbers_and_parts_of_words_are_not_found(quote: str, text: str) -> None:
    assert find(quote, text) is None


def test_a_later_whole_match_is_found_after_a_partial_one() -> None:
    text = "Acme sold 15 million chips. Rivals sold 5 million chips."
    assert find("5 million chips", text) == (40, 55)


def test_every_sentence_of_a_text_is_found_in_it() -> None:
    text = "“We\u00a0sold 5.5 million,” she said. Prices — up 3% — rose.\n\nThe firm’s plant is in the U.S. today."
    for sentence in sentences(text):
        found = find(sentence, text)
        assert found is not None and text[found[0] : found[1]] == sentence


ARTICLE = (
    "Acme opened a plant in Ohio. The mayor came. Music played until late.\n\n"
    "Acme sold 5 million chips in 2025. Analysts had expected 4 million. The price stayed the same.\n\n"
    "Weather was good all week. Visitors ate cake.\n\n"
    "Rival Beta said Acme sold only 3 million chips. Acme denied that."
)


def test_the_passages_that_share_the_most_main_words_come_first() -> None:
    passages = closest("Acme sold 5 million chips.", ARTICLE)
    assert passages[0].startswith("Acme sold 5 million chips in 2025.")
    assert any("Rival Beta said Acme sold only 3 million chips." in passage for passage in passages)
    assert not any("cake" in passage for passage in passages)


def test_passages_are_the_texts_own_words_and_do_not_overlap() -> None:
    passages = closest("Acme sold 5 million chips.", ARTICLE, count=3)
    assert len(passages) == 3
    for passage in passages:
        assert passage in ARTICLE and 1 <= len(sentences(passage)) <= 3
    pieces = [piece for passage in passages for piece in sentences(passage)]
    assert len(pieces) == len(set(pieces))


def test_only_as_many_passages_as_asked_for() -> None:
    assert len(closest("Acme sold 5 million chips.", ARTICLE, count=1)) == 1
    assert closest("Acme sold 5 million chips.", ARTICLE, count=0) == ()


def test_a_text_that_shares_only_small_words_gives_no_passage() -> None:
    assert closest("The chip was sold by Acme.", "It was the end of the day. By then he had left.") == ()
    assert closest("The chip was sold by Acme.", "") == ()


def test_one_and_many_are_the_same_main_word() -> None:
    text = "Rain fell on Monday. The new chip failed in every phone. Trains were late."
    assert closest("Chips fail in phones.", text, count=1) == ("The new chip failed in every phone.",)


@pytest.mark.parametrize(
    "piece",
    ["Acme “sold 5 (million chips. ", "Acme sold chips. ", "‘a (b' ", "“a” ", ". ", "a.b.", "J. ", "\n ", "\n\n", "a", "“!” a ",
     ".", "あ。", "“！” ", "\"", " "],
)
def test_a_huge_text_is_handled_quickly(piece: str) -> None:
    text = "Acme sold chips. " + piece * (400_000 // len(piece)) + "a"
    started = time.monotonic()
    assert sentences(text)
    assert find("no such words", text) is None
    closest("Acme sold chips.", text)
    # Ten times what it takes, and far less than time that grows with the square of the length.
    assert time.monotonic() - started < 10
