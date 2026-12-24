"""The writer's shapes, and what is checked in a script before anyone speaks it."""

import pytest
from pydantic import ValidationError

from salience.studio.writing import (
    ScriptAnswer,
    ScriptClaim,
    ScriptGiven,
    ScriptLine,
    ScriptShot,
    SearchWordsAnswer,
    check_script,
)


CLAIMS = (
    ScriptClaim(claim_id="c-1", text="Bosch checks 2,000 brake parts an hour with small computers beside the line."),
    ScriptClaim(claim_id="c-2", text="A faulty part is found in 20 milliseconds, twenty-five times faster than ever."),
    ScriptClaim(claim_id="c-3", text="The pictures never leave the factory.", said_by="Hannover Messe"),
)
GIVEN = ScriptGiven(
    topic="Edge AI in factories",
    objective="Show why a factory checks its parts on small computers beside the machines.",
    audience="People who run small workshops",
    actions=("A camera looks at parts on a moving line", "A worker takes a faulty part away"),
    claims=CLAIMS,
    seconds=30,
)
SHOTS = (
    ScriptShot(action=1, wanted="A camera above a line of metal parts", search=("factory line camera",)),
    ScriptShot(action=2, wanted="A worker lifting a part off the line", search=("worker factory part",)),
)
GOOD = ScriptAnswer(
    headline="Small computers that catch bad parts",
    lines=(
        ScriptLine(text="Beside the line at Bosch, computers check 2000 brake parts an hour.", claims=(1,), shot=1),
        ScriptLine(text="They find a faulty one in twenty milliseconds.", claims=(2,), shot=2),
        ScriptLine(text="Hannover Messe says: The pictures never leave the factory.", claims=(3,), shot=2),
    ),
    shots=SHOTS,
)


def with_line(text: str, claims: tuple[int, ...] = (1,), shot: int = 1) -> ScriptAnswer:
    return GOOD.model_copy(update={"lines": (ScriptLine(text=text, claims=claims, shot=shot), *GOOD.lines[1:])})


def test_a_right_script_has_nothing_wrong():
    assert check_script(GIVEN, GOOD) == ()


@pytest.mark.parametrize(
    ("line", "wrong"),
    [
        ("Small computers check 3,000 parts an hour.", "3000"),
        ("Small computers check two million parts an hour.", "2000000"),
        ("Small computers check 2.5 thousand parts an hour.", "2500"),
        ("Small computers check forty parts an hour.", "40"),
        ("Small computers check dozens of parts an hour.", "12"),
        ("Small computers check twice as many parts.", "2"),
        ("Half of the parts are checked.", "0.5"),
        ("Computers have checked parts since the 1990s.", "1990"),
        # Right for another claim, but this line does not rest on it.
        ("Small computers check a part in 20 milliseconds.", "20"),
    ],
)
def test_a_number_that_is_not_in_the_lines_claims_is_found(line, wrong):
    found = check_script(GIVEN, with_line(line))
    assert len(found) == 1
    assert found[0] == f"Line 1 has the number {wrong}, which is not in what it rests on."


@pytest.mark.parametrize(
    "line",
    [
        "Small computers check two thousand parts an hour.",
        "Small computers check 2 000 parts an hour.",
        "Small computers check 2,000 parts, one after the other.",
    ],
)
def test_a_number_may_be_written_another_way(line):
    assert check_script(GIVEN, with_line(line)) == ()


@pytest.mark.parametrize("line", ["It is 25 times faster.", "It is twenty five times faster."])
def test_a_number_may_be_written_out_with_or_without_a_hyphen(line):
    assert check_script(GIVEN, with_line(line, claims=(2,))) == ()


def told(claim: str, line: str) -> tuple[str, ...]:
    """What is wrong with a script whose first line rests on this claim."""
    given = GIVEN.model_copy(update={"claims": (ScriptClaim(claim_id="c", text=claim), *CLAIMS[1:])})
    return check_script(given, with_line(line))


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("5,200", "five thousand two hundred"),
        ("245", "two hundred and forty-five"),
        ("2,500", "two thousand and five hundred"),
        ("2.5 million", "2,500,000"),
        ("2.5 million", "two and a half million"),
        ("500,000", "half a million"),
        ("100", "a hundred"),
        ("1,000,000", "one million"),
        ("50%", "fifty percent"),
        ("50%", "half"),
        ("25 percent", "a quarter"),
        ("75%", "three quarters"),
        ("24", "two dozen"),
        ("6", "half a dozen"),
        ("2/3", "two thirds"),
        ("⅔", "two-thirds"),
        ("½", "half"),
        ("2½", "two and a half"),
        ("0.25", "a quarter"),
        ("ten times", "tenfold"),
        ("100", "hundredfold"),
        ("a hundred-fold", "100"),
        ("the 1990s", "the nineties"),
        ("a tenth", "one tenth"),
        ("between 100 and 200", "between one hundred and two hundred"),
        ("between 2,000 and 5,000", "between two thousand and five thousand"),
        ("between 20 and 30", "between twenty and thirty"),
        ("100 and 5", "between one hundred and five"),
    ],
)
def test_the_same_number_is_known_however_it_is_written(one, other):
    for claim, line in ((one, other), (other, one)):
        if (claim, line) == ("the nineties", "the 1990s"):
            continue  # a claim that names no century does not say which one it is
        assert told(f"They checked {claim} parts.", f"They checked {line} parts.") == ()
        assert len(told(f"They checked {claim} parts.", f"They checked {line} parts and three more.")) == 1


@pytest.mark.parametrize(
    ("claim", "line", "number"),
    [
        ("One in 10 parts is bad.", "A third of the parts are bad.", "1/3"),
        ("One in 10 parts is bad.", "Two thirds of the parts are bad.", "2/3"),
        ("One in 10 parts is bad.", "A quarter is bad.", "0.25"),
        ("One in 10 parts is bad.", "½ of the parts are bad.", "0.5"),
        ("One in 10 parts is bad.", "Half of the parts are bad.", "0.5"),
        ("One in 10 parts is bad.", "A dozen parts are bad.", "12"),
        ("Costs fell by 3% in 2024.", "Costs fell a hundredfold.", "100"),
        ("Costs fell by 3% in 2024.", "Costs fell twofold.", "2"),
        ("Costs fell by 3% in 2024.", "In the nineties, costs fell.", "90"),
        ("Costs fell in the nineties.", "In the 1890s, costs fell.", "1890"),
        ("The plant has 25 machines.", "A quarter of the machines stand still.", "0.25"),
        ("They checked between 100 and 200 parts.", "They checked two hundred and one parts.", "201"),
    ],
)
def test_a_part_a_multiple_or_a_decade_is_a_number_too(claim, line, number):
    assert told(claim, line) == (f"Line 1 has the number {number}, which is not in what it rests on.",)


@pytest.mark.parametrize(
    ("line", "name"),
    [
        ("Small computers at Siemens check every part.", "Siemens"),
        ("Small computers by NVIDIA check every part.", "NVIDIA"),
        ("NVIDIA computers check every part.", "NVIDIA"),
        ("Small computers in Germany check every part.", "Germany"),
        ("The iPhone checks every part.", "iPhone"),
        ("Toyota Motor checks every part.", "Motor"),
        ("Small computers check every part, says “Siemens”.", "Siemens"),
        ("Small computers check every part at Müller's.", "Müller"),
        ("Every part is checked, says Dr. Miller.", "Miller"),
        ("Small computers check every part at İşbank.", "İşbank"),
    ],
)
def test_a_name_that_is_not_in_the_lines_claims_is_found(line, name):
    assert f"Line 1 has the name {name}, which is not in what it rests on." in check_script(GIVEN, with_line(line))


@pytest.mark.parametrize(
    "line",
    [
        "Bosch's small computers check every part.",
        "BOSCH uses small computers.",
        "Edge AI checks every part.",
        "Why wait? Small computers check every part. Now I'm sure: They do.",
        "“Small computers check every part.” That is all.",
    ],
)
def test_a_name_from_the_claims_or_the_topic_and_the_start_of_a_sentence_are_fine(line):
    assert check_script(GIVEN, with_line(line)) == ()


def test_a_line_must_name_who_says_a_claim_that_needs_it():
    found = check_script(GIVEN, with_line("The pictures never leave the factory.", claims=(3,)))
    assert found == ("Line 1 does not say that this comes from Hannover Messe.",)


@pytest.mark.parametrize(
    ("said_by", "line", "names_it"),
    [
        ("Nvidia", "Nvidia's new chip cuts power use.", False),
        ("Nvidia", "The new chip by Nvidia cuts power use.", False),
        ("Nvidia", "Nvidia says that its new chip cuts power use.", False),
        ("Nvidia", "Its new chip cuts power use, Nvidia said on Monday.", False),
        ("Nvidia", "Its new chip cuts power use, says Nvidia.", False),
        ("Nvidia", "According to Nvidia, its new chip cuts power use.", True),
        ("Nvidia", "According to Reuters, Nvidia's new chip cuts power use.", False),
        ("AP", "The rapid test works, a doctor says.", False),
        ("AP", "The rapid test works, according to AP.", True),
        ("Nvidia", "According to Nvidia Research, its new chip cuts power use.", False),
        ("Nvidia", "According to Nvidia-Mellanox, its new chip cuts power use.", False),
        ("Nvidia", "According to Nvidia & Partners, its new chip cuts power use.", False),
        ("Nvidia Research", "According to Nvidia Research, its new chip cuts power use.", True),
        ("Nvidia", "According to Nvidia Research and according to Nvidia, its new chip cuts power use.", True),
        # What follows the name can make it another one, also with a small letter.
        ("Nvidia", "According to Nvidia analysts, its new chip cuts power use.", False),
        ("Nvidia", "According to Nvidia critics: Its new chip wastes power.", False),
        ("Nvidia", "According to Nvidia.com, its new chip cuts power use.", False),
        ("Nvidia", "According to Nvidia research, its new chip cuts power use.", True),
        ("Nvidia", "According to Nvidia figures from the spring, its new chip cuts power use.", True),
        ("Nvidia", "According to Nvidia in December 2026: Its new chip cuts power use.", True),
        ("Nvidia", "According to Nvidia in part, its new chip cuts power use.", False),
        ("AP", "The rapid test works, according to an AP reporter.", False),
        ("Wired", "The firm said wired networks lose fewer packets.", False),
        ("the state water office", "The state water office warns: The river is low.", True),
        ("the state water office", "The state says that the water office is closed.", False),
        ("Bosch", "Laut Bosch: Die Kamera prüft jedes Teil.", True),
        ("Bosch", "Laut Bosch Kritikern prüft die Kamera nichts.", False),
    ],
)
def test_the_name_of_a_source_is_not_yet_who_says_it(said_by, line, names_it):
    claims = (ScriptClaim(claim_id="c", text=line, said_by=said_by), *CLAIMS[1:])
    found = check_script(GIVEN.model_copy(update={"claims": claims}), with_line(line))
    assert found == (() if names_it else (f"Line 1 does not say that this comes from {said_by}.",))


def test_a_line_resting_on_no_claim_may_not_state_a_number_or_a_name():
    assert check_script(GIVEN, with_line("Why send pictures away at all?", claims=())) == ()
    assert len(check_script(GIVEN, with_line("Why send 20 pictures to Berlin?", claims=()))) == 2


@pytest.mark.parametrize("claims", [(0,), (4,), (1, 9)])
def test_a_line_resting_on_a_claim_that_does_not_exist_is_found(claims):
    found = check_script(GIVEN, with_line("Small computers check every part.", claims=claims))
    assert found == (f"Line 1 rests on claim {claims[-1]}, but there are only 3 claims.",)


@pytest.mark.parametrize("text", ["…", " - ", "🙂"])
def test_a_line_that_says_nothing_is_found(text):
    assert "Line 1 has no words." in check_script(GIVEN, with_line(text))


@pytest.mark.parametrize(
    ("actions", "found"),
    [
        ((1,), ("No shot shows action 2.",)),
        ((2, 1), ("The shots do not show the actions in order.",)),
        ((1, 2, 3), ("Shot 3 shows action 3, but there are only 2 actions.",)),
        ((1, 1, 2), ()),
    ],
)
def test_every_action_has_a_shot_in_order(actions, found):
    shots = tuple(ScriptShot(action=action, wanted="A line of parts", search=()) for action in actions)
    lines = tuple(line.model_copy(update={"shot": 1}) for line in GOOD.lines)
    assert check_script(GIVEN, GOOD.model_copy(update={"shots": shots, "lines": lines})) == found


def test_lines_belong_to_shots_that_exist_and_follow_their_order():
    assert check_script(GIVEN, with_line(GOOD.lines[0].text, shot=3))[0] == (
        "Line 1 is spoken over shot 3, but there are only 2 shots."
    )
    assert check_script(GIVEN, GOOD.model_copy(update={"lines": GOOD.lines[::-1]})) == (
        "The lines do not follow the order of the shots.",
    )


def test_a_script_too_long_for_its_time_is_found():
    short = GIVEN.model_copy(update={"seconds": 10})
    words = sum(len(line.text.split()) for line in GOOD.lines)
    assert check_script(short, GOOD) == (f"It has {words} words, and 10 seconds hold 24.",)


def test_the_headline_may_not_state_a_new_number_or_name():
    def headline(text: str) -> tuple[str, ...]:
        return check_script(GIVEN, GOOD.model_copy(update={"headline": text}))

    assert headline("5 ways Bosch finds bad parts") == ("The headline has the number 5, which is in no claim.",)
    assert headline("How they find bad parts at Siemens") == (
        "The headline has the name Siemens, which is in no claim.",
    )
    # In a title every word may have a capital, so names cannot be told apart.
    assert headline("Small Computers That Catch Bad Parts") == ()


def test_the_shapes_refuse_what_they_do_not_know():
    with pytest.raises(ValidationError):
        ScriptLine(text="A line", claims=(1,), shot=1, note="more")
    with pytest.raises(ValidationError):
        ScriptGiven(topic="T", objective="", audience="", actions=(), claims=CLAIMS, seconds=30)
    with pytest.raises(ValidationError):
        SearchWordsAnswer(phrases=("x" * 81,))
