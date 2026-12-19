from __future__ import annotations

from loker_pipeline import coverage


def _row(source: str, active: int, eligible: int, active_with: int, eligible_with: int,
         blocked: str | None = None) -> dict:
    return {
        "source": source,
        "active_jobs": active,
        "eligible_active": eligible,
        "active_with_description": active_with,
        "eligible_with_description": eligible_with,
        "detail_blocked_reason": blocked,
    }


def test_normalize_and_overall_summary():
    rows = coverage.normalize_rows([
        _row("alpha", 10, 8, 7, 6),
        _row("beta", 5, 5, 2, 2, blocked="needs browser"),
    ])
    assert rows[0]["eligible_missing"] == 2
    assert rows[1]["eligible_coverage"] == 0.4
    summary = coverage.overall_summary(rows)
    assert summary["active_jobs"] == 15
    assert summary["eligible_active"] == 13
    assert summary["eligible_with_description"] == 8
    assert summary["eligible_missing"] == 5
    assert summary["eligible_coverage"] == round(8 / 13, 4)
    assert summary["gaps"][0]["source"] == "beta"
    assert summary["gaps"][0]["detail_blocked_reason"] == "needs browser"
    assert summary["gaps"][1]["source"] == "alpha"


def test_evaluate_alerts_low_coverage():
    current = [_row("alpha", 10, 10, 9, 9)]
    events = coverage.evaluate_alerts(current, [], target=0.95)
    assert [e["kind"] for e in events] == ["jd_coverage_low"]
    assert "90.0%" in events[0]["message"]
    assert "alpha -1" in events[0]["message"]

    healthy = coverage.evaluate_alerts([_row("alpha", 10, 10, 10, 10)], [], target=0.95)
    assert healthy == []
    small = coverage.evaluate_alerts([_row("alpha", 4, 4, 0, 0)], [], target=0.95)
    assert small == []


def test_evaluate_alerts_drop_per_source():
    previous = [_row("alpha", 100, 100, 100, 100)]
    current = [_row("alpha", 100, 100, 94, 94)]
    events = coverage.evaluate_alerts(current, previous, target=0.90)
    assert [e["kind"] for e in events] == ["jd_coverage_drop"]
    assert events[0]["source"] == "alpha"
    assert "6.0pp" in events[0]["message"]

    # A drop smaller than 5pp does not alert.
    mild = coverage.evaluate_alerts(
        [_row("alpha", 100, 100, 96, 96)], previous, target=0.90,
    )
    assert mild == []

    # Small denominators are ignored to avoid noisy alerts.
    noisy = coverage.evaluate_alerts(
        [_row("alpha", 4, 4, 0, 0)], [_row("alpha", 4, 4, 4, 4)], target=0.90,
    )
    assert noisy == []


def test_coverage_target_env(monkeypatch):
    monkeypatch.setenv("LOKER_JD_COVERAGE_TARGET", "0.98")
    assert coverage.coverage_target() == 0.98
    monkeypatch.setenv("LOKER_JD_COVERAGE_TARGET", "invalid")
    assert coverage.coverage_target() == coverage.DEFAULT_COVERAGE_TARGET


def test_run_ids_are_unique_within_same_second():
    from loker_pipeline.ingest import new_run_id

    first = new_run_id("enrich")
    second = new_run_id("enrich")
    assert first != second
    assert "enrich" in first and "enrich" in second
