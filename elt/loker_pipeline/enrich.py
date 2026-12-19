"""Detail-page enrichment multi-sumber (P0.1): LinkedIn, Loker.id, Workday CWS,
Grab (SmartRecruiters), Traveloka, BCA, Karir.com.

Memakai Fetcher supaya rate limit/jitter per source dihormati, request tercatat di
bronze.fetch, dan circuit breaker 429 tetap berlaku. Update hanya kolom metadata;
tidak mengubah title/score/eligible.
"""
from __future__ import annotations

import datetime
import email.utils
import html as html_lib
import json
import re
import time
import urllib.parse
from html.parser import HTMLParser
from zoneinfo import ZoneInfo

from .config import load_cfg, sources_map
from .fetcher import Fetcher, SourceBlocked
from .ingest import new_run_id

WIB = ZoneInfo("Asia/Jakarta")


def _clean(s: str) -> str:
    s = re.sub(r"<br\s*/?>", "\n", s or "", flags=re.I)
    s = re.sub(r"</(?:p|li|ul|ol|div|h\d|tr)>", "\n", s or "", flags=re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html_lib.unescape(s)
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\n\s*\n+", "\n", s)
    return s.strip()


def _dt(s):
    if s is None or s == "":
        return None
    if isinstance(s, datetime.datetime):
        return s
    if isinstance(s, (int, float)):
        try:
            return datetime.datetime.fromtimestamp(float(s) / 1000.0, tz=WIB)
        except Exception:
            return None
    t = str(s).strip().replace("Z", "+00:00")
    try:
        d = datetime.datetime.fromisoformat(t)
        if d.tzinfo is None:
            d = d.replace(tzinfo=WIB)
        return d
    except Exception:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                return datetime.datetime.strptime(t[:len(fmt) + 4], fmt).replace(tzinfo=WIB)
            except Exception:
                pass
        return None


def _json_ld_objects(h: str):
    for m in re.finditer(
        r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', h, re.S | re.I
    ):
        try:
            d = json.loads(m.group(1).strip())
        except Exception:
            continue
        if isinstance(d, dict):
            yield d
            graph = d.get("@graph")
            if isinstance(graph, list):
                yield from graph
        elif isinstance(d, list):
            yield from d


def _is_type(obj: dict, typ: str) -> bool:
    t = obj.get("@type")
    if isinstance(t, list):
        return typ in t
    return t == typ


# ---------------------------------------------------------------- parsers
def _parse_linkedin(h: str) -> dict:
    m = re.search(
        r'<div class="show-more-less-html__markup[^"]*"[^>]*>(.*?)</div>', h, re.S
    )
    desc = _clean(m.group(1)) if m else ""
    crit = _clean(" ".join(re.findall(
        r'description__job-criteria-text[^>]*>(.*?)</span>', h, re.S
    )))
    parts = [p.strip() for p in re.split(r"\s{2,}|\n", crit) if p.strip()]
    # Kategori LinkedIn biasanya: seniority, employment type, job function, industries
    return {"description": desc[:15000] or None}


def _parse_lokerid(h: str) -> dict:
    out: dict = {}
    for obj in _json_ld_objects(h):
        if not _is_type(obj, "JobPosting"):
            continue
        desc = _clean(obj.get("description") or "")
        if desc:
            out["description"] = desc[:15000]
        posted = _dt(obj.get("datePosted"))
        exp = _dt(obj.get("validThrough"))
        if posted:
            out["posted_at"] = posted
        if exp:
            out["expires_at"] = exp
        et = obj.get("employmentType")
        if et:
            out["employment_type"] = et if isinstance(et, str) else ", ".join(map(str, et))
        sal = obj.get("baseSalary") or {}
        val = sal.get("value") if isinstance(sal, dict) else None
        if isinstance(val, dict):
            for src_k, dst_k in (("minValue", "salary_min"), ("maxValue", "salary_max")):
                try:
                    if val.get(src_k) is not None:
                        out[dst_k] = int(float(val[src_k]))
                except Exception:
                    pass
            if "value" in val and "salary_min" not in out:
                try:
                    out["salary_min"] = int(float(val["value"]))
                except Exception:
                    pass
            if sal.get("currency"):
                out["salary_currency"] = str(sal["currency"])
        break
    return out


def _parse_grab(h: str) -> dict:
    try:
        d = json.loads(h)
    except Exception:
        return {}
    out: dict = {}
    sec = ((d.get("jobAd") or {}).get("sections") or {})
    chunks = []
    for key in ("companyDescription", "jobDescription", "qualifications", "additionalInformation"):
        s = sec.get(key) or {}
        title = s.get("title") or ""
        text = _clean(s.get("text") or "")
        if text:
            chunks.append((f"{title}\n" if title else "") + text)
    if chunks:
        out["description"] = "\n\n".join(chunks)[:15000]
    posted = _dt(d.get("releasedDate"))
    if posted:
        out["posted_at"] = posted
    et = d.get("typeOfEmployment")
    if isinstance(et, dict):
        et = et.get("label") or et.get("id")
    if et:
        out["employment_type"] = str(et)
    if d.get("postingUrl") or d.get("applyUrl"):
        out["apply_url"] = d.get("postingUrl") or d.get("applyUrl")
    return out


class _MicrodataParser(HTMLParser):
    VOID = {"br", "img", "meta", "link", "input", "hr", "area", "base", "col", "embed", "source"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.active = False
        self.depth = 0
        self.item = ""
        self.buf: list[str] = []
        self.parts: list[tuple[str, str]] = []

    def handle_starttag(self, tag, attrs):
        if self.active:
            if tag not in self.VOID:
                self.depth += 1
            if tag in ("br", "p", "li", "tr", "h1", "h2", "h3", "h4"):
                self.buf.append("\n")
            return
        ad = {str(k).lower(): v for k, v in attrs}
        iid = (ad.get("itemprop") or "").lower()
        if iid in ("description", "qualifications", "responsibilities"):
            self.active = True
            self.depth = 1
            self.item = iid
            self.buf = []

    def handle_startendtag(self, tag, attrs):
        if self.active and tag in ("br", "p", "li", "tr"):
            self.buf.append("\n")

    def handle_endtag(self, tag):
        if not self.active or tag in self.VOID:
            return
        if tag in ("p", "li", "tr", "h1", "h2", "h3", "h4"):
            self.buf.append("\n")
        self.depth -= 1
        if self.depth <= 0:
            txt = _clean("".join(self.buf))
            if txt:
                self.parts.append((self.item, txt))
            self.active = False
            self.depth = 0

    def handle_data(self, data):
        if self.active:
            self.buf.append(data)


def _parse_microdata(h: str) -> dict:
    p = _MicrodataParser()
    try:
        p.feed(h)
    except Exception:
        pass
    out: dict = {}
    labels = {"description": "Description", "responsibilities": "Responsibilities",
              "qualifications": "Qualifications"}
    chunks = []
    seen = set()
    for item, txt in p.parts:
        key = (item, txt[:80])
        if key in seen:
            continue
        seen.add(key)
        chunks.append(f"{labels.get(item, item)}:\n{txt}")
    if chunks:
        out["description"] = "\n\n".join(chunks)[:15000]
    m = re.search(
        r'<meta[^>]*itemprop=["\']datePosted["\'][^>]*content=["\']([^"\']+)', h, re.I
    )
    if m:
        raw = m.group(1).strip()
        dt = None
        try:
            dt = email.utils.parsedate_to_datetime(raw)
        except Exception:
            dt = _dt(raw)
        if dt:
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=datetime.timezone.utc)
            out["posted_at"] = dt
    return out


def _parse_jsonld(h: str) -> dict:
    out = _parse_lokerid(h)
    if out.get("description"):
        return out
    return _parse_microdata(h)


def _parse_traveloka(h: str) -> dict:
    out: dict = {}
    m = re.search(r'<h1[^>]*>\s*Job Description\s*</h1>\s*<span[^>]*>(.*?)</span>', h, re.S | re.I)
    if m:
        desc = _clean(m.group(1))
    else:
        # fallback: visible text from "Job Description" sampai "Apply"
        txt = _clean(h)
        i = txt.find("Job Description")
        j = txt.find("Apply", i + 20) if i >= 0 else -1
        desc = txt[i:j if j > i else i + 5000] if i >= 0 else ""
    if desc and len(desc) >= 20:
        out["description"] = desc[:15000]
    return out


def _parse_bca(h: str) -> dict:
    txt = _clean(h)
    i = txt.find("Tentang Pekerjaan")
    if i < 0:
        i = txt.find("Manajemen Development") if "Manajemen Development" in txt else 0
    if i >= 0:
        seg = txt[i:i + 8000]
        out = {"description": seg[:15000]} if len(seg) >= 20 else {}
        return out
    return {}


def _parse_karircom(h: str) -> dict:
    try:
        d = json.loads(h)
    except Exception:
        return {}
    data = d.get("data") if isinstance(d, dict) and isinstance(d.get("data"), dict) else d
    if not isinstance(data, dict):
        return {}
    out: dict = {}
    req = _clean(data.get("requirements") or "")
    resp = _clean(data.get("responsibilities") or "")
    parts = []
    if resp:
        parts.append("Responsibilities:\n" + resp)
    if req:
        parts.append("Requirements:\n" + req)
    if parts:
        out["description"] = "\n\n".join(parts)[:15000]
    for src, dst in (("posted_at", "posted_at"), ("expires_at", "expires_at")):
        dt = _dt(data.get(src))
        if dt:
            out[dst] = dt
    if data.get("salary_lower") is not None:
        out["salary_min"] = int(float(data["salary_lower"]))
    if data.get("salary_upper") is not None:
        out["salary_max"] = int(float(data["salary_upper"]))
    if data.get("salary_lower") is not None or data.get("salary_upper") is not None:
        out["salary_currency"] = "IDR"
    if data.get("job_type"):
        out["employment_type"] = str(data["job_type"])
    if data.get("workplace"):
        wp = str(data["workplace"]).lower()
        if "remote" in wp:
            out["work_arrangement"] = "remote"
        elif "hybrid" in wp:
            out["work_arrangement"] = "hybrid"
        elif "onsite" in wp or "on-site" in wp or "site" in wp:
            out["work_arrangement"] = "onsite"
    if data.get("opportunities_link"):
        apply = str(data["opportunities_link"])
        apply = re.sub(r"(https?://[^/]+)//+", r"\1/", apply)
        out["apply_url"] = apply
    return out


def _parse_workday(json_text: str) -> dict:
    try:
        d = json.loads(json_text)
    except Exception:
        return {}
    jpi = d.get("jobPostingInfo") or {}
    if not isinstance(jpi, dict):
        return {}
    out: dict = {}
    desc = _clean(jpi.get("jobDescription") or "")
    if desc:
        out["description"] = desc[:15000]
    for key in ("startDate", "postedOn", "datePosted"):
        dt = _dt(jpi.get(key))
        if dt:
            out["posted_at"] = dt
            break
    if jpi.get("timeType"):
        out["employment_type"] = str(jpi["timeType"])
    rt = str(jpi.get("remoteType") or "").lower()
    if "remote" in rt:
        out["work_arrangement"] = "remote"
    elif "hybrid" in rt:
        out["work_arrangement"] = "hybrid"
    elif rt:
        out["work_arrangement"] = "onsite"
    return out


# ---------------------------------------------------------------- request builders
def _workday_detail_url(row: dict, workday_sites: dict):
    host, tenant, site, _company, _pages = workday_sites[row["source"]]
    p = urllib.parse.urlsplit(row["canonical_url"] or "")
    prefix = f"/en-US/{site}"
    path = p.path or ""
    if not path.startswith(prefix):
        m = re.search(r"/job/.*$", path)
        rel = m.group(0) if m else None
    else:
        rel = path[len(prefix):]
    if not rel:
        return None
    return f"https://{host}/wday/cxs/{tenant}/{site}{rel}"


def _build_fetch(kind: str, row: dict, cfg: dict, workday_sites: dict):
    src = row["source"]
    ext = str(row["external_id"] or "")
    url = row["canonical_url"] or ""
    headers = {"Accept": "application/json, text/plain, */*"}
    if kind == "linkedin":
        return "GET", f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{ext}", None, {
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "en-US,en;q=0.9,id;q=0.8",
        }
    if kind == "lokerid":
        return "GET", url, None, headers
    if kind == "jsonld":
        return "GET", url, None, {"Accept": "text/html,application/xhtml+xml"}
    if kind == "workday":
        du = _workday_detail_url(row, workday_sites)
        if not du:
            return None
        # Workday/Cloudflare membalas 429 bila ada Accept-Language; kosongkan headernya.
        return "GET", du, None, {"Accept": "application/json", "Accept-Language": None}
    if kind == "grab":
        return "GET", f"https://api.smartrecruiters.com/v1/companies/grab/postings/{ext}", None, headers
    if kind == "traveloka":
        return "GET", url, None, {"Accept": "text/html,application/xhtml+xml"}
    if kind in ("bca",):
        return "GET", url, None, {"Accept": "text/html,application/xhtml+xml"}
    if kind == "karircom":
        oid = int(ext) if str(ext).isdigit() else ext
        body = json.dumps({"opportunity_id": oid, "language": "id"}).encode()
        return "POST", "https://gateway2-beta.karir.com/v1/opportunity/detail", body, {
            "Content-Type": "application/json", "Accept": "application/json",
            "Origin": "https://karir.com", "Referer": "https://karir.com/",
        }
    return None


def _parse_for(kind: str, text: str) -> dict:
    if kind == "linkedin":
        return _parse_linkedin(text)
    if kind == "lokerid":
        return _parse_lokerid(text)
    if kind == "jsonld":
        return _parse_jsonld(text)
    if kind == "workday":
        return _parse_workday(text)
    if kind == "grab":
        return _parse_grab(text)
    if kind == "traveloka":
        return _parse_traveloka(text)
    if kind == "bca":
        return _parse_bca(text)
    if kind == "karircom":
        return _parse_karircom(text)
    return {}


JSONLD_HTML_SOURCES = {
    "glints", "kalibrr", "dealls", "kitalulus", "deloitte", "ey",
    "jobicy", "weworkremotely", "arbeitnow",
}


def _kind(adapter: str, source: str) -> str | None:
    if source in JSONLD_HTML_SOURCES:
        return "jsonld"
    if adapter == "workday_cxs":
        return "workday"
    return {
        "linkedin": "linkedin", "lokerid": "lokerid", "grab": "grab",
        "traveloka": "traveloka", "bca": "bca", "karircom": "karircom",
        "linkedin_guest": "linkedin", "smartrecruiters": "grab",
    }.get(adapter) or ({
        "linkedin": "linkedin", "lokerid": "lokerid", "grab": "grab",
        "traveloka": "traveloka", "bca": "bca", "karircom": "karircom",
    }.get(source))


ALLOWED_UPDATE = {
    "description", "posted_at", "expires_at", "apply_url", "salary_min", "salary_max",
    "salary_currency", "work_arrangement", "employment_type",
}


def _apply_update(conn, cur, job_key: int, fields: dict, mark_verified: bool = True) -> bool:
    sets = []
    vals = []
    for k, v in fields.items():
        if k not in ALLOWED_UPDATE or v in (None, ""):
            continue
        if k == "description" and len(str(v)) < 20:
            continue
        sets.append(f"{k} = %s")
        vals.append(v)
    if not sets:
        return False
    if mark_verified:
        sets.append("last_verified_at = now()")
    vals.append(job_key)
    cur.execute(f"UPDATE silver.job SET {', '.join(sets)} WHERE job_key = %s", vals)
    return True


def run_enrich(conn, source: str = "linkedin", limit: int = 10, delay: float = 0.0,
               eligible_only: bool = False) -> dict:
    cfg = load_cfg()
    srcs = sources_map(cfg)
    from .adapters import WORKDAY_SITES

    if source in ("all", "*"):
        wanted = None
    else:
        wanted = [x.strip() for x in source.split(",") if x.strip()]
    kinds_by_source = {}
    for name, c in srcs.items():
        if not c.get("enabled", True):
            continue
        k = _kind(c.get("adapter") or name, name)
        if k:
            kinds_by_source[name] = k
    if wanted is not None:
        kinds_by_source = {s: k for s, k in kinds_by_source.items() if s in wanted}
    if not kinds_by_source:
        return {"source": source, "picked": 0, "updated": 0, "failed": 0,
                "error": "no supported source selected"}

    run_id = new_run_id("enrich")
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO ops.run (run_id, kind, started_at, status) VALUES (%s, 'enrich', now(), 'running')",
        (run_id,),
    )
    conn.commit()
    fetcher = Fetcher(conn, run_id, cfg)
    total_updated = total_failed = 0
    stats_by_source: dict[str, dict] = {}
    for sname, kind in kinds_by_source.items():
        q = ("""SELECT job_key, source, external_id, canonical_url, title
                FROM silver.job
                WHERE source = %s AND status = 'active'
                  AND (description IS NULL OR length(description) < 20)""")
        if eligible_only:
            q += " AND eligible"
        q += " ORDER BY eligible DESC, last_seen DESC NULLS LAST, job_key LIMIT %s"
        cur.execute(q, (sname, limit))
        rows = cur.fetchall()
        updated = failed = 0
        last_error = ""
        for i, row in enumerate(rows):
            if sname in fetcher._blocked:
                failed += 1
                last_error = fetcher.blocked_reasons.get(sname, "blocked")
                break
            try:
                built = _build_fetch(kind, row, cfg, WORKDAY_SITES)
                if not built:
                    failed += 1
                    last_error = "cannot build detail URL"
                    continue
                method, url, data, headers = built
                res = fetcher.request(sname, "enrich", url, method=method, data=data,
                                      extra_headers=headers, timeout=25, persist_body=False)
                if res.status == 429:
                    time.sleep(60)
                    res = fetcher.request(sname, "enrich", url, method=method, data=data,
                                          extra_headers=headers, timeout=25, persist_body=False)
                if res.status in (404, 410):
                    cur.execute("UPDATE silver.job SET status='closed' WHERE job_key=%s",
                                (row["job_key"],))
                    conn.commit()
                    fetcher.mark_parse(res.fetch_id, False, f"http {res.status}")
                    failed += 1
                    last_error = f"http {res.status}"
                    continue
                if res.status != 200:
                    fetcher.mark_parse(res.fetch_id, False, f"http {res.status}")
                    failed += 1
                    last_error = f"http {res.status}"
                    if delay > 0:
                        time.sleep(delay)
                    continue
                fields = _parse_for(kind, res.text)
                ok = _apply_update(conn, cur, row["job_key"], fields)
                conn.commit()
                fetcher.mark_parse(res.fetch_id, bool(fields))
                if ok:
                    updated += 1
                else:
                    failed += 1
                    last_error = "no fields parsed"
            except SourceBlocked as e:
                failed += 1
                last_error = str(e)[:120]
                break
            except Exception as e:  # noqa: BLE001
                failed += 1
                last_error = f"{type(e).__name__}: {str(e)[:120]}"
            if delay > 0 and i < len(rows) - 1:
                time.sleep(delay)
        remaining = None
        try:
            q2 = ("SELECT count(*) AS n FROM silver.job WHERE source=%s AND status='active' "
                  "AND (description IS NULL OR length(description) < 20)")
            if eligible_only:
                q2 += " AND eligible"
            cur.execute(q2, (sname,))
            remaining = cur.fetchone()["n"]
        except Exception:
            pass
        stats_by_source[sname] = {
            "picked": len(rows), "updated": updated, "failed": failed,
            "remaining_without_description": remaining, "last_error": last_error,
        }
        total_updated += updated
        total_failed += failed
    meta = {"sources": stats_by_source, "updated": total_updated, "failed": total_failed}
    cur.execute(
        "UPDATE ops.run SET finished_at=now(), status='ok', fetched=%s, parsed=%s, meta=%s::jsonb WHERE run_id=%s",
        (total_updated + total_failed, total_updated, json.dumps(meta, default=str), run_id),
    )
    conn.commit()
    return {"run_id": run_id, "source": source, "updated": total_updated,
            "failed": total_failed, "sources": stats_by_source}
