from __future__ import annotations

from loker_pipeline.extract import extract_job, payload_shape_errors, public_payload, summary_is_safe
from tests.review_eval import evaluate_review_set, load_review_set


def test_review_set_size_is_30_to_50():
    rows = load_review_set()
    assert 30 <= len(rows) <= 50
    assert len({r["id"] for r in rows}) == len(rows)


def test_review_set_accuracy_thresholds():
    metrics = evaluate_review_set()
    assert metrics["skill_precision"] >= 0.85, metrics
    assert metrics["skill_recall"] >= 0.80, metrics
    assert metrics["level_accuracy"] >= 0.85, metrics
    assert metrics["level_macro_precision"] >= 0.80, metrics
    assert metrics["level_macro_recall"] >= 0.80, metrics
    assert metrics["min_years_accuracy"] >= 0.85, metrics


def test_review_set_outputs_are_shape_and_summary_safe():
    for row in load_review_set():
        out = extract_job(row)
        payload = public_payload(out)
        assert payload_shape_errors(payload) == [], row["id"]
        assert summary_is_safe(payload["summary_2sent"], row.get("description")), row["id"]
        assert "evidence" not in payload
