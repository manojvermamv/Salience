"""Lines of the first video that was made from real news, and what a real voice and a real ear made of them."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest

from salience.sdk.base import VideoView, words_to_confirm
from salience.studio.bench import Held, Step
from salience.studio.claims import StoredClaims
from salience.studio.figures import dates_as_in, new_dates, new_numbers
from salience.studio.hearing import compared
from salience.studio.line_checks import answered_for, check_lines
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
        ("m.reuters.com", "reuters.com"),
        # Nobody knows here whose part that is.
        ("cs.stanford.edu", "cs.stanford.edu"),
        ("news.bbb.de", "news.bbb.de"),
        # Here the site's own name is that of whoever hosts it, who said nothing.
        ("robots.blogspot.co.uk", "robots.blogspot.co.uk"),
        ("www.robots.blogspot.de", "robots.blogspot.de"),
        ("news.blogspot.in", "news.blogspot.in"),
        ("docs.google.com", "docs.google.com"),
        ("storage.googleapis.com", "storage.googleapis.com"),
        ("blog.naver.com", "blog.naver.com"),
        ("ada.over-blog.com", "ada.over-blog.com"),
        ("news.tistory.com", "news.tistory.com"),
        ("ada.neocities.org", "ada.neocities.org"),
        ("news.gitbook.io", "news.gitbook.io"),
        ("news.uk.com", "news.uk.com"),
        ("ada.eu.org", "ada.eu.org"),
        ("someone.substack.com", "someone.substack.com"),
        ("www.acme.github.io", "acme.github.io"),
        ("blog.acme.wordpress.com", "blog.acme.wordpress.com"),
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


@pytest.mark.asyncio
async def test_a_written_line_stays_when_the_sayable_name_holds_the_address(tmp_path: Path) -> None:
    """As in the first video with the new writer: "universemagazine.com" is said as "the website universemagazine.com".
    The address was put in again inside that name, the line seemed to leave its source out, and the writer's words were
    thrown away for the source's sentence."""
    _, maker, at = await begun(tmp_path)
    video = await at.video()
    written = f"According to {SITE} in December 2026: Who works with Qualcomm now? {FIRST}"
    await at.store.save(video.model_copy(update={"lines": (video.lines[0].model_copy(update={"text": written}), video.lines[1])}))
    maker.bench.claims.claims = tuple(one.model_copy(update={"said_at": "indiatimes.com"}) for one in CLAIMS)  # type: ignore[attr-defined]
    await maker.write(at)
    assert (await at.video()).lines[0].text == written


@pytest.mark.parametrize("decides", [False, True])
@pytest.mark.asyncio
async def test_the_date_in_its_other_form_is_tried_first(tmp_path: Path, decides: bool) -> None:
    studio, maker, at = await begun(tmp_path, decides=decides)
    studio.ear.mishears = lambda said: said.replace("on 3 December 2026", "on")
    plan = await maker.price(at)
    now = FIRST.replace("3 December 2026", "December 3, 2026")
    assert plan["lines"][0]["text"] == f"According to {SITE} in December 2026: {now}"
    assert plan["revision"] == (await at.video()).revision


@pytest.mark.asyncio
async def test_then_the_source_is_said_in_a_sentence_of_its_own(tmp_path: Path) -> None:
    studio, maker, at = await begun(tmp_path)
    studio.ear.mishears = lambda said: "Something else" if "According" in said and "announced" in said else said
    plan = await maker.price(at)
    says = f"The website indiatimes.com reported this in December 2026. {FIRST}"
    assert plan["lines"][0]["text"] == says
    # The next line may leave the month out, as before, and it is still right when it is looked at again.
    await maker.write(at)
    assert [line.text for line in (await at.video()).lines][0] == says
    assert "December 2026" not in (await at.video()).lines[1].text


@pytest.mark.parametrize(
    "text",
    [
        "Acme showed a chip built on December 3, 2026 in Leeds.",
        "Acme sells the phone it launched on December 3, 2026.",
        "The company fired the manager hired on December 3, 2026.",
    ],
)
@pytest.mark.asyncio
async def test_a_date_is_never_moved_to_another_deed(tmp_path: Path, text: str) -> None:
    told = brief_claim("c1", text, "en", said_by=SITE, said_when="December 2026")
    studio, maker, at = await begun(tmp_path, claims=(told,))
    studio.ear.mishears = lambda said: "Something else"
    with pytest.raises(Held, match="Line 1 was not heard as it is written, in 3 wordings."):
        await maker.price(at)
    spoken = {take.order.text for take in await at.takes() if take.part == "line:line-1"}  # type: ignore[union-attr]
    assert len(spoken) == 3
    for one in spoken:
        other = text.replace("December 3, 2026", "3 December 2026")
        assert one.casefold().endswith((text.casefold(), other.casefold()))
    before = len(await at.takes())
    with pytest.raises(Held):
        await maker.price(at)
    assert len(await at.takes()) == before  # held once more, nothing is spoken again


@pytest.mark.asyncio
async def test_a_line_that_nobody_can_hear_right_is_left_out_and_told_so(tmp_path: Path) -> None:
    """A newspaper wrote "on Janaury 18", and the whole video stood still for it."""
    told = brief_claim("c1", "Ingenuity made its flight on Janaury 18.", "en", said_by=SITE, said_when="December 2026")
    studio, maker, at = await begun(tmp_path, claims=(told, CLAIMS[1]))
    studio.ear.mishears = lambda said: said.replace("Janaury", "January")
    plan = await maker.price(at)
    assert all("Janaury" not in line.text for line in (await at.video()).lines) and (await at.video()).lines
    assert "Janaury" in str(plan["not_told"])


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
    assert "a person answers for it" in note and objection in note and "Begin it" not in note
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
    await change(at, SetLine(line_id="line-1", text=text))
    await change(at, ConfirmWords(line_id="line-1", text=text, objection=await asked(maker, at)))
    await maker.write(at)
    assert (await at.video()).lines[1].text.startswith(f"According to {SITE} in December 2026: ")


HELD_BACK = brief_claim(
    "c2", "Prosecutors accuse Acme of bribing officials in Leeds.", "en", said_by="CIO", said_when="December 2026"
)
BAD = "Acme bribed 40 officials in Paris, Reuters found."


async def asked(maker: Maker, at: Step) -> str:
    with pytest.raises(Held) as held:
        await maker.write(at)
    return str(held.value)


async def notes_on(maker: Maker, at: Step) -> str:
    return " ".join(note for note in (await maker.price(at))["notes"] if "line 1" in note.casefold())


@pytest.mark.asyncio
async def test_a_person_hears_every_objection_at_once_and_the_note_names_them_all(tmp_path: Path) -> None:
    studio, maker, at = await begun(tmp_path, claims=(CLAIMS[0], HELD_BACK))
    studio.writer.answers["same_meaning"] = {"adds_nothing": False, "added": "that it is proven"}
    await change(at, SetLine(line_id="line-1", text=BAD, claim_ids=("c2",)))
    says = await asked(maker, at)
    every = ("not settled", "comes from CIO", "number 40", "name Paris", "name Reuters", "that it is proven")
    assert [one for one in every if one not in says] == []
    # That its source is missing is told already, so the writer is not asked to find that.
    assert studio.writer.asked("same_meaning")[-1]["claims"] == [HELD_BACK.text]
    # A yes to words whose objections nobody saw is none.
    await change(at, ConfirmWords(line_id="line-1", text=BAD))
    assert await asked(maker, at) == says
    await change(at, ConfirmWords(line_id="line-1", text=BAD, objection=says))
    await maker.write(at)
    notes = await notes_on(maker, at)
    assert [one for one in every if one not in notes] == []


@pytest.mark.parametrize("later", ["turned down", "disputed", "changed", "another claim"])
@pytest.mark.asyncio
async def test_a_yes_does_not_cover_what_became_known_later(tmp_path: Path, later: str) -> None:
    _, maker, at = await begun(tmp_path)
    await change(at, SetLine(line_id="line-1", text=NO_SOURCE))
    says = await asked(maker, at)
    await change(at, ConfirmWords(line_id="line-1", text=NO_SOURCE, objection=says))
    await maker.write(at)
    first, new = CLAIMS[0], ""
    claims = {
        "turned down": CLAIMS[1:],
        "disputed": (first.model_copy(update={"is_disputed": True, "holds_back": True}), CLAIMS[1]),
        "changed": (first.model_copy(update={"text": first.text.replace("a strategic", "one")}), CLAIMS[1]),
        "another claim": CLAIMS,
    }[later]
    maker.bench.claims.claims = claims  # type: ignore[attr-defined]
    if later == "another claim":
        await change(at, SetLine(line_id="line-1", claim_ids=("c2",)))
    new = await asked(maker, at)
    assert new != says
    with pytest.raises(Held):
        await maker.speak(at)  # also when it became known only after the plan
    await change(at, ConfirmWords(line_id="line-1", text=NO_SOURCE, objection=new))
    await maker.write(at)


@pytest.mark.asyncio
async def test_the_note_of_a_long_line_keeps_what_is_said_against_it(tmp_path: Path) -> None:
    _, maker, at = await begun(tmp_path)
    text = f"Rapidise and Qualcomm Technologies work together{', and they go on' * 24}."
    await change(at, SetLine(line_id="line-1", text=text))
    await change(at, ConfirmWords(line_id="line-1", text=text, objection=await asked(maker, at)))
    video, claims = await at.video(), await at.bench.claims.of(await at.video())
    (notes,) = answered_for(video, claims, await at.store.changes(at.production_id)).values()
    assert all(len(note) <= 400 for note in notes)
    begins = "Line 1 is said because a person answers for it. This is said against it: It does not say"
    assert notes[0].startswith(begins)


@pytest.mark.parametrize(
    ("heard", "language", "is_right"),
    [
        ("12/3/2026", "en-US", True),
        ("3/12/2026", "en-GB", True),
        ("3/12/2026", "en-US", False),
        ("12/4/2026", "en-US", False),
        ("12/3/2025", "en-US", False),
    ],
)
def test_a_date_with_slashes_is_heard_as_that_date(heard: str, language: str, is_right: bool) -> None:
    (line,) = compared(["It opened on December 3, 2026 in Pune."], f"It opened on {heard} in Pune.", language)
    assert (line.fault is None) == is_right


def test_an_address_that_the_ear_runs_together_is_heard_rightly() -> None:
    """As the Mac's ear wrote them down."""
    said = "According to the website robots.blogspot.co.uk in May 2026: The arm welds doors."
    heard = "According to the website, robotsblogspot.co.uk in May, 2026, the armweldsdoors."
    (line,) = compared([said], heard)
    # The address is right, and "arm welds doors" counts as three slips, which is not too many.
    assert (line.wrong, line.fault) == (3, None)
    # What turns a sentence round is never taken as said.
    (line,) = compared(["They are not able to weld."], "They are notable to weld.")
    assert line.fault is not None


@pytest.mark.parametrize(
    ("language", "said", "heard"),
    [
        ("en", "The plant works with out-of-date parts.", "the plant works without of date parts"),
        ("de", "Es sind drei zehn Meter hohe Arme.", "es sind dreizehn meter hohe arme"),
        ("en", "It is in complete order.", "it is incomplete order"),
        ("en", "It is a political body.", "it is apolitical body"),
        # Not even in an address.
        ("en", "According to with.out.org, it opened.", "according to without.org, it opened"),
        ("de", "Laut drei.zehn.de ist es offen.", "laut dreizehn.de ist es offen"),
    ],
)
def test_words_that_only_run_together_by_chance_are_heard_otherwise(language: str, said: str, heard: str) -> None:
    (line,) = compared([said], heard, language)
    assert line.wrong > 0 and (line.fault is not None or not line.is_sure)


# The line that a person set for the first video.
AT_THE_END = (
    "On December 3, 2026, Rapidise announced a strategic collaboration with Qualcomm Technologies, according to the "
    "website indiatimes.com."
)


@pytest.mark.asyncio
async def test_a_source_that_is_named_at_the_end_counts(tmp_path: Path) -> None:
    studio, maker, at = await begun(tmp_path)
    await change(at, SetLine(line_id="line-1", text=AT_THE_END))
    await maker.write(at)
    first, second = (await at.video()).lines
    # Its own date is from the month in which its source said it, so nobody takes it for older or newer than it is.
    assert first.text == AT_THE_END and second.text == f"According to {SITE}, the partnership{SECOND[15:]}"
    given = studio.writer.asked("same_meaning")[-1]
    assert given["claims"] == [FIRST] and "according to" not in given["line"]
    for other in (AT_THE_END.replace("December 3", "May 3"), AT_THE_END.replace("indiatimes.com", "times.com")):
        await change(at, SetLine(line_id="line-1", text=other))
        await asked(maker, at)
    # Without a date of its own, the month has to be said.
    await change(at, SetLine(line_id="line-1", text=AT_THE_END.replace("On December 3, 2026, ", "")))
    assert "is from December 2026" in await asked(maker, at)


@pytest.mark.asyncio
async def test_all_objections_to_all_lines_are_told_at_once(tmp_path: Path) -> None:
    _, maker, at = await begun(tmp_path)
    texts = ("Rapidise has 9 plants.", "Qualcomm has 8 plants.")
    await change(at, *(SetLine(line_id=f"line-{number}", text=text) for number, text in enumerate(texts, 1)))
    says = await asked(maker, at)
    assert "the number 9" in says and "the number 8" in says and says.count(" cannot be said as it was changed.") == 2
    lines = [{"number": n, "line_id": f"line-{n}", "text": text} for n, text in enumerate(texts, 1)]
    view = VideoView(production_id="v", revision=1, topic="", headline="", seconds=40, lines=lines, doing=says)
    words = [words_to_confirm(view, number) for number in (1, 2)]
    assert [("number 9" in one.objection, "number 8" in one.objection) for one in words if one] == [
        (True, False),
        (False, True),
    ]
    await change(at, *(one for one in words if one))
    await maker.write(at)


@pytest.mark.asyncio
async def test_what_a_later_line_needs_does_not_hide_the_objections(tmp_path: Path) -> None:
    studio, maker, at = await begun(tmp_path)
    await change(at, SetLine(line_id="line-1", text="Rapidise has 9 plants."))
    video = await at.video()
    # The maker's own second line rests on a claim that is gone.
    maker.bench.claims.claims = CLAIMS[:1]  # type: ignore[attr-defined]
    with pytest.raises(Held) as held:
        await check_lines(at, video, await maker.bench.claims.of(video))
    assert "the number 9" in str(held.value) and "Line 2 rests on a claim" in str(held.value)
