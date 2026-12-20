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
WORK_ARRANGEMENTS = ("remote", "hybrid", "onsite")
EMPLOYMENT_TYPES = (
    "full_time", "part_time", "contract", "internship", "temporary", "freelance",
)
_SALARY_MULTIPLIERS = {
    "juta": 1_000_000, "jt": 1_000_000, "million": 1_000_000,
    "miliar": 1_000_000_000, "milyar": 1_000_000_000,
    "ribu": 1_000, "rb": 1_000, "k": 1_000, "thousand": 1_000,
}
_NUM_RE = re.compile(r"\d[\d.,]*")


def norm_text(s: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def normalize_work_arrangement(value) -> str | None:
    """Canonical work arrangement (remote/hybrid/onsite), or None when unknown."""
    text = norm_text(s_(value))
    if not text:
        return None
    if "hybrid" in text or "hibrid" in text:
        return "hybrid"
    if any(x in text for x in (
        "remote", "wfh", "work from home", "bekerja dari rumah", "kerja dari rumah",
    )):
        return "remote"
    if any(x in text for x in ("onsite", "on site", "wfo", "work from office", "office")):
        return "onsite"
    return None


def normalize_employment_type(value) -> str | None:
    """Canonical employment type, or None when unknown."""
    text = norm_text(s_(value))
    if not text:
        return None
    if "intern" in text or "magang" in text:
        return "internship"
    if ("part" in text and "time" in text) or "paruh waktu" in text:
        return "part_time"
    if "contract" in text or "kontrak" in text or "fixed term" in text:
        return "contract"
    if "temporary" in text or text == "temp" or "sementara" in text:
        return "temporary"
    if "freelance" in text or "lepas" in text or "self employed" in text:
        return "freelance"
    if (("full" in text and "time" in text) or "fulltime" in text
            or "permanent" in text or "permanen" in text
            or "penuh waktu" in text or "tetap" in text):
        return "full_time"
    return None


def normalize_work_type(value) -> dict[str, str | None]:
    """Normalize a source work_type string into arrangement + employment type."""
    return {
        "work_arrangement": normalize_work_arrangement(value),
        "employment_type": normalize_employment_type(value),
    }


def _int_or_none(value):
    if value in (None, ""):
        return None
    try:
        n = int(float(value))
    except (TypeError, ValueError):
        return None
    return n if n >= 0 else None


def _salary_number(token: str) -> float | None:
    t = token.strip(".,")
    if not t:
        return None
    if "," in t and "." in t:
        if t.rfind(",") > t.rfind("."):
            t = t.replace(".", "").replace(",", ".")
        else:
            t = t.replace(",", "")
    elif "," in t:
        if re.fullmatch(r"\d{1,3}(,\d{3})+", t):
            t = t.replace(",", "")
        else:
            t = t.replace(",", ".")
    elif "." in t and re.fullmatch(r"\d{1,3}(?:\.\d{3})+", t):
        t = t.replace(".", "")
    try:
        value = float(t)
    except ValueError:
        return None
    return value if value > 0 else None


def _salary_currency(text: str) -> str | None:
    low = text.lower()
    if re.search(r"(?:\bs\s*\$)|\bsgd\b", low):
        return "SGD"
    if re.search(r"(?:\brp\.?|\bidr\b|\brupiah\b)", low):
        return "IDR"
    if re.search(r"(?:\bus\s*\$|\busd\b|\bdollars?\b|\$)", low):
        return "USD"
    if re.search(r"(?:\brm\b|\bmyr\b)", low):
        return "MYR"
    if re.search(r"(?:€|\beur\b|\beuros?\b)", low):
        return "EUR"
    if re.search(r"(?:£|\bgbp\b|\bpounds?\b)", low):
        return "GBP"
    return None


def parse_salary(text) -> dict:
    """Parse common ID/EN salary strings into structured min/max/currency.

    Returns source-provided units (no period conversion). Missing/unparseable
    values stay None; ranges with min > max are ignored.
    """
    raw = s_(text)
    empty = {"salary_min": None, "salary_max": None, "salary_currency": None}
    if not raw:
        return empty
    currency = _salary_currency(raw)
    global_mult = 1
    mult_match = re.search(
        r"\b(juta|jt|million|miliar|milyar|ribu|rb|thousand)\b", raw.lower()
    )
    if mult_match:
        global_mult = _SALARY_MULTIPLIERS[mult_match.group(1)]
    elif re.search(r"\d\s*k\b", raw.lower()):
        global_mult = 1_000
    values: list[int] = []
    for m in _NUM_RE.finditer(raw):
        token = m.group(0)
        after = raw[m.end():m.end() + 20].lower()
        suffix = re.match(r"\s*([a-z]+)", after)
        mult = global_mult
        if suffix and suffix.group(1) in _SALARY_MULTIPLIERS:
            mult = _SALARY_MULTIPLIERS[suffix.group(1)]
        num = _salary_number(token)
        if num is None:
            continue
        amount = int(round(num * mult))
        if amount <= 0:
            continue
        if currency is None and global_mult == 1 and amount < 100_000:
            continue
        values.append(amount)
    if not values:
        return empty
    sal_min = values[0]
    sal_max = values[1] if len(values) > 1 else None
    if sal_max is not None and sal_min > sal_max:
        return empty
    if currency is None and global_mult > 1:
        currency = "IDR"
    return {
        "salary_min": sal_min,
        "salary_max": sal_max,
        "salary_currency": currency,
    }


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
    host = (p.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    path = re.sub(r"/+", "/", p.path or "/")
    if len(path) > 1:
        path = path.rstrip("/")
    if host == "linkedin.com" or host.endswith(".linkedin.com"):
        m = re.search(r"/jobs/view/(?:[^/]*?-)?(\d{6,})", path)
        if m:
            return f"https://www.linkedin.com/jobs/view/{m.group(1)}/"
        return f"https://www.linkedin.com{path}"
    if (host == "jobstreet.com" or host.endswith(".jobstreet.com")
            or host.endswith(".jobstreet.co.id")):
        m = re.search(r"/job/(\d{5,})", path)
        if m:
            return f"https://id.jobstreet.com/job/{m.group(1)}"
        return f"https://id.jobstreet.com{path}"
    # generic: drop query & fragment (tersimpan di URL tidak dipakai untuk listing API)
    return f"{scheme}://{host}{path}"


def infer_source_from_url(url: str) -> str:
    h = (urlsplit(url).hostname or "").lower()
    if h.startswith("www."):
        h = h[4:]
    table = [
        ("linkedin.com", "linkedin"),
        ("jobstreet.com", "jobstreet"),
        ("jobstreet.co.id", "jobstreet"),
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
        ("kpmg.com", "kpmg"),
        ("deloitte.com", "deloitte"),
        ("pwc.com", "pwc"),
    ]
    for needle, src in table:
        if h == needle or h.endswith("." + needle):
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
    work_arrangement = normalize_work_arrangement(rec.get("work_arrangement")) \
        or normalize_work_arrangement(work_type)
    if work_arrangement is None and is_remote:
        work_arrangement = "remote"
    employment_type = normalize_employment_type(rec.get("employment_type")) \
        or normalize_employment_type(work_type)
    parsed_salary = parse_salary(salary_text)
    salary_min = _int_or_none(rec.get("salary_min"))
    salary_max = _int_or_none(rec.get("salary_max"))
    salary_currency = s_(rec.get("salary_currency")).upper() or None
    if salary_min is None:
        salary_min = parsed_salary["salary_min"]
    if salary_max is None:
        salary_max = parsed_salary["salary_max"]
    if salary_currency is None:
        salary_currency = parsed_salary["salary_currency"]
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
        "work_arrangement": work_arrangement,
        "employment_type": employment_type,
        "salary_min": salary_min,
        "salary_max": salary_max,
        "salary_currency": salary_currency,
    }
