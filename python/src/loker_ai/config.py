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
