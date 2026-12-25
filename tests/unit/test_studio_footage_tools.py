"""Real footage and music from free sources: what is left out, what comes first, and how a file is fetched."""

import asyncio
import json
import subprocess
from pathlib import Path
from urllib.parse import unquote

import pytest
import pytest_asyncio

from salience.studio.contracts import Camera, Character, Job, MusicOrder, Option, PictureFile, Plan, ShotOrder, Tool
from salience.studio.tools.nasa import NasaFootage
from salience.studio.tools.recorded import Words, licence_of, names_harm
from salience.studio.tools.wikimedia import WikimediaFootage, WikimediaMusic
from tests.support.studio_services import Nasa, Reply, Wikimedia, json_reply
from tests.support.tool_contract import ToolCases, check_tool

SNOW = "File:People walking during a snowstorm in Quebec City.webm"
NOBODY = (
    "null, null null, null",
    "[null Courtesy]",
    "Unknown photographer",
    "Author unknown",
    "<i>Not provided</i>",
    "No machine-readable author provided. Somebody assumed (based on copyright claims).",
    "Anonymous",
    "-",
)
CHIPS = "File:So werden Mikrochips hergestellt.webm"


def shot(*search: str, wanted: str = "people walking in a street", **more) -> ShotOrder:
    return ShotOrder(wanted=wanted, search=search, seconds=more.pop("seconds", 6), aspect="9:16", **more)


def music(*search: str, mood: str = "calm", **more) -> MusicOrder:
    return MusicOrder(mood=mood, search=search, seconds=more.pop("seconds", 30), **more)


def items(plan: Plan) -> list[str]:
    assert plan.why_not is None, plan.why_not
    found = []
    for option in plan.options:
        assert option.source is not None
        found.append(option.source.item)
    return found


@pytest.fixture(scope="session")
def clip(tmp_path_factory) -> bytes:
    """A second of moving picture and sound, made here."""
    file = tmp_path_factory.mktemp("clip") / "clip.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=25:duration=1"]
        + ["-f", "lavfi", "-i", "sine=duration=1", "-shortest", str(file)],
        check=True,
        timeout=30,
    )
    return file.read_bytes()


@pytest.fixture(autouse=True)
def short_pauses(monkeypatch) -> None:
    monkeypatch.setattr("salience.studio.tools.http.BUSY_SECONDS", 0.05)


@pytest.fixture
def wikimedia():
    with Wikimedia() as running:
        yield running


@pytest.fixture
def nasa():
    with Nasa() as running:
        yield running


@pytest_asyncio.fixture
async def commons(wikimedia):
    tool = WikimediaFootage({}, base_url=wikimedia.url)
    yield tool
    await tool.aclose()


@pytest_asyncio.fixture
async def tunes(wikimedia):
    tool = WikimediaMusic({}, base_url=wikimedia.url)
    yield tool
    await tool.aclose()


@pytest_asyncio.fixture
async def space(nasa):
    tool = NasaFootage({}, base_url=nasa.url)
    yield tool
    await tool.aclose()


# --- The rules for every tool


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["wikimedia-footage", "wikimedia-music", "nasa-footage"])
async def test_each_free_tool_keeps_the_rules_for_every_tool(name, wikimedia, nasa, tmp_path, clip) -> None:
    order: ShotOrder | MusicOrder
    if name == "nasa-footage":
        server, make, order = nasa, NasaFootage, shot("robotic arm", wanted="a robotic arm moves")
        nasa.files = {path: clip for path in nasa.bytes}
        nasa.bytes = {path: len(clip) for path in nasa.bytes}
    elif name == "wikimedia-footage":
        server, make, order = wikimedia, WikimediaFootage, shot("people walking")
        wikimedia.files = {"webm": clip, "ogv": clip}
    else:
        server, make, order = wikimedia, WikimediaMusic, music("calm piano")
        wikimedia.files = {".mp3": b"ID3\x04" + b"\0" * 5000}

    def out_of_reach():
        return server.always(Reply(lost=True))

    await check_tool(
        lambda: make({}, base_url=server.url),
        ToolCases(order=order, out_dir=tmp_path, started=lambda: server.given, troubles=(out_of_reach,)),
    )


# --- Licences, words and order


@pytest.mark.parametrize(
    ("said", "licence"),
    [
        ("Public domain", "public-domain"),
        ("Public Domain", "public-domain"),
        ("CC0", "cc0"),
        ("CC0 1.0", "cc0"),
        ("CC BY 4.0", "cc-by"),
        ("CC BY 3.0 us", "cc-by"),
        ("CC BY-SA 3.0 nl", "cc-by-sa"),
        ("CC BY-NC 4.0", None),
        ("CC BY-ND 4.0", None),
        ("CC BY-NC-SA 2.0", None),
        ("Fair use", None),
        ("GFDL", None),
        ("Copyrighted free use", None),
        ("CC BY 4.0 for personal use", None),
        ("CC BY NC", None),
        ("CC BY ND 4.0", None),
        ("CC BY 4.0 nc", None),
        ("CC BY 2.0 nd", None),
        ("CC BY SA", None),
        ("CC BY 3.0 igo", "cc-by"),
        ("", None),
    ],
)
def test_only_a_licence_that_is_known_counts(said, licence) -> None:
    assert licence_of(said) == licence


@pytest.mark.parametrize(
    "text",
    [
        "Man dies in fall",
        "Fatal accident at a mill",
        "Filmed deaths",
        "Police shooting in a car park",
        "Bodycam footage",
        "Inmate walking in shackles",
        "James Dimaya v. Loretta E. Lynch",
        "United States Court of Appeals",
        "A nude model",
        "Wounded soldiers are carried",
        "Injuries at work",
        "War crimes trial",
        # Real titles, and ones like them, that must never be offered.
        "Dayton Shooting Alternate Angle",
        "Shooting of Walter Scott",
        "Israeli drone strike on a vehicle in southern Lebanon",
        "FPV drones to conduct strikes against the AFU",
        "Prefrontal Lobotomy",
        "Open heart surgery",
        "Laparoscopic surgical procedure",
        "Car bomb explodes in market",
        "Public execution in Tehran",
        "Beheading of a statue",
        "Nazi propaganda film",
        "Ku Klux Klan rally",
        "Plane crash wreckage",
        "Attack on Capitol",
        "Slaughter of pigs",
        "Gunman opens fire",
        "Combat footage of a tank crew",
        "Machine guns and rifles of the infantry",
        "Missile launch",
        "The war in Donbas",
        "Artillery shelling at night",
        "Bloody face",
        "Domestic violence",
        "Dissection of a frog",
        "Man shot by police officer",
        "Train derailment",
        "Adolf Hitler speech",
        "Woman giving birth",
        "Dog fight",
        "Uruguay Small Boat & Marksman Operations Classroom",
        "Sniper training",
    ],
)
def test_harm_crime_courts_and_nudity_are_recognised(text) -> None:
    assert names_harm(text)


@pytest.mark.parametrize(
    "text",
    [
        "A diesel engine on a test stand",
        "Die casting of a gearbox",
        "Der Roboter und die Fabrik",
        "Shooting stars over a lake",
        "Tennis court at noon",
        "Clinical trial of an exoskeleton",
        "Deadline day in the newsroom",
        "Army cadets march past",
        "Warsaw street life",
        "Killer whales hunting for herring",
        "Dead Sea salt formations",
        "Dead reckoning navigation",
        "Accident prevention training",
        "Killing weeds with a robot",
        "UV lamp killing bacteria",
        "Naked mole-rat",
        "Lightning strikes a tower",
        "Seasoned award winners",
        "A skilled worker",
        "Software gunicorn",
    ],
)
def test_ordinary_words_are_not_taken_for_harm(text) -> None:
    assert not names_harm(text)


@pytest.mark.parametrize(
    "label",
    [
        "Mass shootings in the United States",
        "Military operations of the Israel-Hamas war",
        "Battles of World War II",
        "Russian invasion of Ukraine",
        "Armed conflicts in 2023",
        "Concentration camps",
        "Human rights abuses",
        "Weapons testing",
        "Executions by hanging",
        "Surgeons at work",
    ],
)
def test_a_category_is_judged_as_a_whole(label) -> None:
    assert names_harm("An ordinary title", (label,))


@pytest.mark.parametrize("label", ["Battlebots", "Conflict resolution", "Operations research", "Invasive species"])
def test_ordinary_categories_are_kept(label) -> None:
    assert not names_harm("An ordinary title", (label,))


def test_words_are_counted_in_any_of_their_forms_and_once_each() -> None:
    words = Words(["industrial robots", "a robot welding in the factory"])
    assert words.found_in("Robotic arm: welded car, robot, ROBOTS") == 2
    assert words.found_in("Tea estates, Assam") == 0


# --- Wikimedia Commons: which videos


@pytest.mark.asyncio
async def test_a_video_comes_with_all_that_its_licence_asks_for(commons, tmp_path) -> None:
    plan = await commons.plan(shot("people walking"), tmp_path)

    option = next(o for o in plan.options if o.source and o.source.item.startswith("File:Sabana Grande"))
    assert option.price_micros == 0
    assert option.seconds == pytest.approx(13, abs=1)
    source = option.source
    assert (source.licence, source.author) == ("cc-by", "QuinteroP, Vicente Quintero")
    assert source.licence_url == "https://creativecommons.org/licenses/by/3.0"
    assert source.page_url.startswith("https://commons.wikimedia.org/wiki/File:Sabana_Grande_Caracas")
    assert source.title.startswith("Sabana Grande Caracas. People walking")
    assert source.warnings == ()
    json.dumps(option.settings)  # it is recorded, so it must be plain data


@pytest.mark.asyncio
async def test_videos_that_may_not_be_used_are_left_out(commons, wikimedia, tmp_path) -> None:
    found = items(await commons.plan(shot("people walking"), tmp_path))

    assert SNOW in found
    assert not any("Hawan Daushe" in item for item in found)  # share-alike, which this order does not allow
    assert not any("Inmate" in item for item in found)  # shows a prisoner
    assert not any("Spheniscus" in item for item in found)  # 360 lines
    allowed = items(await commons.plan(shot("people walking", wanted="a ride", licences=("cc-by-sa",)), tmp_path))
    assert allowed == ["File:Hawan Daushe Ride Clip.webm"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    [
        {"LicenseShortName": "CC BY-NC 4.0"},
        {"LicenseShortName": "CC BY-ND 4.0"},
        {"LicenseShortName": None},
        {"NonFree": "true"},
        {"Categories": "License review needed (video)"},
        {"LicenseShortName": "CC BY 4.0", "Artist": None},  # its author must be named, and nobody is
        *({"LicenseShortName": "CC BY 4.0", "Artist": nobody} for nobody in NOBODY),
        {"LicenseShortName": "CC BY 4.0", "Attribution": "null", "Artist": "null, null null, null"},
        {"Categories": "Mass shootings in Ohio|Videos of 2019"},
        {"ImageDescription": "A man is killed by falling ice"},
    ],
)
async def test_a_doubtful_licence_or_subject_leaves_a_video_out(change, commons, wikimedia, tmp_path) -> None:
    about = wikimedia.page("video", "people walking", "People walking during")["videoinfo"][0]["extmetadata"]
    for name, value in change.items():
        about.pop(name, None)
        if value is not None:
            about[name] = {"value": value}

    assert SNOW not in items(await commons.plan(shot("people walking"), tmp_path))


@pytest.mark.asyncio
async def test_an_author_with_an_odd_name_is_still_an_author(commons, wikimedia, tmp_path) -> None:
    about = wikimedia.page("video", "people walking", "People walking during")["videoinfo"][0]["extmetadata"]
    about["LicenseShortName"] = {"value": "CC BY 4.0"}
    for name in ("Nullarbor Films", "Courtesy Smith", "X"):
        about["Artist"] = {"value": name}
        plan = await commons.plan(shot("people walking"), tmp_path)
        assert name in [option.source.author for option in plan.options if option.source]


@pytest.mark.asyncio
async def test_a_warning_about_a_person_is_passed_on_and_puts_a_video_last(commons, tmp_path) -> None:
    plan = await commons.plan(shot("people walking", seconds=5), tmp_path)

    warned = [bool(option.source and option.source.warnings) for option in plan.options]
    assert True in warned and warned == sorted(warned)
    last = plan.options[-1].source
    assert last is not None
    assert last.warnings == ("People in it may have rights of their own, such as to their likeness.",)


@pytest.mark.asyncio
async def test_length_and_refusals_are_respected(commons, tmp_path) -> None:
    long = await commons.plan(shot("people walking", seconds=100), tmp_path)
    assert items(long) == [SNOW]

    refused = await commons.plan(shot("people walking", seconds=100, already_refused=(SNOW,)), tmp_path)
    assert refused.options == ()
    assert refused.why_not is not None and not refused.ask_again


@pytest.mark.asyncio
async def test_a_dangerous_or_criminal_scene_never_comes_first(commons, tmp_path) -> None:
    plan = await commons.plan(shot("factory worker", "circuit board", wanted="a worker in a factory"), tmp_path)

    assert not any("Mangled" in item or "ICE Raids" in item or "Dimaya" in item for item in items(plan))
    assert CHIPS in items(plan)


@pytest.mark.asyncio
async def test_the_best_match_in_good_shape_comes_first_and_at_most_eight(commons, wikimedia, tmp_path) -> None:
    pages = wikimedia.listings["video"]["people walking"]["query"]["pages"]
    good = wikimedia.page("video", "people walking", "Sabana Grande")
    for number in range(12):
        copy = json.loads(json.dumps(good))
        copy.update(title=f"File:Street {number}.webm", index=100 + number)
        copy["videoinfo"][0]["extmetadata"]["ImageDescription"] = {"value": "A street"}
        copy["videoinfo"][0]["extmetadata"]["Categories"] = {"value": ""}
        pages.append(copy)

    found = items(await commons.plan(shot("people walking"), tmp_path))

    assert len(found) == 8
    assert found[0].startswith("File:Sabana Grande")  # people, walking; 13 seconds long
    assert found.index(SNOW) < found.index("File:Street 0.webm")  # more words count before a better length


@pytest.mark.asyncio
async def test_the_smallest_rendition_that_is_sharp_enough_is_chosen(commons, wikimedia, tmp_path) -> None:
    plan = await commons.plan(shot("people walking", "self-driving car", wanted="a car"), tmp_path)
    files = {o.source.item: [file["url"] for file in o.settings["files"]] for o in plan.options if o.source}

    snow = files[SNOW]
    assert snow[0].endswith("snowstorm_in_Quebec_City.webm.1080p.vp9.webm")  # not the 4K original of 308 MB
    assert not any(url.endswith((".mpd", "360p.mpeg4.mov", "240p.vp9.webm")) for urls in files.values() for url in urls)
    # A picture 1080 wide and 1920 high: its rendition of "1080p" is 608 wide, so the original is taken.
    mirror = next(urls for item, urls in files.items() if "mirrors" in item)
    assert mirror[0].endswith(".webm") and "transcoded" not in mirror[0]


@pytest.mark.asyncio
async def test_no_file_above_150_megabytes_is_offered(commons, wikimedia, tmp_path) -> None:
    film = "File:Documentary - The Fourth Industrial Revolution.webm"  # 234 MB, and 201 MB in 1080 lines
    order = shot("self-driving car", wanted="industrial revolution documentary")
    plan = await commons.plan(order, tmp_path)

    option = next(o for o in plan.options if o.source and o.source.item == film)
    assert [file["url"].rsplit(".", 3)[1] for file in option.settings["files"]] == ["480p"]


@pytest.mark.asyncio
async def test_previews_show_different_moments(commons, wikimedia, tmp_path) -> None:
    plan = await commons.plan(shot("people walking", seconds=100), tmp_path)

    previews = plan.options[0].previews
    assert len(previews) == 3 == len(set(previews))
    assert all(file.parent == tmp_path and file.read_bytes()[:2] == b"\xff\xd8" for file in previews)
    moments = [asked.path.split("px-seek=")[1].split("-")[0] for asked in wikimedia.asked if "/thumb/" in asked.path]
    assert sorted(map(int, moments)) == [28, 95, 162]  # of 191 seconds


@pytest.mark.asyncio
async def test_missing_previews_do_not_lose_an_option(commons, wikimedia, tmp_path) -> None:
    wikimedia.pictures = False
    plan = await commons.plan(shot("people walking", seconds=100), tmp_path)
    assert items(plan) == [SNOW] and plan.options[0].previews == ()


@pytest.mark.asyncio
async def test_planning_fetches_no_video(commons, wikimedia, tmp_path) -> None:
    await commons.plan(shot("people walking", "circuit board"), tmp_path)
    assert all(asked.path == "/w/api.php" or "/thumb/" in asked.path for asked in wikimedia.asked)


@pytest.mark.asyncio
async def test_the_middle_of_every_video_is_shown_before_more_of_any(commons, wikimedia, tmp_path) -> None:
    plan = await commons.plan(shot("people walking"), tmp_path)

    asked = [one.path for one in wikimedia.asked if "/thumb/" in one.path]
    count = len(plan.options)
    assert count > 2 and len(asked) == 3 * count
    assert len({path.split("/thumb/")[1].split("/")[2] for path in asked[:count]}) == count
    snow = next(option for option in plan.options if option.source and option.source.item == SNOW)
    moments = [path.split("px-seek=")[1].split("-")[0] for path in asked if "snowstorm" in path]
    assert moments[0] == "95"  # of 191 seconds
    assert list(snow.previews) == sorted(snow.previews)  # given in the order of time


def test_wikimedia_is_asked_no_more_than_it_allows_a_program_without_contact_details() -> None:
    # https://www.mediawiki.org/wiki/Wikimedia_APIs/Rate_limits and https://wikitech.wikimedia.org/wiki/Robot_policy
    footage, tunes = WikimediaFootage({})._web, WikimediaMusic({})._web
    questions = footage.manners["en.wikipedia.org"]
    files = footage.manners["upload.wikimedia.org"]
    assert (questions.at_once, questions.a_minute, questions.rest_after_slow) == (1, 10, 5.0)
    assert (files.at_once, files.bytes_a_second) == (2, 25_000_000 / 8)
    assert files is footage.manners["thumb.wikimedia.org"]  # two in all, not two for each
    assert tunes.manners == footage.manners  # and both tools together


@pytest.mark.asyncio
async def test_a_source_that_just_answered_is_not_asked_whether_it_works(commons, space, wikimedia, nasa) -> None:
    for server, tool in ((wikimedia, commons), (nasa, space)):
        assert await tool.check() is None
        assert await tool.check() is None
        assert len(server.asked) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("make", [WikimediaFootage, WikimediaMusic])
async def test_an_installation_can_name_itself_to_a_source(make, wikimedia) -> None:
    tool = make({}, base_url=wikimedia.url, identity="Finder/2.0 (https://finder.example)")
    await tool.check()
    assert wikimedia.asked[0].headers["user-agent"] == "Finder/2.0 (https://finder.example)"
    await tool.aclose()


# --- What recorded footage cannot do


@pytest.mark.asyncio
async def test_recorded_footage_refuses_a_cast_and_given_pictures(commons, space, wikimedia, nasa, tmp_path) -> None:
    maya = Character(character_id="maya", name="Maya", looks="a woman with short black hair")
    picture = PictureFile(sha256="0" * 64, path=tmp_path / "maya.png")
    for tool in (commons, space):
        cast = await tool.plan(shot("people walking", characters=(maya,)), tmp_path)
        assert cast.why_not == "Recorded footage cannot show the characters of this video."
        framed = await tool.plan(shot("people walking", first_frame=picture), tmp_path)
        assert framed.why_not == "Recorded footage cannot start or end on a given picture."
        assert not cast.ask_again and not framed.ask_again
    assert wikimedia.asked == nasa.asked == []


@pytest.mark.asyncio
async def test_a_camera_wish_is_said_to_be_only_a_wish(commons, tmp_path) -> None:
    plan = await commons.plan(shot("people walking", camera=Camera(move="orbit")), tmp_path)
    assert plan.options[0].differs == ("Recorded footage is as it was filmed, so the camera wish may not be met.",)


# --- Trouble


@pytest.mark.asyncio
async def test_search_words_cannot_be_taken_for_commands(commons, wikimedia, tmp_path) -> None:
    await commons.plan(shot('-insource:/x/ "self-driving" cars|trucks filetype:audio'), tmp_path)
    assert wikimedia.asked[0].query["gsrsearch"] == "insource x self-driving cars trucks filetype audio filetype:video"


@pytest.mark.asyncio
async def test_a_busy_source_is_worth_asking_again_later(commons, wikimedia, tmp_path) -> None:
    wikimedia.instead(Reply(429, headers={"Retry-After": "300"}))

    plan = await commons.plan(shot("people walking"), tmp_path)

    assert plan.why_not == "Wikimedia Commons is busy and asks to be left alone for 5 minutes."
    assert plan.ask_again
    assert len(wikimedia.asked) == 1


@pytest.mark.asyncio
async def test_a_slow_source_does_not_hold_up_a_plan_for_ever(commons, wikimedia, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("salience.studio.tools.recorded._ASKING_SECONDS", 0.4)
    order = shot("people walking", "circuit board", "self-driving car")
    wikimedia.instead(Reply(wait_seconds=3))
    slow = await commons.plan(order, tmp_path)
    assert slow.why_not == "The answer from Wikimedia Commons did not arrive." and slow.ask_again

    # What was found before the time ran out is used.
    wikimedia.instead(Reply(wait_seconds=3), words="circuit board")
    assert items(await commons.plan(order, tmp_path))


@pytest.mark.asyncio
async def test_an_answer_that_is_no_listing_is_not_a_crash(commons, space, wikimedia, nasa, tmp_path) -> None:
    for server, tool in ((wikimedia, commons), (nasa, space)):
        for body in (b"<html>maintenance</html>", b"[]", b'{"query": {"pages": 7}, "collection": {"items": [1]}}'):
            server.instead(Reply(200, body))
            plan = await tool.plan(shot("people walking"), tmp_path)
            assert plan.why_not is not None and plan.why_not.endswith(".")


@pytest.mark.asyncio
async def test_a_search_that_failed_is_not_taken_for_an_empty_one(commons, wikimedia, tmp_path) -> None:
    # Wikimedia reports its own trouble with status 200.
    trouble = json_reply({"error": {"code": "cirrussearch-too-busy-error", "info": "Search is too busy."}})
    wikimedia.instead(trouble)
    assert items(await commons.plan(shot("people walking"), tmp_path))

    for _ in range(3):
        wikimedia.instead(trouble)
    plan = await commons.plan(shot("people walking"), tmp_path)
    assert plan.why_not == "Wikimedia Commons is busy."
    assert plan.ask_again


@pytest.mark.asyncio
async def test_a_listing_that_comes_in_parts_is_put_together(commons, wikimedia, tmp_path) -> None:
    whole = json.loads(json.dumps(wikimedia.listings["video"]["people walking"]))
    first, second = json.loads(json.dumps(whole)), json.loads(json.dumps(whole))
    for number, (one, other) in enumerate(zip(first["query"]["pages"], second["query"]["pages"], strict=True)):
        del (one if number % 2 else other)["videoinfo"]
    del first["batchcomplete"]
    first["continue"] = {"vicontinue": "Some_file|2026", "continue": "gsroffset||"}
    expected = items(await commons.plan(shot("people walking"), tmp_path))
    wikimedia.instead(json_reply(first))
    wikimedia.instead(json_reply(second))

    assert items(await commons.plan(shot("people walking"), tmp_path)) == expected
    assert any(asked.query.get("vicontinue") == "Some_file|2026" for asked in wikimedia.asked)


@pytest.mark.asyncio
async def test_check_says_why_a_source_cannot_be_used(commons, space, wikimedia, nasa) -> None:
    for server, tool in ((wikimedia, commons), (nasa, space)):
        for _ in range(3):
            server.instead(Reply(500))
        said = await tool.check()
        assert said is not None and said.endswith("did not give a usable answer.")
        assert await tool.check() is None


# --- Fetching


async def planned(tool: Tool, order: ShotOrder | MusicOrder, out_dir: Path, start: str) -> Option:
    plan = await tool.plan(order, out_dir)
    return next(o for o in plan.options if o.source and o.source.item.startswith(start))


@pytest.mark.asyncio
async def test_a_video_is_fetched_once_for_one_key(commons, wikimedia, tmp_path, clip) -> None:
    wikimedia.files["Quebec_City.webm.1080p.vp9.webm"] = clip
    order = shot("people walking", seconds=100)
    option = await planned(commons, order, tmp_path, SNOW)

    job = await commons.start(order, option, "take-1", tmp_path)
    again = await commons.start(order, option, "take-1", tmp_path)
    seen = await commons.look(job.job_id, tmp_path)

    assert job.state == "done" and job.charged_micros == 0
    assert job == again == seen
    (file,) = job.files
    assert file.path.parent == tmp_path and file.path.read_bytes() == clip
    assert file.media_type == "video/mp4"  # what it is, whatever its address says
    assert wikimedia.count("GET", "/transcoded/") == 1
    assert (await commons.cancel(job.job_id)).result == "too_late"


@pytest.mark.asyncio
async def test_two_workers_with_one_key_end_with_the_same_file(commons, wikimedia, tmp_path, clip) -> None:
    wikimedia.files["Quebec_City.webm.1080p.vp9.webm"] = clip
    order = shot("people walking", seconds=100)
    option = await planned(commons, order, tmp_path, SNOW)
    before = set(tmp_path.iterdir())

    one, other = await asyncio.gather(*(commons.start(order, option, "take-1", tmp_path) for _ in range(2)))

    assert one == other and one.state == "done"
    assert one.files[0].path.read_bytes() == clip
    assert sorted(file.suffix for file in set(tmp_path.iterdir()) - before) == [".json", ".mp4"]


@pytest.mark.asyncio
async def test_a_rendition_that_is_missing_gives_way_to_the_next(commons, wikimedia, tmp_path, clip) -> None:
    order = shot("people walking")
    option = await planned(commons, order, tmp_path, "File:Sabana Grande")
    names = [file["url"].rsplit("/", 1)[1] for file in option.settings["files"]]
    assert len(names) > 1
    wikimedia.files[unquote(names[1])] = clip

    job = await commons.start(order, option, "take-1", tmp_path)

    assert job.state == "done" and job.files[0].path.read_bytes() == clip


@pytest.mark.asyncio
async def test_a_video_that_is_gone_is_a_failure_with_a_reason(commons, tmp_path) -> None:
    order = shot("people walking", seconds=100)
    job = await commons.start(order, await planned(commons, order, tmp_path, SNOW), "take-1", tmp_path)

    assert (job.state, job.again, job.charged_micros) == ("failed", "never", 0)
    assert job.reason == "Wikimedia Commons no longer has this file."


@pytest.mark.asyncio
async def test_a_file_that_stops_in_the_middle_is_finished_by_a_later_look(commons, wikimedia, tmp_path, clip) -> None:
    wikimedia.files["Quebec_City.webm.1080p.vp9.webm"] = clip
    order = shot("people walking", seconds=100)
    option = await planned(commons, order, tmp_path, SNOW)
    wikimedia.instead(Reply(200, clip, stop_after=len(clip) // 2), path="/transcoded/")
    before = set(tmp_path.iterdir())

    cut = await commons.start(order, option, "take-1", tmp_path)

    assert (cut.state, cut.again) == ("failed", "now")
    assert cut.reason == "Wikimedia Commons stopped in the middle of the file."
    assert not [file for file in set(tmp_path.iterdir()) - before if file.suffix != ".json"]
    assert (await commons.look(cut.job_id, tmp_path)).state == "done"


@pytest.mark.asyncio
async def test_a_busy_file_server_says_how_long_to_wait(commons, wikimedia, tmp_path) -> None:
    order = shot("people walking", seconds=100)
    option = await planned(commons, order, tmp_path, SNOW)
    wikimedia.instead(Reply(429, headers={"Retry-After": "90"}), path="/transcoded/")

    job = await commons.start(order, option, "take-1", tmp_path)

    assert (job.state, job.again, job.wait_seconds) == ("failed", "later", 90)


@pytest.mark.asyncio
async def test_a_file_that_is_no_video_is_not_kept(commons, wikimedia, tmp_path) -> None:
    order = shot("people walking", seconds=100)
    option = await planned(commons, order, tmp_path, SNOW)
    for file in option.settings["files"]:
        wikimedia.files[unquote(file["url"].rsplit("/", 1)[1])] = b"<!DOCTYPE html><p>Not here</p>"

    job = await commons.start(order, option, "take-1", tmp_path)

    assert (job.state, job.again) == ("failed", "never")
    assert job.reason == "What Wikimedia Commons sent is not a video."
    assert not list(tmp_path.glob("clip*"))


@pytest.mark.asyncio
async def test_settings_cannot_lead_a_tool_to_another_host(commons, tmp_path) -> None:
    order = shot("people walking")
    option = Option(settings={"files": [{"url": "https://evil.example/x.webm"}]}, price_micros=0)

    job = await commons.start(order, option, "take-1", tmp_path)

    assert (job.state, job.again) == ("failed", "never")


@pytest.mark.asyncio
async def test_looking_for_a_job_that_was_never_started_starts_nothing(commons, wikimedia, tmp_path) -> None:
    job = await commons.look("take-9", tmp_path)
    assert isinstance(job, Job) and job.state == "failed" and job.again == "now"
    assert wikimedia.asked == []


# --- Music


@pytest.mark.asyncio
async def test_music_comes_with_its_licence_and_without_what_may_not_be_used(tunes, wikimedia, tmp_path) -> None:
    plan = await tunes.plan(music("calm piano"), tmp_path)

    found = items(plan)
    assert "File:Evening Fall (Piano) (ISRC USUAN1100235).mp3" in found
    assert not any("Satie" in item for item in found)  # notes to be played, not a recording
    assert not any("Piano Between" in item for item in found)  # 25 seconds
    assert not any("Haydn" in item for item in found)  # share-alike
    assert not any("Bradley Joseph" in item for item in found)  # fair use
    assert all(option.source and "Kevin MacLeod" in option.source.author for option in plan.options)


@pytest.mark.asyncio
async def test_a_recording_of_a_place_is_not_music(tunes, tmp_path) -> None:
    found = items(await tunes.plan(music("ambient", licences=("cc0", "cc-by", "cc-by-sa")), tmp_path))
    assert found[0] in (
        "File:Ambient music test, Yamaha CK61.flac",
        "File:Raspberrymusic - Ambient (10 minutes).flac",
    )
    assert not any("Market" in item or "Kitchen" in item for item in found)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("title", "text"),
    [
        ("Birds songs and cars passing by", "Calm morning, piano shop in the background"),
        ("Calm evening", "Recorded at the lake"),  # nothing says that it is music
        ("Calm piano ambience", "Music room, field recording"),
    ],
)
async def test_what_does_not_say_it_is_music_is_left_out(title, text, tunes, wikimedia, tmp_path) -> None:
    page = wikimedia.page("audio", "calm piano", "Evening Fall")
    page["title"] = f"File:{title}.mp3"
    page["videoinfo"][0]["extmetadata"].update(
        ImageDescription={"value": text}, Categories={"value": "Self-published work"}
    )
    found = items(await tunes.plan(music("calm piano"), tmp_path))
    assert f"File:{title}.mp3" not in found and found


@pytest.mark.asyncio
async def test_a_tune_is_fetched(tunes, wikimedia, tmp_path) -> None:
    sound = b"ID3\x04" + b"\0" * 5000
    wikimedia.files["Evening_Fall_(Piano)_(ISRC_USUAN1100235).mp3"] = sound
    order = music("calm piano")

    job = await tunes.start(order, await planned(tunes, order, tmp_path, "File:Evening"), "music-1", tmp_path)

    assert job.state == "done" and job.files[0].media_type == "audio/mpeg"
    assert job.files[0].path.read_bytes() == sound


# --- NASA


@pytest.mark.asyncio
async def test_nasa_footage_comes_with_its_credit_and_stills(space, nasa, tmp_path) -> None:
    plan = await space.plan(shot("robotic arm", wanted="a robotic arm moves"), tmp_path)

    option = next(o for o in plan.options if o.source and o.source.item.startswith("JPL-20210923"))
    source = option.source
    assert source is not None
    assert (source.licence, source.author) == ("nasa-media", "NASA/JPL-Caltech")
    assert source.licence_url == "https://www.nasa.gov/nasa-brand-center/images-and-media/"
    assert source.page_url == "https://images.nasa.gov/details/JPL-20210923-M2020f-0001-Mars%20Rover%20Update%202160"
    assert option.seconds == 131 and option.price_micros == 0
    assert len(option.previews) == 3
    assert option.settings["files"][0]["url"].endswith("~medium.mp4")
    assert nasa.count("GET", ".mp4") == 0


@pytest.mark.asyncio
async def test_nasa_items_of_unknown_length_or_size_are_left_out(space, nasa, tmp_path) -> None:
    for item in nasa.searches["circuit board"]["collection"]["items"]:
        item["data"][0].pop("secondary_creator", None)
    for about in nasa.metadata.values():
        about.pop("AVAIL:SecondaryCreator", None)
    # These are animations, so they are only offered to somebody who asks for one.
    found = items(await space.plan(shot("circuit board", wanted="an animation of a circuit board"), tmp_path))
    # The third, ksc_120805_lsp_yunis, does not say how long it is.
    assert sorted(found) == ["GSFC_20080520_HST_m10224_ACS_Repair1", "GSFC_20080819_HST_m10271_Change_Out"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("where", "name", "value"),
    [
        ("metadata", "XMP:Rights", "Copyright 2020 Some Film Company. All rights reserved."),
        ("metadata", "QuickTime:Copyright", "Getty Images"),
        ("metadata", "XMP:Credit", "SpaceX"),
        ("item", "photographer", "ESA/A. Someone"),
        ("item", "secondary_creator", "Boeing"),
        ("item", "description", "The arm moves. Video courtesy of Some Company."),
        ("item", "description", "The arm moves. Credit: NASA/SpaceX"),
        ("item", "description", "The arm moves. © 2020 Some Company"),
        ("item", "secondary_creator", "Music Provided by Universal Music: Shining Talent by Laws Mason"),
        ("item", "photographer", "NASA/Firefly Aerospace"),
        ("item", "photographer", "Some Unlisted Film Company"),
        ("item", "photographer", "NASA/Lockheed Martin"),
        ("item", "photographer", "NASA/Johns Hopkins"),
        ("item", "description", "The arm moves. © NASA/Jane Doe"),
        ("item", "secondary_creator", "Jane Doe"),
        ("item", "description", "The arm moves. Animation provided by Some Company."),
        ("item", "description", "The arm moves. Music: Shining Talent, Universal Production Music"),
        ("item", "description", "The arm moves. Image credit: NASA/JPL-Caltech/MSSS"),
        ("item", "keywords", ["Mars", "Getty Images"]),
        ("item", "keywords", ["Mars", "NASA/ESA"]),
        ("metadata", "AVAIL:SecondaryCreator", "Jane Doe"),
        ("metadata", "AVAIL:Description", "The arm moves. Footage courtesy Some Company"),
    ],
)
async def test_a_nasa_item_with_another_owner_is_left_out(where, name, value, space, nasa, tmp_path) -> None:
    item = nasa.item("robotic arm", "Mars Report")
    if where == "item":
        item[name] = value
    else:
        nasa.metadata[item["nasa_id"]][name] = value

    found = items(await space.plan(shot("robotic arm", wanted="a robotic arm moves"), tmp_path))

    assert item["nasa_id"] not in found and found


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("photographer", "NASA"),
        ("photographer", "NASA or National Aeronautics and Space Administration"),
        ("photographer", "NASA/JPL-Caltech"),
        ("photographer", "NASA/Jane Q. Doe"),  # so NASA credits its own photographers
        ("description", "The arm moves. Image credit: NASA/Jane Doe"),
        ("photographer", "NASA's Goddard Space Flight Center"),
        ("photographer", "NASA Johnson Space Center"),
        ("secondary_creator", "NASA/Goddard Space Flight Center Scientific Visualization Studio"),
        ("description", "The arm moves. Credit: NASA/JPL-Caltech"),
        ("description", "The arm moves. Courtesy of NASA."),
        ("description", "The arm reaches for a SpaceX Dragon spacecraft."),  # shown, not named as an owner
        ("keywords", ["Mars", "robotic arm", "SpaceX"]),
    ],
)
async def test_an_item_of_nasa_and_its_centres_is_used(name, value, space, nasa, tmp_path) -> None:
    item = nasa.item("robotic arm", "Mars Report")
    item[name] = value
    plan = await space.plan(shot("robotic arm", wanted="a robotic arm moves"), tmp_path)
    source = next(o.source for o in plan.options if o.source and o.source.item == item["nasa_id"])
    assert source.author.startswith("NASA")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("field", "text", "is_offered"),
    [
        ("title", "Robotic Arm Animation", False),
        ("title", "Visualization: how the robotic arm will move", False),
        ("description", "Engineers compare the robotic arm with a visualization.", True),
        ("description", "An artist's concept of the robotic arm.", False),
        ("title", "A simulation of the robotic arm", False),
        ("description", "The robotic arm is tested in a simulation of low gravity.", True),
        ("description", "Engineers test the robotic arm in the space simulator.", True),
    ],
)
async def test_what_says_that_it_is_drawn_is_no_footage(field, text, is_offered, space, nasa, tmp_path) -> None:
    item = nasa.item("robotic arm", "Mars Report")
    item[field] = text
    order = shot("robotic arm", wanted="a robotic arm moves")
    assert (item["nasa_id"] in items(await space.plan(order, tmp_path))) is is_offered
    order = order.model_copy(update={"wanted": "an animation of a robotic arm"})
    assert item["nasa_id"] in items(await space.plan(order, tmp_path))


@pytest.mark.asyncio
async def test_nasas_own_terms_must_be_allowed(space, nasa, tmp_path) -> None:
    plan = await space.plan(shot("robotic arm", licences=("cc0",)), tmp_path)
    assert plan.why_not == "NASA's footage comes under NASA's own terms, which this video does not allow."
    assert nasa.asked == []


@pytest.mark.asyncio
async def test_a_nasa_file_that_is_missing_or_too_big_gives_way(space, nasa, tmp_path, clip) -> None:
    item = nasa.item("robotic arm", "Mars Report")["nasa_id"]
    nasa.bytes[f"/video/{item}/{item}~medium.mp4"] = None
    order = shot("robotic arm", wanted="a robotic arm moves")
    option = await planned(space, order, tmp_path, "JPL-20210923")
    assert option.settings["files"][0]["url"].endswith("~large.mp4")

    nasa.files[f"/video/{item}/{item}~large.mp4"] = clip
    job = await space.start(order, option, "take-1", tmp_path)
    assert job.state == "done" and job.files[0].path.read_bytes() == clip


@pytest.mark.asyncio
async def test_nasa_details_that_fail_lose_one_item_and_not_the_search(space, nasa, tmp_path) -> None:
    del nasa.assets["JPL-20210923-M2020f-0001-Mars Rover Update 2160"]
    found = items(await space.plan(shot("robotic arm", wanted="a robotic arm moves"), tmp_path))
    assert found and not any(item.startswith("JPL-20210923") for item in found)


@pytest.mark.asyncio
async def test_nasa_being_down_halfway_is_not_taken_for_finding_nothing(space, nasa, tmp_path) -> None:
    for _ in range(20):
        nasa.instead(Reply(429, headers={"Retry-After": "60"}), path="/asset/")
    plan = await space.plan(shot("robotic arm", wanted="a robotic arm moves"), tmp_path)
    assert plan.why_not == "NASA is busy and asks to be left alone for 60 seconds." and plan.ask_again
