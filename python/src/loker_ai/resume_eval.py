"""Golden factuality eval for the seeded Resume Studio fixtures.

Usage:
    uv run python -m loker_ai.resume_eval python/tests/fixtures/resume_studio_seed.json \
        python/tests/fixtures/resume_studio_golden.json
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from .resume_llm import MemoryUsageSink, MockLLMProvider
from .resume_workflow import ResumeTailorWorkflow


def evaluate_golden(
    seed: dict[str, Any],
    golden: dict[str, Any],
) -> dict[str, Any]:
    sink = MemoryUsageSink()
    workflow = ResumeTailorWorkflow(
        MockLLMProvider(),
        usage_sink=sink,
        max_repair_attempts=0,
    )
    facts = seed.get("facts") or []
    approved_ids = {str(f.get("id")) for f in facts if isinstance(f, dict) and f.get("id")}
    request = {
        "job_key": (seed.get("job") or {}).get("job_key"),
        "job": seed.get("job") or {},
        "custom_jd": None,
        "target_title": (seed.get("job") or {}).get("title"),
        "facts": facts,
        "profile": seed.get("profile") or {},
        "preferences": seed.get("preferences") or {},
    }
    plan = workflow.plan(request, user_id="00000000-0000-4000-8000-000000000001")
    content, fact_check = workflow.draft(
        {**request, "plan": plan},
        user_id="00000000-0000-4000-8000-000000000001",
    )
    bullet_fact_ids = [
        str(bullet.get("fact_id"))
        for section in content.get("sections", [])
        for bullet in section.get("bullets", [])
        if isinstance(bullet, dict)
    ]
    rendered_text = json.dumps(content, ensure_ascii=False)
    failures: list[str] = []
    expected_plan_ids = list(golden.get("expected_plan_fact_ids") or [])
    if expected_plan_ids and plan.get("selected_fact_ids") != expected_plan_ids:
        failures.append("plan selected_fact_ids mismatch")
    expected_bullet_ids = list(golden.get("expected_bullet_fact_ids") or [])
    if expected_bullet_ids and bullet_fact_ids != expected_bullet_ids:
        failures.append("bullet fact_id sequence mismatch")
    if any(fact_id not in approved_ids for fact_id in bullet_fact_ids):
        failures.append("bullet references unknown fact_id")
    if fact_check.get("status") != golden.get("expected_fact_check_status", "passed"):
        failures.append(f"fact_check status {fact_check.get('status')!r}")
    if int((fact_check.get("counts") or {}).get("red") or 0) != 0:
        failures.append("red findings present")
    for claim in golden.get("forbidden_claims") or []:
        if str(claim).casefold() in rendered_text.casefold():
            failures.append(f"forbidden claim present: {claim}")
    if not sink.records:
        failures.append("llm_usage records missing")
    return {
        "ok": not failures,
        "failures": failures,
        "plan_fact_ids": plan.get("selected_fact_ids", []),
        "bullet_fact_ids": bullet_fact_ids,
        "fact_check": {
            "status": fact_check.get("status"),
            "counts": fact_check.get("counts"),
        },
        "usage_records": len(sink.records),
    }


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 2:
        print("usage: python -m loker_ai.resume_eval <seed.json> <golden.json>", file=sys.stderr)
        return 2
    seed = json.loads(Path(args[0]).read_text(encoding="utf-8"))
    golden = json.loads(Path(args[1]).read_text(encoding="utf-8"))
    result = evaluate_golden(seed, golden)
    print(json.dumps(result, separators=(",", ":")))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
