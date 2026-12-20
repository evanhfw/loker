import json
from pathlib import Path

import pytest

from loker_ai.queue import ClaimedJob
from loker_ai.resume_llm import MemoryUsageSink, MockLLMProvider
from loker_ai.resume_repository import ResumeJobError, ResumeTailorProcessor
from loker_ai.resume_workflow import ResumeTailorWorkflow

FIXTURES = Path(__file__).parent / "fixtures"
USER_ID = "00000000-0000-4000-8000-000000000001"
RESUME_ID = "10000000-0000-4000-8000-000000000001"


class FakeRepository:
    def __init__(self):
        seed = json.loads((FIXTURES / "resume_studio_seed.json").read_text(encoding="utf-8"))
        self.facts = seed["facts"]
        self.profile = seed["profile"]
        self.preferences = seed["preferences"]
        self.resume = {
            "id": RESUME_ID,
            "user_id": USER_ID,
            "job_key": seed["job"]["job_key"],
            "job_snapshot": seed["job"],
            "custom_jd": "We need SQL, Python and Airflow analytics for our team.",
            "target_title": seed["job"]["title"],
            "content": {},
            "fact_check": {},
            "plan": {
                "selected_fact_ids": [fact["id"] for fact in seed["facts"]],
                "sections": [],
            },
            "status": "draft",
            "plan_approved_at": "2026-12-20T00:00:00Z",
            "version": 2,
        }
        self.updated = None

    def load_verified_facts(self, user_id):
        return list(self.facts)

    def load_profile(self, user_id):
        return dict(self.profile)

    def load_preferences(self, user_id):
        return dict(self.preferences)

    def load_resume(self, resume_id, user_id):
        if resume_id != self.resume["id"] or user_id != self.resume["user_id"]:
            return None
        return dict(self.resume)

    def update_draft(self, **kwargs):
        self.updated = kwargs
        self.resume.update(
            content=kwargs["content"],
            fact_check=kwargs["fact_check"],
            version=kwargs["expected_version"] + 1,
        )
        return True


def _job(payload):
    return ClaimedJob(
        id="20000000-0000-4000-8000-000000000001",
        kind="resume_tailor",
        payload=payload,
        attempts=1,
        max_attempts=3,
        user_id=USER_ID,
    )


def test_resume_worker_drafts_from_approved_plan_without_leaking_jd():
    repo = FakeRepository()
    sink = MemoryUsageSink()
    workflow = ResumeTailorWorkflow(MockLLMProvider(), usage_sink=sink, max_repair_attempts=0)
    processor = ResumeTailorProcessor(repo, workflow)
    result = processor.process(
        _job({"tailored_resume_id": RESUME_ID, "user_id": USER_ID})
    )
    assert result == {
        "tailored_resume_id": RESUME_ID,
        "fact_check_status": "passed",
        "red_findings": 0,
        "yellow_findings": 0,
    }
    assert "SQL" not in json.dumps(result)
    assert repo.updated is not None
    assert repo.updated["fact_check"]["status"] == "passed"
    assert [r.operation for r in sink.records] == ["resume_draft"]
    assert sink.records[0].queue_job_id == "20000000-0000-4000-8000-000000000001"


def test_resume_worker_rejects_invalid_payload_and_unapproved_plan():
    repo = FakeRepository()
    workflow = ResumeTailorWorkflow(MockLLMProvider(), usage_sink=MemoryUsageSink())
    processor = ResumeTailorProcessor(repo, workflow)
    with pytest.raises(ResumeJobError) as exc:
        processor.process(_job({"tailored_resume_id": "bad", "user_id": USER_ID}))
    assert exc.value.code == "invalid_payload"
    assert exc.value.retryable is False

    repo.resume["plan_approved_at"] = None
    with pytest.raises(ResumeJobError) as exc:
        processor.process(_job({"tailored_resume_id": RESUME_ID, "user_id": USER_ID}))
    assert exc.value.code == "invalid_state"


def test_golden_factuality_eval_passes_for_seeded_profile_and_job():
    from loker_ai.resume_eval import evaluate_golden, main

    seed = json.loads((FIXTURES / "resume_studio_seed.json").read_text(encoding="utf-8"))
    golden = json.loads((FIXTURES / "resume_studio_golden.json").read_text(encoding="utf-8"))
    result = evaluate_golden(seed, golden)
    assert result["ok"] is True
    assert result["failures"] == []
    assert result["fact_check"]["status"] == "passed"
    assert result["bullet_fact_ids"] == golden["expected_bullet_fact_ids"]
    assert result["usage_records"] == 2
    assert main(
        [str(FIXTURES / "resume_studio_seed.json"), str(FIXTURES / "resume_studio_golden.json")]
    ) == 0
