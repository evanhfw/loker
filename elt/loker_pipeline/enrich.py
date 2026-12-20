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
import http.cookiejar
import json
import os
import re
import time
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from zoneinfo import ZoneInfo

from .config import load_cfg, sources_map
from .fetcher import Fetcher, SourceBlocked, sanitize_error
from .ingest import new_run_id
from .normalize import (
    job_content_hash,
    normalize_employment_type,
    normalize_work_arrangement,
)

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


def _walk_json_dicts(obj):
    if isinstance(obj, dict):
        yield obj
        for value in obj.values():
            yield from _walk_json_dicts(value)
    elif isinstance(obj, list):
        for value in obj:
            yield from _walk_json_dicts(value)


def _json_doc_from_text(raw: str):
    raw = (raw or "").strip()
    if not raw:
        return None
    for candidate in (raw, html_lib.unescape(raw)):
        try:
            return json.loads(candidate)
        except Exception:
            continue
    return None


def _json_ld_objects(h: str):
    for m in re.finditer(
        r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', h, re.S | re.I
    ):
        doc = _json_doc_from_text(m.group(1))
        if doc is not None:
            yield from _walk_json_dicts(doc)


def _is_type(obj: dict, typ: str) -> bool:
    t = obj.get("@type") if isinstance(obj, dict) else None
    types = t if isinstance(t, list) else [t]
    target = typ.lower()
    for item in types:
        if not isinstance(item, str):
            continue
        low = item.strip().lower()
        if low == target or low.rsplit("/", 1)[-1] == target:
            return True
    return False


def _int_or_none(value):
    try:
        if value is None or value == "":
            return None
        return int(float(value))
    except Exception:
        return None


def _jobposting_fields(obj: dict) -> dict:
    out: dict = {}
    desc = _clean(str(obj.get("description") or ""))
    if len(desc) >= 20:
        out["description"] = desc[:15000]
    for src_key, dst_key in (("datePosted", "posted_at"), ("validThrough", "expires_at")):
        dt = _dt(obj.get(src_key))
        if dt:
            out[dst_key] = dt
    et = obj.get("employmentType")
    if et:
        out["employment_type"] = et if isinstance(et, str) else ", ".join(map(str, et))
    sal = obj.get("baseSalary") or obj.get("estimatedSalary") or {}
    if isinstance(sal, dict):
        val = sal.get("value")
        if isinstance(val, dict):
            for src_key, dst_key in (("minValue", "salary_min"), ("maxValue", "salary_max")):
                parsed = _int_or_none(val.get(src_key))
                if parsed is not None:
                    out[dst_key] = parsed
            if "salary_min" not in out and val.get("value") is not None:
                parsed = _int_or_none(val.get("value"))
                if parsed is not None:
                    out["salary_min"] = parsed
        elif val is not None:
            parsed = _int_or_none(val)
            if parsed is not None:
                out["salary_min"] = parsed
        for src_key, dst_key in (("minValue", "salary_min"), ("maxValue", "salary_max")):
            if dst_key not in out:
                parsed = _int_or_none(sal.get(src_key))
                if parsed is not None:
                    out[dst_key] = parsed
        if sal.get("currency"):
            out["salary_currency"] = str(sal["currency"])
    loc_type = str(obj.get("jobLocationType") or "").lower()
    if "telecommute" in loc_type or "remote" in loc_type:
        out["work_arrangement"] = "remote"
    elif "hybrid" in loc_type:
        out["work_arrangement"] = "hybrid"
    return out


# ---------------------------------------------------------------- parsers
def _parse_linkedin(h: str) -> dict:
    desc = ""
    for pattern in (
        r'<div class="show-more-less-html__markup[^"]*"[^>]*>(.*?)</div>',
        r'<div class="[^"]*description__text[^"]*"[^>]*>(.*?)</div>',
        r'<section class="[^"]*description[^"]*"[^>]*>(.*?)</section>',
    ):
        m = re.search(pattern, h, re.S | re.I)
        if m:
            desc = _clean(m.group(1))
            if len(desc) >= 20:
                break
    if len(desc) < 20:
        fallback = _parse_html_job(h)
        desc = fallback.get("description") or desc
    out = {"description": desc[:15000] or None}
    if len(desc) < 20:
        out = {**fallback, "description": None}
    return out


def _parse_jobposting(h: str) -> dict:
    out: dict = {}
    for obj in _json_ld_objects(h):
        if not _is_type(obj, "JobPosting"):
            continue
        fields = _jobposting_fields(obj)
        for key, value in fields.items():
            if not out.get(key):
                out[key] = value
        if out.get("description"):
            break
    return out


def _parse_lokerid(h: str) -> dict:
    return _parse_html_job(h)


def _parse_grab(h: str) -> dict:
    try:
        d = json.loads(h)
    except Exception:
        return {}
    if not isinstance(d, dict):
        return {}
    out: dict = {}
    job_ad = d.get("jobAd") if isinstance(d.get("jobAd"), dict) else {}
    sec = job_ad.get("sections") if isinstance(job_ad.get("sections"), dict) else {}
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
    if not out.get("description"):
        sections = d.get("jobAd", {}).get("sections") if isinstance(d.get("jobAd"), dict) else None
        if isinstance(sections, dict):
            texts = []
            for value in sections.values():
                if isinstance(value, dict) and value.get("text"):
                    txt = _clean(str(value["text"]))
                    if len(txt) >= 20:
                        texts.append(txt)
            if texts:
                out["description"] = "\n\n".join(texts)[:15000]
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


class _SectionParser(HTMLParser):
    VOID = {"br", "img", "meta", "link", "input", "hr", "area", "base", "col", "embed", "source"}
    SKIP = {"script", "style", "noscript", "template", "svg"}
    BLOCK = {"br", "p", "li", "tr", "h1", "h2", "h3", "h4", "div", "section"}
    ATTR_RE = re.compile(
        r"(job[-_ ]?(?:detail|description|desc|ad|content)|jobdesc|job_description|"
        r"vacancy[-_ ]?(?:detail|description)|lowongan[-_ ]?(?:detail|description)|"
        r"detail[-_ ]?(?:lowongan|job)|description[-_ ]?(?:job|lowongan)|"
        r"requirements?|responsibilit|qualifications?|jobad)",
        re.I,
    )

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.active = False
        self.depth = 0
        self.skip_depth = 0
        self.buf: list[str] = []
        self.parts: list[str] = []

    @classmethod
    def _matches(cls, attrs) -> bool:
        for key, value in attrs:
            if str(key).lower() not in (
                "class", "id", "itemprop", "data-automation", "data-testid", "data-qa",
            ):
                continue
            if value and cls.ATTR_RE.search(str(value)):
                return True
        return False

    def _finish(self):
        txt = _clean("".join(self.buf))
        if len(txt) >= 20:
            self.parts.append(txt)
        self.active = False
        self.depth = 0
        self.skip_depth = 0
        self.buf = []

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if not self.active:
            if tag in self.SKIP or tag in ("html", "body"):
                return
            if self._matches(attrs):
                self.active = True
                self.depth = 1
                self.skip_depth = 0
                self.buf = []
            return
        if tag in self.SKIP:
            self.skip_depth += 1
            if tag not in self.VOID:
                self.depth += 1
            return
        if tag not in self.VOID:
            self.depth += 1
        if tag in self.BLOCK:
            self.buf.append("\n")

    def handle_startendtag(self, tag, attrs):
        if self.active and not self.skip_depth and tag.lower() in ("br", "p", "li", "tr"):
            self.buf.append("\n")

    def handle_endtag(self, tag):
        tag = tag.lower()
        if not self.active or tag in self.VOID:
            return
        if tag in self.SKIP and self.skip_depth > 0:
            self.skip_depth -= 1
            self.depth -= 1
            if self.depth <= 0:
                self._finish()
            return
        if tag in self.BLOCK:
            self.buf.append("\n")
        self.depth -= 1
        if self.depth <= 0:
            self._finish()

    def handle_data(self, data):
        if self.active and not self.skip_depth:
            self.buf.append(data)


def _section_text(h: str) -> str:
    parser = _SectionParser()
    try:
        parser.feed(h)
    except Exception:
        pass
    chunks = []
    seen = set()
    for txt in parser.parts:
        key = txt[:120]
        if key in seen:
            continue
        seen.add(key)
        chunks.append(txt)
    return "\n\n".join(chunks)[:15000]


_DESC_KEY_RE = re.compile(
    r"^(?:job_?)?(?:description|description_?html|desc|responsibilities|requirements|"
    r"qualifications|role_description|position_description)$",
    re.I,
)


def _collect_descriptions(obj, chunks: list[str], seen: set[str]) -> None:
    if sum(len(c) for c in chunks) >= 15000:
        return
    if isinstance(obj, dict):
        for key, value in obj.items():
            if isinstance(value, str) and _DESC_KEY_RE.search(str(key)):
                txt = _clean(value)
                if len(txt) >= 20 and txt[:100] not in seen:
                    seen.add(txt[:100])
                    chunks.append(txt)
            elif isinstance(value, (dict, list)):
                _collect_descriptions(value, chunks, seen)
    elif isinstance(obj, (list, tuple)):
        for value in obj:
            _collect_descriptions(value, chunks, seen)


def _balanced_object_end(text: str, start: int) -> int:
    if start < 0 or start >= len(text) or text[start] not in "{[":
        return -1
    depth = 0
    in_str = False
    esc = False
    for idx in range(start, len(text)):
        ch = text[idx]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
            elif ch in "{[":
                depth += 1
            elif ch in "}]":
                depth -= 1
                if depth == 0:
                    return idx + 1
    return -1


def _embedded_descriptions(h: str) -> str:
    chunks: list[str] = []
    seen: set[str] = set()
    scripts = re.findall(
        r'<script[^>]*(?:type=["\']application/json["\']|id=["\']__NEXT_DATA__["\'])[^>]*>'
        r'(.*?)</script>',
        h, re.S | re.I,
    )
    for raw in scripts:
        if len(raw) > 1_500_000:
            continue
        doc = _json_doc_from_text(raw)
        if doc is not None:
            _collect_descriptions(doc, chunks, seen)
    for marker in ("window.__INITIAL_STATE__", "window.__NUXT__", "window.__APOLLO_STATE__"):
        idx = h.find(marker)
        if idx < 0:
            continue
        eq = h.find("=", idx + len(marker))
        brace = h.find("{", eq if eq >= 0 else idx)
        if brace < 0:
            continue
        end = _balanced_object_end(h, brace)
        if end > brace:
            raw = h[brace:end]
            if len(raw) <= 1_500_000:
                doc = _json_doc_from_text(raw)
                if doc is not None:
                    _collect_descriptions(doc, chunks, seen)
    return "\n\n".join(chunks)[:15000]


def _meta_description(h: str) -> str:
    best = ""
    for m in re.finditer(r"<meta\b[^>]*>", h, re.I):
        attrs = {
            a.lower(): html_lib.unescape(b or "")
            for a, b in re.findall(r'([A-Za-z_:][-A-Za-z0-9_:.]*)\s*=\s*["\']([^"\']*)["\']', m.group(0))
        }
        key = (attrs.get("name") or attrs.get("property") or attrs.get("itemprop") or "").lower()
        if key in ("description", "og:description", "twitter:description"):
            content = _clean(attrs.get("content") or "")
            if len(content) > len(best):
                best = content
    return best if len(best) >= 20 else ""


def _parse_html_job(h: str) -> dict:
    out = _parse_jobposting(h)
    md = _parse_microdata(h)
    for key, value in md.items():
        if not out.get(key):
            out[key] = value
    if not out.get("description"):
        embedded = _embedded_descriptions(h)
        if embedded:
            out["description"] = embedded[:15000]
    if not out.get("description"):
        section = _section_text(h)
        if section:
            out["description"] = section[:15000]
    if not out.get("description"):
        meta = _meta_description(h)
        if meta:
            out["description"] = meta[:15000]
    return out


def _parse_jsonld(h: str) -> dict:
    return _parse_html_job(h)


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
    if not out.get("description"):
        out = {**_parse_html_job(h), **out}
    else:
        for key, value in _parse_html_job(h).items():
            out.setdefault(key, value)
    return out


def _parse_bca(h: str) -> dict:
    txt = _clean(h)
    i = txt.find("Tentang Pekerjaan")
    if i < 0:
        i = txt.find("Manajemen Development") if "Manajemen Development" in txt else 0
    if i >= 0:
        seg = txt[i:i + 8000]
        out = {"description": seg[:15000]} if len(seg) >= 20 else {}
        if out:
            return out
    return _parse_html_job(h)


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
    if not out.get("description"):
        for key in ("description", "job_description", "job_requirement"):
            desc = _clean(str(data.get(key) or ""))
            if len(desc) >= 20:
                out["description"] = desc[:15000]
                break
    return out


def _workday_posting_info(d):
    if not isinstance(d, dict):
        return None
    jpi = d.get("jobPostingInfo")
    if isinstance(jpi, dict):
        return jpi
    if any(k in d for k in ("jobDescription", "postedOn", "timeType", "remoteType")):
        return d
    return None


def _parse_workday_dict(d) -> dict:
    jpi = _workday_posting_info(d)
    if not jpi:
        return {}
    out: dict = {}
    for key in ("jobDescription", "additionalJobDescription"):
        desc = _clean(str(jpi.get(key) or ""))
        if len(desc) >= 20:
            if out.get("description"):
                out["description"] = (out["description"] + "\n\n" + desc)[:15000]
            else:
                out["description"] = desc[:15000]
    for key in ("startDate", "postedOn", "datePosted"):
        raw = jpi.get(key)
        dt = _dt(raw)
        if not dt and raw:
            m = re.search(r"(\d+)\s+day", str(raw), re.I)
            if m:
                dt = datetime.datetime.now(WIB) - datetime.timedelta(days=int(m.group(1)))
            elif "yesterday" in str(raw).lower():
                dt = datetime.datetime.now(WIB) - datetime.timedelta(days=1)
            elif "today" in str(raw).lower():
                dt = datetime.datetime.now(WIB)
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
    if jpi.get("externalUrl") and "apply_url" not in out:
        out["apply_url"] = str(jpi["externalUrl"])
    return out


def _parse_workday(json_text: str) -> dict:
    d = _json_doc_from_text(json_text)
    if isinstance(d, dict):
        out = _parse_workday_dict(d)
        if out:
            return out
    if "<" in (json_text or ""):
        h = json_text
        for marker in ('"jobPostingInfo"', "jobPostingInfo"):
            idx = h.find(marker)
            if idx < 0:
                continue
            brace = h.find("{", idx + len(marker))
            if brace < 0:
                continue
            end = _balanced_object_end(h, brace)
            if end > brace:
                doc = _json_doc_from_text(h[brace:end])
                if isinstance(doc, dict):
                    out = _parse_workday_dict({"jobPostingInfo": doc})
                    if out:
                        return out
        for raw in re.findall(
            r'<script[^>]*type=["\']application/json["\'][^>]*>(.*?)</script>', h, re.S | re.I
        ):
            doc = _json_doc_from_text(raw)
            if doc is None:
                continue
            for obj in _walk_json_dicts(doc):
                out = _parse_workday_dict(obj)
                if out:
                    return out
        return _parse_html_job(h)
    return {}


def _parse_generic(h: str) -> dict:
    stripped = (h or "").lstrip()
    if stripped[:1] in ("{", "["):
        doc = _json_doc_from_text(h)
        if doc is not None:
            chunks: list[str] = []
            seen: set[str] = set()
            _collect_descriptions(doc, chunks, seen)
            out: dict = {}
            if chunks:
                out["description"] = "\n\n".join(chunks)[:15000]
            if isinstance(doc, dict):
                out.update(_parse_jobposting_fields(doc))
            if out:
                return out
    return _parse_html_job(h)


def _parse_jobposting_fields(doc: dict) -> dict:
    out: dict = {}
    for obj in _walk_json_dicts(doc):
        if _is_type(obj, "JobPosting"):
            out.update({k: v for k, v in _jobposting_fields(obj).items() if v})
    return out


class _ExactAttrTextParser(HTMLParser):
    """Collect visible text from the first element with an exact attribute value."""

    def __init__(self, attr: str, value: str):
        super().__init__(convert_charrefs=True)
        self.attr = attr.lower()
        self.value = value
        self.active = False
        self.done = False
        self.depth = 0
        self.skip_depth = 0
        self.buf: list[str] = []

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if not self.active:
            if tag in _SectionParser.SKIP or tag in ("html", "body"):
                return
            if any(str(k).lower() == self.attr and (v or "") == self.value for k, v in attrs):
                self.active = True
                self.depth = 1
                self.buf = []
            return
        if tag in _SectionParser.SKIP:
            self.skip_depth += 1
            if tag not in _SectionParser.VOID:
                self.depth += 1
            return
        if tag not in _SectionParser.VOID:
            self.depth += 1
        if tag in _SectionParser.BLOCK:
            self.buf.append("\n")

    def handle_endtag(self, tag):
        tag = tag.lower()
        if not self.active or tag in _SectionParser.VOID:
            return
        if tag in _SectionParser.SKIP and self.skip_depth > 0:
            self.skip_depth -= 1
            self.depth -= 1
        else:
            if tag in _SectionParser.BLOCK:
                self.buf.append("\n")
            self.depth -= 1
        if self.depth <= 0:
            self.active = False
            self.done = True

    def handle_data(self, data):
        if self.active and not self.skip_depth and not self.done:
            self.buf.append(data)


def _attr_text(h: str, attr: str, value: str) -> str:
    parser = _ExactAttrTextParser(attr, value)
    try:
        parser.feed(h or "")
    except Exception:
        pass
    return _clean("".join(parser.buf))


def _parse_jobstreet(h: str) -> dict:
    # SEEK/JobStreet wraps the real ad copy in data-automation="jobAdDetails";
    # generic section fallback grabs the whole page (report form/career advice).
    out = _parse_jobposting(h)
    md = _parse_microdata(h)
    for key, value in md.items():
        if not out.get(key):
            out[key] = value
    if not out.get("description"):
        for attr, value in (
            ("data-automation", "jobAdDetails"),
            ("data-automation", "jobDescription"),
            ("data-testid", "job-details"),
        ):
            desc = _attr_text(h, attr, value)
            if len(desc) >= 20:
                out["description"] = desc[:15000]
                break
    if not out.get("description"):
        embedded = _embedded_descriptions(h)
        if embedded:
            out["description"] = embedded[:15000]
    if not out.get("description"):
        meta = _meta_description(h)
        if meta:
            out["description"] = meta[:15000]
    return out


def _parse_workable(h: str) -> dict:
    return _parse_generic(h)


def _parse_html_only(h: str) -> dict:
    return _parse_generic(h)


# ---------------------------------------------------------------- request builders
def _workday_detail_url(row: dict, workday_sites: dict):
    site_cfg = workday_sites.get(row["source"])
    if not site_cfg:
        return None
    host, tenant, site, _company, _pages = site_cfg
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


HTML_DETAIL_KINDS = {
    "jsonld", "html", "talentics", "karirhub", "maganghub", "blibli", "remotive",
    "workable", "disnakerja", "jobstreet",
}


def _build_fetch(kind: str, row: dict, cfg: dict, workday_sites: dict):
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
    if kind in HTML_DETAIL_KINDS:
        if not url:
            return None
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
    if kind == "jobstreet":
        return _parse_jobstreet(text)
    if kind == "workable":
        return _parse_workable(text)
    if kind in ("html", "talentics", "karirhub", "maganghub", "blibli", "remotive", "disnakerja"):
        return _parse_html_only(text)
    return {}


SOURCE_KINDS = {
    "glints": "jsonld",
    "kalibrr": "jsonld",
    "dealls": "jsonld",
    "talentics": "talentics",
    "pwc": "workday",
    "ey": "jsonld",
    "kpmg": "jsonld",
    "deloitte": "jsonld",
    "remotive": "remotive",
    "linkedin": "linkedin",
    "jobstreet": "jobstreet",
    "lokerid": "lokerid",
    "disnakerja": "jsonld",
    "karirhub": "karirhub",
    "kitalulus": "jsonld",
    "accenture": "workday",
    "pwc_campus": "workday",
    "tiket": "workday",
    "ntt": "workday",
    "mufg": "workday",
    "dbs": "workday",
    "uob": "workday",
    "mastercard": "workday",
    "glencore": "workday",
    "astrazeneca": "workday",
    "erm": "workday",
    "jd": "workday",
    "bdx": "workday",
    "grab": "grab",
    "amartha": "workable",
    "ajaib": "workable",
    "dana": "html",
    "traveloka": "traveloka",
    "goto": "html",
    "blibli": "blibli",
    "maganghub": "maganghub",
    "bca": "bca",
    "karircom": "karircom",
    "techinasia": "jsonld",
    "hn_whoishiring": "html",
    # Historical/removed boards may still have active silver rows until swept.
    "jobicy": "jsonld",
    "himalayas": "jsonld",
    "remoteok": "jsonld",
    "weworkremotely": "jsonld",
    "arbeitnow": "jsonld",
    "other": "html",
}

ADAPTER_KINDS = {
    "workday_cxs": "workday",
    "pwc": "workday",
    "linkedin_guest": "linkedin",
    "smartrecruiters": "grab",
    "workable": "workable",
    "consulting_j2w": "jsonld",
}

JSONLD_HTML_SOURCES = {
    "glints", "kalibrr", "dealls", "kitalulus", "deloitte", "ey", "kpmg", "techinasia",
    "disnakerja", "jobicy", "himalayas", "remoteok", "weworkremotely", "arbeitnow",
}


def _kind(adapter: str, source: str) -> str | None:
    if source in SOURCE_KINDS:
        return SOURCE_KINDS[source]
    if adapter in ADAPTER_KINDS:
        return ADAPTER_KINDS[adapter]
    return None


ALLOWED_UPDATE = {
    "description", "posted_at", "expires_at", "apply_url", "salary_min", "salary_max",
    "salary_currency", "work_arrangement", "employment_type",
}
LEGACY_DETAIL_SOURCES = ("jobicy", "himalayas", "remoteok", "weworkremotely", "arbeitnow", "other")


def _normalize_update_value(key: str, value):
    if key == "work_arrangement":
        return normalize_work_arrangement(value) or value
    if key == "employment_type":
        return normalize_employment_type(value) or value
    if key == "salary_currency":
        return str(value).strip().upper() or value
    return value


def _merge_updates(row: dict, fields: dict) -> dict:
    """Filter parsed fields and add a new content_hash when the description changes."""
    changes: dict = {}
    for key, value in (fields or {}).items():
        if key not in ALLOWED_UPDATE or value in (None, ""):
            continue
        value = _normalize_update_value(key, value)
        if key == "description":
            value = str(value)
            if len(value.strip()) < 20:
                continue
        if row.get(key) != value:
            changes[key] = value
    if not changes:
        return {}
    effective = dict(row)
    effective.update(changes)
    new_hash = job_content_hash(
        effective.get("title"), effective.get("company"), effective.get("location"),
        effective.get("work_type"), effective.get("salary_text"), effective.get("extra"),
        effective.get("description"),
    )
    if new_hash != row.get("content_hash"):
        changes["content_hash"] = new_hash
    return changes


def _apply_update(conn, cur, job_key: int, fields: dict, mark_verified: bool = True,
                  row: dict | None = None) -> bool:
    if row is None:
        try:
            cur.execute(
                """SELECT title, company, location, work_type, salary_text, extra,
                          description, content_hash
                   FROM silver.job WHERE job_key = %s""",
                (job_key,),
            )
            fetched = cur.fetchone()
            if isinstance(fetched, dict):
                row = fetched
        except Exception:
            row = None
    if isinstance(row, dict) and "title" in row:
        changes = _merge_updates(row, fields)
    else:
        changes = {}
        for key, value in (fields or {}).items():
            if key not in ALLOWED_UPDATE or value in (None, ""):
                continue
            value = _normalize_update_value(key, value)
            if key == "description" and len(str(value).strip()) < 20:
                continue
            changes[key] = value
    if not changes:
        return False
    sets = []
    vals = []
    for key, value in changes.items():
        sets.append(f"{key} = %s")
        vals.append(value)
    if mark_verified:
        sets.append("last_verified_at = now()")
        sets.append("last_checked_at = now()")
    vals.append(job_key)
    cur.execute(f"UPDATE silver.job SET {', '.join(sets)} WHERE job_key = %s", vals)
    return True


def _throttle_fetcher(fetcher, source: str) -> None:
    throttle = getattr(fetcher, "_throttle", None)
    if callable(throttle):
        throttle(source)


def _browser_workday_detail(fetcher, source: str, url: str):
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        raise SourceBlocked(f"workday browser unavailable: {e}") from e
    cdp = os.environ.get("LOKER_BROWSER_CDP_URL", "http://127.0.0.1:9222")
    allow_launch = os.environ.get("LOKER_ENRICH_BROWSER", "").lower() in ("1", "true", "yes")
    parsed = urllib.parse.urlsplit(url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    status = None
    text = ""
    try:
        with sync_playwright() as p:
            browser = None
            launched = False
            try:
                browser = p.chromium.connect_over_cdp(cdp, timeout=3000)
            except Exception as e:
                if not allow_launch:
                    raise SourceBlocked(f"workday CDP unavailable: {str(e)[:120]}") from e
                try:
                    browser = p.chromium.launch(headless=True)
                    launched = True
                except Exception as le:
                    raise SourceBlocked(f"workday browser launch failed: {str(le)[:120]}") from le
            own_context = False
            context = None
            page = None
            try:
                if browser.contexts:
                    context = browser.contexts[0]
                else:
                    context = browser.new_context(locale="id-ID")
                    own_context = True
                page = context.new_page()
                _throttle_fetcher(fetcher, source)
                try:
                    page.goto(origin, wait_until="domcontentloaded", timeout=15000)
                except Exception:
                    pass
                result = page.evaluate(
                    """async (url) => {
                        const resp = await fetch(url, {
                          credentials: 'include',
                          headers: {Accept: 'application/json'}
                        });
                        return {status: resp.status, text: await resp.text()};
                    }""",
                    url,
                )
                status = int((result or {}).get("status") or 0)
                text = str((result or {}).get("text") or "")
            finally:
                if page is not None:
                    try:
                        page.close()
                    except Exception:
                        pass
                if own_context and context is not None:
                    try:
                        context.close()
                    except Exception:
                        pass
                if launched and browser is not None:
                    try:
                        browser.close()
                    except Exception:
                        pass
    except SourceBlocked:
        raise
    except Exception as e:
        raise SourceBlocked(f"workday browser failed: {str(e)[:140]}") from e
    return fetcher.record_browser_raw(
        source, "enrich", url, text, status=status or None,
        error=None if status == 200 else f"browser http {status}",
    )


def _fetch_workday_detail(fetcher, source: str, row: dict, url: str, workday_sites: dict):
    st = fetcher.shared.setdefault("workday", {}).setdefault(source, {})
    if not st.get("browser_only"):
        if "opener" not in st:
            jar = http.cookiejar.CookieJar()
            st["opener"] = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
            st["warmed"] = False
        site_cfg = workday_sites.get(source)
        host = site_cfg[0] if site_cfg else urllib.parse.urlsplit(url).netloc
        site = site_cfg[2] if site_cfg else ""
        if not st.get("warmed") and site:
            try:
                lr = fetcher.request(
                    source, "enrich", f"https://{host}/en-US/{site}",
                    opener=st["opener"],
                    extra_headers={
                        "Accept": "text/html,application/xhtml+xml",
                        "Accept-Language": "en-US,en;q=0.9",
                    },
                    timeout=20, persist_body=False,
                )
                st["warmed"] = True
                if lr.status in (403, 429):
                    st["browser_only"] = True
            except SourceBlocked:
                st["browser_only"] = True
            except Exception:
                st["warmed"] = True
        if not st.get("browser_only"):
            try:
                res = fetcher.request(
                    source, "enrich", url, opener=st.get("opener"),
                    extra_headers={
                        "Accept": "application/json",
                        "Referer": f"https://{host}/en-US/{site}" if site else None,
                        "Origin": f"https://{host}",
                        "Accept-Language": None,
                    },
                    timeout=25, persist_body=False,
                )
            except SourceBlocked:
                st["browser_only"] = True
                res = None
            if res is not None:
                if res.status in (403, 429):
                    st["browser_only"] = True
                else:
                    return res
    return _browser_workday_detail(fetcher, source, url)


def _fetch_jobstreet_detail(fetcher, source: str, row: dict, url: str):
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        raise SourceBlocked(f"jobstreet CDP unavailable: {e}") from e
    cdp = os.environ.get("LOKER_BROWSER_CDP_URL", "http://127.0.0.1:9222")
    html = ""
    try:
        with sync_playwright() as p:
            try:
                browser = p.chromium.connect_over_cdp(cdp, timeout=5000)
            except Exception as e:
                raise SourceBlocked(f"jobstreet CDP unavailable: {str(e)[:120]}") from e
            context = browser.new_context(locale="id-ID")
            page = context.new_page()
            try:
                _throttle_fetcher(fetcher, source)
                page.goto(url, wait_until="domcontentloaded", timeout=45000)
                try:
                    page.wait_for_selector(
                        '[data-automation="jobAdDetails"], script[type="application/ld+json"]',
                        timeout=12000,
                    )
                except Exception:
                    pass
                html = page.content()
            finally:
                try:
                    context.close()
                except Exception:
                    pass
    except SourceBlocked:
        raise
    except Exception as e:
        raise SourceBlocked(f"jobstreet CDP failed: {str(e)[:140]}") from e
    low = html[:6000].lower()
    if "challenge-platform" in low or "just a moment" in low:
        res = fetcher.record_browser_raw(
            source, "enrich", url, html, status=200, error="cloudflare challenge",
        )
        fetcher.mark_parse(res.fetch_id, False, "cloudflare challenge")
        return res
    return fetcher.record_browser_raw(source, "enrich", url, html, status=200)


def _fetch_detail(fetcher, source: str, kind: str, row: dict, cfg: dict, workday_sites: dict):
    built = _build_fetch(kind, row, cfg, workday_sites)
    if not built:
        return None, None
    method, url, data, headers = built
    if kind == "jobstreet":
        return _fetch_jobstreet_detail(fetcher, source, row, url), url
    if kind == "workday":
        return _fetch_workday_detail(fetcher, source, row, url, workday_sites), url
    res = fetcher.request(source, "enrich", url, method=method, data=data,
                          extra_headers=headers, timeout=25, persist_body=False)
    if res.status == 429:
        try:
            backoff = float(os.environ.get("LOKER_ENRICH_429_SLEEP", "5") or 0)
        except ValueError:
            backoff = 5.0
        if backoff > 0:
            time.sleep(backoff)
        res = fetcher.request(source, "enrich", url, method=method, data=data,
                              extra_headers=headers, timeout=25, persist_body=False)
    return res, url


def run_enrich(conn, source: str = "linkedin", limit: int = 10, delay: float = 0.0,
               eligible_only: bool = False) -> dict:
    cfg = load_cfg()
    srcs = sources_map(cfg)
    from .adapters import WORKDAY_SITES

    if source in ("all", "*"):
        wanted = None
    else:
        wanted = [x.strip() for x in source.split(",") if x.strip()]
    kinds_by_source: dict[str, str] = {}
    for name, c in srcs.items():
        if not c.get("enabled", True):
            continue
        k = _kind(c.get("adapter") or name, name)
        if k:
            kinds_by_source[name] = k
    if wanted is None:
        for legacy in LEGACY_DETAIL_SOURCES:
            k = _kind("", legacy)
            if k:
                kinds_by_source.setdefault(legacy, k)
    else:
        selected = {}
        for name in wanted:
            if name in kinds_by_source:
                selected[name] = kinds_by_source[name]
                continue
            adapter = (srcs.get(name) or {}).get("adapter") or name
            k = _kind(adapter, name)
            if k:
                selected[name] = k
        kinds_by_source = selected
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
    for legacy in LEGACY_DETAIL_SOURCES:
        fetcher.sources.setdefault(legacy, {"rate_rps": 0.5, "jitter_ms": 1000})

    total_updated = total_failed = 0
    stats_by_source: dict[str, dict] = {
        sname: {
            "picked": 0, "updated": 0, "failed": 0,
            "remaining_without_description": None,
            "remaining_eligible_without_description": None,
            "last_error": "",
        }
        for sname in kinds_by_source
    }
    phases = ["eligible"] if eligible_only else ["eligible", "noneligible"]
    for phase in phases:
        for sname, kind in kinds_by_source.items():
            st = stats_by_source[sname]
            if sname in fetcher._blocked:
                continue
            if phase == "noneligible":
                try:
                    cur.execute(
                        """SELECT count(*) AS n FROM silver.job
                           WHERE source=%s AND status='active' AND eligible
                             AND (description IS NULL OR length(btrim(description)) < 20)""",
                        (sname,),
                    )
                    rem_eligible = int(cur.fetchone()["n"])
                except Exception:
                    rem_eligible = 0
                st["remaining_eligible_without_description"] = rem_eligible
                if rem_eligible > 0:
                    continue
            phase_limit = limit if phase == "eligible" else max(0, limit - st["picked"])
            if phase_limit <= 0:
                continue
            q = ("""SELECT job_key, source, external_id, canonical_url, title, company,
                           location, work_type, salary_text, extra, description, content_hash
                    FROM silver.job
                    WHERE source = %s AND status = 'active'
                      AND (description IS NULL OR length(btrim(description)) < 20)""")
            q += " AND eligible" if phase == "eligible" else " AND NOT eligible"
            q += " ORDER BY last_seen DESC NULLS LAST, job_key LIMIT %s"
            cur.execute(q, (sname, phase_limit))
            rows = cur.fetchall()
            st["picked"] += len(rows)
            for i, row in enumerate(rows):
                if sname in fetcher._blocked:
                    st["failed"] += 1
                    st["last_error"] = fetcher.blocked_reasons.get(sname, "blocked")
                    break
                try:
                    res, _url = _fetch_detail(fetcher, sname, kind, row, cfg, WORKDAY_SITES)
                    if res is None:
                        st["failed"] += 1
                        st["last_error"] = "cannot build detail URL"
                        continue
                    if res.status in (404, 410):
                        cur.execute(
                            """UPDATE silver.job
                               SET status='closed', status_reason=%s, closed_at=COALESCE(closed_at, now()),
                                   last_checked_at=now(), last_verified_at=now()
                               WHERE job_key=%s""",
                            (f"enrich_http_{res.status}", row["job_key"]),
                        )
                        conn.commit()
                        fetcher.mark_parse(res.fetch_id, False, f"http {res.status}")
                        st["failed"] += 1
                        st["last_error"] = f"http {res.status}"
                        continue
                    if res.status != 200:
                        fetcher.mark_parse(res.fetch_id, False, f"http {res.status}")
                        st["failed"] += 1
                        st["last_error"] = f"http {res.status}"
                        continue
                    fields = _parse_for(kind, res.text)
                    ok = _apply_update(conn, cur, row["job_key"], fields, row=row)
                    conn.commit()
                    fetcher.mark_parse(res.fetch_id, bool(fields))
                    if ok:
                        st["updated"] += 1
                    else:
                        st["failed"] += 1
                        st["last_error"] = "no fields parsed"
                except SourceBlocked as e:
                    st["failed"] += 1
                    st["last_error"] = sanitize_error(e, 200)
                    break
                except Exception as e:  # noqa: BLE001
                    try:
                        conn.rollback()
                    except Exception:
                        pass
                    st["failed"] += 1
                    st["last_error"] = sanitize_error(f"{type(e).__name__}: {e}", 160)
                if delay > 0 and i < len(rows) - 1:
                    time.sleep(delay)

    coverage_summary = None
    for sname, kind in kinds_by_source.items():
        st = stats_by_source[sname]
        try:
            q2 = ("SELECT count(*) AS n FROM silver.job WHERE source=%s AND status='active' "
                  "AND (description IS NULL OR length(btrim(description)) < 20)")
            if eligible_only:
                q2 += " AND eligible"
            cur.execute(q2, (sname,))
            st["remaining_without_description"] = int(cur.fetchone()["n"])
            cur.execute(
                """SELECT count(*) AS n FROM silver.job
                   WHERE source=%s AND status='active' AND eligible
                     AND (description IS NULL OR length(btrim(description)) < 20)""",
                (sname,),
            )
            st["remaining_eligible_without_description"] = int(cur.fetchone()["n"])
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
        if sname in LEGACY_DETAIL_SOURCES and st["picked"] == 0 and st["remaining_without_description"] in (0, None):
            stats_by_source.pop(sname, None)
            continue
        total_updated += st["updated"]
        total_failed += st["failed"]

    try:
        from . import coverage
        coverage_summary = coverage.report(conn)["summary"]
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
    meta = {"sources": stats_by_source, "updated": total_updated, "failed": total_failed}
    if coverage_summary is not None:
        meta["coverage"] = coverage_summary
    cur.execute(
        "UPDATE ops.run SET finished_at=now(), status='ok', fetched=%s, parsed=%s, meta=%s::jsonb WHERE run_id=%s",
        (total_updated + total_failed, total_updated, json.dumps(meta, default=str), run_id),
    )
    conn.commit()
    out = {"run_id": run_id, "source": source, "updated": total_updated,
           "failed": total_failed, "sources": stats_by_source}
    if coverage_summary is not None:
        out["coverage"] = coverage_summary
    return out
