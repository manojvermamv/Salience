"""The pictures an installation keeps, and the owner's limits on them."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from salience.studio.contracts import ToolBroken
from salience.studio.tools import shelf as shelves
from salience.studio.tools.shelf import About, Shelf, ShelfFull

JPEG = b"\xff\xd8\xff\xe0" + b"\0" * 996


def about(item: str = "one", **more: str) -> About:
    said = {"source": "Openverse", "title": "A server room", "words": "server room rack", "author": "Ada"}
    said |= {"licence": "cc-by", "licence_url": "https://creativecommons.org/licenses/by/2.0/", "credit": "CC BY 2.0"}
    said |= {"page_url": f"https://pictures.example/{item}", "url": f"https://pictures.example/{item}.jpg"}
    return About(item=item, **(said | more))


class Source:
    def __init__(self, content: bytes = JPEG) -> None:
        self.content = content
        self.fetched: list[int] = []  # how many bytes each could have had at most
        self.at_once = 0

    async def fetch(self, to: Path, limit: int) -> None:
        self.at_once += 1
        assert self.at_once == 1, "two pictures were counted at the same time"
        self.fetched.append(limit)
        await asyncio.sleep(0.02)
        to.write_bytes(self.content)
        self.at_once -= 1


async def fits(path: Path) -> tuple[int, int] | str:
    return 1200, 1600


@pytest.mark.asyncio
async def test_a_picture_is_kept_with_all_that_is_known_of_it(tmp_path: Path) -> None:
    source, shelf = Source(), Shelf(tmp_path / "pictures")
    path = await shelf.bring(about(), source.fetch, fits)
    assert path.parent == tmp_path / "pictures" and path.suffix == ".jpg" and path.read_bytes() == JPEG
    (entry,) = json.loads((tmp_path / "pictures" / "ledger.json").read_text())["pictures"].values()
    assert entry["fetched_at"].endswith("+00:00")
    known = {name: entry[name] for name in ("source", "author", "licence", "page_url", "bytes", "file")}
    assert known == {
        "source": "Openverse",
        "author": "Ada",
        "licence": "cc-by",
        "page_url": "https://pictures.example/one",
        "bytes": 1000,
        "file": path.name,
    }
    assert source.fetched == [10_000_000]


@pytest.mark.asyncio
async def test_one_that_is_there_is_not_fetched_or_counted_again(tmp_path: Path) -> None:
    source = Source()
    first = await Shelf(tmp_path).bring(about(), source.fetch, fits)
    assert await Shelf(tmp_path).bring(about(), source.fetch, fits) == first
    assert len(source.fetched) == 1 and len(Shelf(tmp_path).kept()) == 1
    first.unlink()
    assert Shelf(tmp_path).kept() == {}  # what is gone cannot be used
    assert await Shelf(tmp_path).bring(about(), source.fetch, fits) == first
    assert len(source.fetched) == 2 and len(Shelf(tmp_path).kept()) == 1


@pytest.mark.asyncio
async def test_no_more_than_so_many_however_many_ask_at_once(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(shelves, "MOST_PICTURES", 3)
    source = Source()
    every = [Shelf(tmp_path).bring(about(str(at)), source.fetch, fits) for at in range(6)]
    results = await asyncio.gather(*every, return_exceptions=True)
    refused = [result for result in results if isinstance(result, ShelfFull)]
    assert len(refused) == 3 and len(source.fetched) == 3
    assert str(refused[0]) == "The limit of 3 pictures is reached, so no other picture is fetched."
    assert Shelf(tmp_path).room() == 0 and Shelf(tmp_path).full() == str(refused[0])


@pytest.mark.asyncio
async def test_no_more_than_so_many_bytes_in_all(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(shelves, "MOST_BYTES_IN_ALL", 2500)
    source, shelf = Source(), Shelf(tmp_path)
    assert shelf.room() == 2500
    for item in ("one", "two"):
        await shelf.bring(about(item), source.fetch, fits)
    assert shelf.room() == 500 and shelf.full() is None
    source.content = JPEG[:500]
    await shelf.bring(about("three"), source.fetch, fits)
    assert source.fetched == [2500, 1500, 500]
    with pytest.raises(ShelfFull, match="The limit of 0.0025 MB of pictures is reached"):
        await shelf.bring(about("four"), source.fetch, fits)


@pytest.mark.asyncio
async def test_what_was_fetched_and_is_no_use_counts_and_is_never_fetched_again(tmp_path: Path) -> None:
    async def small(path: Path) -> str:
        return "It is too small."

    source, shelf = Source(b"<html>no picture</html>"), Shelf(tmp_path)
    with pytest.raises(ToolBroken, match="is not a JPEG or PNG picture"):
        await shelf.bring(about("page"), source.fetch, fits)
    source.content = JPEG
    with pytest.raises(ToolBroken, match="It is too small."):
        await shelf.bring(about("small"), source.fetch, small)
    with pytest.raises(ToolBroken, match="It is too small."):
        await shelf.bring(about("small"), source.fetch, small)
    assert len(source.fetched) == 2 and shelf.kept() == {}
    assert len(json.loads((tmp_path / "ledger.json").read_text())["pictures"]) == 2
    assert not list(tmp_path.glob("*.jpg"))


@pytest.mark.asyncio
async def test_a_fetch_that_broke_leaves_nothing_and_counts_for_nothing(tmp_path: Path) -> None:
    async def breaks(to: Path, limit: int) -> None:
        to.write_bytes(b"half")
        raise ToolBroken("It stopped.")

    (tmp_path / ".arriving-old").write_bytes(b"left by a crash")
    shelf = Shelf(tmp_path)
    with pytest.raises(ToolBroken, match="It stopped."):
        await shelf.bring(about(), breaks, fits)
    assert [path.name for path in tmp_path.iterdir()] == ["ledger.lock"]


def test_a_ledger_that_cannot_be_read_is_no_empty_one(tmp_path: Path) -> None:
    (tmp_path / "ledger.json").write_text("{half")
    with pytest.raises(ToolBroken, match="cannot be read"):
        Shelf(tmp_path).room()


@pytest.mark.asyncio
async def test_a_search_is_remembered_for_a_while(tmp_path: Path, monkeypatch) -> None:
    shelf = Shelf(tmp_path)
    assert shelf.remembered("robot arm") is None
    shelf.remember("robot arm", {"results": []})
    assert Shelf(tmp_path).remembered("robot arm") == {"results": []}
    monkeypatch.setattr(shelves, "REMEMBERED_SECONDS", -1)
    assert shelf.remembered("robot arm") is None
