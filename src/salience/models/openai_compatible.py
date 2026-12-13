import json
import os
import re
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from time import perf_counter

import httpx
from jsonschema import ValidationError, validate

from salience.models.contracts import ModelRequest, ModelResult
from salience.models.gateway import ModelDisabledError, ModelGatewayError, ModelOutputInvalidError


def _unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ModelOutputInvalidError("duplicate model response field")
        result[key] = value
    return result


class OpenAICompatibleAdapter:
    """Minimal OpenAI-compatible JSON transport; credentials stay at this edge."""

    def __init__(
        self,
        *,
        runtime_id: str,
        base_url: str,
        model: str,
        api_key: str | None,
        enabled: bool = True,
        http_client_factory: Callable[[], AbstractAsyncContextManager[httpx.AsyncClient]]
        | None = None,
    ) -> None:
        self._runtime_id = runtime_id
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._api_key = api_key
        self._enabled = enabled
        self._http_client_factory = http_client_factory or self._new_http_client
        self._local_credential_env: str | None = None

    @classmethod
    def local(
        cls, *, runtime_id: str, base_url: str, model: str, credential_env: str,
        timeout_seconds: int, max_input_bytes: int,
    ) -> "OpenAICompatibleAdapter":
        """Constrain configured project calls to a literal loopback endpoint."""
        if not re.fullmatch(r"http://127[.]0[.]0[.]1:[0-9]{1,5}/v1/?", base_url):
            raise ValueError("expected a local model endpoint")

        async def check_input(request: httpx.Request) -> None:
            if len(request.content) > max_input_bytes:
                raise ModelGatewayError("model request exceeds size limit")

        adapter = cls(
            runtime_id=runtime_id, base_url=base_url, model=model, api_key=os.environ.get(credential_env),
            http_client_factory=lambda: httpx.AsyncClient(
                timeout=timeout_seconds, trust_env=False, follow_redirects=False,
                headers={"Accept-Encoding": "identity"}, event_hooks={"request": [check_input]},
            ),
        )
        adapter._local_credential_env = credential_env
        return adapter

    def _new_http_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=15)

    async def complete(self, request: ModelRequest) -> ModelResult:
        if not self._enabled or not self._api_key:
            raise ModelDisabledError(f"model runtime {self._runtime_id} is disabled")
        started = perf_counter()
        async with self._http_client_factory() as client:
            async with client.stream(
                "POST", f"{self._base_url}/chat/completions",
                headers={"Authorization": f"Bearer {self._api_key}"},
                json={
                    "model": self._model,
                    "messages": [{"role": "user", "content": request.prompt}],
                    "response_format": {"type": "json_object"},
                },
            ) as response:
                if not response.is_success:
                    raise ModelGatewayError(f"model request failed with {response.status_code}")
                if self._local_credential_env and response.headers.get("content-encoding", "identity") != "identity":
                    raise ModelOutputInvalidError("encoded model responses are unsupported")
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    if self._local_credential_env and len(body) + len(chunk) > 1024 * 1024:
                        raise ModelOutputInvalidError("model response exceeds size limit")
                    body.extend(chunk)
        try:
            payload = json.loads(body, object_pairs_hook=_unique_fields)
            if self._local_credential_env and payload.get("model") != self._model:
                raise ModelOutputInvalidError("response did not match the configured model")
            output = json.loads(payload["choices"][0]["message"]["content"], object_pairs_hook=_unique_fields)
            if self._local_credential_env:
                serialized = json.dumps(output, ensure_ascii=False)
                encoded_key = json.dumps(self._api_key, ensure_ascii=False)[1:-1]
                if encoded_key in serialized or self._local_credential_env in serialized:
                    raise ModelOutputInvalidError("model response included credentials")
            validate(output, request.output_schema)
            usage = payload.get("usage", {})
            if self._local_credential_env and any(
                type(n) is not int or not 0 <= n <= 2**31 - 1
                for n in (usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0))
            ):
                raise ModelOutputInvalidError("invalid model usage")
        except (AttributeError, IndexError, KeyError, TypeError, ValueError, RecursionError, ValidationError):
            raise ModelOutputInvalidError("invalid OpenAI-compatible response") from None
        return ModelResult(
            runtime_id=self._runtime_id,
            output=output,
            usage={
                "input_tokens": int(usage.get("prompt_tokens", 0)),
                "output_tokens": int(usage.get("completion_tokens", 0)),
            },
            latency_ms=round((perf_counter() - started) * 1000),
            provider_metadata={"adapter": "openai-compatible", "model": self._model},
            provider="openai-compatible",
            model=self._model,
        )
