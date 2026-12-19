"""Batch job/profile embeddings via local OVMS on z6 with idempotent sync to sumo.

The sync runs on z6 where OVMS is local (``OVMS_ENDPOINT``, default
``http://127.0.0.1:18000``) and pushes vectors into the ``loker_vectors`` schema
of the app database on sumo-jkt via ``LOKER_VECTORS_DSN`` over a private
Tailscale/SSH path. Sumo web/API processes never call OVMS per request; they
read the local vectors in Postgres.

Canonical text is hashed with SHA-256. Rows whose stored ``(model,
model_version, dim, content_hash)`` already match are skipped, so reruns make
no extra embedding calls. Raw JD/profile text is never logged or stored in the
vectors schema.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from . import alerts

logger = logging.getLogger(__name__)

DEFAULT_OVMS_ENDPOINT = "http://127.0.0.1:18000"
DEFAULT_MODEL = "OpenVINO/Qwen3-Embedding-0.6B-int8-ov"
DEFAULT_MODEL_VERSION = "v1"
EMBEDDING_DIM = 1024
DEFAULT_BATCH_SIZE = 16
DEFAULT_TIMEOUT_SECONDS = 30.0
DEFAULT_MAX_RETRIES = 2
DEFAULT_BACKOFF_SECONDS = 0.5
EMBED_ADVISORY_KEY = 7391468

RequestFn = Callable[[str, str, dict[str, Any] | None, float], Any]


class EmbeddingError(RuntimeError):
    """Raised when OVMS cannot produce a valid 1024-dim embedding response."""

    def __init__(self, message: str, *, retryable: bool = True):
        super().__init__(message)
        self.retryable = retryable


def _collapse(value: Any) -> str:
    if value is None:
        return ""
    return " ".join(str(value).split())


def _text_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        items: list[Any] = [value]
    elif isinstance(value, (list, tuple, set)):
        items = list(value)
    else:
        items = [value]
    out: list[str] = []
    for item in items:
        text = _collapse(item)
        if text:
            out.append(text)
    return out


def _skills_text(value: Any) -> str:
    values = sorted({_collapse(item).lower() for item in _text_list(value) if _collapse(item)})
    return ", ".join(values)


def _unique_parts(parts: Sequence[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in parts:
        text = _collapse(raw)
        if not text:
            continue
        key = text.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(text)
    return out


def canonical_job_text(job: Mapping[str, Any]) -> str:
    """Canonical safe job text: ``title | role | skills | requirements``.

    ``requirements`` uses the safe public summary; raw JD text must never be
    passed here (``description`` is deliberately ignored if present).
    """
    title = _collapse(job.get("title"))
    role_parts = [
        _collapse(job.get("role_family")) or _collapse(job.get("role")),
        _collapse(job.get("level")),
    ]
    role = " ".join(part for part in role_parts if part)
    raw_skills = job.get("skill_tags") if job.get("skill_tags") is not None else job.get("skills")
    skills = _skills_text(raw_skills)
    requirements = _collapse(job.get("requirements") or job.get("summary"))
    return f"{title} | {role} | {skills} | {requirements}"


def canonical_profile_text(profile: Mapping[str, Any]) -> str:
    """Canonical profile text: ``target_role | skills | experience_summary``."""
    target = ", ".join(
        _unique_parts(
            [
                _collapse(profile.get("target_role") or profile.get("headline")),
                *_text_list(profile.get("role_families")),
                *_text_list(profile.get("preferred_functions")),
                _collapse(profile.get("preferred_level")),
            ]
        )
    )
    raw_skills = (
        list(_text_list(profile.get("profile_skills")))
        + list(_text_list(profile.get("preference_skills")))
    )
    if not raw_skills:
        raw_skills = list(_text_list(profile.get("skills")))
    skills = _skills_text(raw_skills)
    experience = _collapse(profile.get("experience_summary") or profile.get("summary"))
    if not any((target, skills, experience)):
        return ""
    return f"{target} | {skills} | {experience}"


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _http_request(
    method: str,
    url: str,
    payload: dict[str, Any] | None,
    timeout: float,
) -> Any:
    data = None
    if payload is not None:
        data = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        retryable = exc.code == 429 or 500 <= exc.code < 600
        raise EmbeddingError(f"OVMS HTTP {exc.code}", retryable=retryable) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise EmbeddingError(f"OVMS request failed: {type(exc).__name__}", retryable=True) from None
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise EmbeddingError("OVMS invalid JSON response", retryable=True) from None


class OVMSClient:
    """Minimal OpenAI-compatible client for the z6 OVMS embeddings endpoint."""

    def __init__(
        self,
        endpoint: str | None = None,
        model: str | None = None,
        model_version: str | None = None,
        *,
        dim: int = EMBEDDING_DIM,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        max_retries: int = DEFAULT_MAX_RETRIES,
        backoff: float = DEFAULT_BACKOFF_SECONDS,
        request: RequestFn | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        configured = endpoint or os.environ.get("OVMS_ENDPOINT") or DEFAULT_OVMS_ENDPOINT
        self.endpoint = configured.strip().rstrip("/")
        self.model = (model or os.environ.get("OVMS_MODEL") or DEFAULT_MODEL).strip()
        self.model_version = (
            model_version or os.environ.get("OVMS_MODEL_VERSION") or DEFAULT_MODEL_VERSION
        ).strip()
        self.dim = int(dim)
        self.timeout = max(float(timeout), 0.1)
        self.max_retries = max(int(max_retries), 0)
        self.backoff = max(float(backoff), 0.0)
        self._request = request or _http_request
        self._sleep = sleep

    def health(self) -> bool:
        try:
            response = self._request(
                "GET", f"{self.endpoint}/v1/models", None, min(self.timeout, 5.0)
            )
        except Exception:  # noqa: BLE001 - health check reports false on any failure
            return False
        return isinstance(response, dict)

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        inputs = list(texts)
        if not inputs:
            return []
        if any(not isinstance(text, str) or not text for text in inputs):
            raise ValueError("embedding inputs must be non-empty strings")
        payload = {"model": self.model, "input": inputs}
        url = f"{self.endpoint}/v1/embeddings"
        last_error: EmbeddingError | None = None
        for attempt in range(self.max_retries + 1):
            try:
                response = self._request("POST", url, payload, self.timeout)
                return self._parse_embeddings(response, len(inputs))
            except Exception as exc:  # noqa: BLE001 - normalized and retried below
                error = (
                    exc
                    if isinstance(exc, EmbeddingError)
                    else EmbeddingError(f"OVMS request failed: {type(exc).__name__}", retryable=True)
                )
                last_error = error
                if not error.retryable or attempt >= self.max_retries:
                    raise error from None
                if self.backoff > 0:
                    self._sleep(self.backoff * (2**attempt))
        raise last_error or EmbeddingError("OVMS embedding failed")

    def _parse_embeddings(self, response: Any, expected: int) -> list[list[float]]:
        if not isinstance(response, dict) or not isinstance(response.get("data"), list):
            raise EmbeddingError("OVMS response missing data", retryable=False)
        data = response["data"]
        if len(data) != expected:
            raise EmbeddingError("OVMS response count mismatch", retryable=False)
        vectors: list[list[float] | None] = [None] * expected
        for position, item in enumerate(data):
            if not isinstance(item, dict):
                raise EmbeddingError("OVMS response item invalid", retryable=False)
            index = item.get("index", position)
            if (
                not isinstance(index, int)
                or isinstance(index, bool)
                or index < 0
                or index >= expected
                or vectors[index] is not None
            ):
                raise EmbeddingError("OVMS response index invalid", retryable=False)
            raw = item.get("embedding")
            if not isinstance(raw, list) or len(raw) != self.dim:
                raise EmbeddingError("OVMS embedding dimension mismatch", retryable=False)
            parsed: list[float] = []
            for value in raw:
                try:
                    number = float(value)
                except (TypeError, ValueError):
                    raise EmbeddingError("OVMS embedding value invalid", retryable=False) from None
                if not math.isfinite(number):
                    raise EmbeddingError("OVMS embedding value invalid", retryable=False)
                parsed.append(number)
            vectors[index] = parsed
        if any(vector is None for vector in vectors):
            raise EmbeddingError("OVMS response missing embeddings", retryable=False)
        return [vector for vector in vectors if vector is not None]


def benchmark_ovms(
    client: OVMSClient,
    *,
    samples: int = 5,
    batch_size: int = 1,
) -> dict[str, Any]:
    """Run a health check plus synthetic sample embeddings; safe for logs."""
    total_samples = max(int(samples), 1)
    size = max(int(batch_size), 1)
    healthy = client.health()
    latencies_ms: list[float] = []
    failures = 0
    error_kinds: list[str] = []
    succeeded = 0
    remaining = total_samples
    batch_no = 0
    while remaining > 0:
        count = min(size, remaining)
        texts = [
            f"loker embedding benchmark sample {batch_no * size + i + 1}" for i in range(count)
        ]
        started = time.perf_counter()
        try:
            vectors = client.embed(texts)
            if len(vectors) != count:
                raise EmbeddingError("benchmark response count mismatch", retryable=False)
        except Exception as exc:  # noqa: BLE001 - benchmark records failure classes
            failures += count
            kind = type(exc).__name__
            if kind not in error_kinds:
                error_kinds.append(kind)
        else:
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            latencies_ms.append(elapsed_ms)
            succeeded += count
        remaining -= count
        batch_no += 1
    total_seconds = sum(latencies_ms) / 1000.0 if latencies_ms else 0.0
    avg_ms = sum(latencies_ms) / len(latencies_ms) if latencies_ms else 0.0
    return {
        "healthy": healthy,
        "model": client.model,
        "model_version": client.model_version,
        "dim": client.dim,
        "samples": total_samples,
        "batch_size": size,
        "succeeded": succeeded,
        "failures": failures,
        "error_kinds": error_kinds,
        "batches_ok": len(latencies_ms),
        "latency_ms": {
            "avg": round(avg_ms, 2),
            "min": round(min(latencies_ms), 2) if latencies_ms else None,
            "max": round(max(latencies_ms), 2) if latencies_ms else None,
        },
        "throughput_texts_per_sec": (
            round(succeeded / total_seconds, 2) if total_seconds > 0 else None
        ),
        "failure_behavior": (
            "retries retryable errors with backoff; failed sync keeps previous vectors "
            "and retries on the next scheduled run"
        ),
    }


def _row_value(row: Any, key: str, position: int) -> Any:
    if isinstance(row, Mapping):
        return row.get(key)
    return row[position]


def _chunks(items: Sequence[Any], size: int) -> list[Sequence[Any]]:
    return [items[i : i + size] for i in range(0, len(items), size)]


def _fetch_public_jobs(elt_conn) -> list[dict[str, Any]]:
    with elt_conn.cursor() as cur:
        cur.execute(
            """
            SELECT job_key, title, role_family, level, skill_tags, summary
            FROM gold.public_job
            WHERE verified
            ORDER BY job_key
            """
        )
        return [dict(row) for row in cur.fetchall()]


def _fetch_profiles(vectors_conn) -> list[dict[str, Any]]:
    with vectors_conn.cursor() as cur:
        cur.execute(
            """
            SELECT user_id, headline, summary, profile_skills, years_experience,
                   role_families, preferred_functions, preference_skills,
                   preferred_level, experience_summary
            FROM loker_vectors.profile_source
            ORDER BY user_id
            """
        )
        return [dict(row) for row in cur.fetchall()]


def _embedding_types(vectors_conn) -> dict[str, str]:
    types = {"job_embedding": "array", "profile_embedding": "array"}
    with vectors_conn.cursor() as cur:
        cur.execute(
            """
            SELECT table_name, udt_name
            FROM information_schema.columns
            WHERE table_schema = 'loker_vectors'
              AND table_name IN ('job_embedding', 'profile_embedding')
              AND column_name = 'embedding'
            """
        )
        for row in cur.fetchall():
            table_name = str(_row_value(row, "table_name", 0))
            udt_name = str(_row_value(row, "udt_name", 1))
            if table_name in types:
                types[table_name] = "vector" if udt_name == "vector" else "array"
    return types


def _load_job_state(vectors_conn) -> dict[int, tuple[str, str, int, str]]:
    out: dict[int, tuple[str, str, int, str]] = {}
    with vectors_conn.cursor() as cur:
        cur.execute(
            """
            SELECT job_key, model, model_version, dim, content_hash
            FROM loker_vectors.job_embedding
            """
        )
        for row in cur.fetchall():
            key = int(_row_value(row, "job_key", 0))
            out[key] = (
                str(_row_value(row, "model", 1)),
                str(_row_value(row, "model_version", 2)),
                int(_row_value(row, "dim", 3)),
                str(_row_value(row, "content_hash", 4)),
            )
    return out


def _load_profile_state(vectors_conn) -> dict[str, tuple[str, str, int, str]]:
    out: dict[str, tuple[str, str, int, str]] = {}
    with vectors_conn.cursor() as cur:
        cur.execute(
            """
            SELECT user_id, model, model_version, dim, content_hash
            FROM loker_vectors.profile_embedding
            """
        )
        for row in cur.fetchall():
            key = str(_row_value(row, "user_id", 0))
            out[key] = (
                str(_row_value(row, "model", 1)),
                str(_row_value(row, "model_version", 2)),
                int(_row_value(row, "dim", 3)),
                str(_row_value(row, "content_hash", 4)),
            )
    return out


def _vector_literal(values: Sequence[float], storage: str) -> str:
    text = ",".join(repr(float(value)) for value in values)
    if storage == "vector":
        return f"[{text}]"
    return "{" + text + "}"


JOB_UPSERT_SQL = """
INSERT INTO loker_vectors.job_embedding
  (job_key, model, model_version, dim, content_hash, embedding, embedded_at, updated_at)
VALUES (%s, %s, %s, %s, %s, %s::{cast}, now(), now())
ON CONFLICT (job_key) DO UPDATE SET
  model = EXCLUDED.model,
  model_version = EXCLUDED.model_version,
  dim = EXCLUDED.dim,
  content_hash = EXCLUDED.content_hash,
  embedding = EXCLUDED.embedding,
  embedded_at = now(),
  updated_at = now()
"""

PROFILE_UPSERT_SQL = """
INSERT INTO loker_vectors.profile_embedding
  (user_id, model, model_version, dim, content_hash, embedding, embedded_at, updated_at)
VALUES (%s, %s, %s, %s, %s, %s::{cast}, now(), now())
ON CONFLICT (user_id) DO UPDATE SET
  model = EXCLUDED.model,
  model_version = EXCLUDED.model_version,
  dim = EXCLUDED.dim,
  content_hash = EXCLUDED.content_hash,
  embedding = EXCLUDED.embedding,
  embedded_at = now(),
  updated_at = now()
"""


def _validated_vectors(client: OVMSClient, texts: Sequence[str], expected_dim: int) -> tuple[list[list[float]], float]:
    started = time.perf_counter()
    vectors = client.embed(texts)
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    if not isinstance(vectors, list) or len(vectors) != len(texts):
        raise EmbeddingError("embedding response count mismatch", retryable=False)
    for vector in vectors:
        if not isinstance(vector, (list, tuple)) or len(vector) != expected_dim:
            raise EmbeddingError("embedding dimension mismatch", retryable=False)
    return [list(map(float, vector)) for vector in vectors], elapsed_ms


def _upsert_rows(vectors_conn, sql_template: str, storage: str, rows: Sequence[tuple[Any, ...]]):
    sql = sql_template.format(cast="vector" if storage == "vector" else "double precision[]")
    with vectors_conn.cursor() as cur:
        for row in rows:
            cur.execute(sql, row)
    vectors_conn.commit()


def _start_sync_run(vectors_conn) -> int:
    with vectors_conn.cursor() as cur:
        cur.execute(
            "INSERT INTO loker_vectors.sync_run (status, started_at) VALUES ('running', now()) RETURNING id"
        )
        row = cur.fetchone()
    vectors_conn.commit()
    return int(_row_value(row, "id", 0))


def _finish_sync_run(
    vectors_conn,
    run_id: int,
    status: str,
    counts: dict[str, int],
    latencies: list[float],
    *,
    error_kind: str | None = None,
    error: str | None = None,
) -> None:
    avg_latency = round(sum(latencies) / len(latencies), 1) if latencies else None
    max_latency = round(max(latencies), 1) if latencies else None
    with vectors_conn.cursor() as cur:
        cur.execute(
            """
            UPDATE loker_vectors.sync_run SET
              status = %s,
              finished_at = now(),
              jobs_seen = %s,
              jobs_embedded = %s,
              jobs_skipped = %s,
              jobs_pruned = %s,
              profiles_seen = %s,
              profiles_embedded = %s,
              profiles_skipped = %s,
              profiles_pruned = %s,
              embedding_calls = %s,
              embedding_batches = %s,
              avg_embedding_latency_ms = %s,
              max_embedding_latency_ms = %s,
              error_kind = %s,
              error = %s
            WHERE id = %s
            """,
            (
                status,
                counts["jobs_seen"],
                counts["jobs_embedded"],
                counts["jobs_skipped"],
                counts["jobs_pruned"],
                counts["profiles_seen"],
                counts["profiles_embedded"],
                counts["profiles_skipped"],
                counts["profiles_pruned"],
                counts["embedding_calls"],
                counts["embedding_batches"],
                avg_latency,
                max_latency,
                error_kind,
                error,
                run_id,
            ),
        )
    vectors_conn.commit()


def _empty_counts() -> dict[str, int]:
    return {
        "jobs_seen": 0,
        "jobs_embedded": 0,
        "jobs_skipped": 0,
        "jobs_pruned": 0,
        "profiles_seen": 0,
        "profiles_embedded": 0,
        "profiles_skipped": 0,
        "profiles_pruned": 0,
        "embedding_calls": 0,
        "embedding_batches": 0,
    }


def _summary(
    run_id: int,
    status: str,
    counts: dict[str, int],
    latencies: list[float],
    client: OVMSClient,
) -> dict[str, Any]:
    avg_latency = round(sum(latencies) / len(latencies), 1) if latencies else None
    max_latency = round(max(latencies), 1) if latencies else None
    return {
        "sync_run_id": run_id,
        "status": status,
        "model": client.model,
        "model_version": client.model_version,
        "dim": client.dim,
        **counts,
        "avg_embedding_latency_ms": avg_latency,
        "max_embedding_latency_ms": max_latency,
    }


def _sync_jobs(
    elt_conn,
    vectors_conn,
    client: OVMSClient,
    counts: dict[str, int],
    latencies: list[float],
    batch_size: int,
    storage: str,
) -> None:
    jobs = _fetch_public_jobs(elt_conn)
    counts["jobs_seen"] = len(jobs)
    existing = _load_job_state(vectors_conn)
    pending: list[tuple[int, str, str]] = []
    active_keys: list[int] = []
    for job in jobs:
        job_key = int(job["job_key"])
        active_keys.append(job_key)
        text = canonical_job_text(job)
        digest = content_hash(text)
        state = existing.get(job_key)
        if state == (client.model, client.model_version, client.dim, digest):
            counts["jobs_skipped"] += 1
        else:
            pending.append((job_key, text, digest))

    for chunk in _chunks(pending, batch_size):
        vectors, elapsed_ms = _validated_vectors(
            client, [text for _, text, _ in chunk], client.dim
        )
        latencies.append(elapsed_ms)
        counts["embedding_calls"] += 1
        counts["embedding_batches"] += 1
        rows = [
            (
                job_key,
                client.model,
                client.model_version,
                client.dim,
                digest,
                _vector_literal(vector, storage),
            )
            for (job_key, _, digest), vector in zip(chunk, vectors)
        ]
        _upsert_rows(vectors_conn, JOB_UPSERT_SQL, storage, rows)
        counts["jobs_embedded"] += len(chunk)

    if active_keys:
        with vectors_conn.cursor() as cur:
            cur.execute(
                "DELETE FROM loker_vectors.job_embedding WHERE NOT (job_key = ANY(%s::bigint[]))",
                (active_keys,),
            )
            counts["jobs_pruned"] = max(int(cur.rowcount or 0), 0)
    vectors_conn.commit()


def _sync_profiles(
    vectors_conn,
    client: OVMSClient,
    counts: dict[str, int],
    latencies: list[float],
    batch_size: int,
    storage: str,
) -> None:
    profiles = _fetch_profiles(vectors_conn)
    counts["profiles_seen"] = len(profiles)
    existing = _load_profile_state(vectors_conn)
    pending: list[tuple[str, str, str]] = []
    active_ids: list[str] = []
    for profile in profiles:
        user_id = str(profile["user_id"])
        active_ids.append(user_id)
        text = canonical_profile_text(profile)
        if not text:
            counts["profiles_skipped"] += 1
            continue
        digest = content_hash(text)
        state = existing.get(user_id)
        if state == (client.model, client.model_version, client.dim, digest):
            counts["profiles_skipped"] += 1
        else:
            pending.append((user_id, text, digest))

    for chunk in _chunks(pending, batch_size):
        vectors, elapsed_ms = _validated_vectors(
            client, [text for _, text, _ in chunk], client.dim
        )
        latencies.append(elapsed_ms)
        counts["embedding_calls"] += 1
        counts["embedding_batches"] += 1
        rows = [
            (
                user_id,
                client.model,
                client.model_version,
                client.dim,
                digest,
                _vector_literal(vector, storage),
            )
            for (user_id, _, digest), vector in zip(chunk, vectors)
        ]
        _upsert_rows(vectors_conn, PROFILE_UPSERT_SQL, storage, rows)
        counts["profiles_embedded"] += len(chunk)

    if active_ids:
        with vectors_conn.cursor() as cur:
            cur.execute(
                "DELETE FROM loker_vectors.profile_embedding WHERE NOT (user_id = ANY(%s::uuid[]))",
                (active_ids,),
            )
            counts["profiles_pruned"] = max(int(cur.rowcount or 0), 0)
    vectors_conn.commit()


def _safe_error(exc: Exception) -> str:
    if isinstance(exc, EmbeddingError):
        return str(exc).replace("\n", " ")[:240]
    return type(exc).__name__


def _safe_rollback(conn) -> None:
    try:
        conn.rollback()
    except Exception:  # noqa: BLE001 - best effort cleanup
        pass


def run_embedding_sync(
    elt_conn,
    vectors_conn,
    client: OVMSClient | None = None,
    *,
    batch_size: int = DEFAULT_BATCH_SIZE,
    scopes: Sequence[str] = ("jobs", "profiles"),
    notify: bool = True,
) -> dict[str, Any]:
    """Embed changed public jobs/profiles and upsert them idempotently."""
    client = client or OVMSClient()
    if int(batch_size) < 1:
        raise ValueError("batch_size must be >= 1")
    scope_set = set(scopes)
    unknown = scope_set - {"jobs", "profiles"}
    if unknown:
        raise ValueError(f"unknown scopes: {sorted(unknown)}")
    size = int(batch_size)
    run_id = _start_sync_run(vectors_conn)
    counts = _empty_counts()
    latencies: list[float] = []
    try:
        types = _embedding_types(vectors_conn)
        if "jobs" in scope_set:
            _sync_jobs(
                elt_conn,
                vectors_conn,
                client,
                counts,
                latencies,
                size,
                types["job_embedding"],
            )
        if "profiles" in scope_set:
            _sync_profiles(
                vectors_conn,
                client,
                counts,
                latencies,
                size,
                types["profile_embedding"],
            )
        result = _summary(run_id, "ok", counts, latencies, client)
        _finish_sync_run(vectors_conn, run_id, "ok", counts, latencies)
        return result
    except Exception as exc:
        _safe_rollback(vectors_conn)
        safe_error = _safe_error(exc)
        try:
            _finish_sync_run(
                vectors_conn,
                run_id,
                "failed",
                counts,
                latencies,
                error_kind=type(exc).__name__,
                error=safe_error,
            )
        except Exception:  # noqa: BLE001 - never mask the original failure
            _safe_rollback(vectors_conn)
            logger.error("embedding sync failure could not be recorded", extra={"run_id": run_id})
        if notify:
            message = (
                f"embedding sync failed: {type(exc).__name__} ({safe_error}); "
                f"jobs_embedded={counts['jobs_embedded']} "
                f"profiles_embedded={counts['profiles_embedded']}"
            )
            try:
                _safe_rollback(elt_conn)
                alerts.notify_failure(elt_conn, "embedding_sync_failed", message, dedupe_hours=1)
            except Exception:  # noqa: BLE001 - alert delivery must not mask sync failure
                _safe_rollback(elt_conn)
        raise
