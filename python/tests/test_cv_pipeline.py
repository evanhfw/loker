import hashlib
import json
import time
from pathlib import Path

import pytest
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from loker_ai.cv_alerts import DeadLetterAlerter
from loker_ai.cv_parser import FileTooLargeError
from loker_ai.cv_processor import CVParseProcessor, CVProcessorConfig
from loker_ai.cv_storage import (
    StorageNotFoundError,
    StorageUnavailableError,
)
from loker_ai.metrics import Metrics
from loker_ai.queue import ClaimedJob, JobFailResult, retry_backoff_seconds
from loker_ai.telemetry import setup_telemetry
from loker_ai.worker import Worker

FIXTURES = Path(__file__).parent / "fixtures"
USER_ID = "11111111-1111-4111-8111-111111111111"
CV_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


def _sample_lines() -> list[str]:
    return (FIXTURES / "cv_sample.txt").read_text(encoding="utf-8").splitlines()


def _make_pdf(lines: list[str], comment: str = "") -> bytes:
    def esc(value: str) -> str:
        return value.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    ops = ["BT", "/F1 12 Tf", "72 720 Td", "14 TL"]
    for line in lines:
        if line:
            ops.append(f"({esc(line)}) Tj T*")
        else:
            ops.append("T*")
    ops.append("ET")
    content = "\n".join(ops).encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>"
        ),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length "
        + str(len(content)).encode()
        + b" >>\nstream\n"
        + content
        + b"\nendstream",
    ]
    out = bytearray(f"%PDF-1.4\n% {comment}\n".encode() if comment else b"%PDF-1.4\n")
    offsets = [0]
    for index, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out.extend(f"{index} 0 obj\n".encode())
        out.extend(obj)
        out.extend(b"\nendobj\n")
    xref = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n".encode())
    out.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        out.extend(f"{offset:010d} 00000 n \n".encode())
    out.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return bytes(out)


def _sample_pdf() -> bytes:
    return _make_pdf(_sample_lines())


def _doc(
    *,
    cv_id: str = CV_ID,
    object_key: str | None = "cvs/user/cv.pdf",
    sha256: str | None = None,
    status: str = "uploaded",
    size_bytes: int | None = None,
    mime_type: str = "application/pdf",
    parse_version: str | None = None,
    raw_deleted_at=None,
    deleted_at=None,
) -> dict:
    payload = _sample_pdf()
    return {
        "id": cv_id,
        "user_id": USER_ID,
        "file_name": "sample_cv.pdf",
        "mime_type": mime_type,
        "size_bytes": len(payload) if size_bytes is None else size_bytes,
        "sha256": hashlib.sha256(payload).hexdigest() if sha256 is None else sha256,
        "r2_object_key": object_key,
        "status": status,
        "parse_error": None,
        "parse_version": parse_version,
        "parsed_at": None,
        "raw_deleted_at": raw_deleted_at,
        "deleted_at": deleted_at,
        "include_in_ai_memory": True,
    }


class FakeRepository:
    def __init__(self):
        self.docs: dict[str, dict] = {}
        self.proposals: dict[str, dict] = {}
        self.mark_failed_calls: list[tuple[str, str]] = []
        self.fact_bank_items: dict[str, dict] = {}

    def get_cv_document(self, cv_id: str):
        doc = self.docs.get(cv_id)
        return dict(doc) if doc is not None else None

    def mark_parsing(self, cv_id: str) -> None:
        doc = self.docs.get(cv_id)
        if doc and doc["deleted_at"] is None and doc["status"] not in {"parsed", "deleted"}:
            doc["status"] = "parsing"
            doc["parse_error"] = None

    def mark_parsed(self, cv_id: str, parser_version: str) -> None:
        doc = self.docs.get(cv_id)
        if doc and doc["deleted_at"] is None and doc["status"] != "deleted":
            doc["status"] = "parsed"
            doc["parse_error"] = None
            doc["parsed_at"] = time.time()
            doc["parse_version"] = parser_version

    def mark_failed(self, cv_id: str, error_code: str) -> None:
        self.mark_failed_calls.append((cv_id, error_code))
        doc = self.docs.get(cv_id)
        if doc and doc["deleted_at"] is None and doc["status"] != "deleted":
            doc["status"] = "failed"
            doc["parse_error"] = error_code

    def clear_raw_object(self, cv_id: str) -> None:
        doc = self.docs.get(cv_id)
        if doc:
            doc["r2_object_key"] = None
            doc["raw_deleted_at"] = time.time()

    def insert_proposals(
        self,
        *,
        user_id: str,
        source_cv_id: str,
        cv_sha256: str,
        parser_version: str,
        candidates: list[dict[str, object]],
    ) -> int:
        inserted = 0
        for candidate in candidates:
            cid = str(candidate["id"])
            if cid in self.proposals:
                continue
            self.proposals[cid] = {
                **candidate,
                "user_id": user_id,
                "source_cv_id": source_cv_id,
                "cv_sha256": cv_sha256,
                "parser_version": parser_version,
                "status": "pending",
            }
            inserted += 1
        return inserted

    def count_proposals_by_hash(
        self,
        *,
        user_id: str,
        cv_sha256: str,
        parser_version: str,
    ) -> int:
        return sum(
            1
            for proposal in self.proposals.values()
            if proposal["user_id"] == user_id
            and proposal["cv_sha256"] == cv_sha256
            and proposal["parser_version"] == parser_version
        )


class FakeStorage:
    def __init__(self):
        self.objects: dict[str, bytes] = {}
        self.fetch_calls = 0
        self.deleted: list[str] = []
        self.fail_fetch: Exception | None = None
        self.fail_delete: Exception | None = None

    def fetch(self, key: str, *, max_bytes: int = 2 * 1024 * 1024) -> bytes:
        self.fetch_calls += 1
        if self.fail_fetch is not None:
            raise self.fail_fetch
        if key not in self.objects:
            raise StorageNotFoundError()
        data = self.objects[key]
        if len(data) > max_bytes:
            raise FileTooLargeError()
        return data

    def delete(self, key: str) -> None:
        if self.fail_delete is not None:
            raise self.fail_delete
        self.deleted.append(key)
        self.objects.pop(key, None)


class FakeQueue:
    configured = True

    def __init__(self, *, retry_base_seconds: float = 30.0, retry_max_seconds: float = 3600.0):
        self.jobs: dict[str, dict] = {}
        self.retry_base_seconds = retry_base_seconds
        self.retry_max_seconds = retry_max_seconds
        self.claims = 0

    def add(self, job_id: str, payload: dict, *, max_attempts: int = 3) -> None:
        self.jobs[job_id] = {
            "id": job_id,
            "kind": "cv_parse",
            "payload": payload,
            "status": "queued",
            "attempts": 0,
            "max_attempts": max_attempts,
            "available_at": 0.0,
            "locked_by": None,
            "created_at": time.time(),
            "result": None,
            "last_error": None,
            "finished_at": None,
            "lease_expires_at": None,
        }

    def claim(self, worker_id: str) -> ClaimedJob | None:
        now = time.time()
        for job in self.jobs.values():
            if job["status"] != "queued" or job["available_at"] > now:
                continue
            job["status"] = "running"
            job["attempts"] += 1
            job["locked_by"] = worker_id
            job["lease_expires_at"] = now + 300
            self.claims += 1
            return ClaimedJob(
                id=job["id"],
                kind=job["kind"],
                payload=job["payload"],
                attempts=job["attempts"],
                max_attempts=job["max_attempts"],
                user_id=None,
                created_at=None,
                queue_wait_seconds=max(now - job["created_at"], 0.0),
            )
        return None

    def finish(self, job_id: str, worker_id: str, result: dict) -> bool:
        job = self.jobs.get(job_id)
        if not job or job["status"] != "running" or job["locked_by"] != worker_id:
            return False
        job.update(
            status="done",
            result=result,
            last_error=None,
            locked_by=None,
            finished_at=time.time(),
        )
        return True

    def fail(
        self,
        job_id: str,
        worker_id: str,
        error_code: str,
        *,
        retryable: bool = True,
    ) -> JobFailResult | None:
        job = self.jobs.get(job_id)
        if not job or job["status"] != "running" or job["locked_by"] != worker_id:
            return None
        job["last_error"] = error_code
        job["locked_by"] = None
        if not retryable or job["attempts"] >= job["max_attempts"]:
            job["status"] = "dead"
            job["finished_at"] = time.time()
        else:
            job["status"] = "queued"
            job["available_at"] = time.time() + retry_backoff_seconds(
                job["attempts"], self.retry_base_seconds, self.retry_max_seconds
            )
        return JobFailResult(job["status"], job["attempts"], job["max_attempts"])

    def recover_expired(self) -> list[dict]:
        now = time.time()
        recovered = []
        for job in self.jobs.values():
            if job["status"] != "running":
                continue
            if job["lease_expires_at"] is None or job["lease_expires_at"] >= now:
                continue
            if job["attempts"] >= job["max_attempts"]:
                job["status"] = "dead"
                job["finished_at"] = now
                job["last_error"] = job["last_error"] or "lease_expired"
            else:
                job["status"] = "queued"
                job["available_at"] = 0.0
                job["last_error"] = job["last_error"] or "lease_expired"
            job["locked_by"] = None
            job["lease_expires_at"] = None
            recovered.append(
                {
                    "id": job["id"],
                    "kind": job["kind"],
                    "payload": job["payload"],
                    "attempts": job["attempts"],
                    "max_attempts": job["max_attempts"],
                    "status": job["status"],
                }
            )
        return recovered


def _make_worker(
    repo: FakeRepository,
    storage: FakeStorage,
    queue: FakeQueue,
    *,
    parser_version: str = "rules-v1",
    delete_raw: bool = True,
    max_jobs: int = 10,
):
    exporter = InMemorySpanExporter()
    state = setup_telemetry(
        "loker-worker",
        {"APP_ENV": "staging", "APP_VERSION": "test"},
        span_exporter=exporter,
        set_global=False,
    )
    metrics = Metrics("loker-worker", "staging", "test")
    processor = CVParseProcessor(
        repo,
        storage,
        tracer=state.tracer,
        config=CVProcessorConfig(
            parser_version=parser_version,
            delete_raw_after_parse=delete_raw,
        ),
    )
    alerts: list[dict] = []
    worker = Worker(
        state,
        metrics,
        None,
        interval_seconds=0.1,
        queue_store=queue,
        job_processor=processor,
        alerter=lambda **kwargs: alerts.append(kwargs),
        max_jobs_per_tick=max_jobs,
        worker_id="test-worker",
    )
    return worker, metrics, exporter, alerts, state


def _setup_success(tmp_env=None):
    repo = FakeRepository()
    repo.docs[CV_ID] = _doc()
    storage = FakeStorage()
    storage.objects["cvs/user/cv.pdf"] = _sample_pdf()
    queue = FakeQueue()
    queue.add("job-1", {"cv_document_id": CV_ID})
    worker, metrics, exporter, alerts, state = _make_worker(repo, storage, queue)
    return repo, storage, queue, worker, metrics, exporter, alerts, state


def test_cv_upload_pipeline_success_pending_proposals_and_privacy(capsys):
    repo, storage, queue, worker, metrics, exporter, alerts, state = _setup_success()
    worker.tick()

    job = queue.jobs["job-1"]
    assert job["status"] == "done"
    assert job["result"] == {
        "cv_document_id": CV_ID,
        "duplicate": False,
        "candidates": 11,
        "proposals_created": 11,
        "parser_version": "rules-v1",
        "raw_deleted": True,
    }
    doc = repo.docs[CV_ID]
    assert doc["status"] == "parsed"
    assert doc["parse_version"] == "rules-v1"
    assert doc["r2_object_key"] is None
    assert doc["raw_deleted_at"] is not None
    assert storage.deleted == ["cvs/user/cv.pdf"]
    assert storage.fetch_calls == 1
    assert len(repo.proposals) == 11
    assert {proposal["kind"] for proposal in repo.proposals.values()} == {
        "summary",
        "skill",
        "experience",
        "education",
        "certification",
        "achievement",
    }
    assert all(proposal["status"] == "pending" for proposal in repo.proposals.values())
    assert repo.fact_bank_items == {}
    assert alerts == []

    metric_text = metrics.render().decode()
    assert 'loker_cv_parse_total{env="staging",service="loker-worker",status="success"} 1.0' in metric_text
    assert (
        'loker_worker_jobs_total{env="staging",job_kind="cv_parse",service="loker-worker",status="success"} 1.0'
        in metric_text
    )
    assert "loker_worker_queue_wait_seconds" in metric_text

    spans = exporter.get_finished_spans()
    names = [span.name for span in spans]
    assert "worker.poll" in names
    assert "job.process" in names
    assert "cv.fetch" in names
    assert "cv.extract" in names
    assert "cv.proposals" in names
    assert "cv.raw_delete" in names
    job_span_attrs = dict(next(s for s in spans if s.name == "job.process").attributes or {})
    assert job_span_attrs["loker.job.status"] == "success"
    assert job_span_attrs["loker.cv.proposals_created"] == 11
    assert "payload" not in job_span_attrs
    assert "source_snippet" not in job_span_attrs

    captured = capsys.readouterr().out
    for forbidden in (
        "ayu@example.invalid",
        "+62 812-3456-7890",
        "Backend engineer with 5 years",
        "%PDF-",
        "Example Corp",
    ):
        assert forbidden not in captured
        assert forbidden not in metric_text
        for span in spans:
            assert forbidden not in json.dumps(dict(span.attributes or {}), default=str)
    entries = [json.loads(line) for line in captured.splitlines() if line.strip().startswith("{")]
    processed = [entry for entry in entries if entry.get("msg") == "job processed"]
    assert processed and processed[0]["proposal_count"] == 11
    assert processed[0]["job_id"] == "job-1"
    state.shutdown()


def test_cv_idempotency_same_job_reupload_and_preserves_reviewed_proposals(tmp_path):
    repo, storage, queue, worker, metrics, exporter, alerts, state = _setup_success()
    worker.tick()
    first_count = len(repo.proposals)
    first_fetches = storage.fetch_calls

    # Re-running the same CV document/job is a no-op duplicate.
    queue.add("job-2", {"cv_document_id": CV_ID})
    worker.tick()
    assert queue.jobs["job-2"]["status"] == "done"
    assert queue.jobs["job-2"]["result"]["duplicate"] is True
    assert queue.jobs["job-2"]["result"]["proposals_created"] == 0
    assert len(repo.proposals) == first_count
    assert storage.fetch_calls == first_fetches

    # Simulate a Go API approval; re-processing the same CV bytes must not
    # overwrite approved/rejected proposals or touch fact_bank_item.
    approved_id = sorted(repo.proposals)[0]
    repo.proposals[approved_id]["status"] = "approved"

    second_cv = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
    second_pdf = _sample_pdf() + b"\n% identical facts, different bytes\n"
    sha = hashlib.sha256(second_pdf).hexdigest()
    repo.docs[second_cv] = _doc(
        cv_id=second_cv,
        object_key="cvs/user/cv2.pdf",
        sha256=sha,
        size_bytes=len(second_pdf),
    )
    storage.objects["cvs/user/cv2.pdf"] = second_pdf
    queue.add("job-3", {"cv_document_id": second_cv, "r2_object_key": "cvs/user/cv2.pdf"})
    worker.tick()

    assert queue.jobs["job-3"]["status"] == "done"
    assert queue.jobs["job-3"]["result"]["proposals_created"] == 0
    assert len(repo.proposals) == first_count
    assert repo.proposals[approved_id]["status"] == "approved"
    assert repo.fact_bank_items == {}
    assert repo.docs[second_cv]["status"] == "parsed"
    assert repo.docs[second_cv]["r2_object_key"] is None
    assert "cvs/user/cv2.pdf" in storage.deleted
    assert alerts == []
    state.shutdown()


def test_retry_with_backoff_then_dead_letter_and_alert(capsys):
    repo = FakeRepository()
    repo.docs[CV_ID] = _doc()
    storage = FakeStorage()
    storage.objects["cvs/user/cv.pdf"] = _sample_pdf()
    storage.fail_fetch = StorageUnavailableError()
    queue = FakeQueue(retry_base_seconds=30.0, retry_max_seconds=3600.0)
    queue.add("job-retry", {"cv_document_id": CV_ID}, max_attempts=2)
    worker, metrics, exporter, alerts, state = _make_worker(repo, storage, queue)

    before = time.time()
    worker.tick()
    job = queue.jobs["job-retry"]
    assert job["status"] == "queued"
    assert job["attempts"] == 1
    assert job["last_error"] == "storage_unavailable"
    assert job["available_at"] >= before + 25
    assert repo.docs[CV_ID]["status"] == "parsing"
    assert alerts == []
    assert 'status="failure"' in metrics.render().decode()

    # Not yet due, so a second worker tick does not claim it again.
    worker.tick()
    assert job["attempts"] == 1

    # Fast-forward availability and exhaust attempts.
    job["available_at"] = 0.0
    worker.tick()
    assert job["status"] == "dead"
    assert job["attempts"] == 2
    assert job["finished_at"] is not None
    assert repo.docs[CV_ID]["status"] == "failed"
    assert repo.docs[CV_ID]["parse_error"] == "storage_unavailable"
    assert alerts == [
        {
            "job_id": "job-retry",
            "job_kind": "cv_parse",
            "attempts": 2,
            "error_code": "storage_unavailable",
        }
    ]
    metric_text = metrics.render().decode()
    assert 'loker_worker_dead_letters_total{env="staging",job_kind="cv_parse",service="loker-worker"} 1.0' in metric_text
    captured = capsys.readouterr().out
    entries = [json.loads(line) for line in captured.splitlines() if line.strip().startswith("{")]
    dead_logs = [entry for entry in entries if entry.get("msg") == "job dead-lettered"]
    assert dead_logs
    assert dead_logs[0]["job_id"] == "job-retry"
    assert dead_logs[0]["error_type"] == "storage_unavailable"
    assert "payload" not in dead_logs[0]
    state.shutdown()


def test_retry_backoff_policy():
    assert retry_backoff_seconds(1, 30, 3600) == 30
    assert retry_backoff_seconds(2, 30, 3600) == 60
    assert retry_backoff_seconds(3, 30, 3600) == 120
    assert retry_backoff_seconds(10, 30, 500) == 500
    assert retry_backoff_seconds(1, 0, 500) == 0


@pytest.mark.parametrize(
    ("case", "doc_overrides", "storage_object", "expected_code"),
    [
        ("oversized_metadata", {"size_bytes": 2 * 1024 * 1024 + 1}, None, "file_too_large"),
        ("missing_key", {"object_key": None}, None, "missing_object_key"),
        ("corrupted_pdf", {}, b"%PDF-1.4\nbroken", "corrupted_file"),
        ("unsupported_mime", {"mime_type": "image/png"}, None, "unsupported_file"),
    ],
)
def test_permanent_file_errors_fail_fast_clear_dead_letter(
    case, doc_overrides, storage_object, expected_code
):
    repo = FakeRepository()
    storage = FakeStorage()
    if storage_object is not None:
        storage.objects["cvs/user/cv.pdf"] = storage_object
        doc_overrides = {
            **doc_overrides,
            "sha256": hashlib.sha256(storage_object).hexdigest(),
            "size_bytes": len(storage_object),
        }
    else:
        storage.objects["cvs/user/cv.pdf"] = _sample_pdf()
    repo.docs[CV_ID] = _doc(**doc_overrides)
    queue = FakeQueue()
    queue.add(f"job-{case}", {"cv_document_id": CV_ID}, max_attempts=3)
    worker, metrics, exporter, alerts, state = _make_worker(repo, storage, queue)

    worker.tick()
    job = queue.jobs[f"job-{case}"]
    assert job["status"] == "dead"
    assert job["attempts"] == 1
    assert job["last_error"] == expected_code
    assert repo.docs[CV_ID]["status"] == "failed"
    assert repo.docs[CV_ID]["parse_error"] == expected_code
    assert repo.proposals == {}
    assert alerts and alerts[0]["error_code"] == expected_code
    assert 'status="failure"' in metrics.render().decode()
    state.shutdown()


def test_encrypted_pdf_fails_clearly(monkeypatch):
    from pypdf import PdfReader, PdfWriter

    pdf = _sample_pdf()
    reader = PdfReader(__import__("io").BytesIO(pdf))
    writer = PdfWriter()
    writer.append_pages_from_reader(reader)
    writer.encrypt("secret")
    out = __import__("io").BytesIO()
    writer.write(out)
    encrypted = out.getvalue()

    repo = FakeRepository()
    repo.docs[CV_ID] = _doc(sha256=hashlib.sha256(encrypted).hexdigest(), size_bytes=len(encrypted))
    storage = FakeStorage()
    storage.objects["cvs/user/cv.pdf"] = encrypted
    queue = FakeQueue()
    queue.add("job-encrypted", {"cv_document_id": CV_ID})
    worker, metrics, exporter, alerts, state = _make_worker(repo, storage, queue)

    worker.tick()
    job = queue.jobs["job-encrypted"]
    assert job["status"] == "dead"
    assert job["last_error"] == "encrypted_file"
    assert repo.docs[CV_ID]["parse_error"] == "encrypted_file"
    assert alerts[0]["error_code"] == "encrypted_file"
    state.shutdown()


def test_worker_recovers_expired_lease_and_dead_letters_lease_expiry():
    repo = FakeRepository()
    repo.docs[CV_ID] = _doc(status="parsing")
    storage = FakeStorage()
    storage.objects["cvs/user/cv.pdf"] = _sample_pdf()
    queue = FakeQueue()
    queue.jobs["job-expired"] = {
        "id": "job-expired",
        "kind": "cv_parse",
        "payload": {"cv_document_id": CV_ID},
        "status": "running",
        "attempts": 1,
        "max_attempts": 3,
        "available_at": 0.0,
        "locked_by": "crashed-worker",
        "created_at": time.time() - 10,
        "result": None,
        "last_error": None,
        "finished_at": None,
        "lease_expires_at": time.time() - 5,
    }
    worker, metrics, exporter, alerts, state = _make_worker(repo, storage, queue)
    worker.tick()
    job = queue.jobs["job-expired"]
    assert job["status"] == "done"
    assert job["attempts"] == 2
    assert repo.docs[CV_ID]["status"] == "parsed"
    assert len(repo.proposals) == 11
    assert alerts == []

    # A dead-expired lease is dead-lettered and alerts without calling R2.
    repo.docs[CV_ID]["status"] = "parsing"
    queue.jobs["job-expired-dead"] = {
        "id": "job-expired-dead",
        "kind": "cv_parse",
        "payload": {"cv_document_id": CV_ID},
        "status": "running",
        "attempts": 3,
        "max_attempts": 3,
        "available_at": 0.0,
        "locked_by": "crashed-worker",
        "created_at": time.time() - 10,
        "result": None,
        "last_error": None,
        "finished_at": None,
        "lease_expires_at": time.time() - 5,
    }
    worker.tick()
    dead = queue.jobs["job-expired-dead"]
    assert dead["status"] == "dead"
    assert dead["last_error"] == "lease_expired"
    assert repo.docs[CV_ID]["status"] == "failed"
    assert repo.docs[CV_ID]["parse_error"] == "lease_expired"
    assert alerts == [
        {
            "job_id": "job-expired-dead",
            "job_kind": "cv_parse",
            "attempts": 3,
            "error_code": "lease_expired",
        }
    ]
    state.shutdown()


def test_retention_policy_can_keep_raw_cv_when_disabled():
    repo = FakeRepository()
    repo.docs[CV_ID] = _doc()
    storage = FakeStorage()
    storage.objects["cvs/user/cv.pdf"] = _sample_pdf()
    queue = FakeQueue()
    queue.add("job-keep", {"cv_document_id": CV_ID})
    worker, metrics, exporter, alerts, state = _make_worker(
        repo, storage, queue, delete_raw=False
    )
    worker.tick()
    assert queue.jobs["job-keep"]["status"] == "done"
    assert queue.jobs["job-keep"]["result"]["raw_deleted"] is False
    assert repo.docs[CV_ID]["r2_object_key"] == "cvs/user/cv.pdf"
    assert storage.deleted == []
    state.shutdown()


def test_unknown_job_kind_dead_letters_without_processor_work():
    repo = FakeRepository()
    storage = FakeStorage()
    queue = FakeQueue()
    queue.jobs["job-unknown"] = {
        "id": "job-unknown",
        "kind": "other_job",
        "payload": {},
        "status": "queued",
        "attempts": 0,
        "max_attempts": 3,
        "available_at": 0.0,
        "locked_by": None,
        "created_at": time.time(),
        "result": None,
        "last_error": None,
        "finished_at": None,
        "lease_expires_at": None,
    }
    worker, metrics, exporter, alerts, state = _make_worker(repo, storage, queue)
    worker.tick()
    assert queue.jobs["job-unknown"]["status"] == "dead"
    assert queue.jobs["job-unknown"]["last_error"] == "unsupported_job_kind"
    assert alerts[0]["error_code"] == "unsupported_job_kind"
    state.shutdown()


def test_dead_letter_webhook_alert_is_safe_and_failures_do_not_crash():
    import httpx

    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(500)

    alerter = DeadLetterAlerter(
        webhook_url="https://alerts.example.invalid/hook",
        transport=httpx.MockTransport(handler),
    )
    alerter(
        job_id="job-9",
        job_kind="cv_parse",
        attempts=3,
        error_code="storage_unavailable",
    )
    alerter.close()
    assert len(seen) == 1
    body = json.loads(seen[0].content)
    assert body == {
        "event": "dead_letter",
        "service": "loker-worker",
        "env": "development",
        "job_id": "job-9",
        "job_kind": "cv_parse",
        "attempts": 3,
        "error_code": "storage_unavailable",
    }
    assert "payload" not in body


