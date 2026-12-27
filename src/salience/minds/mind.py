"""Asking the model that the owner chose for a kind of work. The answer always has the shape that was asked for."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
from collections.abc import Sequence
from typing import Any, Protocol

import anthropic
import httpx
from pydantic import BaseModel, ValidationError

from salience.minds import agent_programs
from salience.minds.by_agent import Questions
from salience.minds.connections import Connections, NotConnected, Role

_LONGEST_ANSWER = 16_000  # tokens, with what the model thinks before
# These decline some harmless questions, and Anthropic then lets another of its models answer in the same call.
_WITH_FALLBACK = ("claude-opus-5", "claude-fable-5", "claude-sonnet-5-5", "claude-sonnet-5-6")
_FALLBACK = "server-side-fallback-2026-07-01"
# What a schema may hold is less than what is checked here afterwards.
_NOT_IN_SCHEMAS = frozenset(
    "title default maxLength minLength maxItems minItems maximum minimum exclusiveMaximum exclusiveMinimum pattern".split()
)

logger = logging.getLogger(__name__)


class MindAway(RuntimeError):
    """It could not be asked now. Another time it can answer. `str()` is a sentence for a person."""


class NoAnswer(RuntimeError):
    """It answered, but not with what was asked for, or it declined. `str()` is a sentence for a person."""


class Asks(Protocol):
    """All that the checks, the writer and the eye know of a model."""

    async def ask[Answer: BaseModel](
        self, role: Role, instructions: str, question: str, shape: type[Answer],
        *, pictures: Sequence[bytes] = (), seconds: float = 90,
    ) -> Answer: ...  # fmt: skip

    def name(self, role: Role) -> str: ...


class Mind:
    def __init__(self, connections: Connections) -> None:
        self._connections = connections

    def name(self, role: Role) -> str:
        """The model for this work, as it is written down beside what it judged. Raises NotConnected without one."""
        model = self._connections.model_for(role)
        if model is None:
            raise NotConnected(
                "No model is connected, and no agent program stands in. Choose one with: content model use PROVIDER/MODEL"
            )
        return model

    def obstacle(self, role: Role) -> str | None:
        """Why it cannot be asked, as far as that is known without asking it."""
        try:
            model = self.name(role)
            self._connections.price(model)
            self._connections.require_money()
            self._require_agent(model)
        except NotConnected as why:
            return str(why)
        return None

    def _require_agent(self, model: str) -> None:
        name = model.split("/", 1)[0]
        speaks = self._connections.provider(name).speaks
        if speaks == "agent" and not Questions(self._connections.folder).is_an_agent_here():
            raise NotConnected("No agent is there to answer. One is while it runs: content model questions --wait 3600")

    async def ask[Answer: BaseModel](
        self,
        role: Role,
        instructions: str,
        question: str,
        shape: type[Answer],
        *,
        pictures: Sequence[bytes] = (),
        seconds: float = 90,
    ) -> Answer:
        """One question that stands alone. JPEG or PNG pictures come before it.

        The chosen model is asked. Without one, the agent programs are asked one after another until one answers, and
        one that did not is left alone for a while.
        """
        try:
            stands_in = self._connections.chosen_for(role) is None
            models = self._connections.models_for(role) or [self.name(role)]
        except NotConnected as why:
            raise MindAway(str(why)) from None
        failed: MindAway | NoAnswer | None = None
        for model in models:
            try:
                return await self._ask(model, role, instructions, question, shape, list(pictures), seconds)
            except NoAnswer as why:
                if not (stands_in and isinstance(why, _CannotSee)):
                    raise
                failed = failed or why  # the next one may see
            except MindAway as why:
                if not stands_in:
                    raise
                self._connections.rest(model.split("/", 1)[1])
                failed = why
        assert failed is not None
        raise failed

    async def _ask[Answer: BaseModel](
        self, model: str, role: Role, instructions: str, question: str, shape: type[Answer], shown: list[bytes],
        seconds: float,
    ) -> Answer:  # fmt: skip
        try:
            provider_name, model_id = model.split("/", 1)
            provider, price = self._connections.provider(provider_name), self._connections.price(model)
            self._connections.require_money()
            self._require_agent(model)
            key = None if provider.speaks in ("agent", "program") else self._connections.key(provider_name)
        except NotConnected as why:
            raise MindAway(str(why)) from None
        if shown and not price.sees:
            raise _CannotSee(f"{model} cannot look at pictures.")
        schema = plain_schema(shape)
        try:
            async with asyncio.timeout(seconds):
                match provider.speaks:
                    case "agent":
                        asking = Questions(self._connections.folder)
                        text, tokens = await asking.ask(role, instructions, question, schema, shown, seconds), (0, 0)
                    case "program":
                        told = self._connections.environment
                        text = await agent_programs.ask(model_id, instructions, question, schema, shown, seconds, told)
                        tokens = (0, 0)
                    case "claude":
                        text, tokens = await _claude(model_id, provider.url, key, instructions, question, schema, shown)
                    case "openai":
                        if provider.url is None or (key is None and provider.key_names):
                            raise MindAway(f"{provider_name} has no key yet. Give it one: content model connect {provider_name}")
                        text, tokens = await _openai(model_id, provider.url, key, instructions, question, schema, shown)
        except agent_programs.ProgramAway as why:
            raise MindAway(str(why)) from None
        except TimeoutError:
            # It may be charged all the same, so about what it could have cost is counted.
            self._connections.paid(model, (len(instructions) + len(question)) // 3, 2_000)
            raise MindAway(f"{model} did not answer in time.") from None
        if any(tokens):
            self._connections.paid(model, *tokens)
        try:
            return shape.model_validate_json(text)
        except ValidationError:
            raise NoAnswer(f"{model} gave an answer that could not be used.") from None


class _CannotSee(NoAnswer):
    pass


def plain_schema(shape: type[BaseModel]) -> dict[str, Any]:
    """The shape as every provider takes it: each field is there, none is added, and no limits."""

    def plain(part: Any) -> Any:
        if isinstance(part, list):
            return [plain(one) for one in part]
        if not isinstance(part, dict):
            return part
        kept = {name: plain(one) for name, one in part.items() if name not in _NOT_IN_SCHEMAS or isinstance(one, dict)}
        if "properties" in kept:
            kept |= {"additionalProperties": False, "required": list(kept["properties"])}
        return kept

    schema: dict[str, Any] = plain(shape.model_json_schema())
    return schema


# --- Claude, with Anthropic's own package


async def _claude(
    model: str, url: str | None, key: str | None, instructions: str, question: str, schema: dict[str, Any],
    pictures: list[bytes],
) -> tuple[str, tuple[int, int]]:  # fmt: skip
    content: list[Any] = [
        {"type": "image", "source": {"type": "base64", "media_type": _kind(one), "data": _letters(one)}}
        for one in pictures
    ]
    more: dict[str, Any] = (
        {"betas": [_FALLBACK], "fallbacks": "default"} if model.startswith(_WITH_FALLBACK) else {}
    )
    try:
        # Without a key it finds the sign-in of `ant auth login` by itself.
        async with anthropic.AsyncAnthropic(api_key=key, base_url=url) as client:
            made = await client.beta.messages.create(
                model=model,
                max_tokens=_LONGEST_ANSWER,
                system=instructions,
                messages=[{"role": "user", "content": [*content, {"type": "text", "text": question}]}],
                output_config={"effort": "medium", "format": {"type": "json_schema", "schema": schema}},
                **more,
            )
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
        raise MindAway("Anthropic does not accept the key or sign-in. Connect it again.") from None
    except anthropic.NotFoundError:
        raise MindAway(f"Anthropic has no model {model}.") from None
    except anthropic.RateLimitError:
        raise MindAway("Anthropic is asked too often now, or its credit is used up.") from None
    except anthropic.APIStatusError as error:
        if error.status_code >= 500:
            raise MindAway("Anthropic is busy or down now.") from None
        logger.warning("anthropic refused a question for %s: %s", model, error.status_code)
        raise NoAnswer("Anthropic could not take in the question.") from None
    except anthropic.AnthropicError:  # no connection, or no key and no sign-in
        raise MindAway("Anthropic could not be reached, or nobody is signed in.") from None
    used = made.usage
    tokens = (
        used.input_tokens + (used.cache_creation_input_tokens or 0) + (used.cache_read_input_tokens or 0),
        used.output_tokens,
    )
    if made.stop_reason != "end_turn":  # refusal, max_tokens, schema_enforcement_failed
        return "", tokens
    return next((block.text for block in reversed(made.content) if block.type == "text"), ""), tokens


# --- All the others


async def _openai(
    model: str, url: str, key: str | None, instructions: str, question: str, schema: dict[str, Any],
    pictures: list[bytes],
) -> tuple[str, tuple[int, int]]:  # fmt: skip
    shown = [{"type": "image_url", "image_url": {"url": f"data:{_kind(one)};base64,{_letters(one)}"}} for one in pictures]
    strict = {"type": "json_schema", "json_schema": {"name": "answer", "strict": True, "schema": schema}}
    in_words = f"{instructions}\n\nAnswer with JSON of this schema and nothing else:\n{json.dumps(schema)}"
    async with httpx.AsyncClient(timeout=None, headers={"Authorization": f"Bearer {key}"} if key else {}) as web:
        # Some know only the plain form, and say so with a 400 or 422.
        for told, form in ((instructions, strict), (in_words, {"type": "json_object"})):
            order = {
                "model": model,
                "messages": [
                    {"role": "system", "content": told},
                    {"role": "user", "content": [*shown, {"type": "text", "text": question}] if shown else question},
                ],
                "response_format": form,
            }
            try:
                answer = await web.post(f"{url.rstrip('/')}/chat/completions", json=order)
            except httpx.HTTPError:
                raise MindAway("The provider could not be reached.") from None
            if answer.status_code not in (400, 422):
                break
    if answer.status_code in (401, 403):
        raise MindAway("The provider does not accept the key. Connect it again.")
    if answer.status_code == 404:
        raise MindAway(f"The provider has no model {model}.")
    if answer.status_code in (402, 429) or answer.status_code >= 500:
        raise MindAway("The provider is busy, or its credit is used up.")
    if not answer.is_success:
        logger.warning("a provider refused a question for %s: %s", model, answer.status_code)
        raise NoAnswer("The provider could not take in the question.")
    try:
        made = answer.json()
        used = made.get("usage") or {}
        tokens = (int(used.get("prompt_tokens") or 0), int(used.get("completion_tokens") or 0))
        return made["choices"][0]["message"]["content"] or "", tokens
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        raise NoAnswer("The provider's answer could not be read.") from None


def _kind(picture: bytes) -> str:
    return "image/png" if picture.startswith(b"\x89PNG") else "image/jpeg"


def _letters(picture: bytes) -> str:
    return base64.b64encode(picture).decode()
