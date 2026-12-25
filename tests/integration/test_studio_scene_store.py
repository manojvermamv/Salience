"""A scene that was chosen for a shot is in the database as it was chosen, with who chose it."""

from __future__ import annotations

import pytest

from salience.studio.production import ChangeRefused, SetLine, SetScene
from salience.studio.scenes import SCENES, scene_from_pairs
from support.studio_postgres import PostgresWorld
from support.studio_productions import intent


@pytest.mark.asyncio
async def test_a_scene_is_kept_with_its_revisions() -> None:
    world = await PostgresWorld.make()
    stills = intent(requires_subject_motion=False, allow_still_fallback=True)
    video = await world.video(intent=stills)
    shot, line = video.shots[0].shot_id, video.lines[0].line_id
    card = next(one for one in SCENES if one.scene == "comparison")
    scene = scene_from_pairs("comparison", ["2024=20 million dollars", "2026=60 million dollars"])
    after = await world.store.change(
        video.production_id,
        expected_revision=video.revision,
        changes=[SetLine(line_id=line, text=card.example_words), SetScene(shot_id=shot, scene=scene)],
        changed_by="an agent",
    )
    assert (await world.store.get(video.production_id)).shots[0].scene == after.shots[0].scene == scene
    kept = (await world.store.changes(video.production_id))[-1]
    assert (kept.change, kept.changed_by, kept.revision) == (SetScene(shot_id=shot, scene=scene), "an agent", after.revision)
    with pytest.raises(ChangeRefused, match="is not in what is said"):
        await world.store.change(
            video.production_id,
            expected_revision=after.revision,
            changes=[SetScene(shot_id=shot, scene=scene_from_pairs("number", ["figure=80 million dollars"]))],
            changed_by="an agent",
        )
    assert (await world.store.get(video.production_id)).revision == after.revision
