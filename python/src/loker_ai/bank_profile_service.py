"""Bank Profile chat service: context, quotas, LangGraph orchestration, history."""

from __future__ import annotations

import logging
import re
import time
from typing import Any, Protocol

from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode

from .bank_profile_graph import BankProfileGraph
from .bank_profile_guardrails import sanitize_user_text
from .config import LLMConfig, load_llm_config
from .llm import llm_call_span, record_llm_usage
from .llm_client import (
    LLMClient,
    LLMNotConfiguredError,
    LLMProviderError,
    LLMResult,
    LLMTimeoutError,
    OpenAICompatibleClient,
)
from .metrics import Metrics

logger = logging.getLogger("loker_ai.bank_profile")

_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
)


class BankProfileError(Exception):
    def __init__(self, code: str, message: str, status_code: int):
        self.code = code
        self.message = message
        self.status_code = status_code
        super().__init__(code)


class BankProfileRepositoryProtocol(Protocol):
    configured: bool

    def get_profile_context(self, user_id: str) -> dict[str, Any]: ...
    def list_approved_facts(self, user_id: str, limit: int = 100) -> list[dict[str, Any]]: ...
    def scope_exists(self, user_id: str, scope: str) -> bool: ...
    def get_or_create_thread(self, user_id: str, scope: str) -> dict[str, Any]: ...
    def get_thread_by_scope(self, user_id: str, scope: str) -> dict[str, Any] | None: ...
    def update_thread(
        self, thread_id: str, *, status: str, rotate_run: bool = False
    ) -> dict[str, Any]: ...
    def list_messages(
        self, thread_id: str, user_id: str, limit: int = 50
    ) -> list[dict[str, Any]]: ...
    def append_messages(
        self, thread_id: str, user_id: str, messages: list[dict[str, Any]]
    ) -> list[dict[str, Any]]: ...
    def insert_pending_proposals(
        self, *, user_id: str, thread_id: str, scope: str, drafts: list[dict[str, Any]]
    ) -> list[dict[str, Any]]: ...
    def daily_spend_micros(self) -> int: ...
    def record_llm_usage(self, **kwargs: Any) -> None: ...


def _normalize_uuid(value: str, *, field: str) -> str:
    text = str(value or "").strip().lower()
    if not _UUID_RE.fullmatch(text):
        raise BankProfileError("invalid_request", f"{field} must be a UUID", 400)
    return text


def _normalize_scope(scope: str) -> str:
    text = str(scope or "").strip().lower()
    if text == "profile":
        return "profile"
    if _UUID_RE.fullmatch(text):
        return text
    raise BankProfileError("invalid_scope", "scope must be 'profile' or a CV id", 400)


def _interrupt_question(result: dict[str, Any]) -> str:
    question = str(result.get("pending_question") or "").strip()
    if question:
        return question[:1000]
    interrupts = result.get("__interrupt__")
    if isinstance(interrupts, (list, tuple)):
        for item in interrupts:
            value = getattr(item, "value", None)
            if isinstance(value, dict):
                candidate = str(value.get("question") or "").strip()
                if candidate:
                    return candidate[:1000]
    return "What exact detail should I use?"


class BankProfileChatService:
    def __init__(
        self,
        *,
        repository: BankProfileRepositoryProtocol | None = None,
        llm: LLMClient | None = None,
        config: LLMConfig | None = None,
        metrics: Metrics | None = None,
        tracer: trace.Tracer | None = None,
        logger_: logging.Logger | None = None,
    ):
        if repository is None:
            from .bank_profile_repository import BankProfileRepository

            repository = BankProfileRepository()
        self.repository = repository
        self.config = config or load_llm_config()
        self.llm: LLMClient = llm or OpenAICompatibleClient(self.config)
        self.metrics = metrics or Metrics("loker-ai", "development")
        self.tracer = tracer or trace.get_tracer("loker_ai.bank_profile")
        self.logger = logger_ or logger
        self.graph = BankProfileGraph(
            repository=self.repository,
            llm_call=self._call_llm,
            config=self.config,
            metrics=self.metrics,
            tracer=self.tracer,
            logger_=self.logger,
        )

    def close(self) -> None:
        close = getattr(self.llm, "close", None)
        if callable(close):
            close()

    def _llm_configured(self) -> bool:
        return bool(getattr(self.llm, "configured", False))

    def _record_usage_db(
        self,
        *,
        user_id: str,
        model: str,
        input_tokens: int,
        output_tokens: int,
        cost_usd: float,
        latency_ms: int,
        status: str,
    ) -> None:
        try:
            self.repository.record_llm_usage(
                user_id=user_id,
                provider=self.config.provider,
                model=model or "unknown",
                operation="bank_profile_chat",
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cost_micros=int(round(max(cost_usd, 0.0) * 1_000_000)),
                latency_ms=latency_ms,
                status=status,
            )
        except Exception as exc:  # noqa: BLE001 - usage persistence must not break chat
            self.logger.warning(
                "llm usage persistence failed",
                extra={"error_type": type(exc).__name__},
            )

    def _call_llm(
        self,
        *,
        user_id: str,
        system: str,
        messages: list[dict[str, str]],
        max_output_tokens: int,
        operation: str,
    ) -> LLMResult:
        model = self.config.model or getattr(self.llm, "model", "") or "unknown"
        started = time.perf_counter()
        with llm_call_span(model, operation, tracer=self.tracer) as span:
            try:
                result = self.llm.complete(
                    system=system,
                    messages=messages,
                    max_output_tokens=max_output_tokens,
                    operation=operation,
                )
            except Exception as exc:
                duration = time.perf_counter() - started
                span.set_attribute("error.type", type(exc).__name__)
                span.set_status(Status(StatusCode.ERROR))
                record_llm_usage(
                    self.metrics,
                    model,
                    duration_seconds=duration,
                    status="error",
                )
                self._record_usage_db(
                    user_id=user_id,
                    model=model,
                    input_tokens=0,
                    output_tokens=0,
                    cost_usd=0.0,
                    latency_ms=int(duration * 1000),
                    status="error",
                )
                self.logger.warning(
                    "llm call failed",
                    extra={"model": model, "error_type": type(exc).__name__},
                )
                raise

            duration = result.duration_seconds or (time.perf_counter() - started)
            used_model = result.model or model
            span.set_attribute("gen_ai.usage.input_tokens", max(result.input_tokens, 0))
            span.set_attribute("gen_ai.usage.output_tokens", max(result.output_tokens, 0))
            span.set_attribute("loker.llm.cost_usd", max(result.cost_usd, 0.0))
            record_llm_usage(
                self.metrics,
                used_model,
                duration_seconds=duration,
                input_tokens=max(result.input_tokens, 0),
                output_tokens=max(result.output_tokens, 0),
                cost_usd=max(result.cost_usd, 0.0),
                status="ok",
            )
            self._record_usage_db(
                user_id=user_id,
                model=used_model,
                input_tokens=max(result.input_tokens, 0),
                output_tokens=max(result.output_tokens, 0),
                cost_usd=max(result.cost_usd, 0.0),
                latency_ms=int(duration * 1000),
                status="ok",
            )
            return result

    def _check_spend_cap(self, user_id: str) -> None:
        cap = self.config.spend_cap_usd
        if cap <= 0:
            return
        try:
            spent = int(self.repository.daily_spend_micros())
        except Exception as exc:  # noqa: BLE001 - fail closed, safe error
            self.logger.warning(
                "llm spend check failed", extra={"error_type": type(exc).__name__}
            )
            raise BankProfileError(
                "chat_unavailable", "AI assistant storage is unavailable.", 503
            ) from exc
        if spent >= int(cap * 1_000_000):
            self.metrics.record_guardrail("spend_cap", "blocked")
            self.metrics.record_bank_profile_chat("capped")
            self._record_usage_db(
                user_id=user_id,
                model=self.config.model or "unknown",
                input_tokens=0,
                output_tokens=0,
                cost_usd=0.0,
                latency_ms=0,
                status="capped",
            )
            raise BankProfileError(
                "llm_spend_capped",
                "Daily AI usage limit reached. Try again later.",
                429,
            )

    def _fresh_state(
        self,
        *,
        user_id: str,
        scope: str,
        thread_id: str,
        message: str,
        history: list[dict[str, Any]],
    ) -> dict[str, Any]:
        return {
            "user_id": user_id,
            "scope": scope,
            "thread_id": thread_id,
            "message": message,
            "history": [
                {"role": item.get("role", "user"), "content": item.get("content", "")}
                for item in history
                if item.get("content")
            ],
            "decision_action": "",
            "reply": "",
            "question": "",
            "pending_question": "",
            "pending_model_proposals": [],
            "saved_proposals": [],
            "interrupt_count": 0,
        }

    def _invoke_fresh(
        self,
        *,
        user_id: str,
        scope: str,
        thread_id: str,
        message: str,
    ) -> tuple[dict[str, Any], str]:
        updated = self.repository.update_thread(thread_id, status="idle", rotate_run=True)
        run_id = str(updated["run_id"])
        history = self.repository.list_messages(
            thread_id, user_id, limit=max(self.config.max_history_messages, 1)
        )
        result = self.graph.invoke(
            thread_id=thread_id,
            run_id=run_id,
            input_state=self._fresh_state(
                user_id=user_id,
                scope=scope,
                thread_id=thread_id,
                message=message,
                history=history,
            ),
        )
        return result, run_id

    def chat(
        self,
        *,
        user_id: str,
        scope: str,
        message: str,
        retry: bool = False,
    ) -> dict[str, Any]:
        user_id = _normalize_uuid(user_id, field="user_id")
        scope = _normalize_scope(scope)
        if not self._llm_configured():
            raise BankProfileError(
                "ai_not_configured", "AI assistant is not configured.", 503
            )
        if not getattr(self.repository, "configured", True):
            raise BankProfileError(
                "chat_unavailable", "AI assistant storage is unavailable.", 503
            )
        try:
            text = sanitize_user_text(
                message, max_len=max(self.config.max_message_chars, 1)
            )
        except ValueError as exc:
            raise BankProfileError(
                "invalid_message",
                f"Message must be 1-{self.config.max_message_chars} characters.",
                400,
            ) from exc
        if not self.repository.scope_exists(user_id, scope):
            raise BankProfileError(
                "scope_not_found", "That CV or profile is unavailable.", 404
            )
        self._check_spend_cap(user_id)

        thread = self.repository.get_or_create_thread(user_id, scope)
        thread_id = str(thread["id"])
        resume = thread.get("status") == "interrupted" and not retry
        run_id = str(thread.get("run_id") or "")

        try:
            if resume:
                try:
                    result = self.graph.resume(
                        thread_id=thread_id, run_id=run_id, message=text
                    )
                except Exception as exc:
                    if isinstance(exc, (LLMNotConfiguredError, LLMTimeoutError, LLMProviderError)):
                        raise
                    # Process restart lost the in-memory LangGraph checkpoint:
                    # continue from durable history as a normal new turn.
                    self.logger.warning(
                        "bank profile resume checkpoint unavailable",
                        extra={"error_type": type(exc).__name__},
                    )
                    result, run_id = self._invoke_fresh(
                        user_id=user_id,
                        scope=scope,
                        thread_id=thread_id,
                        message=text,
                    )
            else:
                result, run_id = self._invoke_fresh(
                    user_id=user_id,
                    scope=scope,
                    thread_id=thread_id,
                    message=text,
                )
        except LLMNotConfiguredError as exc:
            if run_id:
                self.graph.release(thread_id=thread_id, run_id=run_id)
            self._reset_after_error(thread_id)
            raise BankProfileError(
                "ai_not_configured", "AI assistant is not configured.", 503
            ) from exc
        except LLMTimeoutError as exc:
            if run_id:
                self.graph.release(thread_id=thread_id, run_id=run_id)
            self._reset_after_error(thread_id)
            raise BankProfileError(
                "llm_timeout", "The assistant took too long. Please retry.", 504
            ) from exc
        except LLMProviderError as exc:
            if run_id:
                self.graph.release(thread_id=thread_id, run_id=run_id)
            self._reset_after_error(thread_id)
            raise BankProfileError(
                "llm_unavailable",
                "The assistant is temporarily unavailable. Please retry.",
                503,
            ) from exc
        except BankProfileError:
            raise
        except Exception as exc:
            if run_id:
                self.graph.release(thread_id=thread_id, run_id=run_id)
            self._reset_after_error(thread_id)
            self.logger.error(
                "bank profile chat failed",
                extra={"error_type": type(exc).__name__},
            )
            raise BankProfileError(
                "chat_failed", "The assistant could not respond. Please retry.", 503
            ) from exc

        current = self.repository.get_thread_by_scope(user_id, scope)
        if (
            current is None
            or str(current.get("id")) != thread_id
            or str(current.get("run_id")) != run_id
        ):
            self.graph.release(thread_id=thread_id, run_id=run_id)
            self.metrics.record_bank_profile_chat("canceled")
            return {
                "thread_id": thread_id,
                "scope": scope,
                "status": "canceled",
                "interrupted": False,
                "reply": "",
                "question": "",
                "proposals": [],
            }

        interrupted = bool(result.get("__interrupt__"))
        if interrupted:
            question = _interrupt_question(result)
            self.repository.append_messages(
                thread_id,
                user_id,
                [
                    {"role": "user", "content": text[:8000], "kind": "message"},
                    {"role": "assistant", "content": question, "kind": "question"},
                ],
            )
            self.repository.update_thread(thread_id, status="interrupted", rotate_run=False)
            self.metrics.record_bank_profile_chat("interrupted")
            return {
                "thread_id": thread_id,
                "scope": scope,
                "status": "interrupted",
                "interrupted": True,
                "reply": "",
                "question": question,
                "proposals": [],
            }

        reply = str(result.get("reply") or "").strip()[:8000] or "Nothing to change."
        raw_proposals = result.get("saved_proposals") or []
        proposals = [
            item
            for item in raw_proposals
            if isinstance(item, dict) and item.get("status") == "pending"
        ]
        self.repository.append_messages(
            thread_id,
            user_id,
            [
                {"role": "user", "content": text[:8000], "kind": "message"},
                {"role": "assistant", "content": reply, "kind": "message"},
            ],
        )
        self.repository.update_thread(thread_id, status="idle", rotate_run=True)
        self.graph.release(thread_id=thread_id, run_id=run_id)
        self.metrics.record_bank_profile_chat("completed")
        return {
            "thread_id": thread_id,
            "scope": scope,
            "status": "idle",
            "interrupted": False,
            "reply": reply,
            "question": "",
            "proposals": proposals,
        }

    def _reset_after_error(self, thread_id: str) -> None:
        try:
            self.repository.update_thread(thread_id, status="idle", rotate_run=True)
        except Exception as exc:  # noqa: BLE001 - best-effort recovery
            self.logger.warning(
                "bank profile thread reset failed",
                extra={"error_type": type(exc).__name__},
            )

    def cancel(self, *, user_id: str, scope: str) -> dict[str, Any]:
        user_id = _normalize_uuid(user_id, field="user_id")
        scope = _normalize_scope(scope)
        if not getattr(self.repository, "configured", True):
            raise BankProfileError(
                "chat_unavailable", "AI assistant storage is unavailable.", 503
            )
        thread = self.repository.get_thread_by_scope(user_id, scope)
        if thread is not None:
            old_run = str(thread.get("run_id") or "")
            self.repository.update_thread(
                str(thread["id"]), status="canceled", rotate_run=True
            )
            if old_run:
                self.graph.release(thread_id=str(thread["id"]), run_id=old_run)
        return {"scope": scope, "status": "canceled"}

    def history(self, *, user_id: str, scope: str) -> dict[str, Any]:
        user_id = _normalize_uuid(user_id, field="user_id")
        scope = _normalize_scope(scope)
        if not getattr(self.repository, "configured", True):
            raise BankProfileError(
                "chat_unavailable", "AI assistant storage is unavailable.", 503
            )
        if not self.repository.scope_exists(user_id, scope):
            raise BankProfileError(
                "scope_not_found", "That CV or profile is unavailable.", 404
            )
        thread = self.repository.get_thread_by_scope(user_id, scope)
        if thread is None:
            return {"scope": scope, "status": "idle", "messages": []}
        messages = self.repository.list_messages(
            str(thread["id"]), user_id, limit=max(self.config.history_limit, 1)
        )
        return {
            "scope": scope,
            "status": str(thread.get("status") or "idle"),
            "messages": messages,
        }
