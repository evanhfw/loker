"""Load verdicts JSON (ditulis agen digest) -> ops.session_verdict + ops.verdict_raw."""
from __future__ import annotations

import hashlib
import json

from .config import state_dir
from .normalize import canonical_url, infer_source_from_url


def load_verdicts(conn) -> dict:
    sdir = state_dir() / "sessions"
    if not sdir.exists():
        return {"loaded_files": 0, "loaded_items": 0}
    loaded_files = 0
    loaded_items = 0
    for p in sorted(sdir.glob("*.verdicts.json")):
        sid = p.name[: -len(".verdicts.json")]
        raw = p.read_bytes()
        sha = hashlib.sha256(raw).hexdigest()
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM ops.verdict_raw WHERE session_id=%s AND sha256=%s", (sid, sha))
            if cur.fetchone():
                continue
        try:
            data = json.loads(raw)
        except Exception:
            continue
        digest_md = data.get("digest_md")
        if digest_md is not None:
            with conn.cursor() as cur:
                cur.execute("UPDATE ops.session SET digest_md=%s WHERE session_id=%s", (digest_md, sid))
        items = [("pick", x) for x in (data.get("picks") or [])] + \
                [("skip", x) for x in (data.get("skips") or [])]
        for verdict, item in items:
            if not isinstance(item, dict):
                continue
            url = item.get("url") or ""
            job_key = None
            if url:
                src = infer_source_from_url(url)
                cu = canonical_url(url, src)
                with conn.cursor() as cur:
                    cur.execute("SELECT job_key FROM silver.job WHERE canonical_url=%s", (cu,))
                    row = cur.fetchone()
                    if row:
                        job_key = row["job_key"]
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO ops.session_verdict
                      (session_id, url, title, company, location, salary, reason, verdict, job_key)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT DO NOTHING
                    """,
                    (sid, url, item.get("title"), item.get("company"), item.get("location"),
                     item.get("salary"), item.get("reason"), verdict, job_key),
                )
            loaded_items += 1
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO ops.verdict_raw (session_id, path, sha256)
                VALUES (%s, %s, %s)
                ON CONFLICT (session_id) DO UPDATE SET path=EXCLUDED.path, sha256=EXCLUDED.sha256, loaded_at=now()
                """,
                (sid, str(p), sha),
            )
        conn.commit()
        loaded_files += 1
    return {"loaded_files": loaded_files, "loaded_items": loaded_items}
