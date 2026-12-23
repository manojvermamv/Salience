from __future__ import annotations

import time

import pytest

from salience.research.blame import blames_someone

BLAMES = {
    "bribes": ("en", "The mayor of Tarnow took bribes from a builder."),
    "fraud": ("en", "Oliver Trask defrauded 900 investors."),
    "theft": ("en", "Corvid Labs stole trade secrets from its rival Pellan."),
    "a lie": ("en", "The minister lied to parliament about the contract."),
    "hiding": ("en", "Senvia hid the side effects of its sleep drug for two years."),
    "abuse": ("en", "The coach of the Denholm Rovers hit a player."),
    "killing": ("en", "Two officers of the Lind police killed a man at a road block."),
    "copying": ("en", "Tessel copied parts of a rival's program."),
    "polluting": ("en", "Brightwater Foods poisoned the river Cane with ammonia."),
    "a broken rule": ("en", "Kestrel Mobility broke the rules on working hours."),
    "a recall": ("en", "Voltway recalled 12,000 vans."),
    "investigated": ("en", "Regulators are investigating Fennel Bank."),
    "sued": ("en", "Four users have sued the maker of the Lumo app."),
    "charged": ("en", "Two brothers from Marle were charged with arson."),
    "dismissed": ("en", "Audira dismissed its finance chief after an audit."),
    "convicted": ("en", "Marta Quell was convicted of embezzling 3 million euros."),
    "admitted": ("en", "Halden Robotics admitted that its robot had hurt a worker."),
    "fined": ("en", "Orbis Air was fined 2 million euros for late refunds."),
    "failed to": ("en", "Kestrel Rail failed to tell passengers about the closure."),
    "without a permit": ("en", "Greenholm Homes built 40 flats without a permit."),
    "denied": ("en", "Hoshino Mart denied that it had sold spoiled fish."),
    "a harmless verb and then a wrong": ("en", "Norvane opened a plant in Lind and poisoned the well beside it."),
    "ignored a storm": ("en", "Kestrel Rail ignored the storm warnings, and 12 people died."),
    "recorded": ("en", "The Lumo app recorded its users' conversations."),
    "laid off": ("en", "Kestrel Mobility laid off 320 workers in October."),
    "invented results": ("en", "Dr Ada Voss invented the results of her sleep study."),
    "de invented results": ("de", "Doktor Voss erfand die Ergebnisse der Studie."),
    "fr invented results": ("fr", "Le docteur Voss a inventé les résultats de l'étude."),
    "es invented results": ("es", "El doctor Voss inventó los resultados del estudio."),
    "it invented results": ("it", "Il dottor Voss ha inventato i risultati dello studio."),
    "pt invented results": ("pt", "O doutor Voss inventou os resultados do estudo."),
    "changed results": ("en", "Dr Ada Voss changed the results of her sleep study."),
    "a drug for an illness": ("en", "Senvia's cancer drug killed 12 patients."),
    "a drug against an illness": ("en", "The Senvia drug against malaria killed 12 patients."),
    "a barrier for storms": ("en", "Kestrel Rail destroyed the storm barrier at Lind."),
    "deaths in a storm, but by somebody": ("en", "Kestrel Rail killed 12 people in the storm."),
    "it helps and it kills": ("en", "The Senvia pill protects the heart but killed 12 patients."),
    "de a drug for an illness": ("de", "Das Krebsmittel von Senvia tötete 12 Patienten."),
    "fr a drug for an illness": ("fr", "Le médicament de Senvia contre la grippe a tué 12 patients."),
    "private data": ("en", "The Lumo app sold its users' messages to an advertiser."),
    "de private data": ("de", "Audira verkaufte die Daten ihrer Kunden."),
    "fr private data": ("fr", "Audira a vendu les données de ses clients."),
    "es private data": ("es", "Audira vendió los datos de sus clientes."),
    "it private data": ("it", "Audira ha venduto i dati dei suoi clienti."),
    "pt private data": ("pt", "A Audira vendeu os dados dos seus clientes."),
    "without telling": ("en", "Audira opened its users' files without telling them."),
    "de": ("de", "Der Bürgermeister von Tarnow hat sich bestechen lassen."),
    "de without a permit": ("de", "Voltway baute die Halle ohne Genehmigung."),
    "fr without a permit": ("fr", "Voltway a construit le hangar sans autorisation."),
    "es without a permit": ("es", "Voltway construyó la nave sin licencia."),
    "it without a permit": ("it", "Voltway ha costruito il capannone senza permesso."),
    "pt without a permit": ("pt", "A Voltway construiu o armazém sem licença."),
    "de theft": ("de", "Corvid Labs hat dem Rivalen Pellan Pläne gestohlen."),
    "de recall": ("de", "Voltway ruft 12.000 Lieferwagen zurück."),
    "fr": ("fr", "L'ancien directeur a détourné 300 000 euros."),
    "fr lie": ("fr", "La ministre a menti au parlement."),
    "es": ("es", "El alcalde de Tarnow cobró sobornos de un constructor."),
    "es theft": ("es", "El contable robó 600.000 euros a la fundación."),
    "it": ("it", "Il ministro ha mentito al parlamento sul contratto."),
    "it never": ("it", "La Ferrotel ha venduto apparecchi mai provati."),
    "it forged": ("it", "Il banchiere ha falsificato i conti della Fennel Bank."),
    "pt": ("pt", "A prefeita Lúcia Prado desviou verbas da saúde."),
    "pt lie": ("pt", "O ministro mentiu ao parlamento sobre o contrato."),
}
# Words that are in no list. What is not known to be harmless is taken for blame.
NOT_KNOWN = {
    "en": ("en", "The accountant Judith Farrow siphoned 600,000 pounds out of the charity."),
    "en beside a harmless verb": ("en", "Fennel Bank opened accounts and wangled fees out of 9,000 customers."),
    # These verbs are harmless in most sentences, and not in all.
    "en passed off": ("en", "Audira passed off a rival's hearing aid as its own."),
    "en cooked": ("en", "Fennel Bank cooked its books for six years."),
    "en covered": ("en", "Kestrel Rail covered its tracks after the crash."),
    "es changed": ("es", "El doctor Voss cambió los resultados del estudio."),
    "it changed": ("it", "Il dottor Voss ha cambiato i risultati dello studio."),
    "pt changed": ("pt", "O doutor Voss mudou os resultados do estudo."),
    "fr added": ("fr", "Le docteur Voss a ajouté douze patients à son étude."),
    "en made": ("en", "The researcher made his results prettier than they were."),
    "de": ("de", "Der Verwalter zweigte 600.000 Euro vom Konto der Stiftung ab."),
    "fr": ("fr", "La comptable a siphonné le compte de la fondation."),
    "es": ("es", "El administrador sisó 600.000 euros a la fundación."),
    "it": ("it", "Il contabile ha prosciugato il conto della fondazione."),
    "pt": ("pt", "O contador surrupiou 600 mil euros da fundação."),
}
HARMLESS = {
    "sold": ("en", "Voltway sold 41,000 vans last year."),
    "a storm": ("en", "The storm killed 12 people."),
    "died in a flood": ("en", "Twelve people died in the flood in the Elm valley."),
    "a storm with a name": ("en", "The storm Ulla destroyed 40 houses on Wednesday."),
    "killed by a storm": ("en", "Twelve people were killed by the storm in Galicia."),
    "de died in a flood": ("de", "Zwölf Menschen starben bei dem Hochwasser im Elmtal."),
    "an earthquake": ("en", "An earthquake destroyed 300 houses in the town of Marrat."),
    "opened": ("en", "Audira opened a factory in Vietnam on Monday."),
    "a size": ("en", "The Lind tower is 320 metres tall."),
    "a record": ("en", "The bridge at Lind is the longest in the country."),
    "fewer deaths": ("en", "The vaccine halved the number of deaths among children in Recife."),
    "won": ("en", "Kade Lindqvist won the women's marathon in Oslo."),
    "prices": ("en", "Rents in Bergdorf rose faster than wages last year."),
    "a merger": ("en", "Telvia and Comnet will merge in March."),
    "a robot": ("en", "Halden Robotics sells its warehouse robot in Japan."),
    "a diesel bus": ("en", "The town of Sarnow replaced its last diesel bus with an electric one."),
    "a broker": ("en", "The broker Olin Marsh opened an office in Lind."),
    "a secretary": ("en", "The secretary of Orlen Gdynia published the club's history."),
    "without a connection": ("en", "The Bramble chip recognises speech without an internet connection."),
    "one charge": ("en", "The Clear 3 lasts 26 hours on one charge."),
    "es president": ("es", "La presidenta Lucía Prado inauguró un negocio de bicicletas en Vigo."),
    "it shops": ("it", "La società Ferrotel ha aperto tre negozi a Bari mentre il centro cresce."),
    "pt president": ("pt", "O presidente Nuno Sá inaugurou uma fábrica de baterias em Braga."),
    "de": ("de", "Voltway verkaufte im vergangenen Jahr 41.000 Lieferwagen."),
    "de May": ("de", "Voltway eröffnete im Mai ein Werk in Leipzig."),
    "fr May": ("fr", "Voltway a ouvert une usine à Dreux en mai."),
    "de storm": ("de", "Der Sturm hat 12 Menschen getötet."),
    "de opened": ("de", "Das Museum in Kiel wurde nach dem Umbau eröffnet."),
    "fr": ("fr", "Voltway a vendu 41 000 camionnettes l'an dernier."),
    "fr storm": ("fr", "La tempête a tué 12 personnes."),
    "es": ("es", "Voltway vendió 41.000 furgonetas el año pasado."),
    "es storm": ("es", "La tormenta mató a 12 personas."),
    "it": ("it", "Voltway ha venduto 41.000 furgoni l'anno scorso."),
    "it storm": ("it", "La tempesta ha ucciso 12 persone."),
    "pt": ("pt", "Voltway vendeu 41.000 furgonetas no ano passado."),
    "pt storm": ("pt", "A tempestade matou 12 pessoas."),
}


@pytest.mark.parametrize("name", BLAMES)
def test_a_wrong_is_blame(name: str) -> None:
    language, statement = BLAMES[name]
    assert blames_someone(statement, language)


@pytest.mark.parametrize("name", NOT_KNOWN)
def test_what_is_not_known_to_be_harmless_is_blame(name: str) -> None:
    language, statement = NOT_KNOWN[name]
    assert blames_someone(statement, language)


@pytest.mark.parametrize("name", HARMLESS)
def test_what_is_known_to_be_harmless_is_not(name: str) -> None:
    language, statement = HARMLESS[name]
    assert not blames_someone(statement, language)


def test_english_is_the_language_when_none_is_given() -> None:
    assert not blames_someone("Voltway sold 41,000 vans last year.")
    assert blames_someone("Voltway recalled 12,000 vans.")


@pytest.mark.parametrize("language", ["de-AT", "DE", "de_CH"])
def test_a_language_with_a_region(language: str) -> None:
    assert not blames_someone("Voltway verkaufte im vergangenen Jahr 41.000 Lieferwagen.", language)


@pytest.mark.parametrize(
    ("language", "statement"),
    [
        ("hi", "वोल्टवे ने पिछले साल 41,000 वैन बेचीं।"),
        ("nl", "Voltway verkocht vorig jaar 41.000 bestelwagens."),
        ("", "Voltway sold 41,000 vans last year."),
    ],
)
def test_in_a_language_whose_words_are_not_known_everything_is_blame(language: str, statement: str) -> None:
    assert blames_someone(statement, language)


def test_the_language_given_may_be_wrong() -> None:
    # A goal in English can have a German source. English words say nothing about it, though some look the same.
    assert blames_someone("Der Bürgermeister von Tarnow hat sich bestechen lassen.", "en")
    assert blames_someone("Der Verwalter hat das Land der Stiftung an sich gebracht.", "en")


def test_nothing_to_read_is_blame() -> None:
    assert blames_someone("")
    assert blames_someone(" ... ")


def test_kinds_of_mark_and_space_do_not_matter() -> None:
    assert blames_someone("Voltway re\u00adcalled 12,000 vans.")
    assert blames_someone("Voltway\u00a0didn’t tell its customers about the cracks.")


def test_a_long_text_takes_no_time() -> None:
    started = time.monotonic()
    blames_someone("sold " * 50_000)
    assert time.monotonic() - started < 2
