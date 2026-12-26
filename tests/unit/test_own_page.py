from __future__ import annotations

import asyncio
import base64
import errno
import json
import os
import re
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

import httpx
import pytest
from fastapi import FastAPI

from salience.api.routes.watch import watch_router
from salience.posting.contracts import NotAllowedNow, PlaceBroken
from salience.posting.places import BUILT_IN
from salience.posting.places.own_page import OwnPage
from tests.support.places import make_slides, make_words
from tests.support.place_services import CutOff, KeptNotes, a_post

SINCE = datetime(2026, 12, 23, 8, 0, tzinfo=UTC)
ADDRESS = "http://127.0.0.1:8000"
TOKEN = "the-owners-token"
ATOM = "{http://www.w3.org/2005/Atom}"


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    return tmp_path / "page"


@pytest.fixture
def place(folder: Path) -> OwnPage:
    return OwnPage({"OWN_PAGE_DIR": str(folder)})


def browser(folder: Path, token: str = TOKEN) -> httpx.AsyncClient:
    app = FastAPI()
    app.state.control_token = token
    app.include_router(watch_router(folder))
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ADDRESS)


def pages_in(folder: Path) -> list[str]:
    videos = folder / "videos"
    return sorted(entry.name for entry in videos.iterdir()) if videos.exists() else []


def path_of(address: str | None) -> str:
    assert address is not None and address.startswith(ADDRESS + "/watch/")
    return address.removeprefix(ADDRESS)


async def put(place: OwnPage, tmp_path: Path, key: str = "one", **changes: object) -> str:
    """Put a post on the page and give back its path."""
    standing = await place.send(a_post(tmp_path / "made", **changes), key, KeptNotes())
    assert standing.state == "live"
    return path_of(standing.address)


# --- The place


def test_it_is_listed_as_a_free_place_on_this_machine(folder: Path) -> None:
    card = BUILT_IN["own-page"]({"OWN_PAGE_DIR": str(folder)}).card
    assert (card.place_id, card.outside, card.price_micros) == ("own-page", False, 0)
    assert card.can_take_down and card.gives_numbers and card.has_ai_label
    assert card.secrets == () and card.hosts == ()


@pytest.mark.asyncio
async def test_check_names_the_page_and_writes_nothing(place: OwnPage, folder: Path) -> None:
    usable = await place.check()
    assert usable.account == "Your own page on this computer"
    assert not folder.exists()


@pytest.mark.asyncio
async def test_check_says_that_a_folder_is_missing() -> None:
    usable = await OwnPage({}).check()
    assert (usable.problem, usable.cause) == ("No folder has been chosen for your own page.", "needs_setup")


@pytest.mark.asyncio
async def test_check_says_that_the_folder_cannot_be_used(tmp_path: Path) -> None:
    (tmp_path / "page").write_text("a file, not a folder")
    usable = await OwnPage({"OWN_PAGE_DIR": str(tmp_path / "page")}).check()
    assert usable.cause == "needs_setup"
    assert usable.problem is not None and str(tmp_path) not in usable.problem


@pytest.mark.asyncio
async def test_a_sent_post_is_live_and_can_be_found_again(place: OwnPage, folder: Path, tmp_path: Path) -> None:
    post, notes = a_post(tmp_path / "made"), KeptNotes()
    sent = await place.send(post, "one", notes)
    assert (sent.state, sent.who_can_see) == ("live", "everyone")
    assert pages_in(folder) == [sent.handle]
    assert await place.look(post, "one", notes, sent.handle, SINCE) == sent
    assert await place.look(post, "one", KeptNotes(), None, SINCE) == sent  # a send whose answer was lost


@pytest.mark.asyncio
async def test_the_same_key_makes_one_page_even_at_the_same_moment(
    folder: Path, tmp_path: Path
) -> None:
    post = a_post(tmp_path / "made")
    places = [OwnPage({"OWN_PAGE_DIR": str(folder)}) for _ in range(8)]
    sent = await asyncio.gather(*(place.send(post, "one", KeptNotes()) for place in places))
    assert len({standing.handle for standing in sent}) == 1
    assert len(pages_in(folder)) == 1


@pytest.mark.asyncio
async def test_keys_that_another_worker_is_just_beginning_to_keep(
    place: OwnPage, folder: Path, tmp_path: Path
) -> None:
    folder.mkdir()
    (folder / "keys.sqlite3").touch()  # made, but with nothing in it yet
    post = a_post(tmp_path / "made")
    assert (await place.look(post, "one", KeptNotes(), None, SINCE)).state == "not_there"
    assert (await place.send(post, "one", KeptNotes())).state == "live"


@pytest.mark.asyncio
async def test_a_page_that_only_looks_alike_is_shown_but_never_taken(place: OwnPage, tmp_path: Path) -> None:
    post = a_post(tmp_path / "made")
    other = await place.send(post, "another key", KeptNotes())
    long_ago = datetime.now(UTC) - timedelta(hours=1)
    standing = await place.look(post, "one", KeptNotes(), None, long_ago)
    assert (standing.state, standing.handle, standing.could_be) == ("unknown", None, (other.address,))


@pytest.mark.asyncio
async def test_looking_for_what_was_never_sent_sends_nothing(place: OwnPage, folder: Path, tmp_path: Path) -> None:
    standing = await place.look(a_post(tmp_path / "made"), "one", KeptNotes(), None, SINCE)
    assert standing.state == "not_there"
    assert not folder.exists()


@pytest.mark.asyncio
async def test_a_send_that_was_cut_off_shows_nothing_and_goes_on_later(
    place: OwnPage, folder: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    post = a_post(tmp_path / "made")

    def die(*_: object) -> None:
        raise CutOff

    with monkeypatch.context() as patch:
        patch.setattr("salience.posting.places.own_page.os.rename", die)
        with pytest.raises(CutOff):
            await place.send(post, "one", KeptNotes())
    assert pages_in(folder) == []
    assert (await place.look(post, "one", KeptNotes(), None, SINCE)).state == "not_there"
    assert (await place.send(post, "one", KeptNotes())).state == "live"
    assert len(pages_in(folder)) == 1


@pytest.mark.asyncio
async def test_a_video_that_changed_after_the_yes_is_refused(place: OwnPage, folder: Path, tmp_path: Path) -> None:
    post = a_post(tmp_path / "made")
    post.video.write_bytes(b"something else")
    standing = await place.send(post, "one", KeptNotes())
    assert (standing.state, standing.again) == ("refused", "never")
    assert standing.reason == "The video file is not the one that was approved."
    assert pages_in(folder) == []


@pytest.mark.asyncio
async def test_a_missing_video_is_said_plainly(place: OwnPage, tmp_path: Path) -> None:
    post = a_post(tmp_path / "made")
    post.video.unlink()
    with pytest.raises(PlaceBroken) as broken:
        await place.send(post, "one", KeptNotes())
    assert str(broken.value) == "The video file could not be read."
    assert not broken.value.may_have_sent


@pytest.mark.asyncio
async def test_a_full_disk_leaves_nothing_behind(
    place: OwnPage, folder: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(*_: object) -> None:
        raise OSError(errno.ENOSPC, "no space", str(folder))

    monkeypatch.setattr("salience.posting.places.own_page.os.fsync", full)
    with pytest.raises(PlaceBroken) as broken:
        await place.send(a_post(tmp_path / "made"), "one", KeptNotes())
    assert str(broken.value) == "There is not enough room left on the disk for your own page."
    assert not broken.value.may_have_sent
    assert [path for path in folder.rglob("*") if path.is_file()] == []


@pytest.mark.asyncio
async def test_what_a_crash_left_behind_is_cleared_a_day_later(
    place: OwnPage, folder: Path, tmp_path: Path
) -> None:
    old, new = (folder / "unfinished" / name for name in ("old", "new"))
    for left in (old, new):
        left.mkdir(parents=True)
        (left / "video.mp4").write_bytes(b"half")
    long_ago = datetime.now(UTC).timestamp() - 90_000
    os.utime(old, (long_ago, long_ago))
    await put(place, tmp_path)
    assert not old.exists() and new.exists()  # another worker may still be making the new one


@pytest.mark.asyncio
async def test_removing_takes_the_page_away_and_says_so_after_looking(
    place: OwnPage, folder: Path, tmp_path: Path
) -> None:
    post = a_post(tmp_path / "made")
    sent = await place.send(post, "one", KeptNotes())
    assert sent.handle is not None
    assert (await place.remove(sent.handle)).state == "removed"
    assert (await place.remove(sent.handle)).state == "removed"  # safe to repeat
    assert (await place.look(post, "one", KeptNotes(), sent.handle, SINCE)).state == "not_there"
    assert [path for path in folder.rglob("*.mp4")] == []


@pytest.mark.asyncio
async def test_a_page_that_could_not_be_removed_is_not_said_to_be_gone(
    place: OwnPage, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent = await place.send(a_post(tmp_path / "made"), "one", KeptNotes())
    assert sent.handle is not None

    def refuse(*_: object) -> None:
        raise PermissionError(errno.EACCES, "no")

    monkeypatch.setattr("salience.posting.places.own_page.os.rename", refuse)
    with pytest.raises(PlaceBroken) as broken:
        await place.remove(sent.handle)
    assert str(broken.value) == "The page could not be taken down, so it is still there."


@pytest.mark.asyncio
@pytest.mark.parametrize("handle", ["../../made", "..", "", "/etc", "a/b", "A page"])
async def test_a_handle_never_leads_out_of_the_folder(place: OwnPage, tmp_path: Path, handle: str) -> None:
    post = a_post(tmp_path / "made")
    await place.send(post, "one", KeptNotes())
    assert (await place.look(post, "two", KeptNotes(), handle, SINCE)).state == "not_there"
    await place.remove(handle)
    assert post.video.exists()
    assert (await place.look(post, "one", KeptNotes(), None, SINCE)).state == "live"


@pytest.mark.asyncio
async def test_an_address_of_a_page_gives_its_handle(place: OwnPage, tmp_path: Path) -> None:
    post = a_post(tmp_path / "made")
    sent = await place.send(post, "one", KeptNotes())
    assert sent.address is not None
    for address in (sent.address, sent.address + "/", sent.address + "?x#y", sent.address.replace("127.0.0.1", "localhost")):
        handle = place.handle_at(address)
        assert handle == sent.handle
        assert await place.look(post, "two", KeptNotes(), handle, SINCE) == sent


@pytest.mark.parametrize(
    "address",
    ["", "nonsense", "http://127.0.0.1:8000/watch", "http://127.0.0.1:8000/watch/", "http://127.0.0.1:8000/watch/a/b",
     "http://127.0.0.1:8000/watch/../x", "http://127.0.0.1:8000/other/a-page", "http://127.0.0.1:9000/watch/a-page",
     "https://127.0.0.1:8000/watch/a-page", "http://elsewhere.example/watch/a-page", "http://127.0.0.1:x/watch/a-page",
     "http://[::1/watch/a-page", "http://127.0.0.1:8000/watch/feed.xml"],
)
def test_other_addresses_are_not_pages_of_this_place(place: OwnPage, address: str) -> None:
    assert place.handle_at(address) is None


@pytest.mark.asyncio
async def test_only_a_public_page_has_a_readable_address(place: OwnPage, tmp_path: Path) -> None:
    public = await put(place, tmp_path, "one", title="Why is the Sky BLUE? Ça va!")
    hidden = [
        await put(place, tmp_path, key, who_can_see=who)
        for key, who in (("two", "with_link"), ("three", "with_link"), ("four", "only_me"))
    ]
    assert re.fullmatch(r"/watch/why-is-the-sky-blue-ca-va-[0-9a-f]{8}", public)
    assert all(re.fullmatch(r"/watch/[0-9a-f]{32}", path) for path in hidden)
    assert len(set(hidden)) == 3


@pytest.mark.asyncio
async def test_a_title_without_latin_letters_still_has_an_address(place: OwnPage, tmp_path: Path) -> None:
    assert re.fullmatch(r"/watch/[0-9a-f]{8}", await put(place, tmp_path, title="空はなぜ青いのか"))


def test_what_is_shown_has_every_word_of_the_page(place: OwnPage, tmp_path: Path) -> None:
    shown = place.shown(a_post(tmp_path))
    assert shown.title == "Why the sky is blue"
    assert shown.text == (
        "Short light waves scatter more than long ones.\n\nMade with AI\n\nCredits\nFootage: NASA, public domain."
    )
    assert (shown.title_length, shown.text_length) == (19, len(shown.text))
    assert "Made with AI" not in place.shown(a_post(tmp_path, made_with_ai=False)).text


@pytest.mark.asyncio
async def test_files_a_browser_could_not_use_are_problems(place: OwnPage, tmp_path: Path) -> None:
    post = a_post(tmp_path)
    assert await place.problems(post) == ()
    assert post.captions is not None and post.picture is not None
    post.captions.write_text("1\n00:00:00,000 --> 00:00:02,000\nSubRip, not WebVTT\n")
    post.picture.write_bytes(b"GIF89a")
    assert await place.problems(post) == (
        "The captions are not a WebVTT file.",
        "The picture is not a JPEG or PNG file.",
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("in_picture", [True, False, None])
async def test_captions_that_are_in_the_picture_are_offered_but_not_shown_twice(
    place: OwnPage, folder: Path, tmp_path: Path, in_picture: bool | None
) -> None:
    words = tmp_path / "words.vtt"
    words.write_text("WEBVTT\n")
    path = await put(place, tmp_path, captions=words, captions_in_picture=in_picture)
    async with browser(folder) as client:
        page = (await client.get(path)).text
    track = re.search(r"<track [^>]*>", page)
    # Nothing was told by older posts. Every video that is posted here was made by the studio, with its captions lettered.
    assert track is not None and (" default" in track[0]) is (in_picture is False)


@pytest.mark.asyncio
async def test_numbers_of_a_page_nobody_watched(place: OwnPage, tmp_path: Path) -> None:
    sent = await place.send(a_post(tmp_path / "made"), "one", KeptNotes())
    assert sent.handle is not None
    numbers = await place.numbers(sent.handle)
    assert (numbers.views, numbers.watched_share, numbers.likes, numbers.comments) == (0, None, None, None)
    gone = await place.numbers("not-a-page")
    assert gone.views is None


# --- The pages


@pytest.mark.asyncio
async def test_the_page_has_everything_and_works_without_scripts(
    place: OwnPage, folder: Path, tmp_path: Path
) -> None:
    path = await put(place, tmp_path, captions_in_picture=False)
    async with browser(folder) as client:
        page = await client.get(path)
        slug = path.rsplit("/", 1)[1]
        assert page.status_code == 200
        assert page.headers["content-type"] == "text/html; charset=utf-8"
        assert "<title>Why the sky is blue</title>" in page.text
        assert re.search(rf'<video [^>]*controls[^>]*poster="{slug}/picture\.jpg"', page.text)
        assert f'<source src="{slug}/video.mp4" type="video/mp4">' in page.text
        assert re.search(rf'<track kind="captions" src="{slug}/captions\.vtt" srclang="en"[^>]* default>', page.text)
        for words in ("Short light waves", "Footage: NASA, public domain.", "Made with AI", "Credits"):
            assert words in page.text
        assert re.search(r'<time datetime="[^"]+">\d{1,2} \w+ \d{4}</time>', page.text)
        assert 'name="viewport"' in page.text
        for name, kind in (("captions.vtt", "text/vtt; charset=utf-8"), ("picture.jpg", "image/jpeg")):
            file = await client.get(f"{path}/{name}")
            assert (file.status_code, file.headers["content-type"]) == (200, kind)


@pytest.mark.asyncio
async def test_the_date_is_the_one_on_this_machine(
    folder: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TZ", "Asia/Kolkata")
    time.tzset()
    try:
        late = OwnPage({"OWN_PAGE_DIR": str(folder)}, clock=lambda: datetime(2026, 12, 22, 22, 30, tzinfo=UTC))
        path = await put(late, tmp_path)
        async with browser(folder) as client:
            page = (await client.get(path)).text
    finally:
        monkeypatch.undo()
        time.tzset()
    assert '<time datetime="2026-12-23T04:00:00+05:30">23 December 2026</time>' in page


@pytest.mark.asyncio
async def test_a_page_says_only_what_is_true(place: OwnPage, folder: Path, tmp_path: Path) -> None:
    path = await put(place, tmp_path, made_with_ai=False, captions=None, picture=None, credits="", text="")
    async with browser(folder) as client:
        page = (await client.get(path)).text
        for absent in ("Made with AI", "<track", "poster", "Credits"):
            assert absent not in page
        assert (await client.get(f"{path}/captions.vtt")).status_code == 404
        assert (await client.get(f"{path}/picture.jpg")).status_code == 404


NASTY = "</title><script>alert(1)</script> ]]> & \"quotes\" 'single'"


@pytest.mark.asyncio
async def test_words_in_a_post_are_never_code(place: OwnPage, folder: Path, tmp_path: Path) -> None:
    path = await put(place, tmp_path, title=NASTY, text=NASTY, credits=NASTY, language='en" onload="x')
    async with browser(folder) as client:
        for page in (await client.get(path), await client.get("/watch")):
            assert "<script>" not in page.text
            assert 'onload="' not in page.text
            assert "&lt;script&gt;alert(1)&lt;/script&gt; ]]&gt; &amp; &quot;quotes&quot;" in page.text


@pytest.mark.asyncio
async def test_the_feed_is_valid_for_any_title(place: OwnPage, folder: Path, tmp_path: Path) -> None:
    path = await put(place, tmp_path, title=NASTY + "\x0b", text=NASTY, credits="Footage: NASA & others.")
    async with browser(folder) as client:
        answer = await client.get("/watch/feed.xml")
    assert answer.headers["content-type"] == "application/atom+xml; charset=utf-8"
    feed = ElementTree.fromstring(answer.content)
    entry = feed.find(f"{ATOM}entry")
    assert entry is not None
    assert entry.findtext(f"{ATOM}title") == NASTY
    assert entry.findtext(f"{ATOM}summary") == NASTY + "\n\nMade with AI\n\nCredits\nFootage: NASA & others."
    links = {link.get("rel"): link for link in entry.findall(f"{ATOM}link")}
    assert links["alternate"].get("href") == ADDRESS + path
    assert links["enclosure"].get("href") == f"{ADDRESS}{path}/video.mp4"
    assert (links["enclosure"].get("type"), links["enclosure"].get("length")) == ("video/mp4", "5000")
    for required in ("id", "updated"):
        assert entry.findtext(f"{ATOM}{required}") and feed.findtext(f"{ATOM}{required}")
    assert feed.findtext(f"{ATOM}author/{ATOM}name")


@pytest.mark.asyncio
async def test_only_public_pages_are_in_the_list_and_the_feed(place: OwnPage, folder: Path, tmp_path: Path) -> None:
    async with browser(folder) as client:
        empty = await client.get("/watch")
        assert empty.status_code == 200 and "Nothing has been posted yet." in empty.text
        assert (await client.get("/watch/feed.xml")).status_code == 200
        shown = await put(place, tmp_path, "one", title="For everyone")
        with_link = await put(place, tmp_path, "two", title="With the link", who_can_see="with_link")
        await put(place, tmp_path, "three", title="Only for me", who_can_see="only_me")
        for address in ("/watch", "/watch/feed.xml"):
            for headers in ({}, {"Authorization": f"Bearer {TOKEN}"}):
                text = (await client.get(address, headers=headers)).text
                assert "For everyone" in text and shown.rsplit("/", 1)[1] in text
                assert "With the link" not in text and "Only for me" not in text
        page = await client.get(with_link)
        assert page.status_code == 200 and '<meta name="robots" content="noindex">' in page.text


@pytest.mark.asyncio
async def test_a_page_for_the_owner_needs_the_owners_token(place: OwnPage, folder: Path, tmp_path: Path) -> None:
    path = await put(place, tmp_path, who_can_see="only_me", title="A private title")
    typed = base64.b64encode(f"owner:{TOKEN}".encode()).decode()
    async with browser(folder) as client:
        for part in ("", "/video.mp4", "/captions.vtt", "/picture.jpg"):
            for headers in ({}, {"Authorization": "Bearer wrong"}, {"Authorization": "Basic %%%"}):
                refused = await client.get(path + part, headers=headers)
                assert refused.status_code == 401
                assert refused.headers["www-authenticate"].startswith("Basic ")
                assert "A private title" not in refused.text
            for allowed in (f"Bearer {TOKEN}", f"Basic {typed}"):
                assert (await client.get(path + part, headers={"Authorization": allowed})).status_code == 200
        assert (await client.post(path + "/plays", content=b"{}")).status_code == 401


@pytest.mark.asyncio
async def test_without_an_owners_token_nobody_is_the_owner(place: OwnPage, folder: Path, tmp_path: Path) -> None:
    path = await put(place, tmp_path, who_can_see="only_me")
    async with browser(folder, token="") as client:
        for given in ("Bearer ", "Bearer", "Basic Og=="):  # "Og==" is an empty name and an empty password
            assert (await client.get(path, headers={"Authorization": given})).status_code == 401


@pytest.mark.asyncio
async def test_strict_headers_and_no_cookies(place: OwnPage, folder: Path, tmp_path: Path) -> None:
    path = await put(place, tmp_path)
    async with browser(folder) as client:
        nonces = set()
        for address in (path, path, "/watch"):
            page = await client.get(address)
            policy = page.headers["content-security-policy"]
            nonce = re.search(r"'nonce-([^']+)'", policy)
            assert nonce is not None
            nonces.add(nonce[1])
            assert "default-src 'none'" in policy and "frame-ancestors 'none'" in policy
            assert "unsafe" not in policy and "http" not in policy and "*" not in policy
            for tag in re.findall(r"<(?:style|script)[^>]*>", page.text):
                assert f'nonce="{nonce[1]}"' in tag
            assert not re.search(r' (?:style|on\w+)="', page.text)
            assert "http" not in page.text.replace("http-equiv", "")  # nothing from anywhere else
        assert len(nonces) == 3
        for address in (path, "/watch", "/watch/feed.xml", f"{path}/video.mp4", f"{path}/picture.jpg", "/watch/none"):
            answer = await client.get(address)
            assert "set-cookie" not in answer.headers
            assert answer.headers["x-content-type-options"] == "nosniff"
            assert answer.headers["referrer-policy"] == "no-referrer"
            assert answer.headers["cross-origin-resource-policy"] == "same-origin"


@pytest.mark.asyncio
async def test_the_video_can_be_read_in_parts(place: OwnPage, folder: Path, tmp_path: Path) -> None:
    path = await put(place, tmp_path) + "/video.mp4"
    whole = (tmp_path / "made" / "finished.mp4").read_bytes()
    async with browser(folder) as client:
        full = await client.get(path)
        assert (full.status_code, full.content, full.headers["accept-ranges"]) == (200, whole, "bytes")
        assert full.headers["content-type"] == "video/mp4"
        middle = await client.get(path, headers={"Range": "bytes=100-199"})
        assert (middle.status_code, middle.content) == (206, whole[100:200])
        assert middle.headers["content-range"] == "bytes 100-199/5000"
        end = await client.get(path, headers={"Range": "bytes=-10"})
        assert end.content == whole[-10:]
        assert (await client.get(path, headers={"Range": "bytes=9999-"})).status_code == 416


@pytest.mark.asyncio
async def test_a_removed_page_is_gone_for_visitors(place: OwnPage, folder: Path, tmp_path: Path) -> None:
    path = await put(place, tmp_path)
    async with browser(folder) as client:
        await place.remove(path.rsplit("/", 1)[1])
        for address in (path, f"{path}/video.mp4", "/watch/%2e%2e", "/watch/..%2f..%2fmade"):
            assert (await client.get(address)).status_code == 404
        assert path not in (await client.get("/watch")).text


@pytest.mark.asyncio
@pytest.mark.parametrize("damage", ["post.json", "video.mp4"])
async def test_a_damaged_page_does_not_break_the_others(
    place: OwnPage, folder: Path, tmp_path: Path, damage: str
) -> None:
    good, bad = await put(place, tmp_path, "one"), await put(place, tmp_path, "two")
    (folder / "videos" / bad.rsplit("/", 1)[1] / damage).unlink()
    async with browser(folder) as client:
        for address in ("/watch", "/watch/feed.xml"):
            shown = (await client.get(address)).text
            assert good.rsplit("/", 1)[1] in shown and bad.rsplit("/", 1)[1] not in shown
        assert (await client.get(f"{bad}/video.mp4")).status_code == 404


# --- Plays


async def number_in(client: httpx.AsyncClient, path: str) -> str:
    found = re.search(r'data-number="([^"]+)"', (await client.get(path)).text)
    assert found is not None
    return found[1]


async def play(client: httpx.AsyncClient, path: str, number: str, seconds: object) -> int:
    return (await client.post(f"{path}/plays", json={"number": number, "seconds": seconds})).status_code


@pytest.mark.asyncio
async def test_a_view_counts_once_and_no_longer_than_the_video(
    place: OwnPage, folder: Path, tmp_path: Path
) -> None:
    path = await put(place, tmp_path, seconds=40.0)
    slug = path.rsplit("/", 1)[1]
    async with browser(folder) as client:
        first, second = await number_in(client, path), await number_in(client, path)
        assert first != second
        assert await play(client, path, first, 2.9) == 204  # too short to count
        assert (await place.numbers(slug)).views == 0
        assert await play(client, path, first, 10) == 204
        assert await play(client, path, first, 20) == 204  # the same view went on
        assert await play(client, path, first, 5) == 204  # and an older message came late
        assert await play(client, path, second, 5_000) == 204
    numbers = await place.numbers(slug)
    assert numbers.views == 2
    assert numbers.watched_share == pytest.approx((20 + 40) / 2 / 40)
    assert numbers.counted_until == numbers.read_at


@pytest.mark.asyncio
async def test_only_a_number_from_this_page_counts(place: OwnPage, folder: Path, tmp_path: Path) -> None:
    path, other = await put(place, tmp_path, "one"), await put(place, tmp_path, "two")
    async with browser(folder) as client:
        foreign = await number_in(client, other)
        good = await number_in(client, path)
        for number in ("", "made up", "a" * 64, foreign, good[:-1] + ("0" if good[-1] != "0" else "1")):
            assert await play(client, path, number, 10) == 400
        for seconds in (-1, "ten", None, True, float("1e999")):
            body = f'{{"number": "{good}", "seconds": {str(seconds).replace("inf", "1e999")}}}'
            assert (await client.post(f"{path}/plays", content=body)).status_code == 400
        for body in (b"", b"[]", b"\xff", b'"x"', b"[" * 900):
            assert (await client.post(f"{path}/plays", content=body)).status_code == 400
        assert (await client.post(f"{path}/plays", content=b"x" * 100_000)).status_code == 413
        assert (await client.post("/watch/nothing/plays", content=b"{}")).status_code == 404
    assert (await place.numbers(path.rsplit("/", 1)[1])).views == 0


@pytest.mark.asyncio
async def test_plays_at_the_same_moment_are_all_counted(place: OwnPage, folder: Path, tmp_path: Path) -> None:
    path = await put(place, tmp_path)
    async with browser(folder) as one, browser(folder) as two:  # as two processes would, on the same folder
        numbers = [await number_in(one, path) for _ in range(20)]
        answers = await asyncio.gather(
            *(play(client, path, number, 21) for number in numbers for client in (one, two))
        )
    assert set(answers) == {204}
    assert (await place.numbers(path.rsplit("/", 1)[1])).views == 20


@pytest.mark.asyncio
async def test_nothing_about_a_visitor_is_kept(place: OwnPage, folder: Path, tmp_path: Path) -> None:
    path = await put(place, tmp_path)
    async with browser(folder) as client:
        client.headers.update({"User-Agent": "Very-Special-Browser", "X-Forwarded-For": "203.0.113.77"})
        await play(client, path, await number_in(client, path), 10)
    kept = b"".join(file.read_bytes() for file in folder.rglob("*") if file.is_file())
    assert b"Very-Special" not in kept and b"203.0.113" not in kept and b"127.0.0.1" not in kept


@pytest.mark.asyncio
async def test_other_people_on_this_machine_cannot_read_the_folder(
    place: OwnPage, folder: Path, tmp_path: Path
) -> None:
    await put(place, tmp_path, who_can_see="only_me")
    assert os.stat(folder).st_mode & 0o077 == 0


# --- A move to an address that others can reach

PUBLIC = "https://videos.example.com"


def moved_to(folder: Path, address: str) -> OwnPage:
    return OwnPage({"OWN_PAGE_DIR": str(folder), "OWN_PAGE_ADDRESS": address})


def at(folder: Path, address: str) -> httpx.AsyncClient:
    app = FastAPI()
    app.state.control_token = TOKEN
    app.include_router(watch_router(folder, address))
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ADDRESS)


@pytest.mark.asyncio
async def test_after_a_move_only_what_was_allowed_there_is_shown(place: OwnPage, folder: Path, tmp_path: Path) -> None:
    before = await put(place, tmp_path, "one", title="For this computer")
    linked = await put(place, tmp_path, "two", title="With a link", who_can_see="with_link")
    made = await moved_to(folder, PUBLIC).send(a_post(tmp_path / "made", title="For all"), "three", KeptNotes())
    after = (made.address or "").removeprefix(PUBLIC)
    owner = {"Authorization": f"Bearer {TOKEN}"}
    async with at(folder, PUBLIC) as public:
        for path in ("/watch", "/watch/feed.xml"):
            text = (await public.get(path)).text
            assert "For all" in text and "For this computer" not in text
        assert (await public.get(after)).status_code == 200
        for path in (before, linked):
            for part in ("", "/video.mp4", "/captions.vtt", "/picture.jpg"):
                assert (await public.get(path + part)).status_code == 401
            assert (await public.post(path + "/plays", content=b"{}")).status_code == 401
        assert (await public.get(before, headers=owner)).status_code == 200
    # One public address is not another, and at home everything is shown.
    async with at(folder, "https://other.example.com") as elsewhere:
        assert (await elsewhere.get(after)).status_code == 401
    async with at(folder, "http://localhost:9000") as home:
        assert [(await home.get(path)).status_code for path in (before, linked, after)] == [200, 200, 200]


@pytest.mark.asyncio
async def test_a_page_from_before_addresses_were_kept_is_only_for_this_computer(
    place: OwnPage, folder: Path, tmp_path: Path
) -> None:
    path = await put(place, tmp_path)
    file = folder / "videos" / path.rpartition("/")[2] / "post.json"
    old = json.loads(file.read_text())
    del old["address"]
    file.write_text(json.dumps(old))
    async with at(folder, PUBLIC) as public, at(folder, "") as home:
        assert (await public.get(path)).status_code == 401 and (await home.get(path)).status_code == 200


@pytest.mark.asyncio
async def test_a_look_after_a_move_gives_no_address_that_shows_nothing(
    place: OwnPage, folder: Path, tmp_path: Path
) -> None:
    post = a_post(tmp_path / "made")
    made = await place.send(post, "one", KeptNotes())
    found = await moved_to(folder, PUBLIC).look(post, "one", KeptNotes(), made.handle, SINCE)
    assert (found.state, found.address) == ("live", None)


@pytest.mark.asyncio
async def test_told_no_at_the_end_it_shows_no_page_and_leaves_nothing(
    place: OwnPage, folder: Path, tmp_path: Path
) -> None:
    notes = KeptNotes()
    notes.no = NotAllowedNow(is_over=True)
    with pytest.raises(NotAllowedNow):
        await place.send(a_post(tmp_path / "made"), "one", notes)
    assert pages_in(folder) == [] and list((folder / "unfinished").iterdir()) == []


# --- Words without a video


async def write(place: OwnPage, *parts: str, key: str = "words", **changes: object) -> str:
    standing = await place.send_words(make_words(*parts, **changes), key, KeptNotes())
    assert standing.state == "live"
    return path_of(standing.address)


@pytest.mark.asyncio
async def test_a_thread_is_one_page_with_nothing_but_its_words(place: OwnPage, folder: Path) -> None:
    path = await write(place, "Bees <b>dance</b>.", "They tell\nthe way.", made_with_ai=True, language="de")
    async with browser(folder) as client:
        page = await client.get(path)
        assert page.status_code == 200 and "<video" not in page.text
        assert "Bees &lt;b&gt;dance&lt;/b&gt;.\n\nThey tell\nthe way.</div>" in page.text
        assert "Made with AI" in page.text and 'lang="de"' in page.text
        assert (await client.get(f"{path}/video.mp4")).status_code == 404
        shown = await client.get("/watch")
        assert "<h1>Posts</h1>" in shown.text and "Bees &lt;b&gt;dance" in shown.text and "<img" not in shown.text
        entry = ElementTree.fromstring((await client.get("/watch/feed.xml")).content).find(f"{ATOM}entry")
        assert entry is not None
        assert entry.findtext(f"{ATOM}summary") == "Bees <b>dance</b>.\n\nThey tell\nthe way.\n\nMade with AI"
        assert [link.get("rel") for link in entry.findall(f"{ATOM}link")] == ["alternate"]


@pytest.mark.asyncio
async def test_a_text_and_a_video_stand_side_by_side(place: OwnPage, folder: Path, tmp_path: Path) -> None:
    video, text = await put(place, tmp_path), await write(place, "Bees dance.")
    async with browser(folder) as client:
        shown = (await client.get("/watch")).text
        assert video.removeprefix("/") in shown and text.removeprefix("/") in shown and "<h1>Posts</h1>" in shown
        assert "<video" in (await client.get(video)).text


@pytest.mark.asyncio
async def test_a_text_that_is_read_counts_once_and_says_no_share(place: OwnPage, folder: Path) -> None:
    path = await write(place, "Bees dance.")
    async with browser(folder) as client:
        found = re.search('data-number="([^"]+)"', (await client.get(path)).text)
        assert found is not None
        for _ in range(2):
            told = await client.post(f"{path}/plays", json={"number": found[1], "seconds": 3.0})
            assert told.status_code == 204
    numbers = await place.numbers(path.rpartition("/")[2])
    assert (numbers.views, numbers.watched_share) == (1, None)


@pytest.mark.asyncio
async def test_a_text_for_the_owner_is_for_nobody_else(place: OwnPage, folder: Path) -> None:
    path = await write(place, "A secret.", who_can_see="only_me")
    assert "secret" not in path
    async with browser(folder) as client:
        assert (await client.get(path)).status_code == 401
        assert "secret" not in (await client.get("/watch")).text
        assert "A secret." in (await client.get(path, headers={"Authorization": f"Bearer {TOKEN}"})).text


# --- Slides


async def lay(place: OwnPage, tmp_path: Path, *says: str, key: str = "slides", **changes: Any) -> str:
    standing = await place.send_slides(make_slides(tmp_path / "drawn", *says, **changes), key, KeptNotes())
    assert standing.state == "live"
    return path_of(standing.address)


@pytest.mark.asyncio
async def test_slides_are_one_page_with_every_picture_and_its_words(place: OwnPage, folder: Path, tmp_path: Path) -> None:
    says = ("Why <bees> dance", 'They tell the way.\n"Hive Notes"', "Sources\n2. Hive Notes")
    slides = make_slides(tmp_path / "drawn", *says, text="Why bees dance\n\nSource: https://hives.example")
    sent = await place.send_slides(slides, "slides", KeptNotes())
    path = path_of(sent.address)
    async with browser(folder) as visitor:
        page = await visitor.get(path)
        assert page.status_code == 200 and page.text.count("<img ") == 3
        assert 'alt="Why &lt;bees&gt; dance"' in page.text and "&quot;Hive Notes&quot;" in page.text
        assert "Made with AI" in page.text and "https://hives.example" in page.text and "<bees>" not in page.text
        for number, slide in enumerate(slides.slides, 1):
            picture = await visitor.get(f"{path}/slide-{number}.jpg")
            assert (picture.status_code, picture.headers["content-type"]) == (200, "image/jpeg")
            assert picture.content == slide.file.read_bytes()
        assert (await visitor.get(f"{path}/slide-4.jpg")).status_code == 404
        listed = (await visitor.get("/watch")).text
        assert "slide-1.jpg" in listed and "Why bees dance" in listed and "<h1>Posts</h1>" in listed
        assert "They tell the way." in (await visitor.get("/watch/feed.xml")).text
    assert (await place.remove(sent.handle or "")).state == "removed"
    assert pages_in(folder) == []


@pytest.mark.asyncio
async def test_slides_that_are_only_for_the_owner_show_no_picture_to_others(place: OwnPage, folder: Path, tmp_path: Path) -> None:
    path = await lay(place, tmp_path, who_can_see="only_me")
    async with browser(folder) as visitor:
        assert (await visitor.get(path)).status_code == (await visitor.get(f"{path}/slide-1.jpg")).status_code == 401
        mine = await visitor.get(f"{path}/slide-1.jpg", headers={"Authorization": f"Bearer {TOKEN}"})
        assert (mine.status_code, mine.headers["cache-control"]) == (200, "private, no-store")


@pytest.mark.asyncio
async def test_slides_count_as_seen_once_and_have_no_share(place: OwnPage, folder: Path, tmp_path: Path) -> None:
    path = await lay(place, tmp_path)
    async with browser(folder) as visitor:
        number = re.search(r'data-number="([0-9a-f]+)"', (await visitor.get(path)).text)
        assert number is not None
        for _ in range(2):
            await visitor.post(f"{path}/plays", content=json.dumps({"number": number[1], "seconds": 3.0}))
    numbers = await place.numbers(path.removeprefix("/watch/"))
    assert (numbers.views, numbers.watched_share) == (1, None)


@pytest.mark.asyncio
async def test_a_slide_that_is_not_the_one_that_was_approved_makes_no_page(place: OwnPage, folder: Path, tmp_path: Path) -> None:
    slides = make_slides(tmp_path / "drawn")
    slides.slides[2].file.write_bytes(b"\xff\xd8\xff another picture")
    refused = await place.send_slides(slides, "slides", KeptNotes())
    assert (refused.state, refused.reason, refused.again) == ("refused", "The picture of slide 3 is not the one that was approved.", "never")
    slides.slides[2].file.unlink()
    with pytest.raises(PlaceBroken, match="picture file could not be read"):
        await place.send_slides(slides, "slides", KeptNotes())
    assert pages_in(folder) == [] and list((folder / "unfinished").iterdir()) == []


@pytest.mark.asyncio
async def test_a_no_at_the_last_moment_leaves_no_slides(place: OwnPage, folder: Path, tmp_path: Path) -> None:
    class Stopped(KeptNotes):
        async def may_post(self) -> None:
            raise NotAllowedNow(is_over=True)

    with pytest.raises(NotAllowedNow):
        await place.send_slides(make_slides(tmp_path / "drawn"), "slides", Stopped())
    assert pages_in(folder) == []
