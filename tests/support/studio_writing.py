"""Puts a small stand-in in the place of `salience.studio.writing` until that module is joined.

Import this before anything of the maker. It does nothing once the real module is there.
"""

from __future__ import annotations

import importlib.util
import re
import sys
import types
from typing import Literal

from pydantic import BaseModel, ConfigDict

WORDS_A_SECOND = 2.4


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ScriptClaim(_Model):
    claim_id: str
    text: str
    said_by: str = ""


class ScriptGiven(_Model):
    topic: str
    objective: str
    audience: str
    actions: tuple[str, ...]
    claims: tuple[ScriptClaim, ...]
    seconds: float
    style: str = ""
    pace: Literal["calm", "steady", "brisk"] = "steady"


class ScriptLine(_Model):
    text: str
    claims: tuple[int, ...]
    shot: int


class ScriptShot(_Model):
    action: int
    wanted: str
    search: tuple[str, ...] = ()


class ScriptAnswer(_Model):
    headline: str
    lines: tuple[ScriptLine, ...]
    shots: tuple[ScriptShot, ...]


class SameMeaningGiven(_Model):
    line: str
    claims: tuple[str, ...]


class SameMeaningAnswer(_Model):
    adds_nothing: bool
    added: str


class SearchWordsGiven(_Model):
    wanted: str
    tried: tuple[str, ...] = ()


class SearchWordsAnswer(_Model):
    phrases: tuple[str, ...]


class ShortenGiven(_Model):
    line: str
    max_characters: int


class ShortenAnswer(_Model):
    line: str


def check_script(given: ScriptGiven, answer: ScriptAnswer) -> tuple[str, ...]:
    wrong = []
    shown = [shot.action for shot in answer.shots]
    if shown != sorted(shown) or set(shown) != set(range(1, len(given.actions) + 1)):
        wrong.append("The shots do not show the actions in order.")
    for number, line in enumerate(answer.lines, 1):
        claims = [given.claims[claim - 1] for claim in line.claims if 1 <= claim <= len(given.claims)]
        if len(claims) < len(line.claims):
            wrong.append(f"Line {number} rests on a claim that does not exist.")
        if not 1 <= line.shot <= len(answer.shots):
            wrong.append(f"Line {number} is spoken over a shot that does not exist.")
        wrong += [
            f"Line {number} does not say that this comes from {claim.said_by}."
            for claim in claims
            if claim.said_by.casefold() not in line.text.casefold()
        ]
        known = " ".join([given.topic, *(f"{claim.text} {claim.said_by}" for claim in claims)]).casefold()
        names = re.findall(r"(?<=[a-z,] )[A-Z]\w+", line.text)
        for new in [*re.findall(r"\d+", line.text), *names]:
            if new.casefold() not in known:
                wrong.append(f"Line {number} has {new}, which is not in what it rests on.")
    if sum(len(line.text.split()) for line in answer.lines) > given.seconds * WORDS_A_SECOND:
        wrong.append("It has too many words.")
    known = " ".join([given.topic, *(claim.text for claim in given.claims)])
    wrong += [f"The headline has {new}." for new in re.findall(r"\d+", answer.headline) if new not in known]
    return tuple(wrong)


if importlib.util.find_spec("salience.studio.writing") is None:
    module = types.ModuleType("salience.studio.writing")
    vars(module).update({name: value for name, value in globals().items() if not name.startswith("__")})
    sys.modules["salience.studio.writing"] = module
