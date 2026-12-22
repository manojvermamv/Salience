from __future__ import annotations

import asyncio
import errno
import hashlib
import os
import stat
import time
from pathlib import Path

import pytest

from salience.studio import files
from salience.studio.files import FileLost, FileTrouble, NoRoom, StudioFiles

CONTENT = b"a moving picture" * 1000
SHA256 = hashlib.sha256(CONTENT).hexdigest()


@pytest.fixture
def made(tmp_path: Path) -> Path:
    path = tmp_path / "made.mp4"
    path.write_bytes(CONTENT)
    return path


@pytest.fixture
def kept(tmp_path: Path) -> StudioFiles:
    return StudioFiles(tmp_path / "studio" / "files")


def everything_in(root: Path) -> list[Path]:
    return sorted(path for path in root.rglob("*") if path.is_file())


def mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


@pytest.mark.asyncio
async def test_a_file_is_kept_under_its_hash_and_only_for_its_owner(
    kept: StudioFiles, made: Path, tmp_path: Path
) -> None:
    assert await kept.keep(made) == SHA256

    path = kept.path(SHA256)
    assert path == tmp_path / "studio" / "files" / SHA256[:2] / SHA256
    assert path.read_bytes() == CONTENT
    assert (mode(path), mode(path.parent), mode(path.parent.parent)) == (0o600, 0o700, 0o700)
    assert made.read_bytes() == CONTENT  # the maker's own file stays where it is


@pytest.mark.asyncio
async def test_a_folder_that_others_could_read_is_closed(tmp_path: Path, made: Path) -> None:
    root = tmp_path / "open"
    root.mkdir(mode=0o755)
    root.chmod(0o755)
    await StudioFiles(root).keep(made)
    assert mode(root) == 0o700


@pytest.mark.asyncio
async def test_the_same_content_is_kept_once(kept: StudioFiles, made: Path, tmp_path: Path) -> None:
    again = tmp_path / "again.mov"
    again.write_bytes(CONTENT)

    names = await asyncio.gather(*(kept.keep(path) for path in (made, again, made, again)))

    assert set(names) == {SHA256}
    assert everything_in(kept.root) == [kept.path(SHA256)]


@pytest.mark.asyncio
async def test_a_file_whose_content_changed_is_never_given_out_and_can_be_kept_again(
    kept: StudioFiles, made: Path
) -> None:
    await kept.keep(made)
    path = kept.path(SHA256)
    path.write_bytes(b"X" + CONTENT[1:])

    for files_of in (kept, StudioFiles(kept.root)):
        with pytest.raises(FileLost, match="no longer what was kept"):
            files_of.path(SHA256)

    assert await kept.keep(made) == SHA256
    assert kept.path(SHA256).read_bytes() == CONTENT


@pytest.mark.asyncio
async def test_a_changed_file_with_its_old_time_put_back_is_noticed(kept: StudioFiles, made: Path) -> None:
    await kept.keep(made)
    path = kept.path(SHA256)
    times = path.stat()
    path.write_bytes(b"X" + CONTENT[1:])
    os.utime(path, ns=(times.st_atime_ns, times.st_mtime_ns))
    with pytest.raises(FileLost):
        kept.path(SHA256)


@pytest.mark.asyncio
async def test_a_file_already_checked_is_not_read_again(
    kept: StudioFiles, made: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await kept.keep(made)
    kept.path(SHA256)
    monkeypatch.setattr(files, "_hash_of", lambda path: pytest.fail("it was read again"))
    assert kept.path(SHA256).name == SHA256


def test_a_file_that_was_never_kept_is_said_to_be_gone(kept: StudioFiles) -> None:
    with pytest.raises(FileLost) as raised:
        kept.path(SHA256)
    assert str(raised.value) == "A file of this video is missing from the studio's folder."


@pytest.mark.parametrize("name", ["", "../../etc/passwd", SHA256.upper(), SHA256[:-1], SHA256 + "\n", "ab/" + SHA256])
def test_only_a_hash_names_a_file(kept: StudioFiles, name: str) -> None:
    with pytest.raises(FileLost):
        kept.path(name)


@pytest.mark.asyncio
async def test_a_link_in_place_of_a_kept_file_is_not_followed(kept: StudioFiles, made: Path) -> None:
    await kept.keep(made)
    path = kept.path(SHA256)
    path.unlink()
    path.symlink_to(made)
    with pytest.raises(FileLost):
        kept.path(SHA256)


@pytest.mark.asyncio
async def test_a_nearly_full_disk_is_said_before_anything_is_written(tmp_path: Path, made: Path) -> None:
    kept = StudioFiles(tmp_path / "files", disk_usage=lambda folder: (10**12, 10**12 - 3 * 10**8, 3 * 10**8))
    with pytest.raises(NoRoom) as raised:
        await kept.keep(made)
    assert str(raised.value) == "The disk is nearly full: 0.3 GB is free and 0.5 GB is needed."
    assert everything_in(tmp_path / "files") == []


@pytest.mark.asyncio
async def test_a_file_that_is_already_kept_needs_no_room(kept: StudioFiles, made: Path) -> None:
    """A worker that died right after keeping it comes back when the disk is full."""
    await kept.keep(made)
    full = StudioFiles(kept.root, disk_usage=lambda folder: (10**12, 10**12, 0))
    assert await full.keep(made) == SHA256
    full.path(SHA256).write_bytes(b"damaged")
    with pytest.raises(NoRoom):
        await full.keep(made)


@pytest.mark.asyncio
async def test_a_disk_that_fills_up_half_way_leaves_nothing_behind(
    kept: StudioFiles, made: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = os.fsync

    def full(descriptor: int) -> None:
        raise OSError(errno.ENOSPC, "No space left on device", str(made))

    monkeypatch.setattr(os, "fsync", full)
    with pytest.raises(NoRoom) as raised:
        await kept.keep(made)
    assert str(raised.value) == "The disk became full while a file was being kept."
    assert everything_in(kept.root) == []
    monkeypatch.setattr(os, "fsync", real)
    assert await kept.keep(made) == SHA256


@pytest.mark.asyncio
@pytest.mark.parametrize("what", ["missing", "empty", "folder"])
async def test_only_a_file_with_something_in_it_is_kept(kept: StudioFiles, tmp_path: Path, what: str) -> None:
    path = tmp_path / what
    if what == "empty":
        path.touch()
    elif what == "folder":
        path.mkdir()
    with pytest.raises(FileTrouble) as raised:
        await kept.keep(path)
    assert str(raised.value) == "A tool said that it made a file, but there is nothing in it."
    assert not kept.root.exists() or everything_in(kept.root) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("free", [10**12, 0], ids=["room", "no room"])
async def test_a_file_that_is_taken_away_meanwhile_is_told_like_one_that_never_was(
    tmp_path: Path, made: Path, free: int
) -> None:
    """Another worker finished the same take, and tidied up what the tool had left."""

    def tidied(folder: Path) -> tuple[int, int, int]:
        made.unlink()
        return 10**12, 0, free

    kept = StudioFiles(tmp_path / "files", disk_usage=tidied)
    with pytest.raises(FileTrouble, match="nothing in it"):
        await kept.keep(made)
    assert everything_in(kept.root) == []


@pytest.mark.asyncio
async def test_what_a_killed_worker_left_half_written_is_never_taken_for_a_file_and_goes_after_a_day(
    kept: StudioFiles, made: Path
) -> None:
    await kept.keep(made)
    old, fresh = kept.root / f"{files.HALF_WRITTEN}old", kept.root / f"{files.HALF_WRITTEN}fresh"
    for path in (old, fresh):
        path.write_bytes(b"half")
    day_ago = time.time() - 86_500
    os.utime(old, (day_ago, day_ago))

    await kept.keep(made)

    assert everything_in(kept.root) == [fresh, kept.path(SHA256)]


def test_the_folder_is_named_by_its_full_path() -> None:
    with pytest.raises(ValueError, match="full path"):
        StudioFiles(Path("files"))
