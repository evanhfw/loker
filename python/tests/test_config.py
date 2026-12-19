from loker_ai.config import llm_spend_cap_usd, load_config, normalize_env


def test_normalize_env_maps_aliases():
    assert normalize_env("prod") == "production"
    assert normalize_env("STAGING") == "staging"
    assert normalize_env("local") == "development"
    assert normalize_env("") == "development"


def test_load_config_builds_traces_url_and_labels():
    cfg = load_config(
        "loker-ai",
        {
            "OTEL_EXPORTER_OTLP_ENDPOINT": "http://alloy:4318/",
            "APP_ENV": "staging",
            "APP_VERSION": "1.2.3",
        },
    )
    assert cfg.service == "loker-ai"
    assert cfg.env == "staging"
    assert cfg.version == "1.2.3"
    assert cfg.traces_url == "http://alloy:4318/v1/traces"
    assert cfg.enabled is True


def test_load_config_respects_traces_endpoint_and_service_override():
    cfg = load_config(
        "loker-ai",
        {
            "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT": "http://alloy:4318/custom",
            "OTEL_SERVICE_NAME": "loker-ai-canary",
            "OTEL_EXPORTER_OTLP_ENDPOINT": "http://ignored:4318",
        },
    )
    assert cfg.service == "loker-ai-canary"
    assert cfg.traces_url == "http://alloy:4318/custom"


def test_load_config_disables_cleanly_when_unset_or_opted_out():
    assert load_config("loker-ai", {}).enabled is False
    disabled = load_config(
        "loker-ai",
        {
            "OTEL_EXPORTER_OTLP_ENDPOINT": "http://alloy:4318",
            "OTEL_SDK_DISABLED": "true",
        },
    )
    assert disabled.enabled is False
    no_exporter = load_config(
        "loker-ai",
        {
            "OTEL_EXPORTER_OTLP_ENDPOINT": "http://alloy:4318",
            "OTEL_TRACES_EXPORTER": "none",
        },
    )
    assert no_exporter.enabled is False


def test_llm_spend_cap_parsing():
    assert llm_spend_cap_usd({"LLM_SPEND_CAP_USD": "25.5"}) == 25.5
    assert llm_spend_cap_usd({"LLM_SPEND_CAP_USD": "-1"}) == 0.0
    assert llm_spend_cap_usd({"LLM_SPEND_CAP_USD": "bad"}) == 0.0
    assert llm_spend_cap_usd({}) == 0.0
