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
        ScriptLine(text="And Hannover Messe says the pictures never leave the factory.", claims=(3,), shot=2),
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


@pytest.mark.parametrize(
    ("figure", "words"),
    [
        ("5,200", "five thousand two hundred"),
        ("245", "two hundred and forty-five"),
        ("2.5 million", "2,500,000"),
        ("100", "a hundred"),
        ("1,000,000", "one million"),
        ("50%", "fifty percent"),
        ("24", "two dozen"),
    ],
)
def test_the_same_number_is_known_in_figures_and_in_words(figure, words):
    claims = (ScriptClaim(claim_id="c", text=f"They checked {figure} parts."), *CLAIMS[1:])
    given = GIVEN.model_copy(update={"claims": claims})
    assert check_script(given, with_line(f"They checked {words} parts.")) == ()
    assert len(check_script(given, with_line(f"They checked {words} parts and three more."))) == 1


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
