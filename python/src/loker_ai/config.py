"""Configuration helpers shared by the Loker AI API and worker."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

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
