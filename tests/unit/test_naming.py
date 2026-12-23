from __future__ import annotations

import pytest

from salience.research.naming import names_someone

NAMED = {
    "a company": ("en", "The Bramble chip uses 40 milliwatts while it listens."),
    "two words at the start": ("en", "Bramble Semiconductor has begun selling a chip that recognises speech."),
    "a person": ("en", "On Tuesday the board named Mira Okafor as its director."),
    "a title and a name": ("en", "Yesterday President Alder opened the new bridge."),
    "a place that says which": ("en", "The mayor of Tarnow resigned on Monday."),
    "a place that acts": ("en", "Last year Portugal sold more cork than ever."),
    "letters": ("en", "BASF cut 400 jobs at its largest plant."),
    "a capital inside": ("en", "OpenChip sells a model that runs on phones."),
    "a first word": ("en", "Voltway sold 41,000 vans last year, a fifth more than the year before."),
    "a first word with an apostrophe": ("en", "Audira's new plant makes 4,000 hearing aids a day."),
    "a name after a place": ("en", "On Tuesday in Berlin, Norvane showed a chip that needs no network."),
    "names after a place": ("en", "Two retailers in Japan, Hoshino Mart and Kitano, have tested the cameras since May."),
    "a German first word": ("de", "Voltway verkaufte im vergangenen Jahr 41.000 Lieferwagen."),
    "a French first word": ("fr", "Voltway a vendu 41 000 camionnettes l'an dernier."),
    "a Spanish first word": ("es", "Voltway vendió 41.000 furgonetas el año pasado."),
    "an Italian first word": ("it", "Voltway ha venduto 41.000 furgoni l'anno scorso."),
    "a Portuguese first word": ("pt", "Voltway vendeu 41.000 furgonetas no ano passado."),
    "a body": ("en", "About 21,000 wolves live there, according to the European Union."),
    "a German firm": ("de", "Die Fennel Bank wurde am Montag bestraft."),
    "a German title and name": ("de", "Am Dienstag trat Bürgermeister Huber zurück."),
    "German letters": ("de", "Der Autobauer VW streicht 400 Stellen."),
    "French": ("fr", "Le groupe Valmer a fermé son usine."),
    "Spanish": ("es", "La alcaldesa Lucía Prado dimitió el lunes."),
    "Italian": ("it", "La società Ferrotel ha aperto un centro dati."),
    "Portuguese": ("pt", "A petrolífera Atlantis vendeu dois navios."),
}
NOT_NAMED = {
    "the company": ("en", "The company said profits rose."),
    "they": ("en", "They had bought 200 kilos of ammonium nitrate from a farm supplier, the court heard."),
    "she, and a day": ("en", "She was treated in hospital for a broken wrist on Monday."),
    "the club, and a day": ("en", "The club was fined 50,000 euros on Monday."),
    "a month": ("en", "Eleven people have died from the batch since October."),
    "only where": ("en", "The company opened a second plant in Ghent."),
    "only where, in more words": ("en", "The club bought a stadium in the United Kingdom in March."),
    "only where, at the start": ("en", "In Leeds, the company laid off 200 people."),
    "a nationality": ("en", "The German company said profits rose."),
    "an office without a name": ("en", "On Friday the Prime Minister signed the law."),
    "common letters": ("en", "The CEO said the AI model would be sold on CDs."),
    "a common first word": ("en", "Yesterday the figure doubled for the third time."),
    "a first word for how many": ("en", "Most of them went to parcel firms."),
    "a German common first word": ("de", "Gestern wurde die Fabrik geschlossen."),
    "a French common first word": ("fr", "Hier, la société a fermé son usine."),
    "a Spanish common first word": ("es", "Ayer la empresa cerró la fábrica."),
    "an Italian common first word": ("it", "Ieri la società ha chiuso la fabbrica."),
    "a Portuguese common first word": ("pt", "Ontem a empresa fechou a fábrica."),
    "I": ("en", "Last year I sold 300 jars."),
    "after a quotation mark": ("en", "The coach said: “Everybody played well on Saturday.”"),
    "a headline": ("en", "Five Habits That Give Job Seekers An Edge"),
    "German nouns": ("de", "Der Verein wurde am Montag wegen Betrugs zu einer Strafe von 50.000 Euro verurteilt."),
    "German nouns without an article": ("de", "Das Unternehmen kaufte Holz von Bauern in Hessen."),
    "a French place": ("fr", "La société a ouvert une usine à Dreux en mars."),
    "a Spanish place": ("es", "La empresa abrió una fábrica en Vigo."),
    "an Italian place": ("it", "La società ha aperto una fabbrica a Bari."),
    "a Portuguese place": ("pt", "A empresa abriu uma fábrica no Porto em maio."),
}


@pytest.mark.parametrize("name", NAMED)
def test_a_name_is_seen(name: str) -> None:
    language, sentence = NAMED[name]
    assert names_someone(sentence, [sentence], language)


@pytest.mark.parametrize("name", NOT_NAMED)
def test_what_names_nobody_is_seen_too(name: str) -> None:
    language, sentence = NOT_NAMED[name]
    assert not names_someone(sentence, [sentence], language)


def test_a_first_word_that_is_also_an_ordinary_word_is_not_a_name() -> None:
    article = ["Workers stopped on Monday.", "The union Workers United called it a success.", "Other workers went home."]
    assert not names_someone(article[0], article, "en")


def test_a_german_word_that_the_article_uses_as_a_noun_is_not_a_name() -> None:
    # A noun has a capital too, but it also stands behind an article or an adjective.
    noun = "Holz wurde letztes Jahr teurer."
    assert not names_someone(noun, [noun, "Bauern verkaufen Holz.", "Das Holz kommt aus dem Süden."], "de")
    firm = "Norvane verkaufte letztes Jahr drei Millionen Chips."
    assert names_someone(firm, [firm, "Kunden warteten Monate auf Chips von Norvane."], "de")
    # The verb often stands before the name.
    assert names_someone(firm, [firm, "Im Mai eröffnete Norvane ein zweites Werk."], "de")


@pytest.mark.parametrize("language", ["en-GB", "EN", "en_US"])
def test_a_language_with_a_region(language: str) -> None:
    assert not names_someone("The German company said profits rose.", [], language)


def test_where_letters_have_no_capitals_only_the_judge_can_tell() -> None:
    assert names_someone("कंपनी ने अक्टूबर में 320 कर्मचारियों को निकाला।", [], "hi")
    assert names_someone("公司十月裁员三百二十人。", [], "zh")


def test_nothing_names_nobody() -> None:
    assert not names_someone("", [], "en")
    assert not names_someone("... 42!", [], "en")
