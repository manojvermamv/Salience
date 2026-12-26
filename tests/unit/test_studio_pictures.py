"""Free pictures for shots: what is left out, what comes first, and the clip that is made of one."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

import pytest
import pytest_asyncio

from salience.studio.contracts import Camera, Character, Charge, Job, MadeFile, Option, Plan, ShotOrder, ToolCard
from salience.studio.contracts import TitlesOrder as Lettered
from salience.studio.tools import BUILT_IN
from salience.studio.tools import shelf as shelves
from salience.studio.tools.http import IDENTITY
from salience.studio.tools.pictures import FreePictures
from salience.studio.tools.shelf import Shelf
from support.studio_clips import ffmpeg, ffprobe, needs_ffmpeg, png, pretend_program
from support.studio_services import Pictures, Reply
from support.tool_contract import ToolCases, check_tool

pytestmark = needs_ffmpeg

SERVERS, ROVER, ROOF = "data center servers", "mars rover", "solar panels on a roof"
DOVE = "A dove on a solar panel on the…"
RACK = "Rear of rack at NERSC data center - closeup"


class Letters:
    """A lettering tool that draws a white bar where a credit stands, and keeps the words it was given."""

    card = ToolCard(
        tool_id="letters", version="1", name="Letters", ability="titles", charge=Charge(kind="free"), cancel="never",
        same_key_same_job=True,
    )  # fmt: skip

    def __init__(self) -> None:
        self.words: list[str] = []
        self.tall_from = 1000  # credits of so many letters need more than one line

    async def check(self) -> str | None:
        return None

    async def plan(self, order: Lettered, out_dir: Path) -> Plan:
        return Plan(options=(Option(settings={}, price_micros=0),))

    async def start(self, order: Lettered, option: Option, key: str, out_dir: Path) -> Job:
        (card,) = order.cards
        assert card.role == "credit"
        self.words.append(card.text)
        top = round(order.height * (0.14 if order.height > 1.6 * order.width else 0.05))
        height = 100 if len(card.text) >= self.tall_from else 36
        path = out_dir / "letters.png"
        png(path, order.width, order.height, (255, 255, 255, 255), box=(200, top, 700, top + height))
        return Job(job_id=key, state="done", files=(MadeFile(path=path, media_type="image/png"),), charged_micros=0)

    async def aclose(self) -> None:
        pass


def shot(*search: str, wanted: str = "a wish that no source has words of", **more) -> ShotOrder:
    return ShotOrder(wanted=wanted, search=search, **{"seconds": 1, "aspect": "9:16", **more})


@pytest.fixture(scope="session")
def jpeg(tmp_path_factory) -> bytes:
    file = tmp_path_factory.mktemp("picture") / "picture.jpg"
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=1500x2000", "-frames:v", 1, "-update", 1, file)
    return file.read_bytes()


@pytest.fixture(autouse=True)
def short_pauses(monkeypatch) -> None:
    monkeypatch.setattr("salience.studio.tools.http.BUSY_SECONDS", 0.05)


@pytest.fixture
def server(jpeg):
    with Pictures() as running:
        running.file = jpeg
        yield running


@pytest.fixture
def letters() -> Letters:
    return Letters()


@pytest.fixture
def folder(tmp_path) -> Path:
    return tmp_path / "pictures"


@pytest_asyncio.fixture
async def make(server, letters, folder):
    made: list[FreePictures] = []

    def new() -> FreePictures:
        made.append(FreePictures(dict(os.environ), base_url=server.url, folder=folder, letters=letters))
        return made[-1]

    yield new
    for tool in made:
        await tool.aclose()


@pytest.fixture
def tool(make) -> FreePictures:
    return make()


@pytest.fixture
def out(tmp_path) -> Path:
    (tmp_path / "job").mkdir()
    return tmp_path / "job"


def titles(plan: Plan) -> list[str]:
    assert plan.why_not is None, plan.why_not
    return [option.source.title for option in plan.options if option.source is not None]


async def started(tool: FreePictures, order: ShotOrder, out: Path, key: str = "key") -> Job:
    plan = await tool.plan(order, out)
    assert plan.why_not is None, plan.why_not
    return await tool.start(order, plan.options[0], key, out)


async def _made_of(tool: FreePictures, title: str, out: Path) -> Job:
    plan = await tool.plan(shot(SERVERS), out)
    option = next(one for one in plan.options if one.source and one.source.title == title)
    return await tool.start(shot(SERVERS), option, "key", out)


# --- What it is


def test_it_stands_after_footage_and_before_what_is_generated() -> None:
    card = BUILT_IN["free-pictures"]({}).card
    assert (card.tool_id, card.ability, card.origin, card.free, card.secrets) == (
        "free-pictures", "shot", "picture", True, (),
    )  # fmt: skip
    shots = [name for name, new in BUILT_IN.items() if new({}).card.ability == "shot"]
    assert shots[:5] == ["wikimedia-footage", "nasa-footage", "free-pictures", "three-scene", "drawn-graphic"]
    assert shots[5:] == ["runway-video", "kling-video", "omni-video", "seedance-video", "higgsfield-video"]


@pytest.mark.asyncio
async def test_it_keeps_the_rules_for_every_tool(make, server, folder, tmp_path) -> None:
    jobs = tmp_path / "jobs"
    jobs.mkdir()

    def clips() -> int:
        return len(list(jobs.rglob("clip-*.mp4")))

    def out_of_reach():
        for picture in folder.glob("*.jpg"):  # one that is here needs nobody
            picture.unlink()
        return server.always(Reply(lost=True))

    cases = ToolCases(order=shot(SERVERS), out_dir=jobs, started=clips, troubles=(out_of_reach,))
    await check_tool(make, cases)


@pytest.mark.asyncio
async def test_what_it_needs_and_does_not_have_it_says(server, folder, letters, tmp_path) -> None:
    async def says(environment: dict[str, str], **more) -> str | None:
        tool = FreePictures(environment, base_url=server.url, **more)
        try:
            return await tool.check()
        finally:
            await tool.aclose()

    there = dict(os.environ)
    assert await says(there, folder=folder, letters=letters) is None
    assert await says({"PATH": "/nowhere"}, folder=folder, letters=letters) == (
        "FFmpeg was not found. Install it, or set STUDIO_FFMPEG to where it is."
    )
    assert await says(there, letters=letters) == "It has no folder to keep pictures in."
    said = await says({**there, "STUDIO_TOOLS": ""}, folder=folder)
    assert said == "Nothing here can letter the credit that a picture has to carry."
    card = letters.card.model_dump_json()
    program = pretend_program(tmp_path / "some-letters", f"print({card!r})")
    listed = {**there, "STUDIO_TOOLS": f"nasa-footage, {program}", "STUDIO_FILES_DIR": str(tmp_path)}
    assert await says(listed) is None


# --- What it finds


@pytest.mark.asyncio
async def test_a_find_names_all_that_its_licence_asks_for(tool, out) -> None:
    plan = await tool.plan(shot(SERVERS), out)
    assert 1 <= len(plan.options) <= 6
    source = next(one.source for one in plan.options if one.source and one.source.title.startswith("IBMPortable"))
    assert source.author == "Raysonho @ Open Grid Scheduler / Grid Engine"
    assert (source.licence, source.licence_url) == ("cc-by", "https://creativecommons.org/licenses/by/3.0/")
    assert source.page_url == "https://commons.wikimedia.org/w/index.php?curid=16645812"
    for option in plan.options:
        assert option.price_micros == 0 and option.seconds == 1
        (preview,) = option.previews
        assert preview.parent == out and preview.stat().st_size < 2_000_000


@pytest.mark.asyncio
async def test_nasas_own_pictures_are_found_and_those_of_others_are_not(tool, out) -> None:
    plan = await tool.plan(shot(ROVER), out)
    found = titles(plan)
    assert "Mars 2020 Rover Is Roving" in found
    assert not any(word in title for title in found for word in ("Frost", "Test Rover", "Self Portrait", "Concept"))
    for option in plan.options:
        assert option.source is not None
        assert option.source.licence == "nasa-media" and option.source.author.startswith("NASA")


@pytest.mark.asyncio
async def test_what_the_file_itself_says_of_its_owner_counts_too(tool, server, out) -> None:
    server.metadata["PIA23499"] = {"EXIF:Copyright": "Jane Roe Photography"}
    server.metadata["PIA23307"] = {"XMP:Credit": "NASA/JPL-Caltech"}
    found = titles(await tool.plan(shot(ROVER), out))
    assert "Mars 2020 Rover Is Roving" not in found
    assert "Installing SuperCam on the Mars 2020 Rover" in found


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "changes",
    [
        {"license": "by-sa"},
        {"license": "by-nd"},
        {"license": "by-nc"},
        {"license": None},
        {"license": "by", "license_url": None},
        {"license": "by"},  # and its address is still that of CC0
        {"creator": None},
        {"creator": "Unknown author"},
        {"width": 700, "height": 1050},
        {"width": 6000, "height": 590},
        {"width": None},
        {"mature": True},
        {"unstable__sensitivity": ["sensitive_text"]},
        {"category": "illustration"},
        {"title": "Diagram of a data center"},
        {"title": "Data center, artist's impression"},
        {"title": "3D render of servers"},
        {"title": "Servers, AI-generated"},
        {"title": "A data center after the fatal accident"},
        {"url": "https://pictures.example/rack.jpg"},
        {"url": "http://upload.wikimedia.org/rack.jpg"},
        {"url": "https://upload.wikimedia.org/rack.svg"},
    ],
)
async def test_what_may_not_or_cannot_be_used_is_left_out(tool, server, out, changes) -> None:
    find = server.find(SERVERS, RACK)
    find.update(changes)
    found = [option.source.item for option in (await tool.plan(shot(SERVERS), out)).options if option.source]
    assert found and find["id"] not in found


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [None, 10_000_001])
async def test_of_a_file_too_large_or_of_unknown_size_wikimedias_own_copy_is_fetched(tool, server, out, size) -> None:
    server.find(SERVERS, RACK).update(filesize=size)
    job = await _made_of(tool, RACK, out)
    assert job.state == "done", job.reason
    fetched = [asked.path for asked in server.asked if asked.path.endswith("closeup.jpg")]
    name = "Rear_of_rack_at_NERSC_data_center_-_closeup.jpg"
    folder = "/wikipedia/commons/thumb/f/ff/" + name
    assert fetched == [f"{folder}/500px-{name}", f"{folder}/1920px-{name}"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("width", "height", "offered"), [(4500, 3000, True), (6000, 2000, False)])
async def test_a_file_that_is_smaller_than_the_original_counts_with_its_own_size(
    tool, server, out, width, height, offered
) -> None:
    url = "https://cdn.stocksnap.io/img-thumbs/960w/servers_ABC.jpg"
    server.find(SERVERS, RACK).update(url=url, width=width, height=height)
    assert (RACK in titles(await tool.plan(shot(SERVERS), out))) == offered


@pytest.mark.asyncio
async def test_a_file_of_another_host_that_is_too_large_is_left_out(tool, server, out) -> None:
    url = "https://live.staticflickr.com/1/rack.jpg"
    server.find(SERVERS, RACK).update(url=url, filesize=None)
    assert RACK in titles(await tool.plan(shot(SERVERS), out))
    server.instead(Reply(200, said_size=10_000_001), method="HEAD", path="rack.jpg")
    assert RACK not in titles(await tool.plan(shot(SERVERS), out))


@pytest.mark.asyncio
async def test_the_find_that_the_cases_above_change_is_offered_as_it_is(tool, out) -> None:
    assert RACK in titles(await tool.plan(shot(SERVERS), out))


@pytest.mark.asyncio
async def test_a_licence_that_the_order_does_not_allow_is_not_offered(tool, server, out) -> None:
    plan = await tool.plan(shot(SERVERS, licences=("cc0",)), out)
    assert {option.source.licence for option in plan.options if option.source} == {"cc0"}
    before = len(server.asked)
    plan = await tool.plan(shot(SERVERS, licences=("cc-by-sa",)), out)
    assert plan.why_not is not None and not plan.ask_again and len(server.asked) == before


@pytest.mark.asyncio
async def test_what_was_refused_before_is_not_offered_again(tool, out) -> None:
    first = (await tool.plan(shot(SERVERS), out)).options[0].source
    assert first is not None
    assert first.title not in titles(await tool.plan(shot(SERVERS, already_refused=(first.item,)), out))


@pytest.mark.asyncio
async def test_the_find_with_the_words_in_its_title_comes_first(tool, server, out) -> None:
    server.find(SERVERS, "CAMPUS")["title"] = "Servers in a data center.jpg"
    assert titles(await tool.plan(shot(SERVERS), out))[0] == "Servers in a data center"


@pytest.mark.asyncio
async def test_of_two_with_the_words_the_one_that_says_little_else_comes_first(tool, server, out) -> None:
    server.find(SERVERS, "IBMPortable")["title"] = (
        "A row of flags before a data center with many servers and a car park"
    )
    server.find(SERVERS, "CAMPUS")["title"] = "Servers in a data center.jpg"
    assert titles(await tool.plan(shot(SERVERS), out))[0] == "Servers in a data center"


@pytest.mark.asyncio
async def test_a_find_that_has_few_of_the_words_is_left_out(tool, server, out) -> None:
    server.nasa["factory robot arm"] = server.nasa.pop(ROVER)
    plan = await tool.plan(shot("factory robot arm"), out)
    assert plan.why_not == "No free source has a picture for these words that fits and may be used."


@pytest.mark.asyncio
async def test_nasa_and_wordpress_are_asked_at_the_same_time_and_nothing_is_said_of_who_asks(tool, server, out) -> None:
    slow = 0.6
    server.instead(Reply(200, b"[]", wait_seconds=slow), path="/photos/")
    server.instead(Reply(200, json.dumps(server.nasa[ROVER]).encode(), wait_seconds=slow), path="/search")
    began = time.monotonic()
    await tool.plan(shot(ROVER), out)
    assert time.monotonic() - began < 2 * slow
    assert {asked.headers["user-agent"] for asked in server.asked} == {IDENTITY}
    assert not {"from", "authorization", "cookie", "referer"} & {name for one in server.asked for name in one.headers}


@pytest.mark.asyncio
async def test_openverse_is_asked_once_for_an_order_and_not_again_for_the_same_words(make, server, out) -> None:
    order = shot(SERVERS, "server rack", "network cables")
    await make().plan(order, out)
    await make().plan(order.model_copy(update={"licences": ("cc-by",)}), out)
    assert server.searches() == [SERVERS]


@pytest.mark.asyncio
async def test_a_photograph_of_wordpress_names_its_author_licence_and_page(tool, server, out) -> None:
    plan = await tool.plan(shot(ROOF), out)
    option = next(one for one in plan.options if one.source and one.source.title == DOVE)
    assert option.source is not None
    assert (option.source.author, option.source.licence) == ("Moses Cursor Ssebunya", "cc0")
    assert option.source.licence_url == "https://wordpress.org/photos/license/"
    assert option.source.page_url == "https://wordpress.org/photos/photo/77369a1df0/"
    assert (await tool.start(shot(ROOF), option, "key", out)).state == "done"
    assert any(asked.path.endswith("-2048x1365.jpg") for asked in server.asked), "a smaller file is sharp enough"


@pytest.mark.asyncio
async def test_a_photograph_that_only_mentions_the_words_somewhere_is_left_out(tool, out) -> None:
    found = titles(await tool.plan(shot(ROOF), out))
    assert found == ["A building with red roofs and solar panels…", DOVE]  # and no flags, birds or mountains


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["no author", "video", "other host", "no page", "too small", "not cc0"])
async def test_a_photograph_of_wordpress_that_may_not_or_cannot_be_used_is_left_out(tool, server, out, change) -> None:
    dove = next(one for one in server.wordpress["solar panel roof"] if one["slug"] == "77369a1df0")
    media, order = dove["_embedded"]["wp:featuredmedia"][0], shot(ROOF)
    match change:
        case "no author":
            dove["_embedded"]["author"] = [{"code": "rest_user_invalid_id", "message": "Invalid user ID."}]
        case "video":
            media["mime_type"] = "video/mp4"
        case "other host":
            media["media_details"]["sizes"] = {}
            media["source_url"] = "https://pictures.example/dove.jpg"
        case "no page":
            dove["link"] = None
        case "too small":
            media["media_details"].update(width=600, height=400)
            media["media_details"]["sizes"].pop("2048x2048")
        case _:
            order = shot(ROOF, licences=("cc-by",))
    plan = await tool.plan(order, out)
    assert DOVE not in [option.source.title for option in plan.options if option.source]


@pytest.mark.asyncio
async def test_what_fits_the_whole_wish_comes_before_what_fits_only_other_words(tool, out) -> None:
    order = shot("solar panel", ROOF, wanted="solar panels on a red roof")
    assert titles(await tool.plan(order, out))[0] == "A building with red roofs and solar panels…"
    order = shot(ROVER, "2020 rover", wanted="a helicopter under a Mars rover")
    assert titles(await tool.plan(order, out))[0] == "Mars Helicopter Installed on Mars 2020 Rover"


@pytest.mark.asyncio
async def test_a_short_wish_needs_all_of_its_words(tool, server, out) -> None:
    server.nasa["factory robot arm"] = json.loads(
        json.dumps(server.nasa[ROVER]).replace("Mars 2020 Rover", "Robot Arm")
    )
    assert (await tool.plan(shot("factory robot arm"), out)).why_not is not None


@pytest.mark.asyncio
async def test_openverse_is_asked_only_when_the_others_have_too_little(make, server, out) -> None:
    await make().plan(shot(ROVER), out)
    assert server.searches() == []
    server.openverse[ROOF] = {"results": []}
    assert len((await make().plan(shot(ROOF), out)).options) == 2
    assert server.searches() == [ROOF]


@pytest.mark.asyncio
async def test_what_fits_only_the_later_words_does_not_keep_openverse_from_being_asked(tool, server, out) -> None:
    found = titles(await tool.plan(shot(SERVERS, ROVER), out))
    assert server.searches() == [SERVERS]
    assert RACK in found


@pytest.mark.asyncio
async def test_a_wait_that_openverse_asks_for_is_kept_by_the_next_process_too(make, server, out) -> None:
    server.instead(Reply(429, headers={"Retry-After": "40000"}), path="/v1/images/")
    for words in (SERVERS, "wind turbines"):
        plan = await make().plan(shot(words), out)
        assert plan.why_not == "Openverse is busy and asks to be left alone for 667 minutes." and plan.ask_again
    assert server.searches() == [SERVERS]


@pytest.mark.asyncio
async def test_a_photograph_that_openverse_lists_too_is_offered_once(tool, server, out) -> None:
    again = {**server.find(SERVERS, RACK), "title": "Dove on a solar panel on a roof"}
    again |= {"foreign_landing_url": "https://wordpress.org/photos/photo/77369a1df0/"}
    server.openverse[ROOF] = {"results": [again]}
    assert len(titles(await tool.plan(shot(ROOF), out))) == 2


@pytest.mark.asyncio
async def test_wordpress_is_not_asked_again_for_the_same_words(make, server, out) -> None:
    await make().plan(shot(ROOF), out)
    await make().plan(shot(ROOF), out)
    assert server.count("GET", "/photos/") == 1


@pytest.mark.asyncio
async def test_when_one_source_is_away_the_other_does(make, server, out) -> None:
    server.instead(Reply(429, headers={"Retry-After": "40000"}), path="/photos/")
    order = shot(ROVER)
    assert "Mars 2020 Rover Is Roving" in titles(await make().plan(order, out))
    with server.always(Reply(lost=True)):
        plan = await make().plan(shot("wind turbines"), out)
    assert plan.why_not is not None and plan.ask_again


@pytest.mark.asyncio
async def test_a_host_that_refuses_is_left_alone_and_the_next_find_is_taken(tool, server, out) -> None:
    server.refused = {"closeup.jpg"}
    found = titles(await tool.plan(shot(SERVERS), out))
    assert found and RACK not in found
    assert sum(asked.path.endswith("closeup.jpg") for asked in server.asked) == 1


@pytest.mark.asyncio
async def test_when_most_of_the_best_are_refused_the_ones_after_them_are_looked_at(tool, server, out) -> None:
    results = server.openverse[SERVERS]["results"]
    for at in range(3):
        page = f"https://commons.wikimedia.org/w/index.php?curid={at}"
        more = {"id": f"{at:08}-338f-49a8-9aa7-b3ddd349f7a5", "title": f"Rack {at}", "foreign_landing_url": page}
        results.append(results[0] | more)
    for at, one in enumerate(results[:-3]):
        one["title"] = f"Data center servers {at}"
    server.refused = {"ter3.jpg", "20.png", ".jpg/500px-Rear_of_rack_at_NERSC_data_center_-_closeup.jpg"}
    server.refused |= {one["url"].rpartition("/")[2] for one in results[1:-3]}
    results[-1]["url"] = "https://live.staticflickr.com/1/rack.jpg"
    assert "Rack 2" in titles(await tool.plan(shot(SERVERS), out))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("changes", "why"),
    [
        ({"seconds": 31}, "A picture can stand for at most 30 seconds."),
        ({"characters": (Character(character_id="ada", name="Ada", looks="tall"),)}, "A found picture cannot show the"),
    ],
)
async def test_what_a_picture_cannot_do_is_refused(tool, server, out, changes, why) -> None:
    plan = await tool.plan(shot(SERVERS, **changes), out)
    assert plan.why_not is not None and plan.why_not.startswith(why) and not server.asked


@pytest.mark.asyncio
async def test_a_wish_for_the_camera_is_told_as_not_met(tool, out) -> None:
    plan = await tool.plan(shot(SERVERS, camera=Camera(move="orbit")), out)
    assert plan.options[0].differs == ("A picture is only pushed in on slowly, so the camera wish may not be met.",)


# --- The clip


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("words", "credit"),
    [
        (ROVER, "Picture: NASA/JPL-Caltech, NASA media guidelines"),
        (SERVERS, "Picture: Derrick Coetzee from Berkeley, CA, USA, CC0"),
    ],
)
async def test_the_clip_has_the_wished_length_and_shape_and_the_credit(tool, letters, out, words, credit) -> None:
    plan = await tool.plan(shot(words, seconds=1.5), out)
    option = next(one for one in plan.options if one.source and one.source.title in (RACK, "Mars 2020 Rover Is Roving"))
    job = await tool.start(shot(words, seconds=1.5), option, "key", out)
    assert (job.state, job.reason, job.charged_micros) == ("done", None, 0)
    (file,) = job.files
    assert file.media_type == "video/mp4" and file.path.parent == out
    assert ffprobe(file.path, "stream=width,height,avg_frame_rate,nb_frames") == ["1080", "1920", "30/1", "45"]
    assert letters.words == [credit]


@pytest.mark.asyncio
async def test_a_credit_too_long_for_its_place_is_shortened_and_keeps_the_licence(tool, server, letters, out) -> None:
    licence = {"license": "by", "license_version": "2.0", "license_url": "https://creativecommons.org/licenses/by/2.0/"}
    find = server.find(SERVERS, RACK)
    find.update(licence, creator="The Royal Society of Very Long Names " * 6, title="Data center servers.jpg")
    letters.tall_from = 60
    job = await started(tool, shot(SERVERS, aspect="1:1"), out)
    assert job.state == "done", job.reason
    assert len(letters.words[-1]) < 60
    assert letters.words[-1].startswith("Picture: The Royal Society") and letters.words[-1].endswith("…, CC BY 2.0")


@pytest.mark.asyncio
async def test_the_picture_is_kept_and_counted_once_for_all_jobs(make, server, folder, tmp_path) -> None:
    for number in range(3):
        out = tmp_path / f"job-{number}"
        out.mkdir()
        assert (await started(make(), shot(SERVERS), out, f"key-{number}")).state == "done"
    assert server.given == 1
    (entry,) = json.loads((folder / "ledger.json").read_text())["pictures"].values()
    assert entry["bytes"] == len(server.file) and (entry["width"], entry["height"]) == (1500, 2000)


@pytest.mark.asyncio
async def test_a_job_that_was_cut_off_is_made_when_it_is_looked_at(make, out, server) -> None:
    order = shot(SERVERS)
    plan = await make().plan(order, out)
    with server.always(Reply(lost=True)):
        job = await make().start(order, plan.options[0], "key", out)
    assert (job.state, job.again) == ("failed", "now")
    assert (await make().look("key", out)).state == "done"
    assert (await make().look("never was", out)).state == "failed"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("file", "why"),
    [
        (lambda jpeg: b"<html>" * 300, "What Openverse sent is not a JPEG or PNG picture."),
        (lambda jpeg: jpeg[:20] + bytes(3000), "This file could not be read as a picture."),
        (lambda jpeg: jpeg + bytes(10_000_000), "sent more than this tool takes"),
    ],
)
async def test_a_file_that_is_no_good_fails_for_good(
    tool, server, jpeg, out, file: Callable[[bytes], bytes], why
) -> None:
    plan = await tool.plan(shot(SERVERS), out)
    server.file = file(jpeg)
    job = await tool.start(shot(SERVERS), plan.options[0], "key", out)
    assert job.state == "failed" and job.again == "never" and job.reason is not None and why in job.reason


@pytest.mark.asyncio
async def test_a_host_that_asks_for_a_short_wait_gets_it_and_for_a_long_one_the_job_waits(tool, server, out) -> None:
    order = shot(SERVERS)
    plan = await tool.plan(order, out)
    server.instead(Reply(429, headers={"Retry-After": "1"}), method="GET", path="commons")
    began = time.monotonic()
    assert (await tool.start(order, plan.options[0], "key", out)).state == "done"
    assert time.monotonic() - began >= 1
    server.instead(Reply(429, headers={"Retry-After": "600"}), method="GET", path="commons")
    job = await tool.start(order, plan.options[1], "key-2", out)
    assert (job.state, job.again, job.wait_seconds) == ("failed", "later", 600)
    assert job.reason == "The host of the picture is busy and asks to be left alone for 10 minutes."


@pytest.mark.asyncio
async def test_a_picture_smaller_than_its_source_said_fails(tool, server, out, tmp_path) -> None:
    plan = await tool.plan(shot(SERVERS), out)
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=600x800", "-frames:v", 1, "-update", 1, tmp_path / "small.jpg")
    server.file = (tmp_path / "small.jpg").read_bytes()
    job = await tool.start(shot(SERVERS), plan.options[0], "key", out)
    assert (job.state, job.again) == ("failed", "never")
    assert job.reason == "The picture is only 600 by 800 pixels, which would not be sharp."


# --- The owner's limits


@pytest.mark.asyncio
async def test_with_the_limit_reached_it_says_so_and_uses_what_is_there(make, server, monkeypatch, tmp_path) -> None:
    one, two = tmp_path / "one", tmp_path / "two"
    one.mkdir(), two.mkdir()
    monkeypatch.setattr(shelves, "MOST_PICTURES", 1)
    tool = make()
    plan = await tool.plan(shot(SERVERS), one)
    chosen = next(option for option in plan.options if option.source and option.source.title == RACK)
    assert (await tool.start(shot(SERVERS), chosen, "key", one)).state == "done"
    refused = await tool.start(shot(SERVERS), next(o for o in plan.options if o is not chosen), "key-2", one)
    limit = "The limit of 1 pictures is reached, so no other picture is fetched."
    assert (refused.state, refused.reason, refused.again) == ("failed", limit, "never")

    asked = len(server.asked)
    again = await make().plan(shot("data center"), two)
    assert titles(again) == [RACK] and again.options[0].differs == (limit,)
    assert again.options[0].source is not None and chosen.source is not None
    assert again.options[0].source.author == chosen.source.author
    assert again.options[0].previews[0].is_file()
    assert (await make().start(shot("data center"), again.options[0], "key-3", two)).state == "done"
    nothing = await make().plan(shot("a red tractor"), two)
    assert nothing.why_not == f"{limit} None of those that are here fits."
    assert not nothing.ask_again and len(server.asked) == asked and server.given == 1


@pytest.mark.asyncio
async def test_two_workers_at_once_stay_within_the_limit(make, server, monkeypatch, out, folder) -> None:
    monkeypatch.setattr(shelves, "MOST_PICTURES", 2)
    plan = await make().plan(shot(SERVERS), out)
    options = plan.options[:3]
    assert len(options) == 3
    jobs = await asyncio.gather(*(make().start(shot(SERVERS), one, f"key-{at}", out) for at, one in enumerate(options)))
    assert sorted(job.state for job in jobs) == ["done", "done", "failed"]
    assert server.given == 2 and len(Shelf(folder).kept()) == 2


def test_every_module_can_be_the_first_to_be_loaded() -> None:
    for module in ("studio.tools.pictures", "studio.stills", "studio.toolbox", "studio.shoot", "studio.maker"):
        done = subprocess.run(
            [sys.executable, "-c", f"import salience.{module}"],
            env={**os.environ, "PYTHONPATH": "src"}, capture_output=True, text=True, timeout=60,
        )  # fmt: skip
        assert done.returncode == 0, done.stderr
