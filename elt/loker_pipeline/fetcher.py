"""HTTP fetcher: rate limit + jitter + circuit breaker, raw gzip (content-addressed),
bronze.fetch manifest, dan context object untuk adapter."""
from __future__ import annotations

import gzip
import hashlib
import os
import random
import re
import time
import urllib.error
import urllib.request

from .config import data_dir, load_cfg, sources_map

UA = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36",
    "Accept-Language": "id-ID,id;q=0.9,en;q=0.8",
}


class AdapterError(Exception):
    pass


class SourceBlocked(AdapterError):
    pass


_SECRET_RE = re.compile(
    r"(?i)(authorization\s*:\s*bearer\s+|bearer\s+)[^\s\"']+|"
    r"((?:api[_-]?key|access[_-]?token|token|password|secret)\s*[:=]\s*)[^\s,;\"']+"
)
_SECRET_ENV_VARS = (
    "TIA_ALGOLIA_API_KEY", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID",
    "LOKER_PG_PASSWORD", "LOKER_PG_DSN",
)


def sanitize_error(value: object, limit: int = 300) -> str:
    """Redact credential-looking fragments and bound error log length."""
    text = str(value)
    for name in _SECRET_ENV_VARS:
        val = os.environ.get(name)
        if val and len(val) >= 4:
            text = text.replace(val, "[redacted]")
    text = _SECRET_RE.sub(lambda m: (m.group(1) or m.group(2) or "") + "[redacted]", text)
    return text[:limit]


class FetchResult:
    def __init__(self, **kw):
        self.__dict__.update(kw)

    @property
    def text(self) -> str:
        return (self.body_bytes or b"").decode("utf-8", "ignore")


class Fetcher:
    def __init__(self, conn, run_id: str, cfg: dict | None = None):
        self.conn = conn
        self.run_id = run_id
        self.cfg = cfg or load_cfg()
        self.sources = sources_map(self.cfg)
        self.raw_dir = data_dir() / "raw"
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self.shared: dict = {}
        self._last_ts: dict[str, float] = {}
        self._bad_streak: dict[str, int] = {}
        self._blocked: set[str] = set()
        self.blocked_reasons: dict[str, str] = {}
        self.requests_made = 0

    def _throttle(self, source: str) -> None:
        c = self.sources.get(source, {})
        rate = float(c.get("rate_rps", 1.5) or 0)
        jitter = float(c.get("jitter_ms", 400) or 0) / 1000.0
        interval = (1.0 / rate) if rate > 0 else 0.0
        now = time.monotonic()
        last = self._last_ts.get(source)
        wait = 0.0
        if last is not None:
            wait = max(0.0, last + interval - now)
            if jitter:
                wait += random.uniform(0, jitter)
        if wait > 0:
            time.sleep(wait)
        self._last_ts[source] = time.monotonic()

    def _store_raw(self, body: bytes) -> tuple[str, str]:
        sha = hashlib.sha256(body).hexdigest()
        if not body:
            return sha, ""
        d = self.raw_dir / sha[:2]
        d.mkdir(parents=True, exist_ok=True)
        path = d / f"{sha}.gz"
        if not path.exists():
            tmp = d / f"{sha}.tmp-{os.getpid()}-{random.randrange(1 << 30)}"
            with open(tmp, "wb") as f:
                f.write(gzip.compress(body, compresslevel=6, mtime=0))
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        return sha, str(path)

    def request(self, source: str, query_id: str | None, url: str, *, method: str = "GET",
                data: bytes | None = None, extra_headers: dict | None = None, opener=None,
                timeout: int = 25, parser_version: str | None = None,
                persist_body: bool = True) -> FetchResult:
        if source in self._blocked:
            raise SourceBlocked(f"{source}: circuit breaker open ({self.blocked_reasons.get(source)})")
        self._throttle(source)
        headers = {**UA, **(extra_headers or {})}
        headers = {k: v for k, v in headers.items() if v is not None}
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        t0 = time.monotonic()
        status = None
        ctype = ""
        body = b""
        err = None
        final_url = None
        try:
            if opener is not None:
                resp = opener.open(req, timeout=timeout)
                status = getattr(resp, "status", None) or resp.getcode()
                ctype = resp.headers.get_content_type() if resp.headers else ""
                body = resp.read()
                final_url = getattr(resp, "geturl", lambda: None)()
            else:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    status = getattr(resp, "status", None) or resp.getcode()
                    ctype = resp.headers.get_content_type() if resp.headers else ""
                    body = resp.read()
                    final_url = resp.geturl()
        except urllib.error.HTTPError as e:
            status = e.code
            ctype = e.headers.get_content_type() if e.headers else ""
            final_url = e.geturl() if hasattr(e, "geturl") else None
            try:
                body = e.read()
            except Exception:
                body = b""
        except Exception as e:  # URLError, timeout, dsb
            err = sanitize_error(f"{type(e).__name__}: {e}")
        duration_ms = int((time.monotonic() - t0) * 1000)
        self.requests_made += 1

        # circuit breaker: 2x 429 beruntun per source
        if status == 429:
            self._bad_streak[source] = self._bad_streak.get(source, 0) + 1
            if self._bad_streak[source] >= 2:
                self._blocked.add(source)
                self.blocked_reasons[source] = "429 circuit breaker"
        elif status is not None and status < 500:
            self._bad_streak[source] = 0

        if persist_body:
            sha, body_path = self._store_raw(body)
        else:
            sha, body_path = hashlib.sha256(body).hexdigest(), ""
        pv = parser_version or (self.sources.get(source, {}).get("parser_version"))
        with self.conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO bronze.fetch (run_id, source, query_id, url, requested_at, http_status,
                                          content_type, bytes, sha256, body_path, parser_version, parse_ok, error)
                VALUES (%s, %s, %s, %s, now(), %s, %s, %s, %s, %s, %s, NULL, %s)
                RETURNING fetch_id
                """,
                (self.run_id, source, query_id, url, status, ctype, len(body), sha,
                 body_path or None, pv, err),
            )
            fetch_id = cur.fetchone()["fetch_id"]
        self.conn.commit()
        return FetchResult(fetch_id=fetch_id, url=url, final_url=final_url, status=status,
                           ctype=ctype, body_bytes=body, sha256=sha, body_path=body_path,
                           error=err, duration_ms=duration_ms, source=source)

    def record_browser_raw(self, source: str, query_id: str, url: str, text: str,
                           status: int | None = 200, error: str | None = None) -> FetchResult:
        if error:
            error = sanitize_error(error)
        body = (text or "").encode("utf-8", "ignore")
        sha, body_path = self._store_raw(body)
        pv = self.sources.get(source, {}).get("parser_version")
        with self.conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO bronze.fetch (run_id, source, query_id, url, requested_at, http_status,
                                          content_type, bytes, sha256, body_path, parser_version, parse_ok, error)
                VALUES (%s, %s, %s, %s, now(), %s, 'text/html', %s, %s, %s, %s, NULL, %s)
                RETURNING fetch_id
                """,
                (self.run_id, source, query_id, url, status, len(body), sha, body_path or None, pv, error),
            )
            fetch_id = cur.fetchone()["fetch_id"]
        self.conn.commit()
        return FetchResult(fetch_id=fetch_id, url=url, status=status, ctype="text/html",
                           body_bytes=body, sha256=sha, body_path=body_path, error=error,
                           duration_ms=0, source=source)

    def mark_parse(self, fetch_id: int, ok: bool, error: str | None = None) -> None:
        if error:
            error = sanitize_error(error)
        with self.conn.cursor() as cur:
            cur.execute(
                "UPDATE bronze.fetch SET parse_ok = %s, error = COALESCE(%s, error) WHERE fetch_id = %s",
                (bool(ok), error, fetch_id),
            )


class RunContext:
    """Context untuk satu query/adapter run."""

    def __init__(self, fetcher: Fetcher, source: str, query: dict, source_cfg: dict):
        self.fetcher = fetcher
        self.source = source
        self.q = query or {}
        self.query_id = self.q.get("query_id")
        self.source_cfg = source_cfg or {}
        self.shared = fetcher.shared

    @property
    def keyword(self) -> str | None:
        return self.q.get("keyword")

    @property
    def params(self) -> dict:
        return self.q.get("params") or {}

    def get(self, url: str, **kw) -> FetchResult:
        res = self.fetcher.request(
            self.source, self.query_id, url,
            parser_version=self.source_cfg.get("parser_version"), **kw,
        )
        if res.status != 200:
            self.fetcher.mark_parse(res.fetch_id, False, res.error or f"http {res.status}")
            raise AdapterError(f"HTTP {res.status} {url[:140]}")
        self.fetcher.mark_parse(res.fetch_id, True)
        return res

    def mark_parse(self, fetch_id: int, ok: bool, error: str | None = None) -> None:
        self.fetcher.mark_parse(fetch_id, ok, error)

    def record_browser(self, url: str, html: str, status: int | None = 200,
                       error: str | None = None) -> FetchResult:
        return self.fetcher.record_browser_raw(self.source, self.query_id, url, html, status=status, error=error)
