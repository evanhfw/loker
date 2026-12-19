from loker_ai.config import (
    cv_delete_raw_after_parse,
    cv_parser_version,
    llm_kill_switch,
    llm_spend_cap_usd,
    llm_user_quotas,
    load_config,
    normalize_env,
    worker_lease_seconds,
    worker_max_jobs_per_tick,
    worker_retry_base_seconds,
    worker_retry_max_seconds,
)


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
    assert llm_kill_switch({"LLM_KILL_SWITCH": "true"}) is True
    assert llm_kill_switch({"LLM_DISABLED": "1"}) is True
    assert llm_kill_switch({}) is False
    assert llm_user_quotas({}) == {
        "chat": 60,
        "tailor": 20,
        "cover_letter": 20,
        "cv_parse": 10,
    }
    assert llm_user_quotas(
        {
            "CHAT_LIMIT": "4",
            "TAILOR_LIMIT": "5",
            "COVER_LETTER_LIMIT": "7",
            "CV_PARSE_LIMIT": "6",
        }
    ) == {
        "chat": 4,
        "tailor": 5,
        "cover_letter": 7,
        "cv_parse": 6,
    }


def test_worker_and_cv_config_parsing():
    assert cv_delete_raw_after_parse({}) is True
    assert cv_delete_raw_after_parse({"CV_DELETE_RAW_AFTER_PARSE": "false"}) is False
    assert cv_delete_raw_after_parse({"CV_DELETE_RAW_AFTER_PARSE": "0"}) is False
    assert cv_parser_version({}) == "rules-v1"
    assert cv_parser_version({"CV_PARSER_VERSION": "rules-v2"}) == "rules-v2"
    assert worker_lease_seconds({}) == 300.0
    assert worker_lease_seconds({"WORKER_LEASE_SECONDS": "90"}) == 90.0
    assert worker_lease_seconds({"WORKER_LEASE_SECONDS": "0"}) == 300.0
    assert worker_retry_base_seconds({}) == 30.0
    assert worker_retry_base_seconds({"WORKER_RETRY_BASE_SECONDS": "0"}) == 0.0
    assert worker_retry_max_seconds({"WORKER_RETRY_MAX_SECONDS": "bad"}) == 3600.0
    assert worker_max_jobs_per_tick({}) == 10
    assert worker_max_jobs_per_tick({"WORKER_MAX_JOBS_PER_TICK": "3"}) == 3
    assert worker_max_jobs_per_tick({"WORKER_MAX_JOBS_PER_TICK": "0"}) == 10
