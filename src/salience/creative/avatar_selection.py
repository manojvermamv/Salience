"""Resolve explicit personal avatar references against production shot slots."""

from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    model_serializer,
    model_validator,
)


AvatarSelectionFormat = Literal["full", "short", "audio"]
_MAX_SHOTS = 30  # The structured video intent supports up to 30 shots.
ShotSequence = Annotated[int, Field(strict=True, ge=1, le=_MAX_SHOTS)]


class AvatarReference(BaseModel):
    """An exact immutable revision in the program avatar inventory."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    artifact_id: UUID
    revision: int = Field(strict=True, ge=1, le=2**31 - 1)


class AvatarSelection(BaseModel):
    """Production defaults for the likeness and speech roles."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    likeness: AvatarReference | None = None
    voice: AvatarReference | None = None


class ShotAvatarOverride(AvatarSelection):
    """Omitted roles inherit the defaults and explicit nulls clear them."""

    sequence: ShotSequence

    @model_serializer(mode="wrap")
    def _serialize_override(self, serialize: SerializerFunctionWrapHandler) -> dict:
        data = serialize(self)
        for role in ("likeness", "voice"):
            if role not in self.model_fields_set:
                data.pop(role, None)
        return data


class AvatarOutputSelection(BaseModel):
    """Select optional personal inputs for a single production output."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    format: AvatarSelectionFormat = "full"
    defaults: AvatarSelection = Field(default_factory=AvatarSelection)
    shot_overrides: tuple[ShotAvatarOverride, ...] = Field(default=(), max_length=_MAX_SHOTS)

    @model_validator(mode="after")
    def _validate_output(self) -> Self:
        if self.format == "audio":
            if self.defaults.likeness is not None:
                raise ValueError("audio output cannot select a likeness")
            if self.shot_overrides:
                raise ValueError("audio output cannot include shot overrides")
        if len({override.sequence for override in self.shot_overrides}) != len(self.shot_overrides):
            raise ValueError("duplicate shot avatar override")
        return self


class ResolvedShotAvatarSelection(AvatarSelection):
    """Effective role references for one video shot or the audio output."""

    sequence: ShotSequence | None


def resolve_avatar_selection(
    selection: AvatarOutputSelection, *, shot_sequences: tuple[int, ...],
) -> tuple[ResolvedShotAvatarSelection, ...]:
    """Resolve inheritance. Each returned personal reference requires live authorization."""
    if selection.format == "audio":
        return (ResolvedShotAvatarSelection(sequence=None, voice=selection.defaults.voice),)

    if not shot_sequences or any(
        type(sequence) is not int or not 1 <= sequence <= _MAX_SHOTS for sequence in shot_sequences
    ):
        raise ValueError("invalid production shot sequences")
    sequences = set(shot_sequences)
    if len(sequences) != len(shot_sequences):
        raise ValueError("duplicate production shot sequences")

    overrides = {override.sequence: override for override in selection.shot_overrides}
    if overrides.keys() - sequences:
        raise ValueError("avatar override references an unknown shot")

    selected = []
    for sequence in sorted(sequences):
        override = overrides.get(sequence)
        likeness = selection.defaults.likeness
        voice = selection.defaults.voice
        if override is not None:
            if "likeness" in override.model_fields_set:
                likeness = override.likeness
            if "voice" in override.model_fields_set:
                voice = override.voice
        selected.append(ResolvedShotAvatarSelection(sequence=sequence, likeness=likeness, voice=voice))
    return tuple(selected)
