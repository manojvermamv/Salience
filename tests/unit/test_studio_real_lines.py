"""Lines of the first video that was made from real news, and what a real voice and a real ear made of them."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest

from salience.studio.bench import Held, Step
from salience.studio.claims import StoredClaims
from salience.studio.figures import dates_as_in, new_dates, new_numbers
from salience.studio.hearing import compared
from salience.studio.maker import Maker
from salience.studio.own_words import BriefClaim, brief_claim, own_words
from salience.studio.production import ConfirmWords, SetLine
from salience.studio.sites import as_said, site_of
from salience.studio.voices import told_apart
from salience.studio.writing import is_said_by
from support.studio_bench import bench
from support.studio_productions import production
from support.studio_whole import SCRIPT, Studio, wanted
from test_studio_claims import Briefs, claim

HOST = "electronics.economictimes.indiatimes.com"
SITE = "the website indiatimes.com"
FIRST = "Rapidise announced a strategic collaboration with Qualcomm Technologies on 3 December 2026."
SECOND = (
    "The partnership combines Qualcomm Dragonwing platforms with local product engineering and manufacturing."
)
SAID = f"According to {HOST} in December 2026: {FIRST}"
# What the Mac's transcriber wrote down of what the Mac's voice said.
HEARD = (
    "According to Electronics Economic Times Idea Times.com in December, 2026, Rapidees announced a strategic "
    "collaboration with QualCom technologies on December 3rd, 2026."
)


# --- Dates


def test_the_line_that_stopped_the_first_video_is_heard_rightly() -> None:
    (line,) = compared([SAID], HEARD)
    assert line.fault is None and line.is_sure


@pytest.mark.parametrize(
    "date",
    [
        "3 December 2026", "3rd December 2026", "December 3, 2026", "December 3rd, 2026", "December 3 2026",
        "the third of December 2026", "the 3rd of December, 2026", "December the third, 2026", "Dec. 3, 2026",
        "the third of December twenty twenty six", "2026-12-03",
    ],
)  # fmt: skip
def test_a_date_is_the_same_however_it_is_said(date: str) -> None:
    (line,) = compared(["It opened on 3 December 2026 in Pune."], f"It opened on {date} in Pune.")
    assert line.wrong == 0 and line.fault is None
    assert new_dates(f"It opened on {date}.", ["It opened on 3 December 2026."]) == []
    assert new_numbers(f"It opened on {date}.", ["It opened on 3 December 2026."]) == []


@pytest.mark.parametrize(
    "date",
    ["December 13, 2026", "November 3rd, 2026", "December 3rd, 2025", "the 30th of December 2026", "December 2026"],
)
def test_another_day_month_or_year_is_another_date(date: str) -> None:
    (line,) = compared(["It opened on 3 December 2026 in Pune."], f"It opened on {date} in Pune.")
    assert line.fault == "another date is heard"
    (line,) = compared(["It opened in December 2026."], "It opened in November, 2026.")
    assert line.fault == "another date is heard"


def test_a_date_that_no_claim_has_is_new() -> None:
    known = ["It opened on 3 December 2026 and closed on 5 November 2025."]
    assert new_dates("It opened on December 3 and closed in November 2025.", known) == []
    # Each of its numbers is in the claim, and still it is no date of it.
    assert new_dates("It opened on 5 December 2026.", known) == ["5 December 2026"]
    assert new_dates("It opened on December 3, 2025.", known) == ["December 3, 2025"]


def test_words_that_only_look_like_dates_are_none() -> None:
    known = ["They may march 3 times."]
    assert new_dates("They may 3 times march on, and a third may follow.", known) == []
    (line,) = compared(["A third of them may march in 2026."], "a third of them may march in 2026")
    assert line.fault is None
    (line,) = compared(["In December 3 million people came."], "In December, three million people came")
    assert line.fault is None


def test_dates_are_written_as_the_claim_has_them() -> None:
    assert dates_as_in("On December 3, 2026, it opened.", [FIRST]) == "On 3 December 2026, it opened."
    assert dates_as_in("On December 4, 2026, it opened.", [FIRST]) == "On December 4, 2026, it opened."


# --- What was heard otherwise


def test_only_the_part_that_differs_is_shown() -> None:
    (line,) = compared([SAID], HEARD.replace("December 3rd, 2026", "December 13th, 2026"))
    assert told_apart(line) == "“on 3 December 2026” is heard as “on 13 December 2026”: another date is heard."
    (line,) = compared([SAID], HEARD.replace("on December 3rd, 2026", ""))
    assert told_apart(line) == "“on 3 December 2026” is not heard: another date is heard."


# --- Names that can be said


@pytest.mark.parametrize(
    ("address", "site"),
    [
        (HOST, "indiatimes.com"),
        ("www.bbc.co.uk", "bbc.co.uk"),
        ("news.bbc.co.uk", "bbc.co.uk"),
        ("cs.stanford.edu", "stanford.edu"),
        # Here the site's own name is that of whoever hosts it, who said nothing.
        ("someone.substack.com", "someone.substack.com"),
        ("www.acme.github.io", "acme.github.io"),
        ("blog.acme.wordpress.com", "acme.wordpress.com"),
        ("pib.nic.in", "pib.nic.in"),
        ("localhost", "localhost"),
    ],
)
def test_a_site_is_named_and_never_another_company(address: str, site: str) -> None:
    assert site_of(address) == site


@pytest.mark.parametrize(
    ("language", "said_by", "said"),
    [
        ("en", HOST, SITE),
        ("de-DE", HOST, "der Website indiatimes.com"),
        ("fr", HOST, "le site indiatimes.com"),
        ("es", HOST, "el sitio indiatimes.com"),
        ("it", HOST, "il sito indiatimes.com"),
        ("pt", HOST, "o site indiatimes.com"),
        ("en", f"a press release on {HOST}", "a press release on indiatimes.com"),
        ("en", "Weld News", "Weld News"),
        ("en", "Dr. Smith", "Dr. Smith"),
    ],
)
def test_a_source_that_is_only_an_address_is_said_as_a_site(language: str, said_by: str, said: str) -> None:
    assert as_said(said_by, language) == said


@pytest.mark.asyncio
async def test_the_claims_of_the_first_video_have_a_source_that_can_be_said() -> None:
    briefs = Briefs(claim("a", text=FIRST, label="one_source", said_by=HOST, published_at="2026-12-03T08:00:00+00:00"))
    (found,) = await StoredClaims(briefs).of(production())
    assert own_words(found, "en") == f"According to {SITE} in December 2026: {FIRST}"


@pytest.mark.parametrize(
    ("line", "names_it"),
    [
        (f"According to {SITE}: It opened.", True),
        ("According to indiatimes.com, it opened.", True),
        (SAID, True),  # as lines from before say it
        ("According to the website notindiatimes.com, it opened.", False),
        ("According to India Times, it opened.", False),
    ],
)
def test_a_site_is_named_with_and_without_what_stands_before_it(line: str, names_it: bool) -> None:
    assert is_said_by(SITE, line) == names_it


@pytest.mark.parametrize("heard", ["IdeaTimes.com", "India Times dot com", "indiatimes dot com"])
def test_an_address_is_heard_as_it_is_said(heard: str) -> None:
    text = f"According to {SITE}, the partnership combines Qualcomm Dragonwing platforms."
    (line,) = compared([text], text.replace("indiatimes.com", heard).replace("Dragonwing", "Dragon Wing"))
    assert line.fault is None and line.wrong <= 1


# --- The video itself


CLAIMS = tuple(
    brief_claim(name, text, "en", said_by=SITE, said_when="December 2026")
    for name, text in (("c1", FIRST), ("c2", SECOND))
)


async def begun(
    folder: Path, *, decides: bool = True, claims: tuple[BriefClaim, ...] = CLAIMS
) -> tuple[Studio, Maker, Step]:
    studio = Studio([folder / "one.mp4", folder / "two.mp4"])
    lines = [{"text": FIRST, "claims": [1], "shot": 1}, {"text": SECOND, "claims": [2], "shot": 2}]
    studio.writer.answers["script"] = SCRIPT | {"lines": lines, "headline": ""}
    maker = Maker(bench(folder, studio.tools, claims=claims))
    made = wanted(topic="Edge AI", intent=wanted().intent.model_copy(update={"duration_seconds": 40}))
    at = maker.step((await maker.bench.store.create(made)).production_id, run_job_id="run")
    at.a_person_decides = decides
    await maker.write(at)
    return studio, maker, at


async def change(at: Step, *changes: Any) -> None:
    video = await at.video()
    await at.store.change(
        video.production_id, expected_revision=video.revision, changes=changes, changed_by="Ada"
    )


@pytest.mark.asyncio
async def test_lines_from_before_get_the_name_that_can_be_said(tmp_path: Path) -> None:
    _, maker, at = await begun(tmp_path)
    video = await at.video()
    old = video.lines[0].model_copy(update={"text": SAID})
    await at.store.save(video.model_copy(update={"lines": (old, video.lines[1])}))
    claims = tuple(one.model_copy(update={"said_at": HOST}) for one in CLAIMS)
    maker.bench.claims.claims = claims  # type: ignore[attr-defined]
    await maker.write(at)
    assert (await at.video()).lines[0].text == f"According to {SITE} in December 2026: {FIRST}"


@pytest.mark.parametrize("decides", [False, True])
@pytest.mark.asyncio
async def test_another_wording_is_tried_before_a_video_is_held(tmp_path: Path, decides: bool) -> None:
    studio, maker, at = await begun(tmp_path, decides=decides)
    studio.ear.mishears = lambda said: said.replace("on 3 December 2026", "on")
    plan = await maker.price(at)
    line = plan["lines"][0]["text"]
    assert "3 December 2026" not in line and line.startswith(f"According to {SITE} in December 2026: ")
    assert new_dates(line, [FIRST]) == [] and "December 3, 2026" in line
    assert plan["revision"] == (await at.video()).revision


@pytest.mark.asyncio
async def test_when_no_wording_is_heard_the_video_is_held_with_what_differs(tmp_path: Path) -> None:
    studio, maker, at = await begun(tmp_path)
    studio.ear.mishears = lambda said: said.replace("3", "13").replace("Rapidise", "Rapid eyes")
    with pytest.raises(Held) as held:
        await maker.price(at)
    says = str(held.value)
    assert says.startswith("Line 1 was not heard as it is written, in ") and "13 December" in says
    assert len(says) < 200 and says.count("collaboration") == 0
    spoken = {take.order.text for take in await at.takes() if take.part == "line:line-1"}  # type: ignore[union-attr]
    assert len(spoken) > 2 and (await at.video()).lines[0].text in spoken
    # Held once more, nothing is spoken again.
    before = len(await at.takes())
    with pytest.raises(Held, match=re.escape(says)):
        await maker.price(at)
    assert len(await at.takes()) == before


@pytest.mark.asyncio
async def test_a_persons_own_line_is_never_worded_anew(tmp_path: Path) -> None:
    studio, maker, at = await begun(tmp_path)
    mine = f"According to {SITE} in December 2026: On 3 December 2026, Rapidise announced a collaboration."
    await change(at, SetLine(line_id="line-1", text=mine))
    studio.ear.mishears = lambda said: said.replace("3 December 2026", "")
    with pytest.raises(Held, match="Line 1 was spoken 2 times and not heard as it is written."):
        await maker.price(at)
    assert (await at.video()).lines[0].text == mine


# --- A person's own words

NO_SOURCE = "In December 2026, Rapidise announced a strategic collaboration with Qualcomm Technologies."
OTHER_DATE = (
    f"According to {SITE} in December 2026: On December 3, 2026, Rapidise announced a strategic collaboration with "
    "Qualcomm Technologies."
)


@pytest.mark.asyncio
async def test_a_persons_date_in_another_form_is_no_objection(tmp_path: Path) -> None:
    studio, maker, at = await begun(tmp_path)
    await change(at, SetLine(line_id="line-1", text=OTHER_DATE))
    await maker.write(at)
    assert (await at.video()).lines[0].text == OTHER_DATE
    asked = studio.writer.asked("same_meaning")[-1]
    # The writer compares words, so it gets the date as the claim has it.
    assert "On 3 December 2026, Rapidise" in asked["line"]


@pytest.mark.parametrize(
    ("text", "objection"),
    [
        (NO_SOURCE, f"It does not say that this comes from {SITE}"),
        ("Rapidise bought Qualcomm Technologies for 9 dollars.", f"It does not say that this comes from {SITE}"),
        (f"According to {SITE} in December 2026: It cost 9 dollars.", "It has the number 9"),
    ],
)
@pytest.mark.asyncio
async def test_what_a_person_confirms_is_said_and_told(tmp_path: Path, text: str, objection: str) -> None:
    _, maker, at = await begun(tmp_path)
    await change(at, SetLine(line_id="line-1", text=text))
    with pytest.raises(Held) as held:
        await maker.write(at)
    says = str(held.value)
    assert objection in says and says.count(objection) == 1
    assert says.endswith("answer for these very words, confirm them: “content base video confirm-words VIDEO 1”.")
    await change(at, ConfirmWords(line_id="line-1", text=text, objection=says))
    await maker.write(at)
    plan = await maker.price(at)
    assert plan["lines"][0]["text"] == text
    (note,) = [one for one in plan["notes"] if one.startswith("Line 1 ")]
    assert "a person who answers for them" in note and objection in note and "Begin it" not in note
    # It counts for that text only.
    await change(at, SetLine(line_id="line-1", text=text.replace("Rapidise", "Rapidise Inc").replace("It", "That")))
    with pytest.raises(Held):
        await maker.write(at)


@pytest.mark.asyncio
async def test_nothing_is_confirmed_where_nobody_decides(tmp_path: Path) -> None:
    _, maker, at = await begun(tmp_path, decides=False)
    await change(at, SetLine(line_id="line-1", text=NO_SOURCE), ConfirmWords(line_id="line-1", text=NO_SOURCE))
    with pytest.raises(Held, match="counts only where a person decides"):
        await maker.write(at)


@pytest.mark.asyncio
async def test_the_line_after_a_line_without_its_month_says_it(tmp_path: Path) -> None:
    _, maker, at = await begun(tmp_path)
    assert "December 2026" not in (await at.video()).lines[1].text  # the first line has just said it
    text = "Rapidise and Qualcomm Technologies work together."
    await change(at, SetLine(line_id="line-1", text=text), ConfirmWords(line_id="line-1", text=text))
    await maker.write(at)
    assert (await at.video()).lines[1].text.startswith(f"According to {SITE} in December 2026: ")
