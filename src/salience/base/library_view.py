"""The library as a person and an agent read it: what videos are made of, whose each thing is, and where it was used."""

from __future__ import annotations

from typing import Any

from salience.studio.inspect import why_not_ready
from salience.studio.library import Item, Kind, items
from salience.studio.rights import says_whose
from salience.studio.store import StudioStore

_KIND_SAYS: dict[Kind, tuple[str, str]] = {
    "video": ("finished video", "finished videos"),
    "clip": ("clip", "clips"),
    "picture": ("picture", "pictures"),
    "graphic": ("graphic", "graphics"),
    "music": ("piece of music", "pieces of music"),
}


async def library_view(store: StudioStore, *, kind: Kind | None, words: str, most: int) -> dict[str, Any]:
    """The newest `most` of what is of this kind and has all these words. `kinds` counts every kind for these words."""
    found = items(await store.shelf(), words=words)
    kinds = {name: sum(item.kind == name for item in found) for name in _KIND_SAYS}
    wanted = [item for item in found if kind in (None, item.kind)]
    return {
        "says": _says(kind, len(wanted), bool(words.split())),
        "kinds": kinds,
        "items": [await _item(store, item) for item in wanted[:most]],
        "more": len(wanted) > most,
    }


def _says(kind: Kind | None, count: int, was_searched: bool) -> str:
    one, many = ("thing", "things") if kind is None else _KIND_SAYS[kind]
    if not count:
        return f"No {one} has all these words." if was_searched else f"There is no {one} yet."
    return f"{count:,} {one if count == 1 else many}, newest first."


async def _item(store: StudioStore, item: Item) -> dict[str, Any]:
    source = item.source
    return {
        "kind": item.kind,
        "title": item.title,
        "production_id": item.production_id,  # with the hash, the address of the file: /videos/{id}/file?sha256=
        "file_sha256": item.file_sha256,
        "start_seconds": item.start_seconds,  # where in its file the part that was used last begins
        "seconds": item.seconds,
        "made_at": item.made_at.isoformat(),
        "whose": await _whose(store, item),
        "rights": None
        if source is None
        else {
            "author": source.author,
            "licence": source.licence,
            "licence_url": source.licence_url,
            "page_url": source.page_url,
        },
        "used_in": [{"title": video.title, "cycle_id": video.cycle_id} for video in item.used_in],
    }


async def _whose(store: StudioStore, item: Item) -> str:
    if item.source is not None:
        return says_whose(item.source)
    if item.kind != "video":
        return f"Made here. Tool: {item.tool_name}."
    video = await store.get(item.production_id)
    render = next((one for one in reversed(await store.renders(item.production_id)) if one.file_sha256 == item.file_sha256), None)
    is_ready = render is not None and why_not_ready(video, render.checks) is None
    return "Made here. Its credits name everything that came from elsewhere." if is_ready else "Made here. It is not ready."
