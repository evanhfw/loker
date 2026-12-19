"""Upsert record ke silver.job (+ job_query_hit)."""
from __future__ import annotations

import datetime

from .normalize import canonical_url, evaluate, external_id_from_url, s_

INSERT_SQL = """
INSERT INTO silver.job (
  source, external_id, canonical_url, title, title_norm, company, company_norm,
  city_bucket, dedupe_sig, location, work_type, salary_text, extra, description,
  summary, skill_tags, level, company_domain, company_logo_url, company_verified,
  posted_at, expires_at, apply_url, salary_min, salary_max, salary_currency,
  work_arrangement, employment_type, role_family, location_focus, is_remote, fresh_flag,
  score, eligible, reject_reason, first_seen, last_seen, last_verified_at, last_checked_at,
  status, content_hash
) VALUES (
  %(source)s, %(external_id)s, %(canonical_url)s, %(title)s, %(title_norm)s, %(company)s,
  %(company_norm)s, %(city_bucket)s, %(dedupe_sig)s, %(location)s, %(work_type)s,
  %(salary_text)s, %(extra)s, %(description)s, %(summary)s, %(skill_tags)s, %(level)s,
  %(company_domain)s, %(company_logo_url)s, %(company_verified)s,
  %(posted_at)s, %(expires_at)s,
  %(apply_url)s, %(salary_min)s, %(salary_max)s, %(salary_currency)s,
  %(work_arrangement)s, %(employment_type)s, %(role_family)s,
  %(location_focus)s, %(is_remote)s, %(fresh_flag)s, %(score)s, %(eligible)s,
  %(reject_reason)s, %(first_seen)s, %(last_seen)s, now(), now(), 'active', %(content_hash)s
)
RETURNING job_key
"""

UPDATE_SQL = """
UPDATE silver.job SET
  source = %(source)s,
  external_id = %(external_id)s,
  canonical_url = %(canonical_url)s,
  title = %(title)s,
  title_norm = %(title_norm)s,
  company = %(company)s,
  company_norm = %(company_norm)s,
  city_bucket = %(city_bucket)s,
  dedupe_sig = %(dedupe_sig)s,
  location = %(location)s,
  work_type = %(work_type)s,
  salary_text = %(salary_text)s,
  extra = %(extra)s,
  description = COALESCE(%(description)s, silver.job.description),
  summary = COALESCE(%(summary)s, silver.job.summary),
  skill_tags = CASE WHEN cardinality(%(skill_tags)s) > 0
    THEN %(skill_tags)s ELSE silver.job.skill_tags END,
  level = COALESCE(%(level)s, silver.job.level),
  company_domain = COALESCE(%(company_domain)s, silver.job.company_domain),
  company_logo_url = COALESCE(%(company_logo_url)s, silver.job.company_logo_url),
  company_verified = silver.job.company_verified OR %(company_verified)s,
  posted_at = COALESCE(%(posted_at)s, silver.job.posted_at),
  expires_at = COALESCE(%(expires_at)s, silver.job.expires_at),
  apply_url = COALESCE(%(apply_url)s, silver.job.apply_url),
  salary_min = COALESCE(%(salary_min)s, silver.job.salary_min),
  salary_max = COALESCE(%(salary_max)s, silver.job.salary_max),
  salary_currency = COALESCE(%(salary_currency)s, silver.job.salary_currency),
  work_arrangement = COALESCE(%(work_arrangement)s, silver.job.work_arrangement),
  employment_type = COALESCE(%(employment_type)s, silver.job.employment_type),
  role_family = %(role_family)s,
  location_focus = %(location_focus)s,
  is_remote = %(is_remote)s,
  fresh_flag = %(fresh_flag)s,
  score = %(score)s,
  eligible = %(eligible)s,
  reject_reason = %(reject_reason)s,
  last_seen = GREATEST(silver.job.last_seen, %(last_seen)s),
  last_verified_at = now(),
  last_checked_at = now(),
  status = 'active',
  status_reason = NULL,
  closed_at = NULL,
  content_hash = %(content_hash)s
WHERE job_key = %(job_key)s
"""


def _dt(value) -> datetime.datetime:
    if value is None:
        return datetime.datetime.now().astimezone()
    if isinstance(value, datetime.datetime):
        return value
    return datetime.datetime.fromisoformat(str(value))


def _dt_opt(value):
    if value in (None, ""):
        return None
    if isinstance(value, datetime.datetime):
        return value
    try:
        s = str(value).strip().replace("Z", "+00:00")
        return datetime.datetime.fromisoformat(s)
    except Exception:
        return None


def _int_opt(value):
    if value in (None, ""):
        return None
    try:
        return int(float(value))
    except Exception:
        return None


def upsert_job(conn, rec: dict, evcfg: dict, bonus: int = 0, first_seen=None,
               last_seen=None, query_id: str | None = None):
    """Return (job_key, inserted, eligible). Select-then-update/insert supaya aman
    terhadap dua constraint unik (source+external_id dan canonical_url)."""
    source = s_(rec.get("source"))
    title = s_(rec.get("title"))
    url = canonical_url(rec.get("url") or "", source)
    ext = s_(rec.get("external_id") or rec.get("id"))
    if not ext:
        ext = external_id_from_url(url)
    if not source or not title or not url:
        raise ValueError("record tanpa source/title/url")

    ev = evaluate(rec, evcfg)
    raw_tags = rec.get("skill_tags") or []
    if not isinstance(raw_tags, (list, tuple)):
        raw_tags = [raw_tags]
    skill_tags = [s_(tag) for tag in raw_tags if s_(tag)]
    params = {
        "source": source,
        "external_id": ext,
        "canonical_url": url,
        "title": title,
        "title_norm": ev["title_norm"],
        "company": s_(rec.get("company")),
        "company_norm": ev["company_norm"],
        "city_bucket": ev["city_bucket"],
        "dedupe_sig": ev["dedupe_sig"],
        "location": s_(rec.get("location")),
        "work_type": s_(rec.get("work_type")),
        "salary_text": ev["salary_text"],
        "extra": ev["extra"],
        "description": (s_(rec.get("description")) or None),
        "summary": (s_(rec.get("summary")) or None),
        "skill_tags": skill_tags,
        "level": (s_(rec.get("level")) or None),
        "company_domain": (s_(rec.get("company_domain")) or None),
        "company_logo_url": (s_(rec.get("company_logo_url")) or None),
        "company_verified": bool(rec.get("company_verified", False)),
        "posted_at": rec.get("posted_at"),
        "expires_at": _dt_opt(rec.get("expires_at")),
        "apply_url": (s_(rec.get("apply_url")) or None),
        "salary_min": _int_opt(rec.get("salary_min")),
        "salary_max": _int_opt(rec.get("salary_max")),
        "salary_currency": (s_(rec.get("salary_currency")) or None),
        "work_arrangement": (s_(rec.get("work_arrangement")) or None),
        "employment_type": (s_(rec.get("employment_type")) or None),
        "role_family": ev["role_family"],
        "location_focus": ev["location_focus"],
        "is_remote": ev["is_remote"],
        "fresh_flag": ev["fresh_flag"],
        "score": ev["score"] + int(bonus or 0),
        "eligible": ev["eligible"],
        "reject_reason": ev["reject_reason"],
        "first_seen": _dt(first_seen),
        "last_seen": _dt(last_seen),
        "content_hash": ev["content_hash"],
    }

    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT job_key FROM silver.job
            WHERE (source = %s AND external_id = %s) OR canonical_url = %s
            ORDER BY (source = %s AND external_id = %s) DESC
            LIMIT 1
            """,
            (source, ext, url, source, ext),
        )
        existing = cur.fetchone()

    if existing:
        job_key = existing["job_key"]
        inserted = False
        with conn.cursor() as cur:
            cur.execute(UPDATE_SQL, {**params, "job_key": job_key})
    else:
        with conn.cursor() as cur:
            cur.execute(INSERT_SQL, params)
            job_key = cur.fetchone()["job_key"]
        inserted = True

    if query_id:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO silver.job_query_hit (job_key, query_id, first_seen_at, last_seen_at, hit_count)
                VALUES (%s, %s, now(), now(), 1)
                ON CONFLICT (job_key, query_id) DO UPDATE SET
                  last_seen_at = now(),
                  hit_count = silver.job_query_hit.hit_count + 1
                """,
                (job_key, query_id),
            )
    return job_key, inserted, bool(ev["eligible"])
