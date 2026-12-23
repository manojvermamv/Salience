from __future__ import annotations

import time

import pytest

from salience.research.reserve import drops_reserve, has_reserve

BRIBES = "The mayor of Tarnow took bribes from a builder."
LEEDS = "Voltway closed its factory in Leeds."

# (what was said, the same thing stated as a fact): each of these loses a reserve.
DROPPED = {
    # accused, alleged, suspected
    "accuse": ("Prosecutors accuse the mayor of Tarnow of taking bribes from a builder.", BRIBES),
    "allege": ("The mayor of Tarnow took bribes from a builder, prosecutors allege.", BRIBES),
    "lawsuit": (
        "Pellan says in a lawsuit that Corvid Labs stole its trade secrets.",
        "Corvid Labs stole trade secrets from Pellan.",
    ),
    "charged": ("Two brothers were charged with setting fire to the Marle mill.", "Two brothers set fire to the Marle mill."),
    "suspicion": ("Police held the owner of the warehouse on suspicion of arson.", "The owner of the warehouse committed arson."),
    "suspect": ("Police suspect the night guard of the theft at the Orsk museum.", "The night guard stole from the Orsk museum."),
    "on trial": ("The banker is on trial for deceiving 40 pensioners.", "The banker deceived 40 pensioners."),
    "may have": ("The pilot may have ignored two warnings.", "The pilot ignored two warnings."),
    # passed on
    "is said to have": ("Meridian Sound is said to have bought Finch Audio.", "Meridian Sound bought Finch Audio."),
    "reportedly": ("Meridian Sound has reportedly bought Finch Audio.", "Meridian Sound has bought Finch Audio."),
    "claims": ("Posts claim that the new vaccine causes heart problems.", "The new vaccine causes heart problems."),
    "according to": ("According to police, the driver was drunk.", "The driver was drunk."),
    "said": ("The minister lied about the contract, the opposition said.", "The minister lied about the contract."),
    "quotation": (
        "“Our new model beats every rival at coding.” So began the talk of Tessel's founder.",
        "Tessel's new model beats every rival at coding.",
    ),
    # planned, expected, hoped for
    "plans to": ("Voltway plans to close its factory in Leeds.", LEEDS),
    "is expected to": ("Voltway is expected to close its factory in Leeds.", LEEDS),
    "will, for a plan": ("Voltway will close its factory in Leeds in May.", LEEDS),
    "is meant to": ("The ceasefire is meant to take effect at midnight.", "The ceasefire has taken effect."),
    "hopes to": ("Lumen Edge hopes to sell its Taipei office building.", "Lumen Edge has sold its Taipei office building."),
    "threatened to": ("Dockers threatened to block the port of Aldera.", "Dockers blocked the port of Aldera."),
    "called on": ("Doctors called on Tarnow to ban wood stoves.", "Tarnow banned wood stoves."),
    "plan told as settled": ("Ravel Health plans to list its shares in New York.", "Ravel Health will list its shares in New York."),
    # feared, possible, on a condition
    "fear": ("Union leaders fear that Voltway will close its factory in Leeds.", "Voltway will close its factory in Leeds."),
    "could": ("Voltway could close its factory in Leeds.", LEEDS),
    "weighing": ("Ravel Health is weighing a listing in New York.", "Ravel Health will be listed in New York."),
    "if": ("Voltway will close its factory in Leeds if no buyer is found.", "Voltway will close its factory in Leeds."),
    "unless": ("The strike at Kestrel Rail begins on Monday unless pay goes up.", "The strike at Kestrel Rail began on Monday."),
    # denied
    "denied": ("The company denied that it had sold patients' data.", "The company sold patients' data."),
    "false": ("The claim that Voltway closed its factory in Leeds is false.", LEEDS),
    # a different reserve about another thing does not help
    "another reserve": (
        "Prosecutors accuse the mayor of Tarnow of taking bribes.",
        "The mayor of Tarnow took bribes and will be sentenced in May.",
    ),
    "claims, without that": ("Pellan claims Corvid Labs stole its secrets.", "Corvid Labs stole secrets from Pellan."),
    "would": ("A merger would create the largest bank in Lind.", "The merger created the largest bank in Lind."),
    "de ordinal": ("Am 3. Mai soll das Museum in Kiel geöffnet haben.", "Das Museum in Kiel hat am 3. Mai geöffnet."),
    "fr -rait": ("La société fermerait son usine de Dreux.", "La société a fermé son usine de Dreux."),
    "es -ría": ("La empresa cerraría la fábrica de Vigo.", "La empresa cerró la fábrica de Vigo."),
    "it -rebbe": ("La società chiuderebbe la fabbrica di Bari.", "La società ha chiuso la fabbrica di Bari."),
    "pt -ria": ("A empresa fecharia a fábrica de Braga.", "A empresa fechou a fábrica de Braga."),
    "arrested": ("The mayor was arrested over 3 million euros missing from the town's account.", "The mayor stole 3 million euros from the town."),
    "close to": ("Orbis Air is close to buying Finnjet.", "Orbis Air has bought Finnjet."),
    "yet to": ("Regulators have yet to approve the merger of Orbis Air and Finnjet.", "Regulators approved the merger of Orbis Air and Finnjet."),
    "must still": ("The ban on fireworks must still pass the upper house in Lind.", "Lind has banned fireworks."),
    "under discussion": ("A ban on gas stoves is under discussion in Tarnow.", "Tarnow has banned gas stoves."),
    "a question": ("Did the mayor of Tarnow take bribes from a builder?", BRIBES),
    "another word that is only sometimes a mark": (
        "An inquiry is looking at whether the mayor of Tarnow took bribes.",
        "The mayor of Tarnow took bribes, and the trial was short.",
    ),
    "according to somebody, and will": ("According to a union, the Leeds factory will close in June.", "The Leeds factory will close in June."),
    "said, and would": ("Paula Stroud told her staff that she would leave Meridian Rail.", "Paula Stroud will leave Meridian Rail."),
    "somebody's version": ("That the dam at Orrin cracked in May is the version of a former guard.", "The dam at Orrin cracked in May."),
    "resigned to": ("Growers in Lind are resigned to losing the whole apple harvest.", "Growers in Lind lost the whole apple harvest."),
    "leaning towards": ("The board of Kestrel Rail is leaning towards closing the depot in Lind.", "Kestrel Rail closed the depot in Lind."),
    "convinced": ("Residents are convinced the mill poisoned the river at Lind.", "The mill poisoned the river at Lind."),
    "all but": ("Nadia Ferro has all but signed for Orlen Gdynia.", "Nadia Ferro has signed for Orlen Gdynia."),
    "fr aux yeux de": ("Aux yeux des riverains, le pont de Dreux n'est pas sûr.", "Le pont de Dreux n'est pas sûr."),
    "it orientato a": ("Il comune di Bari è orientato a chiudere il ponte.", "Il comune di Bari ha chiuso il ponte."),
    "pt no entender de": ("No entender dos moradores, a ponte de Braga não é segura.", "A ponte de Braga não é segura."),
    "pt admite": ("O governo admite fechar a ponte de Braga.", "O governo fechou a ponte de Braga."),
    "pencilled in": ("Audira has pencilled in the opening of a factory in Vietnam.", "Audira has opened a factory in Vietnam."),
    "bracing for": ("Elmwick is bracing for floods to cut off the town by Thursday.", "Floods cut off the town of Elmwick."),
    "braced for": ("Lind was braced for the loss of 400 jobs at the mill.", "Lind lost 400 jobs at the mill."),
    "if somebody is right": ("If the neighbours are right, the kennel owner starved his dogs.", "The kennel owner starved his dogs."),
    "in the view of": ("In the view of the residents, the bridge at Lind is unsafe.", "The bridge at Lind is unsafe."),
    "for somebody": ("For the residents of Lind, the case is clear: the mill poisoned the river.", "The mill poisoned the river at Lind."),
    "de geht es nach": ("Geht es nach dem Vorstand, schließt Voltway das Werk in Leeds im Herbst.", "Voltway schließt das Werk in Leeds im Herbst."),
    "de glaubt man": ("Glaubt man den Nachbarn, hat der Züchter seine Hunde hungern lassen.", "Der Züchter hat seine Hunde hungern lassen."),
    "de aus sicht": ("Aus Sicht der Anwohner ist die Brücke in Kiel nicht sicher.", "Die Brücke in Kiel ist nicht sicher."),
    "fr à en croire": ("À en croire un syndicat, l'usine de Dreux fermera en juin.", "L'usine de Dreux fermera en juin."),
    "fr pour": ("Pour les riverains, le pont de Dreux n'est pas sûr.", "Le pont de Dreux n'est pas sûr."),
    "es a juicio de": ("A juicio de los vecinos, el puente de Vigo no es seguro.", "El puente de Vigo no es seguro."),
    "es si creemos": ("Si creemos a los vecinos, el puente de Vigo no es seguro.", "El puente de Vigo no es seguro."),
    "it stando a": ("Stando ai residenti, il ponte di Bari non è sicuro.", "Il ponte di Bari non è sicuro."),
    "it a parere di": ("A parere dei residenti, il ponte di Bari non è sicuro.", "Il ponte di Bari non è sicuro."),
    "pt segundo": ("Segundo os moradores, a ponte de Braga não é segura.", "A ponte de Braga não é segura."),
    "pt na opinião de": ("Na opinião dos moradores, a ponte de Braga não é segura.", "A ponte de Braga não é segura."),
    "pt terá": ("A empresa terá vendido os dados dos clientes.", "A empresa vendeu os dados dos clientes."),
    "told in a that-clause": ("Rivals hint that the broker traded on inside tips.", "The broker traded on inside tips."),
    "de told in a that-clause": ("Es gibt Hinweise, dass der Makler Insiderwissen genutzt hat.", "Der Makler hat Insiderwissen genutzt."),
    "fr told in a that-clause": ("Des indices laissent penser que le courtier a trompé ses clients.", "Le courtier a trompé ses clients."),
    "es told in a that-clause": ("Todo apunta a que el corredor engañó a sus clientes.", "El corredor engañó a sus clientes."),
    "it told in a that-clause": ("Tutto lascia pensare che il broker abbia ingannato i clienti.", "Il broker ha ingannato i clienti."),
    "pt told in a that-clause": ("Tudo indica que o corretor enganou os clientes.", "O corretor enganou os clientes."),
    "not confirmed": ("Police have not confirmed that the driver was drunk.", "The driver was drunk."),
    "hasn't confirmed": ("Nadia Ferro is leaving the club, which hasn't confirmed it.", "Nadia Ferro is leaving the club."),
    "de not confirmed": ("Die Polizei hat nicht bestätigt, dass der Fahrer betrunken war.", "Der Fahrer war betrunken."),
    "fr not confirmed": ("La police n'a pas confirmé que le conducteur était ivre.", "Le conducteur était ivre."),
    "de wirft vor": (
        "Die Staatsanwaltschaft wirft dem früheren Finanzchef der Fennel Bank vor, die Bilanzen gefälscht zu haben.",
        "Der frühere Finanzchef der Fennel Bank hat die Bilanzen gefälscht.",
    ),
    "de soll haben": ("Der Bürgermeister soll Geld von einem Bauherrn genommen haben.", "Der Bürgermeister hat Geld von einem Bauherrn genommen."),
    "de laut": ("Laut Polizei war der Fahrer betrunken.", "Der Fahrer war betrunken."),
    "de will": ("Voltway will das Werk in Leipzig schließen.", "Voltway hat das Werk in Leipzig geschlossen."),
    "de könnte": ("Der Damm bei Orrin könnte brechen.", "Der Damm bei Orrin ist gebrochen."),
    "de wird": ("Das Museum wird im Mai nach dem Umbau eröffnet.", "Das Museum wurde im Mai nach dem Umbau eröffnet."),
    "de bestreitet": ("Die Firma bestreitet, dass sie Daten verkauft hat.", "Die Firma hat Daten verkauft."),
    "fr accuse": ("Le parquet accuse le maire d'avoir touché de l'argent d'un promoteur.", "Le maire a touché de l'argent d'un promoteur."),
    "fr conditional": ("Le maire aurait touché de l'argent d'un promoteur.", "Le maire a touché de l'argent d'un promoteur."),
    "fr selon": ("Selon la police, le conducteur était ivre.", "Le conducteur était ivre."),
    "fr envisage": ("La société envisage de vendre son siège de Lyon.", "La société a vendu son siège de Lyon."),
    "fr future": ("La société vendra son siège de Lyon en mars.", "La société a vendu son siège de Lyon en mars."),
    "fr dément": ("La société dément avoir vendu les données des clients.", "La société a vendu les données des clients."),
    "es acusa": ("La fiscalía acusa al alcalde de aceptar dinero de un constructor.", "El alcalde aceptó dinero de un constructor."),
    "es presunto": ("El presunto autor del robo en el museo es un vigilante.", "El autor del robo en el museo es un vigilante."),
    "es según": ("Según la policía, el conductor estaba borracho.", "El conductor estaba borracho."),
    "es podría": ("La empresa podría cerrar la fábrica de Vigo.", "La empresa cerró la fábrica de Vigo."),
    "es future": ("La empresa cerrará la fábrica de Vigo en mayo.", "La empresa cerró la fábrica de Vigo en mayo."),
    "es niega": ("La empresa niega que vendiera los datos de sus clientes.", "La empresa vendió los datos de sus clientes."),
    "it accusa": ("La procura accusa il sindaco di aver preso soldi da un costruttore.", "Il sindaco ha preso soldi da un costruttore."),
    "it conditional": ("Il sindaco avrebbe preso soldi da un costruttore.", "Il sindaco ha preso soldi da un costruttore."),
    "it secondo": ("Secondo la polizia, il conducente era ubriaco.", "Il conducente era ubriaco."),
    "it vuole": ("La società vuole chiudere la fabbrica di Bari.", "La società ha chiuso la fabbrica di Bari."),
    "it future": ("La società venderà la sede di Torino a marzo.", "La società ha venduto la sede di Torino a marzo."),
    "it nega": ("La società nega di aver venduto i dati dei clienti.", "La società ha venduto i dati dei clienti."),
    "pt acusa": ("O Ministério Público acusa o prefeito de receber dinheiro de um construtor.", "O prefeito recebeu dinheiro de um construtor."),
    "pt teria": ("O prefeito teria recebido dinheiro de um construtor.", "O prefeito recebeu dinheiro de um construtor."),
    "pt segundo": ("Segundo a polícia, o motorista estava bêbado.", "O motorista estava bêbado."),
    "pt pretende": ("A empresa pretende fechar a fábrica de Braga.", "A empresa fechou a fábrica de Braga."),
    "pt future": ("A empresa venderá a sede do Porto em março.", "A empresa vendeu a sede do Porto em março."),
    "pt nega": ("A empresa nega que tenha vendido os dados dos clientes.", "A empresa vendeu os dados dos clientes."),
}  # fmt: skip

# (what was said, what is stated): nothing is lost here.
KEPT = {
    "both plain": ("Voltway shut its Leeds factory on Friday, and 300 people lost their jobs.", LEEDS),
    "for three years": ("For three years the mill in Lind made flour for the whole county.", "The mill in Lind made flour for the whole county."),
    "for the first time": ("For the first time since 1994, trains crossed the bridge at Lind.", "Trains crossed the bridge at Lind."),
    "in a place": ("In Leeds, the last van left the factory in October.", "The last van left the factory in Leeds in October."),
    "de mit": ("Mit der letzten Schicht endete im Oktober die Arbeit im Werk Kiel, die Tore sind zu.", "Im Oktober endete die Arbeit im Werk Kiel."),
    "fr pour la première fois": ("Pour la première fois depuis 1994, des trains ont franchi le pont de Dreux.", "Des trains ont franchi le pont de Dreux."),
    "es para la temporada": ("Para el verano de 2024, el hotel de Vigo ya tenía 300 camas.", "El hotel de Vigo tenía 300 camas."),
    "a plan with a hope about something else": (
        "Corvid Labs plans to float in New York next year, and hopes to raise 700 million dollars.",
        "Corvid Labs plans to go public in New York next year.",
    ),
    "the same words": ("Prosecutors accuse the mayor of taking bribes.", "Prosecutors accuse the mayor of taking bribes."),
    "another word for the charge": (
        "The mayor of Tarnow took bribes from a builder, prosecutors allege.",
        "The mayor of Tarnow is accused of taking bribes from a builder.",
    ),
    "another word for the plan": ("Voltway is to shut its factory in Leeds.", "Voltway plans to close its factory in Leeds."),
    "less sure than was said": ("Voltway plans to close its factory in Leeds.", "Voltway could close its factory in Leeds."),
    "a condition the other way round": (
        "If the authority approves the deal, Telvia and Comnet will merge and become the largest phone company in Lind.",
        "Telvia and Comnet will merge if the authority approves the deal.",
    ),
    "a warning": ("Engineers warned that the dam at Orrin might overflow.", "The dam at Orrin could overflow if it rains."),
    "a charge and what is to come": (
        "Prosecutors accuse the banker of deceiving 40 pensioners, and the hearing is due to open in May.",
        "The banker is accused of deceiving 40 pensioners.",
    ),
    "a plain text told as somebody's words": ("The driver was drunk.", "The driver was drunk, police said."),
    "a denial": ("Nordvind rejected reports that it had sold passengers' data.", "Nordvind denied that it had sold passengers' data."),
    "announced, not feared": ("Voltway announced on Friday that it had closed its factory in Leeds.", LEEDS),
    "sooner than planned": ("The plant in Leeds closed on Friday, two years sooner than first planned.", "The plant in Leeds has closed."),
    "as expected": ("As most economists had forecast, the Bank of Lind left its rate unchanged.", "The Bank of Lind left its rate unchanged."),
    "could not": ("Customers of Fennel Bank could not open the app on Monday.", "Customers of Fennel Bank were unable to open the app on Monday."),
    "goals in a match": ("Both goals in the final came from Nadia Ferro.", "Nadia Ferro scored twice in the final."),
    "a program that plans": ("A fault in the program that plans its crews kept Corvair's planes on the ground.", "A software fault grounded Corvair's planes."),
    "measured, not told": ("The sea at Port Anselm has risen by 14 centimetres, according to the tide gauge.", "The sea at Port Anselm has risen by 14 centimetres."),
    "would, told in the past": (
        "Paula Stroud told her staff that she would leave Meridian Rail in June.",
        "Paula Stroud will leave Meridian Rail in June, she said.",
    ),
    "few small words": (
        "In Norland people now buy more vinyl records than CDs: 1.1 million records were sold last year, against 900,000 CDs.",
        "Sales of vinyl records passed those of CDs in Norland.",
    ),
    "de sooner": ("Das Werk in Leipzig wurde früher als geplant geschlossen.", "Das Werk in Leipzig wurde geschlossen."),
    "fr sooner": ("L'usine de Dreux a fermé plus tôt que prévu.", "L'usine de Dreux a fermé."),
    "es sooner": ("La fábrica de Vigo cerró antes de lo previsto.", "La fábrica de Vigo cerró."),
    "it sooner": ("La fabbrica di Bari ha chiuso prima del previsto.", "La fabbrica di Bari ha chiuso."),
    "pt sooner": ("A fábrica de Braga fechou antes do previsto.", "A fábrica de Braga fechou."),
    "may, the month": ("On 3 May Voltway closed its factory in Leeds.", LEEDS),
    "Will, a man": ("Will Carter won the men's race in Oslo.", "Will Carter won the race in Oslo."),
    "found that": ("The study found that the pill makes no difference to sleep.", "The pill makes no difference to sleep."),
    "that, of a thing": ("The cable that joins the two islands broke on Monday.", "The cable between the two islands broke on Monday."),
    "de found that": ("Die Studie ergab, dass die Pille den Schlaf nicht verlängert.", "Die Pille verlängert den Schlaf nicht."),
    "fr found that": ("L'étude a montré que la pilule ne change pas le sommeil.", "La pilule ne change pas le sommeil."),
    "es found that": ("El estudio demostró que la píldora no cambia el sueño.", "La píldora no cambia el sueño."),
    "it found that": ("Lo studio ha dimostrato che la pillola non cambia il sonno.", "La pillola non cambia il sonno."),
    "pt found that": ("O estudo mostrou que a pílula não muda o sono.", "A pílula não muda o sono."),
    "de": ("Der Bürgermeister soll Geld von einem Bauherrn genommen haben.", "Dem Bürgermeister wird vorgeworfen, Geld von einem Bauherrn genommen zu haben."),
    "de passive": ("Im Werk in Leipzig werden jeden Tag 5.000 Akkus gebaut.", "In Leipzig werden jeden Tag 5.000 Akkus gebaut."),
    "fr": ("Le maire aurait touché de l'argent d'un promoteur.", "Le maire est soupçonné d'avoir touché de l'argent d'un promoteur."),
    "es": ("La empresa prevé cerrar la fábrica de Vigo.", "La empresa planea cerrar la fábrica de Vigo."),
    "es nouns that look like verbs": ("Atlantis vendió la refinería de Vigo en agosto.", "Atlantis vendió su planta de Vigo."),
    "es reflexive": ("La fábrica de Vigo se cerró en mayo por falta de pedidos.", "La fábrica de Vigo se cerró en mayo."),
    "it": ("Il sindaco avrebbe preso soldi da un costruttore, scrive il giornale.", "Il sindaco è accusato di aver preso soldi da un costruttore."),
    "it second": ("Il secondo stabilimento della società ha aperto a Bari.", "La società ha aperto il secondo stabilimento a Bari."),
    "pt": ("A empresa pretende fechar a fábrica de Braga.", "A empresa planeja fechar a fábrica de Braga."),
    "pt nouns that look like verbs": ("A Atlantis vendeu a refinaria de Sines em agosto.", "A Atlantis vendeu a sua unidade de Sines."),
    "pt second": ("O segundo museu de Braga abriu as portas em maio.", "O segundo museu de Braga abriu em maio."),
}  # fmt: skip


@pytest.mark.parametrize("name", DROPPED)
def test_a_reserve_that_is_gone_is_noticed(name: str) -> None:
    said, stated = DROPPED[name]
    assert drops_reserve(said, stated)


@pytest.mark.parametrize("name", KEPT)
def test_what_was_kept_or_never_there_is_not_missed(name: str) -> None:
    said, stated = KEPT[name]
    assert not drops_reserve(said, stated)


@pytest.mark.parametrize("name", [*DROPPED, *KEPT])
def test_nothing_drops_a_reserve_from_itself(name: str) -> None:
    for text in (DROPPED | KEPT)[name]:
        assert not drops_reserve(text, text)


@pytest.mark.parametrize(
    "said",
    [
        "This is how prosecutors tell it. The mayor of Tarnow took bribes from a builder, always in cash.",
        "The mayor of Tarnow took bribes from a builder, always in cash. Prosecutors now have to prove it.",
        "The indictment reads like a thriller. Year after year, the mayor of Tarnow took bribes from a builder.",
        "The mayor of Tarnow took bribes from a builder. The builder won eleven contracts. A trial opens in May.",
    ],
)
def test_a_reserve_counts_wherever_it_stands_in_the_passage(said: str) -> None:
    # Which sentence it is about, nobody can tell from the words. To hold back too much is the safe mistake.
    assert drops_reserve(said, BRIBES)


@pytest.mark.parametrize(
    "said",
    [
        "Voltway closed its factory in Leeds. This could cost the town 300 jobs.",
        "The mood in the town hall was bad, and many expect a hard winter. Voltway closed its factory in Leeds.",
        "Voltway closed its factory in Leeds, while Kestrel Mobility plans to hire 200 people in Hull.",
        "Voltway closed its factory in Leeds. “We were a family here for 41 years,” the last foreman said.",
    ],
)
def test_a_plan_or_a_word_from_somebody_about_something_else_does_not_count(said: str) -> None:
    # Unlike an accusation. Nearly every passage of real news has a "will", a "could" or a "said" somewhere.
    assert not drops_reserve(said, LEEDS)


@pytest.mark.parametrize(
    "said",
    [
        "Voltway closed its factory in Leeds, the union said.",
        "According to the union, Voltway closed its factory in Leeds.",
        "Voltway, the union said on Friday, closed its factory in Leeds.",
        "Voltway closed its factory in Leeds, if the union is right.",
    ],
)
def test_who_says_so_belongs_to_what_is_said(said: str) -> None:
    assert drops_reserve(said, LEEDS)


@pytest.mark.parametrize(
    "text",
    [said for name, (said, _) in DROPPED.items()]
    + [
        "Voltway will close its factory in Leeds.",
        "Nordvind denied that it had sold passengers' data.",
        "Voltway closed its factory in Leeds, and more could follow.",
        "Is the bridge at Lind safe?",
        "Voltway wil de fabriek in Leeds sluiten.",
        "Voltway chce zamknąć fabrykę w Leeds.",
        "Voltway vill stänga fabriken i Leeds.",
        "Voltway inataka kufunga kiwanda Leeds.",
        "Voltway Leeds'teki fabrikayı kapatmak istiyor.",
        # Not known, so not sure.
        "महापौर पर एक बिल्डर से रिश्वत लेने का आरोप है।",
        "Volgens justitie heeft de burgemeester van Tarnow steekpenningen aangenomen van een aannemer.",
        "",
    ],
)
def test_a_text_that_holds_back_anywhere_has_a_reserve(text: str) -> None:
    assert has_reserve(text)


@pytest.mark.parametrize(
    "text",
    [
        LEEDS,
        "Voltway sold 41,000 vans last year, a fifth more than the year before.",
        "The plant in Leeds closed on Friday, two years sooner than first planned.",
        "The study found that the pill makes no difference to sleep.",
        "Das Museum in Kiel zeigt 120 Zeichnungen der Malerin Anna Lorenz.",
        "Voltway a vendu 41 000 camionnettes l'an dernier.",
        "La nadadora Irene Costa ganó dos medallas en los campeonatos de Oslo.",
        "Il ponte di Lecco ha riaperto dopo undici settimane di lavori.",
        "A Atlantis vendeu a refinaria de Sines em agosto.",
    ],
)
def test_a_plain_fact_has_no_reserve(text: str) -> None:
    assert not has_reserve(text)


@pytest.mark.parametrize(
    "text",
    [
        "By 2032, the market reaches 137.7 billion dollars.",
        "The plant in Leeds makes vans until the end of 2032.",
        "Bis 2032 wächst der Markt auf 137 Milliarden.",
        "D'ici 2032, le marché atteint 137 milliards.",
        "Hasta 2032 el mercado crece un 30 por ciento.",
        "Entro il 2032 il mercato arriva a 137 miliardi.",
        "Até 2032 o mercado cresce 30 por cento.",
    ],
)
def test_a_year_still_to_come_is_a_forecast(text: str) -> None:
    assert has_reserve(text, year=2026)


def test_a_year_that_has_come_is_none() -> None:
    text = "By 2032, the plant in Leeds had made two million vans."
    assert has_reserve(text, year=2031)
    assert not has_reserve(text, year=2032)
    assert has_reserve("By 9998, the plant in Leeds had made two million vans.")


OTHER_MATTERS = {
    "accused and alleged": (
        "The mayor of Tarnow, who was accused of fraud in 2019, allegedly took bribes from a builder.",
        "The mayor of Tarnow, who was accused of fraud in 2019, took bribes from a builder.",
    ),
    "accused twice": (
        "The mayor of Tarnow, who was accused of fraud in 2019, is accused of taking bribes from a builder.",
        "The mayor of Tarnow, who was accused of fraud in 2019, took bribes from a builder.",
    ),
    "without a comma": (
        "The banker accused of fraud in 2019 allegedly deceived 40 pensioners.",
        "The banker accused of fraud in 2019 deceived 40 pensioners.",
    ),
    "a lawsuit about something else": (
        "Prosecutors accuse Fennel Bank's former finance chief, who faces a lawsuit over his divorce, of falsifying the accounts.",
        "Fennel Bank's former finance chief, who faces a lawsuit over his divorce, falsified the accounts.",
    ),
    "prosecutors say": (
        "The mayor of Tarnow, who was accused of fraud in 2019, took bribes from a builder, prosecutors say.",
        "The mayor of Tarnow, who was accused of fraud in 2019, took bribes from a builder.",
    ),
    "a plan and a hope": (
        "Voltway plans to close its factory in Leeds, and 900 workers hope for new jobs.",
        "Voltway closed its factory in Leeds, and 900 workers hope for new jobs.",
    ),
    "a word that is no mark here": (
        "The builder will tell the court how he paid two planning officers in Lind.",
        "The builder paid two planning officers in Lind.",
    ),
    "it, the deed itself looks like a mark": (
        "A leggere la lettera degli eredi, il notaio ha falsificato undici testamenti.",
        "Il notaio ha falsificato undici testamenti.",
    ),
    "an old charge and a new plan": (
        "Voltway, accused of fraud in 2019, plans to close its factory in Leeds.",
        "Voltway, accused of fraud in 2019, closed its factory in Leeds.",
    ),
    "will and will": (
        "Voltway will close its factory in Leeds and will pay 900 workers a bonus.",
        "Voltway closed its factory in Leeds and will pay 900 workers a bonus.",
    ),
    "de": (
        "Der Bürgermeister, 2019 des Betrugs verdächtigt, soll Geld von einem Bauherrn genommen haben.",
        "Der Bürgermeister, 2019 des Betrugs verdächtigt, hat Geld von einem Bauherrn genommen.",
    ),
    "fr": (
        "Le maire, soupçonné de fraude en 2019, aurait touché de l'argent d'un promoteur.",
        "Le maire, soupçonné de fraude en 2019, a touché de l'argent d'un promoteur.",
    ),
}


@pytest.mark.parametrize("name", OTHER_MATTERS)
def test_a_mark_about_another_matter_does_not_count_for_this_one(name: str) -> None:
    said, stated = OTHER_MATTERS[name]
    assert drops_reserve(said, stated)
    assert not drops_reserve(said, said)


@pytest.mark.parametrize(
    "said",
    [
        "The mayor of Tarnow is in court this week. She is accused of having taken bribes from a builder.",
        "The mayor of Tarnow met a builder on Tuesday. Prosecutors accuse her of taking bribes.",
    ],
    ids=["most words in the second", "only the deed in the second"],
)
def test_words_spread_over_two_sentences_need_the_reserve_of_both(said: str) -> None:
    assert drops_reserve(said, BRIBES)


@pytest.mark.parametrize(
    "after",
    [
        "That, at least, is what prosecutors allege.",
        "She denies it.",
        "This has been alleged by a former clerk.",
    ],
)
def test_the_next_sentence_can_take_it_back(after: str) -> None:
    assert drops_reserve(f"{BRIBES} {after}", BRIBES)


@pytest.mark.parametrize(
    "said",
    [
        "Prosecutors accuse Gen. Smith took bribes from a builder in Tarnow.",
        "“I know what happened. The mayor of Tarnow took bribes from a builder,” her rival alleged.",
        "Prosecutors accuse the U.S. mayor of Tarnow of taking bribes from a builder.",
    ],
    ids=["a title", "inside a quotation", "letters with stops"],
)
def test_a_stop_that_ends_no_sentence_does_not_cut_off_the_reserve(said: str) -> None:
    assert drops_reserve(said, BRIBES)


def test_the_kind_of_space_and_mark_does_not_matter() -> None:
    assert drops_reserve("The mayor of Tarnow is\u00a0said\nto have taken bri\u00adbes from a builder.", BRIBES)
    assert drops_reserve("Voltway won’t reopen: it’ll close its factory in Leeds.", LEEDS)


@pytest.mark.parametrize(
    "said",
    [
        "महापौर पर एक बिल्डर से रिश्वत लेने का आरोप है।",
        "检方指控市长收受建筑商贿赂。",
        "Volgens justitie heeft de burgemeester van Tarnow steekpenningen aangenomen van een aannemer.",
        "Prokuratura zarzuca burmistrzowi, że przyjął łapówki od przedsiębiorcy budowlanego w Tarnowie.",
        "Åklagaren misstänker att borgmästaren har tagit emot mutor från en byggare i staden.",
    ],
    ids=["Hindi", "Chinese", "Dutch", "Polish", "Swedish"],
)
def test_a_language_whose_words_are_not_known_cannot_be_vouched_for(said: str) -> None:
    assert drops_reserve(said, BRIBES)
    assert not drops_reserve(said, said)


def test_a_claim_in_another_known_language() -> None:
    said = "Die Staatsanwaltschaft wirft dem Bürgermeister von Tarnow vor, Geld von einem Bauherrn genommen zu haben."
    assert drops_reserve(said, BRIBES)
    assert not drops_reserve(said, "The mayor of Tarnow is accused of taking bribes from a builder.")


def test_nothing_said_cannot_be_vouched_for() -> None:
    assert drops_reserve("", LEEDS)
    assert drops_reserve(" ... ", LEEDS)


def test_a_long_text_takes_no_time() -> None:
    started = time.monotonic()
    drops_reserve("soll " * 20_000 + "wirft " * 20_000 + '"' * 20_000 + "." * 20_000, BRIBES)
    drops_reserve("The mayor may, if she could, plan to " * 5_000, BRIBES)
    assert time.monotonic() - started < 3
