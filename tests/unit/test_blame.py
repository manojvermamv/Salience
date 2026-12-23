from __future__ import annotations

from collections.abc import Sequence

import pytest

from salience.research.blame import blames_someone, names_a_wrong
from salience.research.claim_judge import BlameAnswer, ClaimJudge, ClaimJudgeUnavailable, Compared, Picked
from salience.research.relevance import RelevanceTopic

WRONGS = {
    "bribes": ("en", "The mayor of Tarnow took bribes from a builder."),
    "fraud": ("en", "Oliver Trask defrauded 900 investors."),
    "theft": ("en", "Corvid Labs stole trade secrets from its rival Pellan."),
    "a lie": ("en", "The minister lied to parliament about the contract."),
    "sued": ("en", "Four users have sued the maker of the Lumo app."),
    "charged": ("en", "Two brothers from Marle were charged with arson."),
    "accused": ("en", "Rivals accuse Voltway of copying their design."),
    "convicted": ("en", "Marta Quell was convicted on Tuesday."),
    "fined": ("en", "Orbis Air was fined 2 million euros for late refunds."),
    "denied": ("en", "Tormetti denies that there are drums of solvent under the school yard."),
    "de denied": ("de", "Tormetti bestreitet, dass Fässer unter dem Schulhof liegen."),
    "fr denied": ("fr", "Tormetti nie que des fûts se trouvent sous la cour."),
    "es denied": ("es", "Tormetti niega que haya bidones bajo el patio del colegio."),
    "it denied": ("it", "Tormetti nega che ci siano bidoni sotto il cortile."),
    "pt denied": ("pt", "A Tormetti nega que haja bidões sob o pátio."),
    "de bribes": ("de", "Der Bürgermeister von Tarnow hat sich bestechen lassen."),
    "de fraud": ("de", "Ein Gericht hat den Reeder wegen Betrugs verurteilt."),
    "de theft": ("de", "Corvid Labs hat dem Rivalen Pellan Pläne gestohlen."),
    "fr fraud": ("fr", "Le banquier a été condamné pour escroquerie."),
    "fr lie": ("fr", "La ministre a menti au parlement."),
    "es bribes": ("es", "El alcalde de Tarnow cobró sobornos de un constructor."),
    "es theft": ("es", "El contable robó 600.000 euros a la fundación."),
    "it forged": ("it", "Il banchiere ha falsificato i conti della Fennel Bank."),
    "it accused": ("it", "Il sindaco è accusato di corruzione."),
    "pt embezzled": ("pt", "O tesoureiro foi condenado por corrupção."),
    "pt lie": ("pt", "O ministro mentiu ao parlamento sobre o contrato."),
}
# As they stand in real news, long and full of words that only sound like a wrong.
ORDINARY = {
    "a market": (
        "en",
        "The global Artificial Intelligence (AI) Edge Computing market, valued at US$21.5 billion in 2025, is projected "
        "to reach US$137.7 billion by 2032.",
    ),
    "a fraud check": ("en", "Banks run the model on the card reader itself, so that fraud detection takes 20 milliseconds."),
    "denied entry": ("en", "Two travellers were denied boarding because their visas had run out."),
    "an attack surface": ("en", "Keeping data on the device cuts latency and leaves attackers a smaller target."),
    "forged ahead": ("en", "The center also forged ahead with key milestones on the Dragonfly mission to Saturn’s moon Titan."),
    "a charge": ("en", "The robot, which charges in 40 minutes, took over the night shift at the Leeds warehouse in May."),
    "jobs": ("en", "Voltway will cut 300 jobs in Leeds and close the plant by the end of the year."),
    "a storm": ("en", "The storm killed 12 people and left 60,000 homes without power."),
    "de": ("de", "Hartmann Stahl senkte im Mai die Preise und nahm ein neues Werk mit 400 Stellen in Betrieb."),
    "fr": ("fr", "Voltway a volé la vedette à ses rivaux avec un fourgon qui se recharge en 20 minutes."),
    "es": ("es", "La presidenta inauguró un negocio de robots sin conductor que negocia con tres puertos."),
    "it": ("it", "La società ha aperto tre negozi mentre il mercato, stimato in 4 miliardi, cresce del 12 per cento."),
    "pt": ("pt", "O presidente inaugurou uma fábrica de baterias que processa 40 toneladas por dia."),
}


@pytest.mark.parametrize("name", WRONGS)
def test_a_word_for_a_wrong_is_enough(name: str) -> None:
    language, statement = WRONGS[name]
    assert names_a_wrong(statement, language)


@pytest.mark.parametrize("name", ORDINARY)
def test_ordinary_news_names_no_wrong(name: str) -> None:
    language, statement = ORDINARY[name]
    assert not names_a_wrong(statement, language)


def test_a_language_with_a_region_and_one_that_is_not_known() -> None:
    assert names_a_wrong("Die Reederei wurde wegen Betrugs verurteilt.", "de-AT")
    # Nothing is sure there, so the judge has to say.
    assert not names_a_wrong("वोल्टवे ने पिछले साल 41,000 वैन बेचीं।", "hi")


def test_hidden_characters_do_not_hide_a_word() -> None:
    assert names_a_wrong("Oliver Trask de\u00adfrauded 900 investors.", "en")


class Judge(ClaimJudge):
    """Gives one answer and remembers what it was asked."""

    def __init__(self, answer: BlameAnswer | None) -> None:
        self.answer = answer
        self.asked: list[tuple[str, str]] = []

    async def pick(self, topic: RelevanceTopic, sentences: Sequence[str]) -> Picked:
        raise NotImplementedError

    async def compare(self, claim: str, passages: Sequence[str]) -> Compared:
        raise NotImplementedError

    async def blame(self, statement: str, language: str) -> BlameAnswer:
        self.asked.append((statement, language))
        if self.answer is None:
            raise ClaimJudgeUnavailable("the claim judge took too long")
        return self.answer


SOLD = "Voltway sold 41,000 vans last year."


@pytest.mark.asyncio
@pytest.mark.parametrize(("answer", "blames"), [("yes", True), ("unsure", True), ("no", False), (None, True)])
async def test_only_a_clear_no_from_the_judge_clears_a_statement(answer: BlameAnswer | None, blames: bool) -> None:
    judge = Judge(answer)

    assert await blames_someone(SOLD, "en", judge) is blames
    assert judge.asked == [(SOLD, "en")]


@pytest.mark.asyncio
async def test_a_sure_word_needs_no_judge() -> None:
    judge = Judge("no")

    assert await blames_someone("Voltway bribed a minister.", "en", judge)
    assert judge.asked == []
