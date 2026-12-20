"""CV parse job processor: R2 bytes -> sanitized text -> pending proposals."""

from __future__ import annotations

import hashlib
import time
import uuid
from dataclasses import dataclass

from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode

from .config import cv_delete_raw_after_parse, cv_parser_version
from .cv_parser import (
    MAX_CV_BYTES,
    CVParseError,
    extract_text,
    generate_fact_candidates,
)
from .cv_storage import CVStorageError, ObjectStorage
from .cv_repository import CVRepository
from .queue import ClaimedJob

# Errors that mean the stored CV document itself could not be parsed or stored.
_CV_FAILURE_CODES = {
    "file_too_large",
    "unsupported_file",
    "corrupted_file",
    "encrypted_file",
    "empty_document",
    "missing_object_key",
    "hash_mismatch",
    "object_not_found",
    "storage_access_denied",
    "storage_unconfigured",
    "storage_unavailable",
    "database_unavailable",
    "parse_failed",
    "pdf_support_unavailable",
    "lease_expired",
}


CV_PARSE_JOB_KINDS = {"cv_parse", "parse_cv", "cv.parse"}


class CVJobError(Exception):
    """Classified job failure with safe code and retryability."""

    def __init__(self, code: str, *, retryable: bool = False):
        self.code = code
        self.retryable = retryable
        super().__init__(code)


@dataclass(frozen=True)
class CVProcessorConfig:
    parser_version: str = "rules-v1"
    delete_raw_after_parse: bool = True
    max_bytes: int = MAX_CV_BYTES

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> CVProcessorConfig:
        return cls(
            parser_version=cv_parser_version(env),
            delete_raw_after_parse=cv_delete_raw_after_parse(env),
        )


def extract_cv_document_id(payload: dict[str, object]) -> str | None:
    raw = payload.get("cv_document_id") or payload.get("cv_id")
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        return str(uuid.UUID(raw.strip()))
    except ValueError:
        return None


def _valid_sha(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    candidate = value.strip().lower()
    if len(candidate) == 64 and all(ch in "0123456789abcdef" for ch in candidate):
        return candidate
    return None


class CVParseProcessor:
    """Processes one cv_parse queue job without auto-approving facts."""

    def __init__(
        self,
        repository: CVRepository,
        storage: ObjectStorage,
        *,
        tracer: trace.Tracer | None = None,
        config: CVProcessorConfig | None = None,
    ):
        self.repository = repository
        self.storage = storage
        self.tracer = tracer or trace.get_tracer("loker_ai.cv")
        self.config = config or CVProcessorConfig()

    def _mark_failed(self, cv_id: str, code: str) -> None:
        if code not in _CV_FAILURE_CODES:
            return
        try:
            self.repository.mark_failed(cv_id, code)
        except Exception:  # noqa: BLE001 - preserve primary failure diagnosis
            pass

    def _delete_raw_if_configured(self, cv_id: str, object_key: str | None) -> bool:
        if not self.config.delete_raw_after_parse or not object_key:
            return False
        with self.tracer.start_as_current_span("cv.raw_delete") as span:
            try:
                self.storage.delete(object_key)
            except CVStorageError as exc:
                span.set_attribute("error.type", type(exc).__name__)
                span.set_status(Status(StatusCode.ERROR))
                raise CVJobError("raw_delete_failed", retryable=exc.retryable) from exc
            except Exception as exc:  # noqa: BLE001
                span.set_attribute("error.type", type(exc).__name__)
                span.set_status(Status(StatusCode.ERROR))
                raise CVJobError("raw_delete_failed", retryable=True) from exc
            try:
                self.repository.clear_raw_object(cv_id)
            except Exception as exc:  # noqa: BLE001
                span.set_attribute("error.type", type(exc).__name__)
                span.set_status(Status(StatusCode.ERROR))
                raise CVJobError("raw_delete_failed", retryable=True) from exc
        return True

    def process(self, job: ClaimedJob) -> dict[str, object]:
        cv_id = extract_cv_document_id(job.payload)
        if cv_id is None:
            raise CVJobError("invalid_payload", retryable=False)
        try:
            doc = self.repository.get_cv_document(cv_id)
        except Exception as exc:  # noqa: BLE001 - DB outage should retry
            raise CVJobError("database_unavailable", retryable=True) from exc
        if doc is None:
            raise CVJobError("cv_not_found", retryable=False)
        if doc.get("deleted_at") is not None or doc.get("status") == "deleted":
            return {"cv_document_id": cv_id, "duplicate": True, "skipped": "cv_deleted"}

        user_id = str(doc.get("user_id") or "")
        if not user_id:
            raise CVJobError("invalid_metadata", retryable=False)
        object_key = doc.get("r2_object_key") or job.payload.get("r2_object_key")
        if object_key is None:
            object_key = job.payload.get("object_key")
        object_key = str(object_key).strip() if object_key is not None else ""
        raw_sha_value = doc.get("sha256")
        raw_doc_sha = raw_sha_value.strip().lower() if isinstance(raw_sha_value, str) else ""
        expected_sha = _valid_sha(raw_doc_sha)
        if raw_doc_sha and expected_sha is None:
            raise CVJobError("invalid_metadata", retryable=False)

        if doc.get("status") == "parsed" and str(doc.get("parse_version") or "") == (
            self.config.parser_version
        ):
            raw_deleted = False
            if (
                self.config.delete_raw_after_parse
                and object_key
                and doc.get("raw_deleted_at") is None
            ):
                raw_deleted = self._delete_raw_if_configured(cv_id, object_key)
            return {
                "cv_document_id": cv_id,
                "duplicate": True,
                "candidates": 0,
                "proposals_created": 0,
                "parser_version": self.config.parser_version,
                "raw_deleted": raw_deleted,
            }

        # Idempotency per user + CV content hash + parser version: a re-upload
        # of identical bytes does not re-create or overwrite existing proposals.
        if expected_sha and doc.get("status") != "parsed":
            try:
                existing = self.repository.count_proposals_by_hash(
                    user_id=user_id,
                    cv_sha256=expected_sha,
                    parser_version=self.config.parser_version,
                )
            except Exception as exc:  # noqa: BLE001
                raise CVJobError("database_unavailable", retryable=True) from exc
            if existing > 0:
                try:
                    self.repository.mark_parsed(cv_id, self.config.parser_version)
                except Exception as exc:  # noqa: BLE001
                    raise CVJobError("database_unavailable", retryable=True) from exc
                raw_deleted = self._delete_raw_if_configured(cv_id, object_key)
                return {
                    "cv_document_id": cv_id,
                    "duplicate": True,
                    "skipped": "already_processed",
                    "candidates": 0,
                    "proposals_created": 0,
                    "parser_version": self.config.parser_version,
                    "raw_deleted": raw_deleted,
                }

        size_bytes = doc.get("size_bytes")
        if isinstance(size_bytes, int) and size_bytes > self.config.max_bytes:
            self._mark_failed(cv_id, "file_too_large")
            raise CVJobError("file_too_large", retryable=False)
        if not object_key:
            self._mark_failed(cv_id, "missing_object_key")
            raise CVJobError("missing_object_key", retryable=False)

        try:
            self.repository.mark_parsing(cv_id)
        except Exception as exc:  # noqa: BLE001
            raise CVJobError("database_unavailable", retryable=True) from exc

        with self.tracer.start_as_current_span("cv.fetch") as span:
            started = time.perf_counter()
            try:
                data = self.storage.fetch(object_key, max_bytes=self.config.max_bytes)
            except CVParseError as exc:
                span.set_attribute("error.type", type(exc).__name__)
                span.set_status(Status(StatusCode.ERROR))
                self._mark_failed(cv_id, exc.code)
                raise CVJobError(exc.code, retryable=False) from exc
            except CVStorageError as exc:
                span.set_attribute("error.type", type(exc).__name__)
                span.set_status(Status(StatusCode.ERROR))
                if not exc.retryable:
                    self._mark_failed(cv_id, exc.code)
                raise CVJobError(exc.code, retryable=exc.retryable) from exc
            except Exception as exc:  # noqa: BLE001 - storage failures retry
                span.set_attribute("error.type", type(exc).__name__)
                span.set_status(Status(StatusCode.ERROR))
                raise CVJobError("storage_unavailable", retryable=True) from exc
            finally:
                span.set_attribute("loker.cv.fetch_seconds", time.perf_counter() - started)
            span.set_attribute("loker.cv.bytes", len(data))
            if len(data) > self.config.max_bytes:
                self._mark_failed(cv_id, "file_too_large")
                raise CVJobError("file_too_large", retryable=False)

        cv_sha256 = hashlib.sha256(data).hexdigest()
        if expected_sha and cv_sha256 != expected_sha:
            self._mark_failed(cv_id, "hash_mismatch")
            raise CVJobError("hash_mismatch", retryable=False)

        with self.tracer.start_as_current_span("cv.extract") as span:
            try:
                text = extract_text(data, str(doc.get("mime_type") or "") or None)
                candidates = generate_fact_candidates(
                    text,
                    user_id=user_id,
                    cv_sha256=cv_sha256,
                    parser_version=self.config.parser_version,
                )
            except CVParseError as exc:
                span.set_attribute("error.type", type(exc).__name__)
                span.set_status(Status(StatusCode.ERROR))
                self._mark_failed(cv_id, exc.code)
                raise CVJobError(exc.code, retryable=False) from exc
            span.set_attribute("loker.cv.candidates", len(candidates))

        with self.tracer.start_as_current_span("cv.proposals") as span:
            try:
                inserted = self.repository.insert_proposals(
                    user_id=user_id,
                    source_cv_id=cv_id,
                    cv_sha256=cv_sha256,
                    parser_version=self.config.parser_version,
                    candidates=candidates,
                )
            except Exception as exc:  # noqa: BLE001
                span.set_attribute("error.type", type(exc).__name__)
                span.set_status(Status(StatusCode.ERROR))
                raise CVJobError("database_unavailable", retryable=True) from exc
            span.set_attribute("loker.cv.proposals_created", inserted)
            span.set_attribute("loker.cv.candidates", len(candidates))
            try:
                self.repository.mark_parsed(cv_id, self.config.parser_version)
            except Exception as exc:  # noqa: BLE001
                span.set_attribute("error.type", type(exc).__name__)
                span.set_status(Status(StatusCode.ERROR))
                raise CVJobError("database_unavailable", retryable=True) from exc

        raw_deleted = self._delete_raw_if_configured(cv_id, object_key)
        return {
            "cv_document_id": cv_id,
            "duplicate": False,
            "candidates": len(candidates),
            "proposals_created": inserted,
            "parser_version": self.config.parser_version,
            "raw_deleted": raw_deleted,
        }

    def on_terminal_failure(self, job: ClaimedJob, error_code: str) -> None:
        """Mark CV failed only when a job dead-letters before a successful parse."""
        if error_code not in _CV_FAILURE_CODES:
            return
        cv_id = extract_cv_document_id(job.payload)
        if cv_id is None:
            return
        try:
            doc = self.repository.get_cv_document(cv_id)
            if doc is not None and doc.get("status") not in {"parsed", "deleted"}:
                self.repository.mark_failed(cv_id, error_code)
        except Exception:  # noqa: BLE001 - terminal alert path must not crash
            pass
