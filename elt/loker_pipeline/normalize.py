"""Normalisasi URL/teks + evaluasi kelayakan digest (dari config.taxonomy-style YAML)."""
from __future__ import annotations

import hashlib
import re
from urllib.parse import urlsplit

MAJOR_CITIES = [
    "jakarta", "surabaya", "bandung", "medan", "semarang", "yogyakarta", "jogja",
    "surakarta", "solo", "denpasar", "makassar", "balikpapan", "malang", "batam",
    "tangerang", "bekasi", "depok", "bogor", "banten", "padang", "palembang", "pekanbaru",
]
SPECIAL_LOC = ("remote", "anywhere", "worldwide")


def norm_text(s: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def s_(v) -> str:
    """Coerce nilai (str/None/list/angka) ke string strip."""
    if v is None:
        return ""
    if isinstance(v, str):
        return v.strip()
    if isinstance(v, (list, tuple)):
        return ", ".join(str(x).strip() for x in v if x is not None).strip()
    return str(v).strip()


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")


def city_bucket(location: str | None) -> str:
    loc = (location or "").lower()
    for c in MAJOR_CITIES:
        if c in loc:
            return c
    first = re.split(r"[,\-/|]", loc)[0]
    first = re.sub(r"[^a-z ]+", "", first).strip()
    if first in ("", "indonesia", "remote", "anywhere", "worldwide"):
        return ""
    return first[:40]


def canonical_url(url: str, source: str | None = None) -> str:
    url = s_(url)
    if not url:
        return ""
    if "://" not in url:
        url = "https://" + url
    try:
        p = urlsplit(url)
    except Exception:
        return url
    scheme = (p.scheme or "https").lower()
    host = (p.netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    path = re.sub(r"/+", "/", p.path or "/")
    if len(path) > 1:
        path = path.rstrip("/")
    if "linkedin.com" in host:
        m = re.search(r"/jobs/view/(?:[^/]*?-)?(\d{6,})", path)
        if m:
            return f"https://www.linkedin.com/jobs/view/{m.group(1)}/"
        return f"https://www.linkedin.com{path}"
    if "jobstreet" in host:
        m = re.search(r"/job/(\d{5,})", path)
        if m:
            return f"https://id.jobstreet.com/job/{m.group(1)}"
        return f"https://id.jobstreet.com{path}"
    # generic: drop query & fragment (tersimpan di URL tidak dipakai untuk listing API)
    return f"{scheme}://{host}{path}"


def infer_source_from_url(url: str) -> str:
    h = (urlsplit(url).netloc or "").lower()
    table = [
        ("linkedin.com", "linkedin"),
        ("jobstreet", "jobstreet"),
        ("glints.com", "glints"),
        ("kalibrr.com", "kalibrr"),
        ("dealls.com", "dealls"),
        ("talentics.id", "talentics"),
        ("remoteok.com", "remoteok"),
        ("remotive.com", "remotive"),
        ("himalayas.app", "himalayas"),
        ("jobicy.com", "jobicy"),
        ("arbeitnow.com", "arbeitnow"),
        ("weworkremotely.com", "weworkremotely"),
        ("ey.com", "ey"),
        ("kpmg", "kpmg"),
        ("deloitte.com", "deloitte"),
        ("pwc", "pwc"),
    ]
    for needle, src in table:
        if needle in h:
            return src
    return "other"


def external_id_from_url(url: str) -> str:
    u = canonical_url(url)
    m = re.search(r"/jobs/view/(\d{6,})", u)
    if m:
        return m.group(1)
    m = re.search(r"/job/(\d{5,})", u)
    if m:
        return m.group(1)
    m = re.search(r"/jobs/([0-9a-f-]{16,})", u, re.I)
    if m:
        return m.group(1)
    m = re.search(r"([0-9a-f]{8}-[0-9a-f-]{27,})", u, re.I)
    if m:
        return m.group(1)
    return hashlib.sha1(u.encode()).hexdigest()[:16]


def loc_in_focus(loc: str, evcfg: dict) -> bool:
    loc_norm = re.sub(r"\s+", " ", (loc or "").lower())
    if any(d in loc_norm for d in evcfg["districts"]):
        return True
    if any(c in loc_norm for c in evcfg["cities"] if c != "indonesia"):
        return True
    rest = loc_norm.replace("indonesia", "").strip(" ,-–();")
    return rest in ("", "remote", "anywhere", "worldwide")


def build_eval_config(tax: dict) -> dict:
    families = []
    for name, spec in (tax.get("families") or {}).items():
        families.append({
            "name": name,
            "include": [str(x).lower() for x in (spec.get("include") or [])],
            "exclude": [str(x).lower() for x in (spec.get("exclude") or [])],
        })
    tr = tax.get("title_rules") or {}
    locs = tax.get("locations") or {}
    return {
        "families": families,
        "noise": [str(x).lower() for x in tr.get("noise") or []],
        "block": [str(x).lower() for x in tr.get("block") or []],
        "boost": [str(x).lower() for x in tr.get("boost") or []],
        "cities": [str(x).lower() for x in locs.get("cities") or []],
        "districts": [str(x).lower() for x in locs.get("districts") or []],
        "special": [str(x).lower() for x in locs.get("special") or []],
    }


def job_content_hash(title, company, location, work_type, salary_text, extra, description) -> str:
    """Stable content hash shared by ingest and enrichment (description-aware)."""
    return hashlib.sha256(
        "|".join([
            norm_text(title), norm_text(company), (location or "").lower(),
            (work_type or "").lower(), str(salary_text or "").lower(),
            str(extra or "").lower(), (description or "").lower()[:2000],
        ]).encode()
    ).hexdigest()


def evaluate(rec: dict, evcfg: dict) -> dict:
    """Compute normalized/derived fields for a raw record (tidak menyentuh DB)."""
    title = s_(rec.get("title"))
    company = s_(rec.get("company"))
    location = s_(rec.get("location"))
    work_type = s_(rec.get("work_type"))
    salary_text = s_(rec.get("salary_text") or rec.get("salary"))
    extra = s_(rec.get("extra"))
    description = s_(rec.get("description")) or None
    t = title.lower()
    loc = location.lower()
    wt = work_type.lower()

    is_remote = ("remote" in wt) or ("remote" in loc)
    loc_ok = is_remote or loc_in_focus(loc, evcfg)
    boost_hit = [b for b in evcfg["boost"] if b in t]
    fresh_flag = ("fresh-grad" in extra.lower()) or any(b in ("fresh grad", "fresh graduate", "graduate", "trainee", "intern", "magang") for b in boost_hit)
    noise_hit = any(n in t for n in evcfg["noise"])
    block_hit = any(b in t for b in evcfg["block"]) and not boost_hit

    role_family = None
    include_hits = 0
    for fam in evcfg["families"]:
        matched = [x for x in fam["include"] if x and x in t]
        if not matched:
            continue
        if any(ex and ex in t for ex in fam["exclude"]):
            continue
        role_family = fam["name"]
        include_hits = len(set(matched))
        break
    if role_family is None:
        # untuk skor, hitung match lintas semua family juga (walau kena exclude)
        include_hits = len({x for fam in evcfg["families"] for x in fam["include"] if x and x in t})

    reject = None
    if noise_hit:
        reject = "judul noise (di luar peran target)"
    elif block_hit:
        reject = "level senior/lead/manager"
    elif role_family is None:
        reject = "bukan peran data/AI"
    elif not loc_ok:
        reject = "lokasi di luar fokus"
    eligible = reject is None

    score = include_hits
    if boost_hit:
        score += 3
    if fresh_flag:
        score += 2
    if is_remote:
        score += 2
    if loc_in_focus(loc, evcfg) and "indonesia" not in loc:
        score += 2
    elif loc_in_focus(loc, evcfg):
        score += 1

    tn = norm_text(title)
    cn = norm_text(company)
    cb = city_bucket(location)
    dedupe_sig = f"{tn}|{cn}|{cb}"
    ch = job_content_hash(title, company, location, work_type, salary_text, extra, description)

    return {
        "title_norm": tn,
        "company_norm": cn,
        "city_bucket": cb,
        "dedupe_sig": dedupe_sig,
        "is_remote": is_remote,
        "location_focus": loc_ok,
        "fresh_flag": fresh_flag,
        "role_family": role_family,
        "eligible": eligible,
        "reject_reason": reject,
        "score": score,
        "content_hash": ch,
        "salary_text": salary_text,
        "extra": extra,
    }
