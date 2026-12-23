from __future__ import annotations

import time

import pytest

from salience.research.origins import names_of_publisher, outlets_named


@pytest.mark.parametrize(
    ("text", "outlet"),
    [
        # Well-known agencies and wires, however they are named.
        ("Acme won three orders, Reuters reported on Tuesday.", "reuters"),
        ("According to Reuters, Acme won three orders.", "reuters"),
        ("Acme won three orders, one person told Reuters.", "reuters"),
        ("In a report by the news agency Reuters, three buyers are named.", "reuters"),
        ("Reuters cited three people familiar with the matter.", "reuters"),
        ("Reuters news agency says Acme has stopped its shipments.", "reuters"),
        ("UBS estimates cited by Reuters show the same.", "reuters"),
        ("Acme declined to comment in a statement to Reuters.", "reuters"),
        ("Acme did not respond to a Reuters request for comment.", "reuters"),
        ("Shares rose, Reuters data showed.", "reuters"),
        ("TOKYO, Dec 23 (Reuters) - Acme won three orders.", "reuters"),
        ("A person told a Reuters reporter that the deal was done.", "reuters"),
        ("The deal was announced, according to Bloomberg News.", "bloomberg"),
        ("The Associated Press reported the deal on Monday.", "associatedpress"),
        ("The deal was done, the AP reported.", "associatedpress"),
        ("A minister told AP that the deal was done.", "associatedpress"),
        ("PARIS (AFP) – Acme won three orders.", "afp"),
        ("Acme won three orders. (With inputs from PTI)", "pti"),
        ("TOKYO, Dec. 23, 2026 /PRNewswire/ -- Acme won three orders.", "prnewswire"),
        ("TOKYO--(BUSINESS WIRE)--Acme won three orders.", "businesswire"),
        # Outlets that no list names, by what is said of them.
        ("The deal was first reported by The Information.", "information"),
        ("Semafor first reported the deal on Monday.", "semafor"),
        ("As reported by Semafor, the deal is done.", "semafor"),
        ("Semafor reported on Monday, citing people familiar with the matter, that the deal was done.", "semafor"),
        ("The deal was done, according to a report in Nikkei Asia.", "nikkeiasia"),
        ("The deal is done, Ruiz told Semafor in an interview.", "semafor"),
        ("“It is done,” Ruiz told Semafor.", "semafor"),
        ("Prices will rise, he told CNBC's \"Morning Bell\" on Monday.", "cnbc"),
        ("A memo seen by Semafor names three buyers.", "semafor"),
        ("(via 9to5Chips)", "9to5chips"),
        # Named more than once.
        ("Semafor reported on Monday that it was done. According to Semafor, three people know.", "semafor"),
        ("People told Semafor that the deal was done. The Semafor report names them.", "semafor"),
        ("The deal was first reported by Semafor. Semafor has offices in New York.", "semafor"),
        # "The" is part of the name.
        ("The deal is done, according to The Information. The Information Commissioner did not comment.", "information"),
        ("Via The Verge", "verge"),
        # By a name that only a newspaper or a broadcaster has.
        ("Acme spoke to the Financial Times about its plans.", "financialtimes"),
        ("According to The Financial Times, the deal is done.", "financialtimes"),
        ("The Financial Times revealed the deal.", "financialtimes"),
        ("Yet The New York Times reports that nobody has signed.", "newyorktimes"),
        ("The Times of India said the deal was done.", "timesofindia"),
        ("According to the BBC, the deal is done.", "bbc"),
        ("The FT said the deal was done.", "financialtimes"),
        # Any name that stands where a source of news stands.
        ("The deal is done, according to Bolt Weekly Digest.", "boltweeklydigest"),
        ("The deal is done, according to Chipworld.", "chipworld"),
        ("Chipworld has learned that the deal is done.", "chipworld"),
        ("The deal is done, per Chipworld.", "chipworld"),
        ("The deal is done, reports Chipworld.", "chipworld"),
        ("Citing Chipworld, the site said the deal was done.", "chipworld"),
        ("The plan was first published by Chipworld.", "chipworld"),
        ("Chipworld was first to report the plan.", "chipworld"),
        ("The news was broken by Chipworld.", "chipworld"),
        ("In its report, Axios says the deal is done.", "axios"),
        ("A Chipworld report said the deal was done.", "chipworld"),
        ("Axios said on Monday that the deal was done.", "axios"),
        ("The deal is done, according to the Information.", "information"),
        ("The deal is done, according to Politico.", "politico"),
        ("The deal is done, according to DigiTimes. DigiTimes is based in Taipei.", "digitimes"),
        # Agencies by their letters.
        ("The minister told news agency AFP that it was done.", "afp"),
        ("He told news agency PTI that it was done.", "pti"),
        ("An AFP journalist saw smoke over the plant.", "afp"),
        ("Police told AFP on Monday that it was done.", "afp"),
        ("He told The AP that it was done.", "associatedpress"),
        ("The AP's review found it.", "associatedpress"),
        ("State media Tass said it was done.", "tass"),
        ("State news agency SPA said it was done.", "spa"),
        # In other languages.
        ("Das teilte die Behörde der Deutschen Presse-Agentur mit.", "dpa"),
        ("Das sagte ein Sprecher der Nachrichtenagentur dpa.", "dpa"),
        ("Das sagte sie der dpa.", "dpa"),
        ("Der Verkauf ist beschlossen, laut Reuters.", "reuters"),
        ("Der Verkauf ist beschlossen, berichtet das Handelsblatt.", "handelsblatt"),
        ("Das sagte sie der Süddeutschen Zeitung.", "suddeutschezeitung"),
        ("La vente est faite, a-t-il déclaré à l'AFP.", "afp"),
        ("La vente est faite, selon l'agence de presse AFP.", "afp"),
        ("La vente est faite, a indiqué lundi à l’AFP le ministre.", "afp"),
        ("La vente est faite, selon Le Monde.", "monde"),
        ("La vente est faite, rapporte Mediapart.", "mediapart"),
        ("La venta está hecha, según informó EFE.", "efe"),
        ("El ministro lo dijo a la agencia EFE.", "efe"),
        ("La venta está hecha, según El País.", "pais"),
        ("La vendita è fatta, ha detto all'ANSA.", "ansa"),
        ("La vendita è fatta, secondo il Corriere della Sera.", "corrieredellasera"),
        ("A venda está feita, segundo a Folha de S.Paulo.", "folhadespaulo"),
        # A company's own release.
        ("Nvidia said in a blog post that the chip was ready. Nvidia's shares rose.", "nvidia"),
        ("The chip is ready, according to a press release from Nvidia. Nvidia sells it in May.", "nvidia"),
    ],
)  # fmt: skip
def test_an_outlet_that_a_report_rests_on_is_found(text: str, outlet: str) -> None:
    assert outlets_named(text) == {outlet}


@pytest.mark.parametrize(
    "text",
    [
        # Mentioned, but nothing rests on it.
        "A Reuters journalist was arrested in Tokyo on Monday.",
        "Police freed two Reuters reporters after a week.",
        "Shares of Thomson Reuters rose 3 percent.",
        "The study is by the Reuters Institute for the Study of Journalism.",
        "Michael Bloomberg gave 5 million dollars to the school.",
        "The former mayor, Mr. Bloomberg, was there.",
        "The AP government will build a second plant.",
        "Acme will start in AP, Kerala and Goa.",
        "The party, Pakistan Tehreek-e-Insaf (PTI), won three seats.",
        "People paid by UPI at most shops.",
        # Companies, people and offices that speak or are spoken to.
        "Nvidia said the chip was ready.",
        "Nvidia reported revenue of 57 billion dollars.",
        "Acme reported a profit on Tuesday.",
        "The fault was reported by OpenAI. OpenAI has mended it.",
        "According to Nvidia, the chip is ready. Nvidia will sell it in May.",
        "According to Krueger, the chip is ready. David Krueger teaches in Leeds.",
        "According to Ana Ruiz, the chip is ready.",
        "According to Dr. Lee, the chip is ready.",
        "Nvidia said in a statement that the chip was ready.",
        "Nvidia reported on Wednesday that sales rose.",
        "Zuckerberg told Meta employees he was sorry.",
        "The minister told Acme to stop.",
        "She told Tim Cook she was happy.",
        "The documents were seen by Judge Smith on Monday.",
        "Beijing told Washington that it was ready.",
        "He left Reuters in 2009.",
        "He once worked for The Associated Press.",
        "The Australian Federal Police (AFP) searched the plant. The AFP found nothing.",
        "The authority (DPA) fined Acme.",
        "Laut Polizei ist der Verkauf beschlossen.",
        "Sie kommen per Linienflug nach Leeds.",
        "A US-based news agency will sell the plant.",
        "Nach Angaben des Unternehmens ist der Verkauf beschlossen.",
        "Ruiz told reporters that the chip was ready.",
        "Ruiz told Congress that the chip was ready.",
        "Ruiz told the US Senate that the chip was ready.",
        "The minister told Intel to stop. Intel said it would.",
        "“Stop it,” Ruiz told Musk. Elon Musk did not answer.",
        "In an interview with Jensen Huang, the chip was shown. Huang said it was ready.",
        "According to White House Press Secretary Jo Doe, the bill was signed.",
        "Acme's plant was seen by Ruiz on Monday.",
        "Ruiz said on Tuesday, citing officials, that the deal was done. Ana Ruiz then left.",
        "Ruiz cited three people. Ana Ruiz then left.",
        "The judges, according to The Hague, will decide.",
        "The chip was sold via Amazon and in shops.",
        "",
    ],
)
def test_a_name_in_passing_or_of_someone_quoted_is_not_an_origin(text: str) -> None:
    assert outlets_named(text) == frozenset()


@pytest.mark.parametrize(
    ("text", "outlet"),
    [
        ("Das berichtet das „Handelsblatt“.", "handelsblatt"),
        ("Laut „Handelsblatt“ soll das Werk schließen.", "handelsblatt"),
        ("Das berichtet die „Süddeutsche Zeitung“ (SZ).", "suddeutschezeitung"),
        ("Laut »Chipwelt« soll das Werk schließen.", "chipwelt"),
        ("Laut ‚Chipwelt‘ soll das Werk schließen.", "chipwelt"),
        ("Selon « Les Echos », l'usine va fermer.", "echos"),
        ("Selon «\u00a0Les Echos\u00a0», l'usine va fermer.", "echos"),
        ("L'usine va fermer, rapporte «\u202fLes Echos\u202f».", "echos"),
        ("Secondo «Il Sole 24 Ore», la fabbrica chiuderà.", "sole24ore"),
        ("Secondo Il Sole 24 Ore la fabbrica chiuderà.", "sole24ore"),
        ("Selon France 24, l'usine va fermer.", "france24"),
        ("According to Chipworld 24 people were there.", "chipworld"),
        ("The site sold data, according to 404 Media.", "404media"),
        ("Das Werk schließt, berichtet 20 Minuten.", "20minuten"),
        ("On May 5 Chipworld reported that the plant will close.", "chipworld"),
        ("On Dec 23 Chipworld reported that the plant will close.", "chipworld"),
        ("Según ‹El País›, la planta cerrará.", "pais"),
        ("Segundo o “Chipmundo”, a fábrica vai fechar.", "chipmundo"),
        ('According to "ETNews", the plant will close.', "etnews"),
        ("According to “ETNews,” the plant will close.", "etnews"),
        ("According to 'ETNews', the plant will close.", "etnews"),
        ("According to ‘ETNews’, the plant will close.", "etnews"),
        ("“ETNews” reported on Monday that the plant will close.", "etnews"),
    ],
)
def test_an_outlet_inside_quotation_marks_is_the_same_as_without(text: str, outlet: str) -> None:
    assert outlets_named(text) == {outlet}


def test_the_name_of_an_outlet_can_hold_an_apostrophe() -> None:
    for text in (
        "The card is loud, according to Tom's Hardware.",
        "The card is loud, Tom’s Hardware reported on Monday.",
        "The card is loud, says a report by Tom's Hardware's Jo Doe.",
        "The card was first reported by Tom's Hardware.",
        "(via Tom's Hardware)",
    ):
        assert outlets_named(text) == {"tomshardware"}, text


def test_a_publisher_counts_where_a_source_stands_whatever_else_is_said_of_it() -> None:
    known = frozenset({"etnews", "carlsdigest"})
    for text in (
        "The plant will open, according to ETNews. ETNews said it would be in May.",
        "The plant will open, ETNews reported on Monday. ETNews's Jo Doe saw the letter.",
        "The opening was reported by ETNews. ETNews has offices in Seoul.",
        "Das Werk öffnet, berichtet ETNews. ETNews sagte nicht wann.",
        "Laut „ETNews“ öffnet das Werk. ETNews sagte nicht wann.",
        "Selon ETNews, l'usine va ouvrir. ETNews ne dit pas quand.",
        "Según ETNews, la planta abrirá. ETNews no dice cuándo.",
        "Segundo o ETNews, a fábrica vai abrir. ETNews não diz quando.",
        "Secondo ETNews, la fabbrica aprirà. ETNews non dice quando.",
    ):
        assert outlets_named(text, publishers=known) == {"etnews"}, text
        assert outlets_named(text) == frozenset(), text
    twice = "It rains, according to Carl's Digest. Carl's Digest is new."
    assert outlets_named(twice, publishers=known) == {"carlsdigest"}
    # That it is quoted is not enough.
    for text in ("ETNews said it opens.", "ETNews says so.", "An ETNews analysis was shown.", "ETNews wrote back."):
        assert outlets_named(text, publishers=known) == frozenset(), text


def test_a_title_and_a_credit_name_an_origin_too() -> None:
    assert outlets_named("Acme won.", title="Reuters: Acme wins three orders") == {"reuters"}
    assert outlets_named("Acme won.", title="Acme Wins Three Orders, Bloomberg Says") == {"bloomberg"}
    assert outlets_named("Acme won.", title="Reuters Journalist Told To Leave") == frozenset()
    assert outlets_named("Acme won.", credit="Associated Press") == {"associatedpress"}
    assert outlets_named("Acme won.", credit="AFP, Associated Press, dpa") == {"afp", "associatedpress", "dpa"}
    # A company is who a release is from, not an outlet.
    assert outlets_named("Acme won.", credit="Acme Corp") == frozenset()


def test_the_subject_of_an_article_is_known_by_its_title_too() -> None:
    text = "The chip is ready, according to Chipworld."
    assert outlets_named(text) == {"chipworld"}
    assert outlets_named(text, title="Chipworld builds a chip") == frozenset()


@pytest.mark.parametrize(
    ("publisher", "address", "names"),
    [
        ("Reuters", "https://www.reuters.com/a", {"reuters"}),
        ("BBC News", "https://www.bbc.co.uk/news/a", {"bbc"}),
        ("AP News", "https://apnews.com/article/a", {"associatedpress"}),
        ("Financial Times", "https://www.ft.com/content/a", {"financialtimes"}),
        ("The Verge", "https://www.theverge.com/a", {"verge", "theverge"}),
        ("Le Monde", "https://www.lemonde.fr/a", {"monde", "lemonde"}),
        ("El País", "https://elpais.com/a", {"pais", "elpais"}),
        ("NVIDIA Blog", "https://blogs.nvidia.com/a", {"nvidia"}),
        ("Acme Corp.", "https://www.acme.com/a", {"acme"}),
        ("GOV.UK", "https://www.gov.uk/a", {"govuk", "gov.uk"}),
        ("Gov.pl", "https://www.gov.pl/a", {"govpl", "gov.pl"}),
        ("Fox Business", "https://www.foxnews.com/a", {"foxbusiness", "foxnews", "fox"}),
        ("Tom's Hardware", "https://www.tomshardware.com/a", {"tomshardware"}),
        ("TNW | Semiconductors", "https://thenextweb.com/a", {"tnw", "thenextweb", "nextweb"}),
        ("", "https://finance.yahoo.com/a", {"yahoo"}),
        ("", "", set()),
        ("", "https://93.184.216.34/a", {"93.184.216.34"}),
    ],
)
def test_a_publisher_is_known_by_its_name_and_its_site(publisher: str, address: str, names: set[str]) -> None:
    assert names_of_publisher(publisher, address) == names


@pytest.mark.parametrize(
    "piece",
    ["A", "A.", "Reuters ", "told A ", "A & ", "a report by A ", "(via ", "Reuters A ", "according to Apple Inc ", "laut A ",
     "Apple reported ", "Apple reported a a a a a a a a a a ", "told Apple", "AFP ", "Apple Of And "],
)  # fmt: skip
def test_a_huge_text_is_searched_quickly(piece: str) -> None:
    started = time.process_time()
    outlets_named(piece * (200_000 // len(piece)))
    assert time.process_time() - started < 10


def test_a_text_of_very_many_names_is_searched_quickly() -> None:
    text = " ".join(f"Word{n % 977} of Apple{n} reported on Monday, he told Name{n}." for n in range(3500))
    started = time.process_time()
    outlets_named(text)
    assert time.process_time() - started < 3
