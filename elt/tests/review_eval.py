"""Offline metrics for the manually reviewed 40-job JD sample."""
from __future__ import annotations

import json
from pathlib import Path

from loker_pipeline.extract import extract_job, public_payload

REVIEW_SET = Path(__file__).parent / "fixtures" / "jd_review_set.jsonl"


def load_review_set() -> list[dict]:
    rows: list[dict] = []
    for line in REVIEW_SET.read_text().splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def evaluate_review_set() -> dict:
    rows = load_review_set()
    tp = fp = fn = 0
    level_tp = level_total = level_correct = 0
    level_pred: dict[str, int] = {}
    level_true: dict[str, int] = {}
    level_hit: dict[str, int] = {}
    min_ok = 0
    for row in rows:
        out = extract_job(row)
        expected = row["expected"]
        pred_skills = set(out["skills"])
        true_skills = set(expected["skills"])
        tp += len(pred_skills & true_skills)
        fp += len(pred_skills - true_skills)
        fn += len(true_skills - pred_skills)
        true_level = expected["level"]
        pred_level = out["level"]
        level_total += 1
        level_true[true_level] = level_true.get(true_level, 0) + 1
        if pred_level is not None:
            level_pred[pred_level] = level_pred.get(pred_level, 0) + 1
        if pred_level == true_level:
            level_correct += 1
            level_tp += 1
            level_hit[true_level] = level_hit.get(true_level, 0) + 1
        if out["min_years"] == expected["min_years"]:
            min_ok += 1
        assert "evidence" not in public_payload(out)
    precision = tp / (tp + fp) if tp + fp else 1.0
    recall = tp / (tp + fn) if tp + fn else 1.0
    level_acc = level_correct / level_total if level_total else 0.0
    macro_precision = 0.0
    macro_recall = 0.0
    if level_true:
        precisions = []
        recalls = []
        for lvl in sorted(level_true):
            p = level_hit.get(lvl, 0) / level_pred[lvl] if level_pred.get(lvl) else 0.0
            r = level_hit.get(lvl, 0) / level_true[lvl] if level_true[lvl] else 0.0
            precisions.append(p)
            recalls.append(r)
        macro_precision = sum(precisions) / len(precisions)
        macro_recall = sum(recalls) / len(recalls)
    return {
        "samples": len(rows),
        "skill_precision": round(precision, 3),
        "skill_recall": round(recall, 3),
        "skill_tp": tp,
        "skill_fp": fp,
        "skill_fn": fn,
        "level_accuracy": round(level_acc, 3),
        "level_macro_precision": round(macro_precision, 3),
        "level_macro_recall": round(macro_recall, 3),
        "min_years_accuracy": round(min_ok / len(rows), 3) if rows else 0.0,
    }


if __name__ == "__main__":
    print(json.dumps(evaluate_review_set(), indent=2, sort_keys=True))
