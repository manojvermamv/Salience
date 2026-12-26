"""Slides tell one checked claim each, and nothing on them is cut, too small to read or without its source."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from salience.studio.bench import Held, Step
from salience.studio.maker import Maker
from salience.studio.own_words import BriefClaim, brief_claim
from salience.studio.production import Production, SetLine, TextSettings, VideoSettings, posts_of
from salience.studio.slides import (
    HEIGHT,
    LETTERS,
    MARGIN,
    MOST_WORDS,
    WIDTH,
    Block,
    Drawn,
    Lettered,
    Slide,
    deck_of,
    faults_in,
    faults_seen,
    sources_line,
)
from support.studio_bench import GivenClaims, bench, step
from support.studio_productions import intent, production
from support.studio_standins import Writer

ARM = brief_claim("c1", "The arm learned to weld in 40 hours.", "en")
PLANT = brief_claim("c2", "The plant in Leeds uses twelve arms.", "en", said_by="Weld News", said_when="May 2026")
SHIFT = brief_claim("c3", "The night shift in Leeds has nine welders.", "en", said_by="Weld News", said_when="May 2026")
SHOTS = [{"action": 1, "wanted": "Anything", "search": []}]


def script(*lines: tuple[str, list[int]], headline: str = "") -> dict[str, Any]:
    told = [{"text": text, "claims": claims, "shot": 1} for text, claims in lines]
    return {"headline": headline, "lines": told, "shots": SHOTS}


GOOD = script(
    ("The arm learned to weld in 40 hours.", [1]),
    ("The plant in Leeds uses twelve arms.", [2]),
    ("The night shift in Leeds has nine welders.", [3]),
)


class Proven(GivenClaims):
    """Claims with the article that each is from, as they are stored."""

    async def under(self, video: Production) -> dict[str, dict[str, Any]]:
        found = await super().under(video)
        for claim_id, claim in found.items():
            claim["provenance"] = {"proof": {
                "said_by": "Weld News", "published_at": "2026-05-21T08:00:00+00:00", "address": f"https://www.weld.example/{claim_id}",
            }}
        return found


class Drawer:
    """Draws nothing, and says that every text stands well in its place."""

    def __init__(self) -> None:
        self.decks: list[tuple[Slide, ...]] = []
        self.missing: str | None = None
        self.size = 60.0

    async def check(self) -> str | None:
        return self.missing

    async def draw(self, slides: Sequence[Slide]) -> tuple[Drawn, ...]:
        self.decks.append(tuple(slides))
        box = {"left": 80.0, "top": 90.0, "right": 900.0, "bottom": 400.0}
        return tuple(
            Drawn(
                picture=f"{number} {slide.says}".encode(),
                letters=tuple(
                    Lettered(role=role, text=text, size=max(self.size, LETTERS[role].smallest), **box) for role, text in slide.texts
                ),
            )
            for number, slide in enumerate(slides)
        )


class World:
    def __init__(self, folder: Path, answer: Any = GOOD, claims: tuple[BriefClaim, ...] = (ARM, PLANT, SHIFT)) -> None:
        self.writer, self.drawer = Writer(answer), Drawer()
        self.bench = bench(folder, [self.writer], given=Proven(*claims), slides=self.drawer)
        self.maker = Maker(self.bench)

    async def begin(self, posts: int = 10, **changes: Any) -> Step:
        empty: dict[str, Any] = {
            "lines": (), "shots": (), "music": None, "headline": "", "settings": VideoSettings(), "topic": "Robots that weld",
            "text": TextSettings(posts=posts, characters=300, slides=True),
            "intent": intent(required_actions=(), requires_subject_motion=False),
        }
        made = step(self.bench, await self.bench.store.create(production(**empty | changes)))
        made.is_planning = True
        return made


# --- How slides are ordered


def test_a_text_that_was_ordered_before_there_were_slides_is_kept_as_it_was() -> None:
    assert TextSettings(posts=2).model_dump() == {"posts": 2, "characters": 500}
    assert TextSettings(posts=5, slides=True).model_dump(mode="json") == {"posts": 5, "characters": 500, "slides": True}
    assert TextSettings.model_validate({"posts": 5, "characters": 500, "slides": True}).slides


@pytest.mark.parametrize("posts", [1, 2])
def test_slides_need_a_cover_a_claim_and_the_sources(posts: int) -> None:
    with pytest.raises(ValueError, match="at least 3 slides"):
        TextSettings(posts=posts, slides=True)


# --- What stands on them


@pytest.mark.asyncio
async def test_one_claim_stands_on_each_slide_between_the_cover_and_the_sources(tmp_path: Path) -> None:
    world = World(tmp_path)
    made = await world.begin()
    video = await world.maker.write(made)
    assert [[line.claim_ids for line in post] for post in posts_of(video)] == [[("c1",)], [("c2",)], [("c3",)]]
    plan = await world.maker.price(made)
    (deck,) = world.drawer.decks
    assert [slide.kind for slide in deck] == ["cover", "claim", "claim", "claim", "sources"]
    assert deck[0].heading == "Robots that weld"
    # Who says it stands apart, as on a graphic. Where no line has to say it, the article is named all the same.
    assert deck[1].blocks == (Block(text="The arm learned to weld in 40 hours.", source="Weld News, 2026-05-21"),)
    assert deck[2].blocks == (Block(text="The plant in Leeds uses twelve arms.", source="According to Weld News in May 2026"),)
    assert deck[1].figure == "40 hours"
    assert deck[-1].lines == tuple(f"{number}. Weld News, 2026-05-21, weld.example/{one}" for number, one in ((2, "c1"), (3, "c2"), (4, "c3")))
    assert [one["says"] for one in plan["slides"]] == [slide.says for slide in deck]
    assert deck[2].says == "The plant in Leeds uses twelve arms.\nAccording to Weld News in May 2026"
    kept = [await made.kept_file(one["sha256"]) for one in plan["slides"]]
    assert [path.read_bytes() for path in kept] == [f"{number} {slide.says}".encode() for number, slide in enumerate(deck)]


@pytest.mark.asyncio
async def test_a_deck_is_planned_for_the_slides_that_there_are(tmp_path: Path) -> None:
    world = World(tmp_path)
    made = await world.begin(posts=4)
    assert len(posts_of(await world.maker.write(made))) == 2
    plan = await world.maker.price(made)
    assert len(plan["slides"]) == 4 and [one["claim_id"] for one in plan["not_told"]] == ["c3"]


@pytest.mark.asyncio
async def test_what_states_no_fact_is_on_no_slide_and_a_line_with_two_claims_becomes_two(tmp_path: Path) -> None:
    told = script(("How fast does a robot learn?", []), ("Twelve arms and nine welders work in Leeds.", [2, 3]))
    world = World(tmp_path, told)
    video = await world.maker.write(await world.begin())
    assert [line.claim_ids for line in video.lines] == [("c2",), ("c3",)] or {one for line in video.lines for one in line.claim_ids} >= {"c2", "c3"}
    assert all(len(line.claim_ids) == 1 for line in video.lines)


@pytest.mark.asyncio
async def test_a_claim_with_too_many_words_is_shortened_or_left_out(tmp_path: Path) -> None:
    long = brief_claim("c1", "The arm " + "in the hall " * 14 + "learned to weld in 40 hours.", "en")
    told = script((long.text, [1]), ("The plant in Leeds uses twelve arms.", [2]))
    world = World(tmp_path, told, (long, PLANT))
    world.writer.answers["shorten"] = {"line": "The arm in the hall learned to weld in 40 hours."}
    assert (await world.maker.write(await world.begin())).lines[0].text == "The arm in the hall learned to weld in 40 hours."
    world = World(tmp_path / "no", told, (long, PLANT))
    world.writer.answers["shorten"] = None
    made = await world.begin()
    assert [line.claim_ids for line in (await world.maker.write(made)).lines] == [("c2",)]
    assert (await world.maker.price(made))["not_told"][0]["why"] == "It is too long for one slide, and is not cut."


@pytest.mark.asyncio
async def test_a_hook_that_is_too_long_gives_way_to_the_topic(tmp_path: Path) -> None:
    lines = [(line["text"], line["claims"]) for line in GOOD["lines"]]
    world = World(tmp_path, script(*lines, headline="The arm learned to weld and the plant in Leeds uses arms"))
    world.writer.answers["same_meaning"] = {"adds_nothing": True, "added": ""}
    assert (await world.maker.write(await world.begin())).headline == "Robots that weld"


# --- What keeps them from being shown to anybody


@pytest.mark.asyncio
async def test_a_changed_line_with_too_many_words_is_told_before_anything_is_drawn(tmp_path: Path) -> None:
    world = World(tmp_path)
    video = await world.maker.write(await world.begin())
    text = "The arm learned to weld in 40 hours. " * 6
    changed = await world.bench.store.change(
        video.production_id, expected_revision=video.revision, changes=[SetLine(line_id="line-1", text=text)], changed_by="owner"
    )
    again = step(world.bench, changed)
    again.is_planning = True
    with pytest.raises(Held, match=f"Slide 2 has 48 words, and {MOST_WORDS} are the most"):
        await world.maker.price(again)
    assert world.drawer.decks == []


@pytest.mark.asyncio
async def test_text_that_does_not_fit_holds_the_deck_with_the_slide_named(tmp_path: Path) -> None:
    world = World(tmp_path)
    made = await world.begin()
    await world.maker.write(made)
    good = world.drawer.draw

    async def too_low(slides: Sequence[Slide]) -> tuple[Drawn, ...]:
        first, second, *rest = await good(slides)
        low = second.letters[0].model_copy(update={"bottom": HEIGHT - 10.0})
        return (first, second.model_copy(update={"letters": (low, *second.letters[1:])}), *rest)

    world.drawer.draw = too_low  # type: ignore[method-assign]
    with pytest.raises(Held, match="Slide 2 has more text than fits on it"):
        await world.maker.price(made)


@pytest.mark.asyncio
async def test_without_a_browser_nothing_is_written(tmp_path: Path) -> None:
    world = World(tmp_path)
    world.drawer.missing = "Google Chrome was not found. Install it, or set STUDIO_BROWSER to where it is."
    with pytest.raises(Held, match="Chrome was not found"):
        await world.maker.write(await world.begin())
    assert world.writer.asked("script") == []


COVER = Slide(kind="cover", heading="Robots that weld")
CLAIM = Slide(kind="claim", blocks=(Block(text="It welds.", source="Weld News"),))
SOURCES = Slide(kind="sources", heading="Sources", lines=("2. Weld News",))


@pytest.mark.parametrize(
    ("slides", "says"),
    [
        ((COVER, SOURCES), "at least 3 slides"),
        ((COVER, *[CLAIM.model_copy(update={"blocks": (Block(text=f"It welds {n}.", source="A"),)}) for n in range(9)], SOURCES), "11 slides, and 10 are the most"),
        ((CLAIM, COVER, SOURCES), "first slide has to be the cover"),
        ((COVER, SOURCES, CLAIM), "last slide has to list the sources"),
        ((COVER, CLAIM, CLAIM, SOURCES), "Slides 2 and 3 say the same"),
        ((COVER.model_copy(update={"heading": "one two three four five six seven eight nine ten eleven"}), CLAIM, SOURCES), "Slide 1 has 11 words, and 10 are the most"),
        ((COVER.model_copy(update={"heading": " "}), CLAIM, SOURCES), "Slide 1 has no words"),
        ((COVER, CLAIM.model_copy(update={"blocks": (Block(text="It welds."),)}), SOURCES), "Slide 2 does not say where it is from"),
        ((COVER, CLAIM.model_copy(update={"figure": "7 arms"}), SOURCES), "“7 arms” on slide 2 is not in its words"),
        ((COVER, CLAIM, SOURCES.model_copy(update={"lines": ()})), "Slide 3 names no source"),
    ],
)
def test_each_fault_of_a_deck_is_a_sentence(slides: tuple[Slide, ...], says: str) -> None:
    assert says in " ".join(faults_in(slides))
    assert faults_in((COVER, CLAIM, SOURCES)) == ()


@pytest.mark.parametrize(
    ("change", "says"),
    [
        ({"left": MARGIN - 9.0}, "more text than fits"),
        ({"right": WIDTH - MARGIN + 9.0}, "more text than fits"),
        ({"top": 20.0}, "more text than fits"),
        ({"bottom": HEIGHT - 20.0}, "more text than fits"),
        ({"size": LETTERS["text"].smallest - 1}, "too small to read on a phone"),
        ({"text": "It wel"}, "did not come out with the words"),
    ],
)
def test_what_was_drawn_is_looked_at(change: dict[str, Any], says: str) -> None:
    box = {"left": 80.0, "top": 90.0, "right": 900.0, "bottom": 400.0}
    text = Lettered(role="text", text="It welds.", size=60.0, **box)
    source = Lettered(role="source", text="Weld News", size=36.0, **box)
    assert faults_seen(2, CLAIM, Drawn(picture=b"x", letters=(text, source))) == ()
    seen = Drawn(picture=b"x", letters=(text.model_copy(update=change), source))
    assert says in " ".join(faults_seen(2, CLAIM, seen))


def test_a_source_is_named_with_its_site_and_without_an_article_by_who_says_it() -> None:
    proof = {"said_by": "Weld News", "published_at": "2026-05-21T08:00:00+00:00", "address": "https://www.weld.example/arms/leeds?utm=1"}
    assert sources_line({"provenance": {"proof": proof}}, ARM) == "Weld News, 2026-05-21, weld.example/arms/leeds"
    assert sources_line({"provenance": {}}, PLANT) == "Weld News"
    assert sources_line({"provenance": None}, ARM) == ""


def test_a_number_is_only_large_where_its_words_say_it_plainly_in_english() -> None:
    def figure(text: str, language: str = "en") -> str:
        claim = brief_claim("c1", text, language, said_by="Weld News")
        video = production(
            lines=(), shots=(), music=None, settings=VideoSettings(), headline="Robots", intent=intent(required_actions=(), language=language),
            text=TextSettings(posts=3, slides=True),
        )
        line = {"line_id": "line-1", "shot_id": "post-1", "text": text, "claim_ids": ("c1",)}
        video = Production.model_validate(video.model_dump() | {"lines": [line]})
        return deck_of(video, (claim,), {})[1].figure

    assert figure("A hive holds up to 60,000 bees.") == "up to 60,000 bees"
    assert figure("Bees dance.") == ""
    assert figure("Der Arm lernte in 40 Stunden schweißen.", "de") == ""
