"""The library through the API: what videos were made of, whose it is, and who may look."""

from __future__ import annotations

from pathlib import Path

import pytest

from support.home_page import House


@pytest.fixture
def house(tmp_path: Path) -> House:
    return House(tmp_path)


def shown(house: House, **asked: object) -> dict[str, object]:
    answer = house.by_token.get("/v1/base/library", params=asked)  # type: ignore[arg-type]
    assert answer.status_code == 200, answer.text
    body: dict[str, object] = answer.json()
    return body


def test_nothing_was_made_yet(house: House) -> None:
    seen = shown(house)
    assert (seen["says"], seen["items"], seen["more"]) == ("There is no thing yet.", [], False)


def filmed(house: House) -> str:
    """A finished video with one film from elsewhere. Gives its cycle."""
    cycle = house.start()["cycle"]
    house.film(cycle["outputs"]["production_id"])
    return str(cycle["cycle_id"])


def test_everything_says_whose_it_is_and_where_it_is_used(house: House) -> None:
    cycle_id = filmed(house)
    items = shown(house)["items"]
    assert isinstance(items, list) and sorted(item["kind"] for item in items) == ["clip", "video"]
    for item in items:
        assert item["whose"].startswith(("By ", "Made here."))
        assert (item["rights"] is None) == item["whose"].startswith("Made here.")
        if item["rights"] is not None:
            assert item["rights"]["author"] and item["rights"]["licence"] and item["rights"]["page_url"]
        assert [video["cycle_id"] for video in item["used_in"]] == [cycle_id]
        file = house.by_token.get(f"/v1/base/videos/{item['production_id']}/file", params={"sha256": item["file_sha256"]})
        assert file.status_code == 200 and file.content


def test_it_is_cut_short_and_says_that_there_is_more(house: House) -> None:
    filmed(house)
    everything = shown(house)["items"]
    seen = shown(house, most=1)
    assert isinstance(everything, list) and seen["items"] == everything[:1] and seen["more"]


def test_one_kind_is_shown_and_all_are_counted(house: House) -> None:
    filmed(house)
    seen = shown(house, kind="video")
    assert isinstance(seen["items"], list) and isinstance(seen["kinds"], dict)
    assert [item["kind"] for item in seen["items"]] == ["video"]
    assert (seen["says"], seen["kinds"]["video"]) == ("1 finished video, newest first.", 1)
    assert seen["kinds"]["clip"] == 1
    assert house.by_token.get("/v1/base/library", params={"kind": "poem"}).status_code == 422


def test_a_stranger_sees_nothing(house: House) -> None:
    assert house.browser().get("/v1/base/library").status_code == 401


def test_without_a_studio_it_is_empty_and_says_why(house: House) -> None:
    house.env.runtime.studio = None
    assert shown(house)["says"] == "This installation has no tools to make videos."
