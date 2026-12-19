"""Configuration helpers shared by the Loker AI API and worker."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field

_ALLOWED_ENVS = {"development", "staging", "production", "test"}


def normalize_env(raw: str | None) -> str:
    value = (raw or "").strip().lower()
    if value in {"prod", "production"}:
        return "production"
    if value in {"stage", "staging"}:
        return "staging"
    if value in {"test", "testing"}:
        return "test"
    if value == "development":
        return "development"
    return "development" if value not in _ALLOWED_ENVS else value


def _first_env(env: Mapping[str, str], *names: str, default: str = "") -> str:
    for name in names:
        value = (env.get(name) or "").strip()
        if value:
            return value
    return default


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def _float_env(
    env: Mapping[str, str],
    name: str,
    default: float,
    *,
    minimum: float = 0.0,
) -> float:
    raw = (env.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return value if value >= minimum else default


def _int_env(env: Mapping[str, str], name: str, default: int, *, minimum: int = 1) -> int:
    raw = (env.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value >= minimum else default


def _first_cost_rate(env: Mapping[str, str], *names: str) -> float:
    for name in names:
        raw = (env.get(name) or "").strip()
        if raw:
            return _float_env(env, name, 0.0, minimum=0.0)
    return 0.0


def env_bool(env: Mapping[str, str], name: str, default: bool) -> bool:
    raw = (env.get(name) or "").strip().lower()
    if not raw:
        return default
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    return default


def cv_delete_raw_after_parse(env: Mapping[str, str] | None = None) -> bool:
    source = os.environ if env is None else env
    return env_bool(source, "CV_DELETE_RAW_AFTER_PARSE", True)


def cv_parser_version(env: Mapping[str, str] | None = None) -> str:
    source = os.environ if env is None else env
    return (source.get("CV_PARSER_VERSION") or "").strip() or "rules-v1"


def worker_lease_seconds(env: Mapping[str, str] | None = None) -> float:
    return _float_env(os.environ if env is None else env, "WORKER_LEASE_SECONDS", 300.0, minimum=1.0)


def worker_retry_base_seconds(env: Mapping[str, str] | None = None) -> float:
    return _float_env(
        os.environ if env is None else env, "WORKER_RETRY_BASE_SECONDS", 30.0, minimum=0.0
    )


def worker_retry_max_seconds(env: Mapping[str, str] | None = None) -> float:
    return _float_env(
        os.environ if env is None else env, "WORKER_RETRY_MAX_SECONDS", 3600.0, minimum=0.0
    )


def worker_max_jobs_per_tick(env: Mapping[str, str] | None = None) -> int:
    return _int_env(os.environ if env is None else env, "WORKER_MAX_JOBS_PER_TICK", 10, minimum=1)


@dataclass(frozen=True)
class EmailConfig:
    provider: str
    requested_provider: str
    from_address: str
    api_key: str
    api_base_url: str
    app_env: str
    live_send: bool
    test_recipient: str
    capture_dir: str
    rate_limit_per_minute: int
    max_per_tick: int
    retry_base_seconds: float
    retry_max_seconds: float
    unsubscribe_secret: str
    unsubscribe_ttl_days: int
    public_api_origin: str
    public_web_origin: str
    app_base_url: str

    @property
    def live_ready(self) -> bool:
        return (
            self.provider == "resend"
            and self.live_send
            and bool(self.api_key)
            and bool(self.from_address)
            and bool(self.api_base_url)
        )


def _normalize_email(value: str | None) -> str:
    return (value or "").strip().lower()


def load_email_config(env: Mapping[str, str] | None = None) -> EmailConfig:
    source = os.environ if env is None else env
    requested = (source.get("EMAIL_PROVIDER") or "test").strip().lower() or "test"
    provider = requested if requested in {"test", "noop", "resend"} else "test"
    api_base = (source.get("EMAIL_API_BASE_URL") or "https://api.resend.com").strip().rstrip("/")
    if not api_base:
        api_base = "https://api.resend.com"
    app_base = _first_env(source, "AUTH_BASE_URL", "PUBLIC_APP_ORIGIN")
    return EmailConfig(
        provider=provider,
        requested_provider=requested,
        from_address=(source.get("EMAIL_FROM") or "").strip(),
        api_key=(source.get("EMAIL_PROVIDER_API_KEY") or "").strip(),
        api_base_url=api_base,
        app_env=normalize_env(_first_env(source, "APP_ENV", "DEPLOY_ENV", default="development")),
        live_send=env_bool(source, "EMAIL_LIVE_SEND", False),
        test_recipient=_normalize_email(source.get("EMAIL_TEST_RECIPIENT")),
        capture_dir=(source.get("EMAIL_CAPTURE_DIR") or "/tmp/loker-email-capture").strip(),
        rate_limit_per_minute=_int_env(source, "EMAIL_RATE_LIMIT_PER_MINUTE", 60, minimum=1),
        max_per_tick=_int_env(source, "EMAIL_MAX_PER_TICK", 10, minimum=1),
        retry_base_seconds=_float_env(
            source, "EMAIL_RETRY_BASE_SECONDS", 30.0, minimum=0.0
        ),
        retry_max_seconds=_float_env(
            source, "EMAIL_RETRY_MAX_SECONDS", 3600.0, minimum=0.0
        ),
        unsubscribe_secret=(source.get("EMAIL_UNSUBSCRIBE_SECRET") or "").strip(),
        unsubscribe_ttl_days=_int_env(source, "EMAIL_UNSUBSCRIBE_TTL_DAYS", 90, minimum=1),
        public_api_origin=_first_env(source, "PUBLIC_API_ORIGIN").rstrip("/"),
        public_web_origin=_first_env(source, "PUBLIC_WEB_ORIGIN").rstrip("/"),
        app_base_url=app_base.rstrip("/"),
    )


@dataclass(frozen=True)
class TelemetryConfig:
    service: str
    env: str
    version: str
    traces_url: str | None
    enabled: bool


def load_config(default_service: str, env: Mapping[str, str] | None = None) -> TelemetryConfig:
    source = os.environ if env is None else env
    service = _first_env(source, "OTEL_SERVICE_NAME", default=default_service)
    app_env = normalize_env(_first_env(source, "APP_ENV", "DEPLOY_ENV", default="development"))
    version = _first_env(source, "APP_VERSION", "SERVICE_VERSION", default="dev")

    base = _first_env(source, "OTEL_EXPORTER_OTLP_ENDPOINT")
    traces = _first_env(source, "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT")
    if traces:
        traces_url: str | None = traces
    elif base:
        trimmed = base.rstrip("/")
        if trimmed.endswith("/v1/traces"):
            traces_url = trimmed
        else:
            traces_url = f"{trimmed}/v1/traces"
    else:
        traces_url = None

    disabled = _truthy(source.get("OTEL_SDK_DISABLED")) or (
        (source.get("OTEL_TRACES_EXPORTER") or "").strip().lower() == "none"
    )
    enabled = bool(traces_url) and not disabled
    return TelemetryConfig(
        service=service,
        env=app_env,
        version=version,
        traces_url=traces_url,
        enabled=enabled,
    )


def llm_spend_cap_usd(env: Mapping[str, str] | None = None) -> float:
    source = os.environ if env is None else env
    raw = (source.get("LLM_SPEND_CAP_USD") or "").strip()
    if not raw:
        return 0.0
    try:
        value = float(raw)
    except ValueError:
        return 0.0
    return value if value > 0 else 0.0


def llm_kill_switch(env: Mapping[str, str] | None = None) -> bool:
    """Global LLM kill switch (LLM_KILL_SWITCH; LLM_DISABLED accepted as alias)."""
    source = os.environ if env is None else env
    return env_bool(source, "LLM_KILL_SWITCH", False) or env_bool(
        source, "LLM_DISABLED", False
    )


def llm_model_config(env: Mapping[str, str] | None = None) -> dict[str, object]:
    """Non-secret LLM client settings for OpenAI-compatible chat completions."""
    source = os.environ if env is None else env
    return {
        "api_key": (source.get("LLM_API_KEY") or "").strip(),
        "base_url": (source.get("LLM_BASE_URL") or "https://api.openai.com/v1").strip().rstrip("/"),
        "model": (source.get("LLM_MODEL") or "gpt-4o-mini").strip(),
        "input_cost_per_million": _first_cost_rate(
            source, "LLM_INPUT_COST_PER_MILLION", "LLM_INPUT_COST_PER_MILLION_USD"
        ),
        "output_cost_per_million": _first_cost_rate(
            source, "LLM_OUTPUT_COST_PER_MILLION", "LLM_OUTPUT_COST_PER_MILLION_USD"
        ),
    }


def llm_user_quotas(env: Mapping[str, str] | None = None) -> dict[str, int]:
    """Per-user daily quotas for chat/tailor/cover letter/CV parse actions."""
    source = os.environ if env is None else env
    return {
        "chat": _int_env(source, "CHAT_LIMIT", 60, minimum=1),
        "tailor": _int_env(source, "TAILOR_LIMIT", 20, minimum=1),
        "cover_letter": _int_env(source, "COVER_LETTER_LIMIT", 20, minimum=1),
        "cv_parse": _int_env(source, "CV_PARSE_LIMIT", 10, minimum=1),
    }


@dataclass(frozen=True)
class LLMConfig:
    provider: str = "openai_compatible"
    base_url: str = "https://api.openai.com/v1"
    api_key: str = (
        field(default="", repr=False)
    )
    model: str = ""
    timeout_seconds: float = 20.0
    max_retries: int = 0
    max_output_tokens: int = 1200
    max_message_chars: int = 4000
    max_history_messages: int = 20
    max_context_facts: int = 100
    max_proposals_per_turn: int = 5
    max_interrupts: int = 3
    history_limit: int = 50
    input_cost_per_million_usd: float = 0.0
    output_cost_per_million_usd: float = 0.0
    spend_cap_usd: float = 0.0

    @property
    def configured(self) -> bool:
        return (
            self.provider == "openai_compatible"
            and bool(self.api_key)
            and bool(self.model)
            and bool(self.base_url)
        )

    def cost_usd(self, input_tokens: int, output_tokens: int) -> float:
        return (
            max(input_tokens, 0) * self.input_cost_per_million_usd
            + max(output_tokens, 0) * self.output_cost_per_million_usd
        ) / 1_000_000


def load_llm_config(env: Mapping[str, str] | None = None) -> LLMConfig:
    source = os.environ if env is None else env
    provider = (source.get("LLM_PROVIDER") or "openai_compatible").strip().lower()
    timeout = min(_float_env(source, "LLM_TIMEOUT_SECONDS", 20.0, minimum=1.0), 120.0)
    return LLMConfig(
        provider=provider or "openai_compatible",
        base_url=(source.get("LLM_BASE_URL") or "https://api.openai.com/v1").strip().rstrip("/"),
        api_key=(source.get("LLM_API_KEY") or "").strip(),
        model=(source.get("LLM_MODEL") or "").strip(),
        timeout_seconds=timeout,
        max_retries=_int_env(source, "LLM_MAX_RETRIES", 0, minimum=0),
        max_output_tokens=_int_env(source, "LLM_MAX_OUTPUT_TOKENS", 1200, minimum=64),
        max_message_chars=_int_env(source, "BANK_PROFILE_MAX_MESSAGE_CHARS", 4000, minimum=1),
        max_history_messages=_int_env(source, "BANK_PROFILE_MAX_HISTORY_MESSAGES", 20, minimum=1),
        max_context_facts=_int_env(source, "BANK_PROFILE_MAX_CONTEXT_FACTS", 100, minimum=1),
        max_proposals_per_turn=_int_env(source, "BANK_PROFILE_MAX_PROPOSALS", 5, minimum=1),
        max_interrupts=_int_env(source, "BANK_PROFILE_MAX_INTERRUPTS", 3, minimum=1),
        history_limit=_int_env(source, "BANK_PROFILE_HISTORY_LIMIT", 50, minimum=1),
        input_cost_per_million_usd=_float_env(
            source, "LLM_INPUT_COST_PER_MILLION_USD", 0.0, minimum=0.0
        ),
        output_cost_per_million_usd=_float_env(
            source, "LLM_OUTPUT_COST_PER_MILLION_USD", 0.0, minimum=0.0
        ),
        spend_cap_usd=llm_spend_cap_usd(source),
    )


def llm_provider_name(env: Mapping[str, str] | None = None) -> str:
    source = os.environ if env is None else env
    return (_first_env(source, "LLM_PROVIDER", default="openai_compatible")).lower()


def llm_base_url(env: Mapping[str, str] | None = None) -> str:
    source = os.environ if env is None else env
    return _first_env(source, "LLM_BASE_URL").rstrip("/")


def llm_model(env: Mapping[str, str] | None = None) -> str:
    source = os.environ if env is None else env
    return _first_env(source, "LLM_MODEL")


def llm_api_key(env: Mapping[str, str] | None = None) -> str:
    source = os.environ if env is None else env
    return _first_env(source, "LLM_API_KEY")


def llm_timeout_seconds(env: Mapping[str, str] | None = None) -> float:
    return _float_env(
        os.environ if env is None else env, "LLM_TIMEOUT_SECONDS", 20.0, minimum=0.1
    )


def llm_max_retries(env: Mapping[str, str] | None = None) -> int:
    source = os.environ if env is None else env
    raw = (source.get("LLM_MAX_RETRIES") or "").strip()
    if not raw:
        return 2
    try:
        value = int(raw)
    except ValueError:
        return 2
    return min(max(value, 0), 5)


def llm_retry_backoff_seconds(env: Mapping[str, str] | None = None) -> float:
    return _float_env(
        os.environ if env is None else env, "LLM_RETRY_BACKOFF_SECONDS", 0.5, minimum=0.0
    )


def llm_input_cost_per_million(env: Mapping[str, str] | None = None) -> float:
    source = os.environ if env is None else env
    return _float_env(
        source,
        "LLM_INPUT_COST_PER_1M_USD",
        _float_env(source, "LLM_INPUT_COST_PER_MILLION_USD", 0.0, minimum=0.0),
        minimum=0.0,
    )


def llm_output_cost_per_million(env: Mapping[str, str] | None = None) -> float:
    source = os.environ if env is None else env
    return _float_env(
        source,
        "LLM_OUTPUT_COST_PER_1M_USD",
        _float_env(source, "LLM_OUTPUT_COST_PER_MILLION_USD", 0.0, minimum=0.0),
        minimum=0.0,
    )


def resume_max_repair_attempts(env: Mapping[str, str] | None = None) -> int:
    source = os.environ if env is None else env
    raw = (source.get("RESUME_MAX_REPAIR_ATTEMPTS") or "").strip()
    if not raw:
        return 1
    try:
        value = int(raw)
    except ValueError:
        return 1
    return min(max(value, 0), 3)


def resume_pdf_engine(env: Mapping[str, str] | None = None) -> str:
    source = os.environ if env is None else env
    value = (_first_env(source, "RESUME_PDF_ENGINE", default="auto")).lower()
    return value if value in {"auto", "weasyprint", "typst"} else "auto"
