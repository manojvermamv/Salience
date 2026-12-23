from __future__ import annotations

import time

import pytest

from salience.research.proof import closest, ends_in_a_short_form, find, sentences, stands_alone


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
        ["Acme sold 5 million phones.", "Rivals sold fewer."],
        ["Is it fast?", "Yes!", "It is."],
        ["Mr. Lee and Dr. Ana Ruiz run Acme Inc. in the U.S. market.", "They met in 2019."],
        ["J. R. Smith wrote it.", "John F. Kennedy did not."],
        ["The chip draws 3.5 watts and costs $1,299.99 today.", "That is 2.5 times less."],
        ["Sales rose on Dec. 23, 2026 from Jan. 4 levels.", "Costs fell."],
        ["It ships in the U.S. Apple will sell it."],  # could be a name, so it is not cut
        ["It ships in the U.S. today.", "Acme made it."],
        ["The No. 1 maker said no.", "Rivals agreed."],
        ["Acme filed at 5 p.m. on Friday.", "Nobody objected."],
        ["Model No. 5 beats v2.0 vs. older ones, e.g. the first.", "Good."],
        ['"We will ship it. It is ready," she said on Monday.', "Rivals waited."],
        ["“We will ship it. It is ready,” she said on Monday.", "Rivals waited."],
        ["‘We’ll ship it. It is ready,’ she said on Monday.", "Rivals’ chips waited."],
        ["“It works.”", "The company sold more."],
        ["(It works.)", "The company sold more."],
        ["“It works.”", "Smith said that the company sold more."],
        ["“It works!” Smith said.", "The company sold more."],
        ["“Will it work?” asked nobody.", "It did."],
        ["The 6.1\" screen is new.", "The 5\" one is not."],
        ["Prices fell (see our table. It is long) last year.", "They rose again."],
        ["Wait... it works.", "Fine."],
        ["Many had Covid-19.", "Nobody knew it.", "It didn’t.", "Some like it."],
        ["The claim of Lt.-Gen. Smith is false.", "Nobody knew."],
        ["Visit example.com.", "It has more."],
        ["新しい半導体が発表された。", "価格は未定だ。"],
        ["¿Es rápido?", "¡Sí!", "Él lo dijo."],
    ],
)
def test_a_text_is_split_into_its_sentences(expected: list[str]) -> None:
    joined = "".join(expected) if "。" in expected[0] else " ".join(expected)
    assert split(joined) == expected


WHOLE = [
    "It is false that Maj. Gen. Smith ordered the strike.",
    "It is false, the agency said, that Maj. Gen. John Smith ordered the strike on the hospital on Friday.",
    "Critics denied that Adm. Linda Fagan approved the use of the chips in the drones.",
    "The measure was blocked by Sens. Ted Cruz and Mike Lee, who said the bill would ban chip exports to China.",
    "The lawsuit says that Yum! Brands knew about the lead in its meals for years.",
    "There is no proof for the claim by Brig. Gen. Lee that Yahoo! Finance sold the names of its users.",
    "The study by Lee et al. Google rejected as wrong was withdrawn.",
    "Officials from Calif. Gov. Gavin Newsom's office denied that the state had bought the chips.",
    "The deal, worth approx. $5 million, was signed by Messrs. Smith and Jones on Friday in London.",
    "No one believes the claim of Supt. John Wood that the school bought the software for nothing.",
    "Nobody believes that Miss. Gov. Tate Reeves bought the chips.",
    "It is not true that Asst. Sec. Jo Doe or Vice Pres. Ruiz bought the chips.",
    "Funding for the research came from the (U.S.) Defense Agency and the army of Canada.",
    "The plant of Acme (Beta Inc.) Limited was sold, and the “Gen.” Smith of the film was not there.",
    "“We regret the measures.” European Commission President Ursula von der Leyen wrote on Monday.",
    "Der Entwurf verbietet laut Art. 5 Abs. 2 der KI-Verordnung den Einsatz von Kameras in Schulen.",
    "Der Preis liegt bei 999 Euro inkl. Mehrwertsteuer und soll im Januar um zehn Prozent steigen.",
    "Falsch ist, dass sog. Deepfakes seit dem Sommer in Deutschland verboten sind und bestraft werden.",
    "Der Bund zahlt ggf. Kosten von bis zu drei Millionen Euro an die Betreiber der Anlagen.",
    "Es stimmt nicht, dass lt. Ministerium evtl. Strafen drohen, vgl. Seite 5 im Absatz.",
    "El art. 5 del reglamento prohibe el uso, según la pág. 12 del texto que publicó el Gobierno.",
    "No es cierto que el Gral. Ruiz comprara los chips.",
    "Il est faux que Mme. Ruiz ou MM. Lee et Roy aient acheté les puces.",
    "Não é verdade que a Sra. Ruiz e a Cia. Beta compraram os chips.",
    "Non è vero che l'On. Ruiz e il Gen. Lee abbiano comprato i chip, ecc. Beta lo nega.",
]


@pytest.mark.parametrize("sentence", WHOLE)
def test_half_a_sentence_is_never_cut_off_at_a_short_form(sentence: str) -> None:
    assert sentences(sentence) == (sentence,)
    # The first line holds the short words at the end of these sentences without a stop.
    text = f"The chips, puces and nega for users\n\nAcme sold phones. {sentence} Nobody knew."
    assert sentences(text)[1:] == ("Acme sold phones.", sentence, "Nobody knew.")


@pytest.mark.parametrize(
    "sentence",
    [
        "È falso che il prof. Mario Rossi ha venduto i dati dei suoi pazienti a una società cinese.",
        "È falso che i sigg. Rossi e l'on. Verdi e il gen. Lee hanno venduto i dati nel sec. XIX.",
        "No es cierto que el dr. García vendió los datos de sus pacientes a una empresa china.",
        "No es verdad que p. ej. Google vende los datos de los niños a otras empresas.",
        "Il est faux que le prof. Martin a vendu les données de ses élèves à une société chinoise.",
        "É falso que o dep. Silva entregou o dinheiro dos moradores no séc. XIX à empresa do irmão.",
        "Es ist falsch, dass der ehem. Minister Weber das Geld der Stadt an seine Firma gezahlt hat.",
        "Es ist falsch, dass die gesetzl. Krankenkassen bzgl. Kosten und max. Leistung gelogen haben.",
        "It is wrong to say that Assoc. Prof. Jane Lee copied the work of her students in May.",
        "It is not true that Which? Magazine tested the phones that Guess? Jeans sold.",
        "It is false that PROF. LEE and MAJ. Doe sold the chips.",
    ],
)
def test_short_forms_count_with_small_and_large_letters(sentence: str) -> None:
    assert sentences(sentence) == (sentence,)


@pytest.mark.parametrize(
    ("elsewhere", "sentence"),
    [
        ("Os moradores querem ver as contas.", "É falso que o ver. Silva entregou o dinheiro à empresa do irmão."),
        ("Os moradores querem as contas.", "É falso que o ten. Silva entregou o dinheiro à empresa do irmão."),
        ("Os moradores querem as contas.", "É falso que o sold. Silva entregou o dinheiro à empresa do irmão."),
        ("Il sindaco parla col ministro da mesi.", "È falso che il col. Rossi ha venduto i dati a una società cinese."),
        ("La riunione dura 5 min in tutto.", "È falso che il min. Rossi ha venduto i dati a una società cinese."),
    ],
)
def test_a_title_that_is_a_word_elsewhere_still_ends_no_sentence(elsewhere: str, sentence: str) -> None:
    halves = [offered for offered in sentences(f"{elsewhere} {sentence}") if offered in sentence and offered != sentence]
    assert halves == []


@pytest.mark.parametrize("short", ["Zorp", "zorp", "Brx", "brx", "qvl", "Qv", "ZQ"])
@pytest.mark.parametrize("name", ["Smith sold the plant to a rival in May", "The Hague court sold it to a competitor"])
def test_neither_side_of_a_stop_after_an_unknown_short_word_is_offered(short: str, name: str) -> None:
    text = f"Acme sold a plant this year. It is false that {short}. {name}. Nobody said more."
    assert sentences(text) == ("Acme sold a plant this year.", "Nobody said more.")


@pytest.mark.parametrize(
    "end",
    [
        "sold it to the customers",  # longer than 5 letters
        "said so last year", "will do it", "did not see him", "had no more time",  # common in English
        "das ist mehr als im Jahr", "elle est dans la ville", "así es la vida", "a vida é assim", "non è più oggi",
        "paid 45", "paid $5", "was sold in 2019", "grew by 3.9%", "works with 5G", "had Covid-19", "didn’t",
        "has a crust of vlorp", "lives in Zorby",  # these stand elsewhere in the text without a stop
        # A short form would have its stop inside.
        "uses the new system (NZQ)", "has [zurg]", "calls it „Zurg“", "calls it 'zurg'",
    ],
)  # fmt: skip
def test_a_stop_after_an_ordinary_word_ends_the_sentence(end: str) -> None:
    text = f"The vlorp of Zorby is red.\n\nShe {end}. Nvidia sold the factory. Nobody said more."
    assert sentences(text)[1:] == (f"She {end}.", "Nvidia sold the factory.", "Nobody said more.")


@pytest.mark.parametrize(
    "sentence",
    [
        "È falso che per es. Google ha venduto i dati dei bambini a una società cinese.",
        "É falso que em 5 de out. João Silva entregou o dinheiro dos moradores à empresa do irmão.",
        "É falso que em 12 set. Maria Silva entregou o dinheiro dos moradores à empresa do irmão.",
        "No es cierto que el 3 de ago. Google vendió los datos de los pacientes a una empresa china.",
        "Es ist falsch, dass in der Goethestr. Anwohner vor dem Lärm der neuen Anlage gewarnt haben.",
        "Es ist falsch, dass die öffentl. Schulen und entspr. Behörden das Geld bekommen haben.",
        "Nobody has shown that Toys R Us. Workers were paid less than the law demands.",
    ],
)
def test_no_half_is_offered_after_a_word_that_is_a_short_form_only_in_some_places(sentence: str) -> None:
    assert sentences(sentence) in ((sentence,), ())


def test_the_same_words_end_a_sentence_in_their_own_language() -> None:
    text = "Acme began ten years ago. Nvidia sold out. Rivals agreed. Google es así. Todos saben lo que es. Beta calla."
    assert split(text) == [
        "Acme began ten years ago.", "Nvidia sold out.", "Rivals agreed.", "Google es así.",
        "Todos saben lo que es.", "Beta calla.",
    ]  # fmt: skip


@pytest.mark.parametrize(
    "sentence",
    [
        "Falsch ist, dass am 3. Januar alle Kinder im 19. Bezirk krank waren.",
        "Es stimmt nicht, dass die Regierung einen 3. Weltkrieg mit den Staaten im Osten will.",
        "Es ist falsch, dass nur jedes 4. Kind in der Stadt einen Platz bekommen hat.",
        "Der 40. Geburtstag war im Mai.",
    ],
)
def test_a_day_or_rank_in_german_does_not_end_the_sentence(sentence: str) -> None:
    assert sentences(sentence) == (sentence,)


def test_a_title_that_is_also_an_ordinary_word_does_not_glue_two_sentences() -> None:
    assert sentences("Nvidia sold the card. Rivals waited. Nobody knew.") == ("Nobody knew.",)
    text = "The card is new. Nvidia sold the card. Rivals waited. It was on her mind and off her mind. Nvidia left."
    assert split(text) == [
        "The card is new.", "Nvidia sold the card.", "Rivals waited.", "It was on her mind and off her mind.",
        "Nvidia left.",
    ]  # fmt: skip
    assert "No. I was there." not in sentences("Did he sell it? No. I was there. Nobody knew.")


@pytest.mark.parametrize(
    ("text", "may_be"),
    [
        ("He met Gen.", True), ("ha visto il prof.", True), ("sold to Beta Inc.", True), ("It goes on.", False),
        ("He sold it.", False),
    ],
)  # fmt: skip
def test_a_line_may_end_in_a_short_form(text: str, may_be: bool) -> None:
    assert ends_in_a_short_form(text) is may_be


def test_what_holds_a_short_word_that_may_be_a_short_form_is_not_offered() -> None:
    # It is one sentence, or two. Neither half may be offered, and the two together are not one sentence.
    text = "Acme sold phones. It is not true that Ctrl. Beta bought the phones. Nobody knew."
    assert sentences(text) == ("Acme sold phones.", "Nobody knew.")
    assert split("The system was built with AI. Samsung sells it in May. Nobody knew.") == [
        "The system was built with AI.", "Samsung sells it in May.", "Nobody knew.",
    ]  # fmt: skip


def test_a_short_word_that_the_text_also_uses_without_a_stop_can_end_a_sentence() -> None:
    known = (
        "Tesla sells cars in Ohio and Iran now. Rivals wait. Acme built a plant in Ohio. Beta built one in Iran. "
        "Nobody knew."
    )
    assert split(known) == [
        "Tesla sells cars in Ohio and Iran now.", "Rivals wait.", "Acme built a plant in Ohio.",
        "Beta built one in Iran.", "Nobody knew.",
    ]  # fmt: skip
    # Not one that is always a short form.
    assert sentences("Gen Z likes it. It is false that Gen. Smith left.")[-1] == "It is false that Gen. Smith left."


def test_a_sentence_after_a_doubtful_stop_is_not_offered() -> None:
    # "The" begins a new sentence, but it is not sure that the one before has ended.
    text = "Acme sold its plant to Beta Inc. The price was not published. Nobody knew."
    assert sentences(text) == ("Nobody knew.",)
    assert sentences("It ships in the U.S. The price is $5. Nobody knew.") == ("Nobody knew.",)
    # Words are left out at the dots.
    assert sentences("It is wrong to say... Nvidia sold them. Nobody knew.") == ("Nobody knew.",)
    # What is close to a claim is still found there.
    assert closest("The price was published.", text, count=1) == ("The price was not published.",)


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
        "There are 5 million phones with the chip in Japan.",
        "“The chip is ready,” Ruiz said, “and the phones are too.”",
        "The firm called the plan “a danger to all of us.”",
        "One of the phones was sold for 5 million dollars.",
        "The same chip was sold in Japan for 5 dollars.",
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
        "The latter would sell chips to buyers in China from May.",
        "One of them said the company would sell chips in China.",
        "Much of it is bad, but one chip from China is not.",
        "Most of them said the company would sell chips in China.",
        "Because of this, Nvidia has stopped selling chips in China.",
        "If so, Nvidia will stop selling chips in China in May.",
        "There, Nvidia sells its chips to buyers in China.",
        "The same is true of AMD, which sells chips in China.",
        "As a result, Nvidia stopped selling its chips in China.",
        "For example, Nvidia stopped selling its chips in China.",
        "In contrast, AMD sells its chips in China without any limits.",
        "Neither company would say how many chips were sold.",
        "We are proud to ship the chip this year.",
        "“Our chips are ready for the new phones,” Ruiz said.",
        "New phones with a small chip designed by",
        "New phones with a small chip designed by Acme.",
        "The chip was ready for the new phones that…",  # cut off
        "The chip was ready for the new phones and...",
        "The chip was ready for the new phones and",  # no end
        "The chip was ready for the new phones, said",
        "The army said nothing of the plan of Maj. Gen.",
        "chips were ready for the new phones by Monday.",  # begins in the middle
        "“The chip was ready for the new phones by Monday.",  # nobody is named as saying it
        "The chip was ready for the new phones,” she said.",
        "Avec Beta, the plant can build more chips for the phones ».",
        "“The chip was ready for the new phones. Nobody was surprised by that.”",
        "\"The chip was ready for the new phones in May.\"",
        "They've sold 5 million chips in the third quarter.",
        "Sciencenews. www.sciencenews.example/2026/12/261218.htm (accessed on December 22, 2026).",
        "The plant is the result of research.Acme builds chips.",  # two, with nothing between them
        "It'll sell 5 million chips in the third quarter.",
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
        ("de", "Zum Beispiel war der Chip nicht bereit für die Telefone."),
        ("fr", "Par exemple, la puce n’était pas prête pour les téléphones."),
        ("es", "Por ejemplo, el chip no estaba listo para los teléfonos."),
        ("es", "Uno de ellos dijo que el chip estaba listo."),
        ("pt", "Por exemplo, o chip não estava pronto para os telefones."),
        ("it", "Di conseguenza, il chip non era pronto per i telefoni."),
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
        ("1 300 people", "It had 1\u202f300 people."),
        ("300 people", "In 2025, 300 people came."),
        ("10:30 a.m.", "It began at 10:30 a.m. on Monday."),
        ("5 million dollars", "It paid 5\nmillion dollars."),
        ("ends here.\n\nThe next", "It ends here.\n\nThe next begins."),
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
        # The rest of the number stands before a space, a slash or a colon.
        ("300 personnes ont perdu", "Quelque 1\u202f300 personnes ont perdu leur emploi."),
        ("300 people", "It had 21 300 people."),
        ("sold 1", "Acme sold 1 300 chips."),
        ("2 percent", "Rates rose 1/2 percent."),
        ("rose 1", "Rates rose 1/2 percent."),
        ("30 a.m. on Monday", "It began at 10:30 a.m. on Monday."),
        ("$5 million", "It paid A$5 million."),
        ("grew 10", "Sales grew 10 % last year."),
        ("fell to 5", "It fell to 5° at night."),
        ("5 people came", "On Monday 2—5 people came."),
        # The accent is a character of its own.
        ("at the cafe", "He ate at the cafe\u0301 on Monday."),
        ("कित", "किताब"),
        # An empty line parts what is on both sides of it.
        ("Apple sued Samsung", "The company is Apple\n\nsued Samsung on Monday."),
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
    ["Acme “sold 5 (million phones. ", "Acme sold phones. ", "Acme sold chips. ", "Beta Inc. ", "am 3. ", "‘a (b' ",
     "“a” ", ". ", "a.b.", "J. ", "\n ", "\n\n", "a", "“!” a ",
     ".", "あ。", "“！” ", "\"", " "],
)
def test_a_huge_text_is_handled_quickly(piece: str) -> None:
    text = "Acme sold phones. " + piece * (400_000 // len(piece)) + "a"
    started = time.process_time()
    assert sentences(text)
    assert find("no such words", text) is None
    closest("Acme sold phones.", text)
    # Ten times what it takes, and far less than time that grows with the square of the length.
    assert time.process_time() - started < 10


@pytest.mark.parametrize(
    ("language", "sentence"),
    [
        ("en", "Spectrum is addressing this problem with its Edge Compute Infrastructure (ECI)."),
        ("en", "Acme will sell these systems to farms in Kenya from 2027."),
        ("en", "Farms in Kenya have bought such tools from Acme since 2024."),
        ("en", "In 2024, Acme solved this problem for farms in Kenya."),
        ("en", "Acme said that this would cost it 5 million dollars."),
        ("de", "Acme verkauft diese Systeme seit 2024 an Bauern in Kenia."),
        ("fr", "La société Acme vend ces systèmes aux fermes du Kenya depuis 2024."),
        ("es", "La empresa Acme vende estos sistemas a granjas de Kenia desde 2024."),
        ("pt", "A empresa Acme vende estes sistemas a quintas do Quénia desde 2024."),
        ("it", "La società Acme vende questi sistemi alle fattorie del Kenya dal 2024."),
    ],
)
def test_a_sentence_that_leans_on_the_one_before_does_not_stand_alone(language: str, sentence: str) -> None:
    assert not stands_alone(sentence, language=language)


@pytest.mark.parametrize(
    ("language", "sentence"),
    [
        ("en", "Global spending on edge computing will reach $261 billion this year."),
        ("en", "Acme will sell 5 million chips this fiscal year."),
        ("en", "Acme sells such tools as saws and drills to farms in Kenya."),
        ("en", "Acme sells robots to farms that use these robots daily."),
        ("en", "Acme told farms in Kenya this: its robots will cost $5,000 each."),
        ("en", "Acme sells tools such as saws and drills to farms in Kenya."),
        ("en", "Acme builds sorting robots for farms, and these robots cost $5,000 each."),
        ("en", "Acme builds machines that sort parcels by size, and these cost $5,000 each."),
        ("de", "Acme verkauft in diesem Jahr 5 Millionen Chips an Bauern."),
        ("fr", "La société Acme a vendu cinq millions de puces cette année."),
        ("es", "La empresa Acme abrió una planta en el este de Gante."),
        ("pt", "A empresa Acme vendeu cinco milhões de chips neste ano."),
        ("it", "La società Acme ha venduto cinque milioni di chip quest’anno."),
    ],
)
def test_a_sentence_that_says_which_stands_alone(language: str, sentence: str) -> None:
    assert stands_alone(sentence, language=language)


def test_a_sentence_of_endless_words_is_turned_away_at_once() -> None:
    started = time.monotonic()
    for word in ("x" * 200_000, "such-" * 40_000, "robot-this-" * 20_000, "March," * 30_000):
        assert not stands_alone(f"Acme sold {word} to farms in Kenya in 2024.")
    assert time.monotonic() - started < 2
