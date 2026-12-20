"""Host-configurable LLM client for the Loker AI service (no live calls in tests)."""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from .config import LLMConfig


class LLMError(Exception):
    """Safe classified LLM failure; messages never contain prompts or user data."""

    def __init__(self, code: str, *, retryable: bool = False, status_code: int = 503):
        self.code = code
        self.retryable = retryable
        self.status_code = status_code
        super().__init__(code)


class LLMNotConfiguredError(LLMError):
    def __init__(self) -> None:
        super().__init__("llm_not_configured", retryable=False, status_code=503)


class LLMTimeoutError(LLMError):
    def __init__(self) -> None:
        super().__init__("llm_timeout", retryable=True, status_code=504)


class LLMProviderError(LLMError):
    def __init__(self, code: str = "llm_upstream_error", *, retryable: bool = False) -> None:
        super().__init__(code, retryable=retryable, status_code=503)


@dataclass(frozen=True)
class LLMResult:
    text: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    duration_seconds: float = 0.0
    status: str = "ok"


class LLMClient(Protocol):
    @property
    def configured(self) -> bool: ...

    def complete(
        self,
        *,
        system: str,
        messages: list[dict[str, str]],
        max_output_tokens: int,
        operation: str = "bank_profile_chat",
    ) -> LLMResult: ...

    def close(self) -> None: ...


def _chat_completions_url(base_url: str) -> str:
    trimmed = base_url.rstrip("/")
    if trimmed.endswith("/chat/completions"):
        return trimmed
    return f"{trimmed}/chat/completions"


class OpenAICompatibleClient:
    """Minimal OpenAI-compatible /chat/completions adapter.

    Provider, model, base URL, key and cost rates come from host environment via
    ``LLMConfig``. Request/response bodies are never logged or put in spans.
    """

    def __init__(
        self,
        config: LLMConfig,
        *,
        client: httpx.Client | None = None,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.config = config
        self._client = client
        self._transport = transport
        self._owns_client = client is None
        self._sleep = sleep

    @property
    def configured(self) -> bool:
        return self.config.configured

    def _http(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client(
                timeout=self.config.timeout_seconds,
                transport=self._transport,
                follow_redirects=False,
            )
        return self._client

    def close(self) -> None:
        if self._owns_client and self._client is not None:
            self._client.close()
            self._client = None

    def complete(
        self,
        *,
        system: str,
        messages: list[dict[str, str]],
        max_output_tokens: int,
        operation: str = "bank_profile_chat",
    ) -> LLMResult:
        del operation  # safe name callers may instrument; not sent to provider
        if not self.config.configured:
            raise LLMNotConfiguredError()
        payload: dict[str, Any] = {
            "model": self.config.model,
            "messages": [
                {"role": "system", "content": system},
                *[
                    {"role": str(item.get("role") or "user"), "content": str(item.get("content") or "")}
                    for item in messages
                ],
            ],
            "temperature": 0.2,
            "max_tokens": max(1, int(max_output_tokens)),
            "response_format": {"type": "json_object"},
        }
        headers = {
            "Authorization": f"Bearer {self.config.api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        url = _chat_completions_url(self.config.base_url)
        attempts = max(self.config.max_retries, 0) + 1
        started = time.perf_counter()

        for attempt in range(1, attempts + 1):
            try:
                response = self._http().post(url, json=payload, headers=headers)
            except httpx.TimeoutException as exc:
                if attempt < attempts:
                    self._sleep(min(0.2 * attempt, 1.0))
                    continue
                raise LLMTimeoutError() from exc
            except httpx.RequestError as exc:
                if attempt < attempts:
                    self._sleep(min(0.2 * attempt, 1.0))
                    continue
                raise LLMProviderError("llm_network_error") from exc

            if response.status_code in (401, 403):
                raise LLMNotConfiguredError()
            if response.status_code == 429 or response.status_code >= 500:
                if attempt < attempts:
                    self._sleep(min(0.2 * attempt, 1.0))
                    continue
                raise LLMProviderError("llm_upstream_error", retryable=True)
            if response.status_code >= 400:
                raise LLMProviderError("llm_upstream_rejected", retryable=False)

            try:
                body = response.json()
            except ValueError as exc:
                raise LLMProviderError("llm_invalid_response") from exc
            if not isinstance(body, Mapping):
                raise LLMProviderError("llm_invalid_response")
            choices = body.get("choices")
            if not isinstance(choices, list) or not choices:
                raise LLMProviderError("llm_invalid_response")
            first = choices[0]
            message = first.get("message") if isinstance(first, Mapping) else None
            content = message.get("content") if isinstance(message, Mapping) else None
            if not isinstance(content, str):
                raise LLMProviderError("llm_invalid_response")

            usage = body.get("usage")
            usage = usage if isinstance(usage, Mapping) else {}
            input_tokens = _safe_int(usage.get("prompt_tokens"))
            output_tokens = _safe_int(usage.get("completion_tokens"))
            model = body.get("model") if isinstance(body.get("model"), str) else self.config.model
            return LLMResult(
                text=content,
                model=str(model or self.config.model),
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cost_usd=self.config.cost_usd(input_tokens, output_tokens),
                duration_seconds=time.perf_counter() - started,
                status="ok",
            )
        raise LLMProviderError("llm_upstream_error", retryable=True)


def _safe_int(value: object) -> int:
    try:
        number = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0
    return max(number, 0)
