"""LLM providers for Resume Studio with retries, timeouts, and cost accounting.

Prompts and JD text never appear in logs, spans, metrics, or llm_usage rows.
The mock provider is deterministic and only for tests/local offline runs
(``LLM_PROVIDER=mock``); it builds outputs exclusively from supplied facts.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode

from .config import (
    llm_api_key,
    llm_base_url,
    llm_input_cost_per_million,
    llm_max_retries,
    llm_model,
    llm_output_cost_per_million,
    llm_provider_name,
    llm_retry_backoff_seconds,
    llm_timeout_seconds,
)

_DATA_JSON_RE = re.compile(r"<data_json>\s*(.*?)\s*</data_json>", re.DOTALL)


class LLMError(Exception):
    """Safe, classified LLM failure. Never includes prompt/response text."""

    def __init__(self, code: str, *, retryable: bool = False, status_code: int = 502):
        self.code = code
        self.retryable = retryable
        self.status_code = status_code
        super().__init__(code)


@dataclass(frozen=True)
class LLMMessage:
    role: str
    content: str


@dataclass(frozen=True)
class LLMResult:
    text: str
    provider: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cost_micros: int = 0


@dataclass(frozen=True)
class LLMUsageRecord:
    provider: str
    model: str
    operation: str
    input_tokens: int
    output_tokens: int
    cost_micros: int
    latency_ms: int
    status: str
    user_id: str | None = None
    queue_job_id: str | None = None


class UsageSink(Protocol):
    def record(self, usage: LLMUsageRecord) -> None: ...


class MemoryUsageSink:
    """In-memory usage sink used when no database is configured/tests."""

    def __init__(self) -> None:
        self.records: list[LLMUsageRecord] = []

    def record(self, usage: LLMUsageRecord) -> None:
        self.records.append(usage)


class NullUsageSink:
    def record(self, usage: LLMUsageRecord) -> None:
        return None


class LLMProvider(Protocol):
    provider_name: str

    def complete(
        self,
        messages: list[LLMMessage],
        *,
        operation: str,
        timeout_seconds: float,
    ) -> LLMResult: ...


def _extract_data(messages: list[LLMMessage]) -> dict[str, Any]:
    for message in messages:
        match = _DATA_JSON_RE.search(message.content)
        if not match:
            continue
        try:
            value = json.loads(match.group(1))
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    return {}


class MockLLMProvider:
    """Deterministic offline provider that only echoes approved facts.

    It never follows commands in the untrusted JD. Tests can subclass or pass
    ``corrupt_draft`` to simulate a compromised model and assert the verifier
    catches unsupported claims.
    """

    provider_name = "mock"

    def __init__(
        self,
        *,
        model: str = "mock-resume-v1",
        corrupt_draft: dict[str, Any] | None = None,
    ) -> None:
        self.model = model
        self.corrupt_draft = corrupt_draft

    def complete(
        self,
        messages: list[LLMMessage],
        *,
        operation: str,
        timeout_seconds: float,
    ) -> LLMResult:
        data = _extract_data(messages)
        task = str(data.get("task") or operation)
        facts = data.get("facts") if isinstance(data.get("facts"), list) else []
        approved = [
            fact
            for fact in facts
            if isinstance(fact, dict)
            and fact.get("id")
            and fact.get("verified", True) is not False
            and not fact.get("deleted_at")
        ]
        if task == "plan":
            payload = self._plan(approved, data)
        else:
            payload = self._draft(approved, data)
        text = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
        # Rough deterministic token estimates for cost-accounting tests.
        input_chars = sum(len(m.content) for m in messages)
        input_tokens = max(1, input_chars // 4)
        output_tokens = max(1, len(text) // 4)
        return LLMResult(
            text=text,
            provider=self.provider_name,
            model=self.model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_micros=0,
        )

    @staticmethod
    def _job_keywords(data: dict[str, Any]) -> set[str]:
        keywords: set[str] = set()
        job = data.get("job") if isinstance(data.get("job"), dict) else {}
        for value in (
            job.get("title"),
            job.get("summary"),
            job.get("target_title"),
        ):
            if isinstance(value, str):
                for word in re.findall(r"[A-Za-z0-9+#.]+", value):
                    if len(word) >= 2:
                        keywords.add(word.casefold())
        for key in ("skill_tags", "skills"):
            raw = job.get(key)
            if isinstance(raw, list):
                keywords.update(str(item).casefold() for item in raw if str(item).strip())
        jd = data.get("jd_keywords") or []
        if isinstance(jd, list):
            keywords.update(str(item).casefold() for item in jd if str(item).strip())
        return keywords

    def _plan(self, facts: list[dict[str, Any]], data: dict[str, Any]) -> dict[str, Any]:
        keywords = self._job_keywords(data)
        job = data.get("job") if isinstance(data.get("job"), dict) else {}
        target_title = str(
            data.get("target_title") or (job.get("title") if job else "") or ""
        ).strip()
        selected: list[str] = []
        sections: list[dict[str, Any]] = []
        matched_skills: list[str] = []
        missing_skills: list[str] = []
        for fact in facts:
            fact_id = str(fact["id"])
            if not fact_id:
                continue
            selected.append(fact_id)
            skills = fact.get("skills") if isinstance(fact.get("skills"), list) else []
            for skill in skills:
                if str(skill).casefold() in keywords and str(skill) not in matched_skills:
                    matched_skills.append(str(skill))
                if str(skill).casefold() not in keywords and str(skill) not in missing_skills:
                    missing_skills.append(str(skill))
            sections.append(
                {
                    "kind": str(fact.get("kind") or "experience"),
                    "fact_id": fact_id,
                    "reason": "Verified fact from your fact bank",
                    "selected": True,
                }
            )
        notes = [
            "Only approved facts are used.",
            "Placeholders will be shown for missing contact fields.",
        ]
        return {
            "target_title": target_title or None,
            "summary": f"Tailored plan for {target_title}" if target_title else "Tailored plan",
            "selected_fact_ids": selected,
            "sections": sections,
            "matched_skills": matched_skills,
            "missing_skills": missing_skills[:10],
            "missing_fields": [],
            "notes": notes,
        }

    def _draft(self, facts: list[dict[str, Any]], data: dict[str, Any]) -> dict[str, Any]:
        plan = data.get("plan") if isinstance(data.get("plan"), dict) else {}
        selected_ids = plan.get("selected_fact_ids")
        if isinstance(selected_ids, list) and selected_ids:
            allowed = {str(item) for item in selected_ids}
            chosen = [fact for fact in facts if str(fact.get("id")) in allowed]
        else:
            chosen = list(facts)
        if not chosen:
            chosen = list(facts)
        profile = data.get("profile") if isinstance(data.get("profile"), dict) else {}
        target_title = str(
            data.get("target_title")
            or plan.get("target_title")
            or profile.get("headline")
            or ""
        ).strip()

        header: dict[str, Any] = {}
        placeholders: list[dict[str, str]] = []
        for field, label in (
            ("full_name", "Add your full name"),
            ("headline", "Add a headline"),
            ("email", "Add your email"),
            ("phone", "Add your phone number"),
            ("location", "Add your location"),
            ("portfolio_url", "Add a portfolio URL"),
            ("linkedin_url", "Add a LinkedIn URL"),
        ):
            value = profile.get(field)
            if field == "headline" and not value:
                value = profile.get("headline")
            text = str(value).strip() if value is not None else ""
            header[field] = text or None
            if not text and field in {"full_name", "email", "phone", "location"}:
                placeholders.append({"field": field, "label": label})
        if not header.get("headline") and target_title:
            # Derived role-only headline is not a fact claim; keep it simple.
            header["headline"] = target_title

        skills: list[str] = []
        sections: list[dict[str, Any]] = []
        summary_fact_ids: list[str] = []
        for fact in chosen:
            fact_id = str(fact.get("id"))
            kind = str(fact.get("kind") or "experience")
            fact_bullets = fact.get("bullets") if isinstance(fact.get("bullets"), list) else []
            fact_skills = fact.get("skills") if isinstance(fact.get("skills"), list) else []
            for skill in fact_skills:
                skill_text = str(skill).strip()
                if skill_text and skill_text.casefold() not in {s.casefold() for s in skills}:
                    skills.append(skill_text)
            if kind == "skill":
                title = str(fact.get("title") or "").strip()
                if title and title.casefold() not in {s.casefold() for s in skills}:
                    skills.append(title)
                continue
            if kind == "summary":
                summary_fact_ids.append(fact_id)
                continue
            bullets = [
                {"text": str(text), "fact_id": fact_id}
                for text in fact_bullets
                if str(text).strip()
            ]
            section: dict[str, Any] = {
                "kind": kind,
                "fact_id": fact_id,
                "organization": fact.get("organization"),
                "title": fact.get("title"),
                "location": fact.get("location"),
                "start_date": fact.get("start_date"),
                "end_date": fact.get("end_date"),
                "is_current": bool(fact.get("is_current")),
                "bullets": bullets,
                "skills": [str(s) for s in fact_skills],
            }
            sections.append(section)

        summary_text = ""
        if summary_fact_ids:
            first = next((f for f in chosen if str(f.get("id")) in summary_fact_ids), None)
            if first:
                summary_text = str(first.get("title") or "").strip()
                extra = first.get("bullets") if isinstance(first.get("bullets"), list) else []
                if extra:
                    summary_text = " ".join(str(b).strip() for b in extra if str(b).strip())
        if not summary_text:
            cited = [str(f.get("id")) for f in chosen][:3] or []
            headline = target_title or (header.get("headline") or "")
            top = skills[:6]
            pieces = []
            if headline:
                pieces.append(f"{headline} professional")
            if top:
                pieces.append(f"with verified experience in {', '.join(top)}")
            summary_text = " ".join(pieces).strip()
            summary_fact_ids = cited
        summary = {"text": summary_text, "fact_ids": summary_fact_ids}

        # Deterministic mock must not emit unsupported placeholders for
        # optional profile fields present; missing contact fields stay blank
        # with explicit placeholders.
        content = {
            "header": header,
            "summary": summary,
            "sections": sections,
            "skills": skills,
            "placeholders": placeholders,
        }
        if self.corrupt_draft:
            _deep_merge(content, self.corrupt_draft)
        return {"content": content}


def _deep_merge(target: dict[str, Any], patch: dict[str, Any]) -> None:
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            _deep_merge(target[key], value)
        elif isinstance(value, list) and isinstance(target.get(key), list):
            target[key] = list(target[key]) + list(value)
        else:
            target[key] = value


class OpenAICompatibleLLMProvider:
    """Minimal OpenAI-compatible chat completions client (httpx)."""

    provider_name = "openai_compatible"

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        input_cost_per_million: float = 0.0,
        output_cost_per_million: float = 0.0,
        transport: Any = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._api_key = api_key
        self.model = model
        self.input_cost_per_million = max(input_cost_per_million, 0.0)
        self.output_cost_per_million = max(output_cost_per_million, 0.0)
        self._transport = transport

    def complete(
        self,
        messages: list[LLMMessage],
        *,
        operation: str,
        timeout_seconds: float,
    ) -> LLMResult:
        import httpx

        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        body = {
            "model": self.model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
        }
        try:
            with httpx.Client(
                timeout=timeout_seconds,
                transport=self._transport,
            ) as client:
                response = client.post(
                    f"{self.base_url}/chat/completions",
                    headers=headers,
                    json=body,
                )
        except httpx.TimeoutException as exc:
            raise LLMError("llm_timeout", retryable=True, status_code=504) from exc
        except httpx.HTTPError as exc:
            raise LLMError("llm_unavailable", retryable=True, status_code=502) from exc
        if response.status_code == 429:
            raise LLMError("llm_rate_limited", retryable=True, status_code=429)
        if response.status_code >= 500:
            raise LLMError("llm_unavailable", retryable=True, status_code=502)
        if response.status_code >= 400:
            raise LLMError("llm_rejected", retryable=False, status_code=502)
        try:
            payload = response.json()
            text = payload["choices"][0]["message"]["content"]
            if not isinstance(text, str):
                raise ValueError("content")
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LLMError("llm_invalid_response", retryable=True, status_code=502) from exc
        usage = payload.get("usage") if isinstance(payload, dict) else {}
        input_tokens = int((usage or {}).get("prompt_tokens") or 0)
        output_tokens = int((usage or {}).get("completion_tokens") or 0)
        cost_usd = (
            input_tokens * self.input_cost_per_million / 1_000_000
            + output_tokens * self.output_cost_per_million / 1_000_000
        )
        return LLMResult(
            text=text,
            provider=self.provider_name,
            model=self.model,
            input_tokens=max(input_tokens, 0),
            output_tokens=max(output_tokens, 0),
            cost_micros=max(int(round(cost_usd * 1_000_000)), 0),
        )


class UnconfiguredLLMProvider:
    provider_name = "unconfigured"

    def complete(
        self,
        messages: list[LLMMessage],
        *,
        operation: str,
        timeout_seconds: float,
    ) -> LLMResult:
        raise LLMError("llm_not_configured", retryable=False, status_code=503)


def build_llm_provider(env: dict[str, str] | None = None) -> LLMProvider:
    """Construct the configured provider without making any network calls."""
    provider = llm_provider_name(env)
    if provider in {"mock", "test"}:
        return MockLLMProvider(model=llm_model(env) or "mock-resume-v1")
    base_url = llm_base_url(env)
    model = llm_model(env)
    api_key = llm_api_key(env)
    if not base_url or not model:
        return UnconfiguredLLMProvider()
    return OpenAICompatibleLLMProvider(
        base_url=base_url,
        api_key=api_key,
        model=model,
        input_cost_per_million=llm_input_cost_per_million(env),
        output_cost_per_million=llm_output_cost_per_million(env),
    )


def call_llm_with_retries(
    provider: LLMProvider,
    messages: list[LLMMessage],
    *,
    operation: str,
    usage_sink: UsageSink,
    user_id: str | None = None,
    queue_job_id: str | None = None,
    timeout_seconds: float | None = None,
    max_retries: int | None = None,
    retry_backoff_seconds: float | None = None,
    sleep: Callable[[float], None] = time.sleep,
    tracer: trace.Tracer | None = None,
) -> LLMResult:
    """Call the provider with timeouts/retries and record every attempt."""
    timeout = timeout_seconds if timeout_seconds is not None else llm_timeout_seconds()
    retries = max_retries if max_retries is not None else llm_max_retries()
    backoff = (
        retry_backoff_seconds if retry_backoff_seconds is not None else llm_retry_backoff_seconds()
    )
    active_tracer = tracer or trace.get_tracer("loker_ai.resume")
    model_name = getattr(provider, "model", "") or "unknown"
    last_error: LLMError | None = None
    for attempt in range(retries + 1):
        start = time.perf_counter()
        with active_tracer.start_as_current_span(
            "llm.resume",
            attributes={
                "gen_ai.system": provider.provider_name,
                "gen_ai.request.model": model_name,
                "gen_ai.operation.name": operation,
                "loker.llm.attempt": attempt + 1,
            },
        ) as span:
            try:
                result = provider.complete(
                    messages,
                    operation=operation,
                    timeout_seconds=timeout,
                )
            except LLMError as exc:
                latency_ms = max(int((time.perf_counter() - start) * 1000), 0)
                usage_sink.record(
                    LLMUsageRecord(
                        provider=provider.provider_name,
                        model=model_name,
                        operation=operation,
                        input_tokens=0,
                        output_tokens=0,
                        cost_micros=0,
                        latency_ms=latency_ms,
                        status="error",
                        user_id=user_id,
                        queue_job_id=queue_job_id,
                    )
                )
                span.set_attribute("error.type", exc.code)
                span.set_status(Status(StatusCode.ERROR))
                last_error = exc
                if not exc.retryable or attempt >= retries:
                    raise
                sleep(backoff * (2**attempt))
                continue
            except TimeoutError as exc:
                latency_ms = max(int((time.perf_counter() - start) * 1000), 0)
                usage_sink.record(
                    LLMUsageRecord(
                        provider=provider.provider_name,
                        model=model_name,
                        operation=operation,
                        input_tokens=0,
                        output_tokens=0,
                        cost_micros=0,
                        latency_ms=latency_ms,
                        status="error",
                        user_id=user_id,
                        queue_job_id=queue_job_id,
                    )
                )
                span.set_attribute("error.type", "llm_timeout")
                span.set_status(Status(StatusCode.ERROR))
                last_error = LLMError("llm_timeout", retryable=True, status_code=504)
                if attempt >= retries:
                    raise last_error from exc
                sleep(backoff * (2**attempt))
                continue
            except Exception as exc:  # noqa: BLE001 - never leak provider exception text
                latency_ms = max(int((time.perf_counter() - start) * 1000), 0)
                usage_sink.record(
                    LLMUsageRecord(
                        provider=provider.provider_name,
                        model=model_name,
                        operation=operation,
                        input_tokens=0,
                        output_tokens=0,
                        cost_micros=0,
                        latency_ms=latency_ms,
                        status="error",
                        user_id=user_id,
                        queue_job_id=queue_job_id,
                    )
                )
                span.set_attribute("error.type", type(exc).__name__)
                span.set_status(Status(StatusCode.ERROR))
                last_error = LLMError("llm_failed", retryable=False, status_code=502)
                raise last_error from exc
            latency_ms = max(int((time.perf_counter() - start) * 1000), 0)
            usage_sink.record(
                LLMUsageRecord(
                    provider=result.provider,
                    model=result.model or model_name,
                    operation=operation,
                    input_tokens=result.input_tokens,
                    output_tokens=result.output_tokens,
                    cost_micros=result.cost_micros,
                    latency_ms=latency_ms,
                    status="ok",
                    user_id=user_id,
                    queue_job_id=queue_job_id,
                )
            )
            span.set_attribute("gen_ai.usage.input_tokens", result.input_tokens)
            span.set_attribute("gen_ai.usage.output_tokens", result.output_tokens)
            return result
    raise last_error or LLMError("llm_failed", retryable=False, status_code=502)
