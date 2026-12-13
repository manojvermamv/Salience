from uuid import UUID

import pytest
from pydantic import ValidationError

from salience.creative.avatar_selection import (
    AvatarOutputSelection,
    AvatarReference,
    AvatarSelection,
    ShotAvatarOverride,
    resolve_avatar_selection,
)


LIKENESS_ID = UUID("0cec29bb-a3d9-41a4-9a01-6720fe16148b")
VOICE_ID = UUID("8210be11-fc37-4b06-a5e5-dbdbd5284332")


def _resolved(selection, shot_sequences):
    return tuple(
        (shot.sequence, shot.likeness, shot.voice)
        for shot in resolve_avatar_selection(selection, shot_sequences=shot_sequences)
    )


@pytest.mark.parametrize("output_format", ["full", "short"])
def test_video_without_personal_selection_uses_fictional_roles_in_shot_order(output_format):
    selection = AvatarOutputSelection(format=output_format)

    assert _resolved(selection, (3, 1, 2)) == (
        (1, None, None),
        (2, None, None),
        (3, None, None),
    )


@pytest.mark.parametrize("output_format", ["full", "short"])
def test_video_overrides_pin_or_clear_each_personal_role_independently(output_format):
    likeness = AvatarReference(artifact_id=LIKENESS_ID, revision=2)
    voice = AvatarReference(artifact_id=VOICE_ID, revision=3)
    older_voice = AvatarReference(artifact_id=VOICE_ID, revision=1)
    selection = AvatarOutputSelection(
        format=output_format,
        defaults=AvatarSelection(likeness=likeness, voice=voice),
        shot_overrides=(
            ShotAvatarOverride(sequence=3, voice=None),
            ShotAvatarOverride(sequence=2, likeness=None, voice=older_voice),
        ),
    )

    restored = AvatarOutputSelection.model_validate_json(selection.model_dump_json())

    assert _resolved(restored, (1, 2, 3)) == (
        (1, likeness, voice),
        (2, None, older_voice),
        (3, likeness, None),
    )


def test_audio_only_resolves_one_production_voice_without_a_shot_slot():
    voice = AvatarReference(artifact_id=VOICE_ID, revision=3)
    selection = AvatarOutputSelection(format="audio", defaults=AvatarSelection(voice=voice))

    assert _resolved(selection, ()) == ((None, None, voice),)
    assert _resolved(selection, (1, 2)) == ((None, None, voice),)


def test_audio_only_rejects_personal_likeness_and_video_overrides():
    likeness = AvatarReference(artifact_id=LIKENESS_ID, revision=2)
    voice = AvatarReference(artifact_id=VOICE_ID, revision=3)

    with pytest.raises(ValueError, match="likeness"):
        AvatarOutputSelection(format="audio", defaults=AvatarSelection(likeness=likeness))
    with pytest.raises(ValueError, match="shot overrides"):
        AvatarOutputSelection(format="audio", shot_overrides=(ShotAvatarOverride(sequence=1, voice=voice),))


def test_video_rejects_override_for_unknown_shot():
    selection = AvatarOutputSelection(shot_overrides=(ShotAvatarOverride(sequence=2, voice=None),))

    with pytest.raises(ValueError, match="unknown shot"):
        _resolved(selection, (1,))


def test_rejects_duplicate_shot_overrides_before_resolving():
    with pytest.raises(ValueError, match="duplicate"):
        AvatarOutputSelection(
            shot_overrides=(ShotAvatarOverride(sequence=1, voice=None), ShotAvatarOverride(sequence=1, likeness=None)),
        )


@pytest.mark.parametrize("shot_sequences", [(), (1, 1), (True,), (0,), (31,)])
def test_video_rejects_invalid_plan_shot_sequences(shot_sequences):
    with pytest.raises(ValueError, match="shot sequences"):
        _resolved(AvatarOutputSelection(), shot_sequences)


@pytest.mark.parametrize("revision", [None, "latest", "1", False, 0, 2**31])
def test_personal_reference_requires_bounded_integer_revision(revision):
    with pytest.raises(ValidationError):
        AvatarReference(artifact_id=VOICE_ID, revision=revision)


def test_personal_reference_rejects_provider_supplied_handles():
    with pytest.raises(ValidationError):
        AvatarReference(artifact_id="provider-voice-handle", revision=3)
    with pytest.raises(ValidationError):
        AvatarReference(artifact_id=VOICE_ID, revision=3, provider_handle="provider-voice-handle")
