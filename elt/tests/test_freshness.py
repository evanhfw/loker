"""Offline tests for freshness lifecycle v2 (no live job boards or DB required)."""
from __future__ import annotations

import datetime

from loker_pipeline import alerts, freshness, ingest


def test_classify_soft_404_and_redirects() -> None:
    url = "https://id.loker.example/job/123"
    assert ingest.classify_sweep_response(url, 404) == ("closed", "http_404")
    assert ingest.classify_sweep_response(url, 410) == ("closed", "http_410")

    for marker in (
        "Maaf, lowongan ini sudah ditutup",
        "Lowongan kerja tidak tersedia",
        "This job is no longer available",
        "No longer accepting applications",
        "Job posting is closed",
    ):
        outcome, reason = ingest.classify_sweep_response(url, 200, f"<html>{marker}</html>")
        assert (outcome, reason) == ("closed", "soft_404")

    outcome, reason = ingest.classify_sweep_response(
        "https://www.linkedin.com/jobs/view/999999",
        200,
        "<html>Welcome</html>",
        "https://linkedin.com/",
    )
    assert (outcome, reason) == ("closed", "redirect_home")

    assert ingest.classify_sweep_response(url, 200, "Real active job description") == (
        "active",
        None,
    )
    assert ingest.classify_sweep_response(
        "https://id.loker.example/job/123", 200, "Valid", "https://id.loker.example/job/123"
    ) == ("active", None)


def test_transient_statuses_are_not_closed() -> None:
    url = "https://id.loker.example/job/123"
    for status in (403, 429, 500, 503):
        outcome, reason = ingest.classify_sweep_response(url, status, "error")
        assert outcome == "transient"
        assert reason == f"http_{status}"
    assert ingest.classify_sweep_response(url, None, None) == ("transient", "transport_error")


def test_report_threshold_rules() -> None:
    now = datetime.datetime(2026, 12, 19, tzinfo=datetime.timezone.utc)
    fresh = now - datetime.timedelta(days=1)
    old = now - datetime.timedelta(days=4)
    assert freshness.report_threshold_met(2, fresh, now=now) is True
    assert freshness.report_threshold_met(1, old, now=now) is True
    assert freshness.report_threshold_met(1, fresh, now=now) is False
    assert freshness.report_threshold_met(0, old, now=now) is False
    assert freshness.report_threshold_met(1, None, now=now, last_seen_at=old) is True
    assert freshness.report_threshold_met(1, None, now=now) is True


def test_reporter_hash_is_opaque_and_deterministic() -> None:
    h1 = freshness.hash_reporter("user@example.com")
    h2 = freshness.hash_reporter("user@example.com")
    assert h1 == h2
    assert len(h1) == 64
    assert "example.com" not in h1
    assert freshness.hash_reporter("user@example.com", salt="other") != h1
    assert freshness.normalize_report_reason("closed") == "closed"
    assert freshness.normalize_report_reason("email me at x@y") is None


def test_sweep_budget_loader() -> None:
    budgets = ingest.load_sweep_budgets({
        "LOKER_SWEEP_LINKEDIN_BUDGET": "5",
        "LOKER_SWEEP_JOBSTREET_BUDGET": "bad",
    })
    assert budgets == {"linkedin": 5, "jobstreet": 0}
    assert ingest.load_sweep_budgets({}) == {"linkedin": 0, "jobstreet": 0}


def test_closed_audit_evidence() -> None:
    assert freshness.classify_closed_evidence("soft_404", 200) == (True, "soft_404")
    assert freshness.classify_closed_evidence("redirect_home", 200) == (True, "redirect_home")
    assert freshness.classify_closed_evidence("expires_at", None) == (True, "expires_at")
    assert freshness.classify_closed_evidence("user_report", 404) == (True, "user_report+http_404")
    assert freshness.classify_closed_evidence("user_report", None) == (
        False,
        "user_report_unverified",
    )
    assert freshness.classify_closed_evidence(None, 404) == (True, "fetch_http_404")
    assert freshness.classify_closed_evidence(None, None) == (False, "unknown")


def test_prometheus_metrics_and_alerts() -> None:
    metrics = {
        "total": 100,
        "active": 20,
        "stale": 20,
        "closed": 30,
        "zombie": 10,
        "public_active": 15,
        "expired_active": 2,
        "stale_ratio": 0.5,
    }
    sweep_meta = {
        "run_id": "r1",
        "checked": 50,
        "closed": 5,
        "errors": 2,
        "transient": 9,
        "failures": 11,
        "requests_made": 50,
        "per_source_used": {"linkedin": 3},
        "budgets": {"linkedin": 5, "jobstreet": 0},
    }
    text = freshness.render_prometheus_metrics(metrics, sweep_meta)
    assert 'loker_elt_jobs_total{status="closed"} 30' in text
    assert "loker_elt_sweep_failures_total 11" in text
    assert 'loker_elt_sweep_budget_used{source="linkedin"} 3' in text
    assert "loker_elt_stale_ratio 0.5" in text

    conditions = dict(alerts.freshness_alert_conditions(metrics, sweep_meta))
    assert "sweep_failures" in conditions
    assert "stale_ratio_high" in conditions

    quiet = alerts.freshness_alert_conditions(
        {**metrics, "active": 90, "stale": 5, "stale_ratio": 0.05},
        {"checked": 10, "closed": 1, "failures": 0},
    )
    assert quiet == []


def test_sweep_failures_alias() -> None:
    assert freshness.sweep_failures({"errors": 2, "transient": 3}) == 5
    assert freshness.sweep_failures({"failures": 7, "errors": 1}) == 7
    assert freshness.sweep_failures(None) == 0
