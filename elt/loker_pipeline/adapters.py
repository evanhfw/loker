"""Adapter per sumber: fetch (via RunContext -> Fetcher) + parse menjadi record mentah.

Record dict keys: source, external_id, title, company, location, work_type, salary_text,
extra, url, description, posted_at.
"""
from __future__ import annotations

import datetime
import html as html_lib
import http.cookiejar
import json
import os
import re
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

from .fetcher import AdapterError, RunContext
from .normalize import (
    normalize_employment_type,
    normalize_work_arrangement,
    parse_salary,
)

WIB = ZoneInfo("Asia/Jakarta")

TIMEOUT = 25


def _rec(source, ext, title, company, location, work_type, url, salary="", extra="",
         description=None, posted_at=None, expires_at=None, apply_url=None,
         salary_min=None, salary_max=None, salary_currency=None, work_arrangement=None,
         employment_type=None):
    parsed = parse_salary(salary)
    wt = (work_type or "").strip()
    return {
        "source": source,
        "external_id": None if ext is None else str(ext),
        "title": (title or "").strip(),
        "company": (company or "").strip(),
        "location": (location or "").strip(),
        "work_type": wt,
        "salary_text": (salary or "").strip(),
        "extra": (extra or "").strip(),
        "url": (url or "").strip(),
        "description": description,
        "posted_at": posted_at,
        "expires_at": expires_at,
        "apply_url": apply_url,
        "salary_min": salary_min if salary_min is not None else parsed["salary_min"],
        "salary_max": salary_max if salary_max is not None else parsed["salary_max"],
        "salary_currency": (str(salary_currency).upper() if salary_currency else None)
        or parsed["salary_currency"],
        "work_arrangement": normalize_work_arrangement(work_arrangement)
        or normalize_work_arrangement(wt),
        "employment_type": normalize_employment_type(employment_type)
        or normalize_employment_type(wt),
    }


def _load_json(ctx: RunContext, res) -> dict | list:
    try:
        return json.loads(res.text)
    except Exception as e:
        ctx.mark_parse(res.fetch_id, False, f"parse json: {e}")
        raise AdapterError(f"parse json: {e}") from e


def _slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")


def _next_data(html: str):
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    return json.loads(m.group(1)) if m else None


# ---------------------------------------------------------------- Glints
def adapter_glints(ctx: RunContext, q: dict):
    kw = ctx.keyword or ""
    url = "https://glints.com/id/opportunities/jobs/explore?keyword=" + urllib.parse.quote(kw) + "&country=ID"
    res = ctx.get(url)
    try:
        nd = _next_data(res.text)
        jobs = (((nd or {}).get("props") or {}).get("pageProps") or {}).get("initialJobs", {}).get("jobsInPage") or []
        if nd is None:
            raise ValueError("no __NEXT_DATA__")
    except Exception as e:
        ctx.mark_parse(res.fetch_id, False, f"parse glints: {e}")
        raise AdapterError(f"parse glints: {e}") from e
    out = []
    for j in jobs:
        loc = ""
        if isinstance(j.get("location"), dict):
            loc = j["location"].get("formattedName") or ""
        loc = loc or " / ".join(filter(None, [j.get("citySubDivision"), (j.get("country") or {}).get("name")]))
        wa = (j.get("workArrangementOption") or "").upper()
        miny = j.get("minYearsOfExperience")
        if isinstance(miny, (int, float)) and miny >= 3:
            continue
        extra = ""
        if miny is not None:
            extra = f"exp min {miny}y"
        if j.get("salaries"):
            extra += " | ada info gaji (lihat link)"
        title = j.get("title")
        out.append(_rec(
            "glints", j.get("id"), title, (j.get("company") or {}).get("name"), loc,
            wa or "ONSITE",
            "https://glints.com/id/opportunities/jobs/" + _slugify(title or "") + "/" + str(j.get("id")),
            extra=extra,
        ))
    return out


# ---------------------------------------------------------------- Kalibrr
def adapter_kalibrr(ctx: RunContext, q: dict):
    kw = ctx.keyword or ""
    url = "https://www.kalibrr.com/kjs/job_board/search?limit=30&offset=0&text=" + urllib.parse.quote(kw)
    res = ctx.get(url)
    data = _load_json(ctx, res)
    out = []
    for j in (data or {}).get("jobs", []):
        wx = str(j.get("workExperience") or "")
        if re.search(r"\b([3-9]|[1-9][0-9])\s*(?:-|\+)?\s*(?:to\s*\d+\s*)?(?:years?|tahun)", wx, re.I):
            continue
        if re.search(r"senior|lead|principal|manager|head", wx, re.I) and "junior" not in wx.lower():
            continue
        flags = []
        if j.get("isWorkFromHome"):
            flags.append("WFH")
        if j.get("isHybrid"):
            flags.append("hybrid")
        if j.get("isOpenToFreshGrads"):
            flags.append("fresh-grad OK")
        sal = ""
        if j.get("salaryShown") and (j.get("baseSalary") or j.get("maximumSalary")):
            sal = f"{j.get('baseSalary') or '?'}-{j.get('maximumSalary') or '?'} {j.get('salaryCurrency') or ''}".strip()
        code = ((j.get("company") or {}).get("code") or "x")
        url_job = f"https://www.kalibrr.com/c/{code}/jobs/{j.get('id')}/{j.get('slug')}"
        gloc = j.get("googleLocation")
        loc = "Indonesia"
        if isinstance(gloc, dict):
            ac = gloc.get("addressComponents") or {}
            loc = ", ".join(str(v) for v in (ac.get("city"), ac.get("region")) if v) or "Indonesia"
        comp = j.get("companyName") or (j.get("company") or {}).get("name") or j.get("companyInfo")
        out.append(_rec("kalibrr", j.get("id"), j.get("name"), comp, loc[:60],
                        " / ".join(flags) or str(j.get("tenure") or ""), url_job, sal, extra=wx[:60],
                        employment_type=j.get("tenure")))
    return out


# ---------------------------------------------------------------- RemoteOK
def adapter_remoteok(ctx: RunContext, q: dict):
    res = ctx.get("https://remoteok.com/api")
    data = _load_json(ctx, res)
    out = []
    for j in data if isinstance(data, list) else []:
        if not isinstance(j, dict) or not j.get("position"):
            continue
        desc = _strip_tags(j.get("description") or "")
        out.append(_rec(
            "remoteok", j.get("id"), j.get("position"), j.get("company"),
            j.get("location") or "Remote (global)", "REMOTE", j.get("url") or "",
            j.get("salary") or "", extra=", ".join((j.get("tags") or [])[:6]),
            description=(desc[:15000] or None),
        ))
    return out


# ---------------------------------------------------------------- Remotive
def adapter_remotive(ctx: RunContext, q: dict):
    kw = ctx.keyword or "data"
    url = "https://remotive.com/api/remote-jobs?search=" + urllib.parse.quote(kw) + "&limit=25"
    res = ctx.get(url)
    data = _load_json(ctx, res)
    out = []
    for j in (data or {}).get("jobs", []):
        desc = _strip_tags(j.get("description") or "")
        out.append(_rec(
            "remotive", j.get("id"), j.get("title"), j.get("company_name"),
            j.get("candidate_required_location") or "Remote", "REMOTE", j.get("url") or "",
            j.get("salary") or "", extra=j.get("job_type") or "",
            description=(desc[:15000] or None),
        ))
    return out


# ---------------------------------------------------------------- Dealls
def adapter_dealls(ctx: RunContext, q: dict):
    kw = ctx.keyword or ""
    u = ("https://api.sejutacita.id/v1/explore-job/job?page=1&limit=50&published=true"
         "&status=active&search=" + urllib.parse.quote(kw))
    res = ctx.get(u, extra_headers={
        "Accept": "application/json", "Origin": "https://dealls.com", "Referer": "https://dealls.com/",
    })
    data = _load_json(ctx, res)
    docs = ((data or {}).get("data") or {}).get("docs") or []
    out = []
    for d in docs:
        co = d.get("company") or {}
        sal = d.get("salaryRange") or {}
        salary = ""
        if sal.get("start") and sal.get("end"):
            salary = f"Rp{sal['start']:,.0f}-{sal['end']:,.0f}".replace(",", ".")
        city = (d.get("city") or {}).get("name") or ""
        country = (d.get("country") or {}).get("name") or ""
        comp_slug = co.get("slug") or _slugify(co.get("name"))
        url = f"https://dealls.com/loker/{d.get('slug') or _slugify(d.get('role'))}~{comp_slug}"
        out.append(_rec("dealls", d.get("id"), d.get("role"), co.get("name"),
                        ", ".join(x for x in (city, country) if x), d.get("workplaceType") or "",
                        url, salary, ",".join(d.get("employmentTypes") or [])))
    return out


# ---------------------------------------------------------------- Talentics
def _talentics_session(ctx: RunContext):
    st = ctx.shared.setdefault("talentics", {})
    if "opener" not in st:
        jar = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
        res = ctx.get("https://jobs.talentics.id/jobs", opener=opener)
        m = re.search(r'name="csrf-token"\s+content="([^"]+)"', res.text)
        st["opener"] = opener
        st["token"] = m.group(1) if m else ""
    return st


def adapter_talentics(ctx: RunContext, q: dict):
    st = _talentics_session(ctx)
    kw = ctx.keyword or ""
    u = "https://jobs.talentics.id/ajaxs/jobs?page=1&search=" + urllib.parse.quote(kw)
    res = ctx.get(u, opener=st["opener"], extra_headers={
        "Accept": "application/json", "X-Requested-With": "XMLHttpRequest",
        "X-CSRF-TOKEN": st["token"], "Referer": "https://jobs.talentics.id/jobs",
    })
    data = _load_json(ctx, res)
    items = (data or {}).get("data") or []
    out = []
    for it in items:
        org = it.get("organization") or {}
        org_slug = org.get("slug") or _slugify(it.get("organization_name"))
        url = f"https://jobs.talentics.id/{org_slug}/{it.get('slug')}"
        extra = " ".join(str(x) for x in (it.get("level"), it.get("type")) if x)
        out.append(_rec("talentics", it.get("job_id") or it.get("id"), it.get("title"),
                        it.get("organization_name"), it.get("location"), it.get("workplace") or "",
                        url, "", extra))
    return out


# ---------------------------------------------------------------- Himalayas / Jobicy / Arbeitnow / WWR
def adapter_himalayas(ctx: RunContext, q: dict):
    res = ctx.get("https://himalayas.app/jobs/api?limit=100")
    data = _load_json(ctx, res)
    out = []
    for j in (data or {}).get("jobs", []):
        loc = ", ".join(j.get("locationRestrictions") or []) or "Remote (global)"
        salary = ""
        if j.get("minSalary") and j.get("maxSalary"):
            salary = f"{j.get('currency') or ''} {j['minSalary']}-{j['maxSalary']} {j.get('salaryPeriod') or ''}".strip()
        desc = _strip_tags(j.get("description") or j.get("excerpt") or "")
        out.append(_rec("himalayas", j.get("guid"), j.get("title"), j.get("companyName"),
                        loc, "REMOTE", j.get("guid"), salary, j.get("seniority") or "",
                        description=(desc[:15000] or None)))
    return out


def adapter_jobicy(ctx: RunContext, q: dict):
    res = ctx.get("https://jobicy.com/api/v2/remote-jobs?count=50")
    data = _load_json(ctx, res)
    out = []
    for j in (data or {}).get("jobs", []):
        extra = " ".join(list(j.get("jobType") or []) + [j.get("jobLevel") or ""]).strip()
        desc = _strip_tags(j.get("jobDescription") or j.get("jobExcerpt") or "")
        out.append(_rec("jobicy", j.get("id"), j.get("jobTitle"), j.get("companyName"),
                        j.get("jobGeo") or "Remote", "REMOTE", j.get("url"), "", extra,
                        description=(desc[:15000] or None)))
    return out


def adapter_arbeitnow(ctx: RunContext, q: dict):
    pages = int(ctx.params.get("pages", 2) or 2)
    out = []
    for page in range(1, pages + 1):
        res = ctx.get(f"https://www.arbeitnow.com/api/job-board-api?page={page}")
        data = _load_json(ctx, res)
        for j in (data or {}).get("data", []):
            if not j.get("remote"):
                continue
            desc = _strip_tags(j.get("description") or "")
            out.append(_rec("arbeitnow", j.get("slug"), j.get("title"), j.get("company_name"),
                            "Remote (global)", "REMOTE", j.get("url"), "",
                            ", ".join(j.get("tags") or [])[:60],
                            description=(desc[:15000] or None)))
    return out


def adapter_weworkremotely(ctx: RunContext, q: dict):
    res = ctx.get("https://weworkremotely.com/remote-jobs.rss")
    xml = res.text
    out = []
    for block in re.findall(r"<item>(.*?)</item>", xml, re.S):
        tm = re.search(r"<title>(.*?)</title>", block, re.S)
        lm = re.search(r"<link>(.*?)</link>", block, re.S)
        rm = re.search(r"<region>(.*?)</region>", block, re.S)
        if not tm or not lm:
            continue
        raw = html_lib.unescape(re.sub(r"<!\[CDATA\[|\]\]>", "", tm.group(1))).strip()
        company, _, title = raw.partition(": ")
        if not title:
            company, title = "", raw
        loc = html_lib.unescape(rm.group(1)).strip() if rm else "Remote (global)"
        link = lm.group(1).strip()
        dm = re.search(r"<description>(.*?)</description>", block, re.S)
        desc = _strip_tags(dm.group(1)) if dm else ""
        out.append(_rec("weworkremotely", link, title, company, loc, "REMOTE", link,
                        description=(desc[:15000] or None)))
    return out


# ---------------------------------------------------------------- Consulting J2W (EY/KPMG/Deloitte)
J2W_SITES = {
    "ey": ("https://careers.ey.com", "EY", "https://careers.ey.com/ey/search/?q=&locationsearch=Indonesia"),
    "kpmg": ("https://careersatadvisory.kpmg.co.id", "KPMG",
             "https://careersatadvisory.kpmg.co.id/search/?q=&locationsearch=Indonesia"),
    "deloitte": ("https://jobs.sea.deloitte.com", "Deloitte",
                 "https://jobs.sea.deloitte.com/search/?q=&locationsearch=Indonesia&locale=en_GB"),
}


def adapter_consulting_j2w(ctx: RunContext, q: dict):
    src = ctx.source
    base, company, listing = J2W_SITES[src]
    out = []
    for start in (0, 25):
        url = listing + (f"&startrow={start}" if start else "")
        res = ctx.get(url)
        html = res.text
        for row in re.findall(r'<tr class="data-row">(.*?)</tr>', html, re.S):
            link = re.search(r'href="([^"]*/job/[^"]+)"', row)
            tm = re.search(r'class="jobTitle-link"[^>]*>(.*?)</a>', row, re.S)
            if not link or not tm:
                continue
            title = html_lib.unescape(re.sub(r"<[^>]+>", "", tm.group(1))).strip()
            lm = re.search(r'class="jobLocation"[^>]*>(.*?)</span>', row, re.S)
            loc = html_lib.unescape(re.sub(r"<[^>]+>", "", lm.group(1))).strip() if lm else ""
            loc = re.sub(r"\s*\+\d+\s*more…?\s*$", "", loc)
            jid = re.search(r"/(\d+)/?$", link.group(1))
            out.append(_rec(src, jid.group(1) if jid else link.group(1), title, company, loc,
                            "Full time", base + html_lib.unescape(link.group(1))))
        for tile in re.findall(r'<li class="job-tile[^"]*"(.*?)</li>', html, re.S):
            link = re.search(r'data-url="([^"]*/job/[^"]+)"', tile) or \
                re.search(r'href="([^"]*/job/[^"]+)"', tile)
            tm = re.search(r'class="jobTitle-link[^"]*"[^>]*>(.*?)</a>', tile, re.S)
            if not link or not tm:
                continue
            title = html_lib.unescape(re.sub(r"<[^>]+>", "", tm.group(1))).strip()
            lm = re.search(r'class="jobLocation[^"]*"[^>]*>(.*?)</span>', tile, re.S)
            loc = html_lib.unescape(re.sub(r"<[^>]+>", "", lm.group(1))).strip() if lm else ""
            if not loc:
                seg = link.group(1).split("/")[2] if link.group(1).count("/") >= 2 else ""
                loc = seg.split("-")[0]
            jid = re.search(r"/(\d+)/?$", link.group(1))
            out.append(_rec(src, jid.group(1) if jid else link.group(1), title, company, loc,
                            "Full time", base + html_lib.unescape(link.group(1))))
    return out


# ---------------------------------------------------------------- PwC Workday CWS
def adapter_pwc(ctx: RunContext, q: dict):
    u = "https://pwc.wd3.myworkdayjobs.com/wday/cxs/pwc/Global_Experienced_Careers/jobs"
    out = []
    for offset in (0, 20, 40, 60):
        body = json.dumps({"appliedFacets": {}, "limit": 20, "offset": offset,
                           "searchText": "Indonesia"}).encode()
        res = ctx.get(u, method="POST", data=body, extra_headers={
            "Content-Type": "application/json", "Accept": "application/json",
        })
        data = _load_json(ctx, res)
        posts = (data or {}).get("jobPostings") or []
        for p in posts:
            loc = p.get("locationsText") or ""
            jid = (p.get("bulletFields") or [p.get("externalPath")])[0]
            out.append(_rec(
                "pwc", jid, p.get("title"), "PwC", loc, p.get("timeType") or "",
                "https://pwc.wd3.myworkdayjobs.com/en-US/Global_Experienced_Careers" + (p.get("externalPath") or ""),
            ))
        if len(posts) < 20:
            break
    return out


# ---------------------------------------------------------------- LinkedIn guest API
def adapter_linkedin_guest(ctx: RunContext, q: dict):
    kw = ctx.keyword or ""
    pages = int(ctx.params.get("pages", 2) or 2)
    out = []
    for start in [0, 25][:pages]:
        url = ("https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search?keywords="
               + urllib.parse.quote(kw) + "&location=Indonesia&f_TPR=r604800&f_E=1%2C2&start=" + str(start))
        res = ctx.get(url)
        h = res.text
        low = h[:5000].lower()
        cards = h.split("<li>")[1:]
        parsed = []
        for c in cards:
            u = re.search(r'href="(https://[a-z]{0,3}\.?linkedin\.com/jobs/view/[^"?#]+)', c)
            if not u:
                continue
            tm = re.search(r'base-search-card__title"[^>]*>(.*?)</h3>', c, re.S)
            if not tm:
                tm = re.search(r'class="[^"]*sr-only[^"]*"[^>]*>(.*?)</span>', c, re.S)
            if not tm:
                continue
            co = re.search(r'base-search-card__subtitle"[^>]*>(.*?)</h4>', c, re.S)
            lo = re.search(r'job-search-card__location"[^>]*>(.*?)</(?:span|div)>', c, re.S)
            sa = re.search(r'job-search-card__salary-info"[^>]*>(.*?)</span>', c, re.S)

            def clean(s):
                s = re.sub(r"<[^>]+>", " ", s or "")
                return html_lib.unescape(re.sub(r"\s+", " ", s)).strip()

            raw_url = u.group(1)
            m = re.search(r"/jobs/view/[^\"?#]*?(\d{8,12})(?:[/\"?#]|$)", raw_url)
            if not m:
                continue
            url_job = f"https://www.linkedin.com/jobs/view/{m.group(1)}/"
            parsed.append(_rec(
                "linkedin", m.group(1), clean(tm.group(1)), clean(co.group(1)) if co else "",
                clean(lo.group(1)) if lo else "", "", url_job, clean(sa.group(1)) if sa else "",
            ))
        if not parsed and ("authwall" in low or "checkpoint" in low or ("sign in" in low and len(h) < 5000)):
            ctx.mark_parse(res.fetch_id, False, "authwall")
            raise AdapterError("linkedin authwall")
        out.extend(parsed)
    return out


# ---------------------------------------------------------------- JobStreet via Chromium CDP
def adapter_jobstreet_cdp(ctx: RunContext, q: dict):
    path = ctx.params.get("path") or ctx.keyword or "data-analyst-jobs"
    url = f"https://id.jobstreet.com/{path}"
    if "?" not in url:
        url += "?daterange=7&sortmode=ListedDate"
    items = []
    html = ""
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        raise AdapterError(f"playwright import: {e}") from e
    try:
        with sync_playwright() as p:
            browser = p.chromium.connect_over_cdp("http://127.0.0.1:9222", timeout=20000)
            context = browser.new_context(locale="id-ID")
            try:
                page = context.new_page()
                page.set_default_timeout(30000)
                page.goto(url, wait_until="domcontentloaded", timeout=45000)
                try:
                    page.wait_for_selector('article[data-automation="normalJob"]', timeout=15000)
                except Exception:
                    pass
                html = page.content()
                low = html[:3000].lower()
                if "challenge-platform" in low or "just a moment" in low:
                    fr = ctx.record_browser(url, html, status=200)
                    ctx.mark_parse(fr.fetch_id, False, "cloudflare challenge")
                    raise AdapterError("jobstreet cloudflare challenge")
                arts = page.locator('article[data-automation="normalJob"]')
                n = arts.count()
                for i in range(min(n, 100)):
                    a = arts.nth(i)

                    def txt(sel):
                        try:
                            loc = a.locator(sel)
                            if loc.count() == 0:
                                return ""
                            return (loc.first.inner_text() or "").strip()
                        except Exception:
                            return ""

                    title = txt('[data-automation="jobTitle"]')
                    company = txt('[data-automation="jobCompany"]')
                    location = txt('[data-automation="jobLocation"]')
                    salary = txt('[data-automation="jobSalary"]')
                    href = ""
                    try:
                        href = a.locator('[data-automation="jobTitle"]').first.get_attribute("href") or ""
                    except Exception:
                        pass
                    if href.startswith("/"):
                        href = "https://id.jobstreet.com" + href
                    if not title or not href:
                        continue
                    items.append(_rec("jobstreet", None, title, company, location, "",
                                      href, salary, ""))
            finally:
                try:
                    context.close()
                except Exception:
                    pass
    except AdapterError:
        raise
    except Exception as e:
        try:
            fr = ctx.record_browser(url, "", status=None, error=f"CDP: {e}"[:300])
            ctx.mark_parse(fr.fetch_id, False, f"CDP: {e}"[:300])
        except Exception:
            pass
        raise AdapterError(f"jobstreet CDP: {e}") from e

    fr = ctx.record_browser(url, html, status=200)
    ctx.mark_parse(fr.fetch_id, True)
    return items


# ---------------------------------------------------------------- helpers baru
def _wib_dt(s):
    if not s:
        return None
    try:
        s = str(s).strip().replace("Z", "+00:00")
        if "T" not in s:
            s = s.replace(" ", "T")
        d = datetime.datetime.fromisoformat(s[:19])
        if d.tzinfo is None:
            d = d.replace(tzinfo=WIB)
        return d
    except Exception:
        return None


def _strip_tags(s: str) -> str:
    s = re.sub(r"<[^>]+>", " ", s or "")
    return re.sub(r"\s+", " ", html_lib.unescape(s)).strip()


def _extract_embedded_array(h: str, marker: str = '"jobs":['):
    i = h.find(marker)
    if i < 0:
        return []
    start = h.find("[", i)
    if start < 0:
        return []
    depth = 0
    in_str = False
    esc = False
    for idx in range(start, len(h)):
        ch = h[idx]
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
            elif ch == "[":
                depth += 1
            elif ch == "]":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(h[start:idx + 1])
                    except Exception:
                        return []
    return []


# ---------------------------------------------------------------- Loker.id
def adapter_lokerid(ctx: RunContext, q: dict):
    kw = ctx.keyword or ""
    url = "https://www.loker.id/cari-lowongan-kerja?q=" + urllib.parse.quote(kw)
    res = ctx.get(url)
    h = res.text
    jobs = _extract_embedded_array(h)
    if not jobs:
        return []
    url_map = {}
    m = re.search(r'<script type="application/ld\+json">(.*?)</script>', h, re.S)
    if m:
        try:
            ld = json.loads(m.group(1))
            for el in ((ld.get("mainEntity") or {}).get("itemListElement") or []):
                u = el.get("url") or ""
                url_map[u.rsplit("/", 1)[-1].removesuffix(".html")] = u
        except Exception:
            pass
    out = []
    for j in jobs:
        slug = j.get("slug") or ""
        u = url_map.get(slug) or f"https://www.loker.id/lowongan/{slug}.html"
        title = j.get("title") or ""
        if not title:
            continue
        remote = bool(j.get("is_remote"))
        jt = j.get("job_type") or ""
        wt = ("REMOTE " + jt).strip() if remote else jt
        extra = " | ".join(x for x in [((j.get("level") or {}).get("name")), j.get("category")] if x)
        out.append(_rec(
            "lokerid", j.get("id"), title, j.get("company_name"), j.get("location"), wt, u,
            j.get("job_salary") or "", extra=extra,
            posted_at=_wib_dt(j.get("published_at") or j.get("post_date")),
        ))
    return out


# ---------------------------------------------------------------- Disnakerja
def adapter_disnakerja(ctx: RunContext, q: dict):
    kw = ctx.keyword or ""
    url = ("https://disnakerja.com/wp-json/wp/v2/posts?search=" + urllib.parse.quote(kw)
           + "&per_page=10&page=1&_fields=id,date,link,title,content")
    res = ctx.get(url, extra_headers={"Accept": "application/json"})
    data = _load_json(ctx, res)
    if not isinstance(data, list):
        return []
    out = []
    for p in data:
        content = (p.get("content") or {}).get("rendered") if isinstance(p.get("content"), dict) else ""
        text = _strip_tags(content)
        if kw and kw.lower() not in text.lower():
            continue
        post_title = _strip_tags((p.get("title") or {}).get("rendered") or "")
        role = None
        if kw:
            m = re.search(
                r"((?:Tenaga Ahli|Tenaga|Staff|Staf|Analis|Analyst|Posisi|Jabatan|Sebagai|Bagian|"
                r"Konsultan|Spesialis|Specialist|Officer|Manager|Manajer)[^.;:\n]{0,35}?"
                + re.escape(kw) + r")", text, re.I,
            )
            if m:
                role = re.sub(r"\s+", " ", m.group(1)).strip()[:120]
        if not role:
            m = re.search(re.escape(kw), text, re.I)
            if m:
                prefix = text[max(0, m.start() - 45):m.start()]
                prefix = re.split(r"[.;:\n|]", prefix)[-1]
                prefix = re.sub(r"^\s*\d+[.)]?\s*", "", prefix)
                prefix = re.sub(r"[^A-Za-z/&()\- ]", " ", prefix)
                prefix = re.sub(r"\s+", " ", prefix).strip()[-35:]
                matched = text[m.start():m.end()]
                role = ((prefix + " " + matched).strip() if prefix else matched)[:120]
            else:
                role = kw.title()
        loc = "Indonesia"
        lm = re.search(r"(?:Penempatan|Lokasi(?: Kerja)?)\s*[:\-]\s*([A-Za-z .'/-]{3,50})", text, re.I)
        if lm:
            cand = lm.group(1).strip(" .,-")
            if cand and cand.lower() not in {"penempatan", "lokasi", "kerja", "penempatan kerja"}:
                loc = cand
        out.append(_rec(
            "disnakerja", p.get("id"), role, post_title, loc, "", p.get("link"), "",
            extra="Disnakerja", description=text[:12000] or None,
            posted_at=_wib_dt(p.get("date")),
        ))
    return out


# ---------------------------------------------------------------- Karirhub Kemnaker
def adapter_karirhub(ctx: RunContext, q: dict):
    pages = int(ctx.params.get("pages", 3) or 3)
    out = []
    seen = set()
    for page in range(1, pages + 1):
        url = "https://karirhub.kemnaker.go.id/lowongan-dalam-negeri/lowongan"
        if page > 1:
            url += f"?page={page}"
        try:
            res = ctx.get(url)
        except Exception:
            break
        h = res.text
        cards = re.findall(
            r'<h4[^>]*>\s*<a[^>]*href="(/lowongan-dalam-negeri/lowongan/[^"]+)"[^>]*>(.*?)</a>\s*</h4>\s*<p[^>]*>(.*?)</p>',
            h, re.S,
        )
        added = 0
        for path, t, comp in cards:
            if path in seen:
                continue
            seen.add(path)
            added += 1
            title = html_lib.unescape(re.sub(r"<[^>]+>", "", t)).strip()
            company = html_lib.unescape(re.sub(r"<[^>]+>", "", comp)).strip()
            out.append(_rec("karirhub", path.rsplit("/", 1)[-1], title, company, "Indonesia", "",
                            "https://karirhub.kemnaker.go.id" + path, "", extra="Karirhub Kemnaker"))
        if added == 0:
            break
    return out


# ---------------------------------------------------------------- Kitalulus
def adapter_kitalulus(ctx: RunContext, q: dict):
    res = ctx.get("https://www.kitalulus.com/lowongan")
    h = res.text
    out = []
    seen = set()
    for m in re.finditer(r'href="(/lowongan/detail/[^"]+)"', h):
        path = m.group(1)
        if path in seen:
            continue
        seg = h[m.end():m.end() + 2200]
        tm = re.search(r'<h3[^>]*title="([^"]+)"', seg)
        if not tm:
            tm = re.search(r"<h3[^>]*>(.*?)</h3>", seg, re.S)
        if not tm:
            continue
        title = html_lib.unescape(re.sub(r"<[^>]+>", "", tm.group(1))).strip()
        cm = re.search(r'<p[^>]*title="([^"]+)"', seg)
        company = html_lib.unescape(cm.group(1)).strip() if cm else ""
        seen.add(path)
        out.append(_rec("kitalulus", path.rsplit("/", 1)[-1], title, company, "Indonesia", "",
                        "https://www.kitalulus.com" + path))
    return out


# ---------------------------------------------------------------- Workday CWS (multi-tenant)
# source -> (host, tenant, site, company, max_pages)
WORKDAY_SITES = {
    "pwc": ("pwc.wd3.myworkdayjobs.com", "pwc", "Global_Experienced_Careers", "PwC", 4),
    "accenture": ("accenture.wd103.myworkdayjobs.com", "accenture", "AccentureCareers", "Accenture", 7),
    "pwc_campus": ("pwc.wd3.myworkdayjobs.com", "pwc", "Global_Campus_Careers", "PwC", 3),
    "tiket": ("tiketdotcom.wd3.myworkdayjobs.com", "tiketdotcom", "Tiket_Careers", "Tiket.com", 1),
    "ntt": ("nttlimited.wd3.myworkdayjobs.com", "nttlimited", "NTT_Careers", "NTT", 3),
    "mufg": ("mufgub.wd3.myworkdayjobs.com", "mufgub", "MUFG-Careers", "MUFG", 1),
    "dbs": ("dbs.wd3.myworkdayjobs.com", "dbs", "DBS_Careers", "DBS", 7),
    "uob": ("uobgroup.wd3.myworkdayjobs.com", "uobgroup", "UOBExternal", "UOB", 10),
    "mastercard": ("mastercard.wd1.myworkdayjobs.com", "mastercard", "CorporateCareers", "Mastercard", 1),
    "glencore": ("glencorecorp.wd3.myworkdayjobs.com", "glencorecorp", "External", "Glencore", 1),
    "astrazeneca": ("astrazeneca.wd3.myworkdayjobs.com", "astrazeneca", "Careers", "AstraZeneca", 1),
    "erm": ("erm.wd3.myworkdayjobs.com", "erm", "ERM_Careers", "ERM", 1),
    "jd": ("jd.wd103.myworkdayjobs.com", "jd", "careers_at_jd", "JD", 10),
    "bdx": ("bdx.wd1.myworkdayjobs.com", "bdx", "EXTERNAL_CAREER_SITE_INDONESIA", "BD", 1),
}


def adapter_workday_cxs(ctx: RunContext, q: dict):
    cfg = WORKDAY_SITES.get(ctx.source)
    if not cfg:
        raise AdapterError(f"workday site unknown: {ctx.source}")
    host, tenant, site, company, max_pages = cfg
    url = f"https://{host}/wday/cxs/{tenant}/{site}/jobs"
    out = []
    offset = 0
    total = None
    for _ in range(max_pages):
        body = json.dumps({"appliedFacets": {}, "limit": 20, "offset": offset,
                           "searchText": "Indonesia"}).encode()
        res = ctx.get(url, method="POST", data=body, extra_headers={
            "Content-Type": "application/json", "Accept": "application/json",
        })
        data = _load_json(ctx, res)
        posts = data.get("jobPostings") or []
        if total is None:
            total = int(data.get("total") or 0)
        for p in posts:
            bf = p.get("bulletFields") or []
            ext = str(bf[0]) if bf else (p.get("externalPath") or "").rstrip("/").rsplit("/", 1)[-1]
            loc = bf[1] if len(bf) > 1 else (p.get("locationsText") or "Indonesia")
            out.append(_rec(
                ctx.source, ext or None, p.get("title"), company, loc,
                p.get("timeType") or "",
                f"https://{host}/en-US/{site}{p.get('externalPath') or ''}",
                extra=p.get("postedOn") or "",
            ))
        if len(posts) < 20:
            break
        offset += 20
        if total and offset >= total:
            break
    return out


# ---------------------------------------------------------------- SmartRecruiters (Grab)
SMART_SLUGS = {"grab": ("grab", "Grab")}


def adapter_smartrecruiters(ctx: RunContext, q: dict):
    slug, company = SMART_SLUGS.get(ctx.source, (ctx.source, ctx.source.title()))
    out = []
    offset = 0
    for _ in range(10):
        url = f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=100&offset={offset}"
        res = ctx.get(url, extra_headers={"Accept": "application/json"})
        data = _load_json(ctx, res)
        items = data.get("content") or []
        for it in items:
            loc = it.get("location") or {}
            if (loc.get("country") or "").lower() != "id":
                continue
            city = loc.get("city") or ""
            full = loc.get("fullLocation") or ""
            locname = city or full or "Indonesia"
            ext = str(it.get("id") or "")
            wt = ((it.get("typeOfEmployment") or {}).get("label") or "")
            extra = " | ".join(x for x in [
                (it.get("experienceLevel") or {}).get("label"),
                (it.get("department") or {}).get("label"),
            ] if x)
            out.append(_rec(ctx.source, ext, it.get("name"), company, locname, wt,
                            f"https://jobs.smartrecruiters.com/{slug}/{ext}", extra=extra))
        total = int(data.get("totalFound") or 0)
        offset += len(items)
        if len(items) < 100 or offset >= total:
            break
    return out


# ---------------------------------------------------------------- Workable (Amartha/Ajaib)
WORKABLE_SLUGS = {"amartha": ("amartha", "Amartha"), "ajaib": ("ajaib", "Ajaib")}


def adapter_workable(ctx: RunContext, q: dict):
    slug, company = WORKABLE_SLUGS.get(ctx.source, (ctx.source, ctx.source.title()))
    res = ctx.get(f"https://apply.workable.com/api/v1/widget/accounts/{slug}?details=true",
                  extra_headers={"Accept": "application/json"})
    data = _load_json(ctx, res)
    out = []
    for j in data.get("jobs") or []:
        country = j.get("country") or ""
        if country and "indonesia" not in country.lower():
            continue
        city = j.get("city") or ""
        locname = ", ".join(x for x in (city, "Indonesia") if x) or "Indonesia"
        ext = j.get("shortcode") or j.get("code") or j.get("id")
        url = j.get("url") or f"https://apply.workable.com/{slug}/j/{j.get('shortcode')}"
        extra = " | ".join(str(x) for x in [j.get("department"), j.get("experience")] if x)
        posted = _wib_dt(j.get("published_on"))
        out.append(_rec(ctx.source, ext, j.get("title"), company, locname,
                        j.get("employment_type") or "", url, "",
                        extra=extra, description=j.get("description") or None,
                        posted_at=posted))
    return out


# ---------------------------------------------------------------- DANA Career
def adapter_dana(ctx: RunContext, q: dict):
    res = ctx.get("https://api.career.dana.id/api/career/jobs",
                  extra_headers={"Accept": "application/json"})
    data = _load_json(ctx, res)
    out = []
    for cat in data.get("data") or []:
        cat_name = cat.get("name") or ""
        for j in cat.get("jobs") or []:
            title = (j.get("title") or "").strip()
            if not title:
                continue
            loc = j.get("location") or "Indonesia"
            wt = j.get("employmentType") or ""
            desc = j.get("description") or j.get("shortDescription") or ""
            out.append(_rec(
                "dana", j.get("jobId"), title, "DANA Indonesia", loc, wt,
                f"https://www.career.dana.id/jobs/{j.get('jobId')}", "",
                extra=" | ".join(x for x in [cat_name, j.get("department")] if x),
                description=(desc[:15000] if desc else None),
                posted_at=_wib_dt(j.get("openedAt")),
            ))
    return out


# ---------------------------------------------------------------- Traveloka
def adapter_traveloka(ctx: RunContext, q: dict):
    res = ctx.get("https://careers.traveloka.com/api/career/jobs/search?limit=100&page=1",
                  extra_headers={"Accept": "application/json"})
    data = _load_json(ctx, res).get("data") or {}
    out = []
    for j in data.get("jobs") or []:
        rid = j.get("requisitionId") or ""
        title = (j.get("title") or "").strip()
        if not title:
            continue
        link = j.get("link") or f"/jobs/{rid}"
        posted = None
        c = j.get("createdAt")
        if isinstance(c, (int, float)):
            try:
                posted = datetime.datetime.fromtimestamp(c / 1000.0, tz=WIB)
            except Exception:
                posted = None
        out.append(_rec(
            "traveloka", rid, title, "Traveloka", j.get("location") or "Indonesia",
            j.get("employmentType") or "", "https://careers.traveloka.com" + link, "",
            extra=j.get("department") or "", posted_at=posted,
        ))
    return out


# ---------------------------------------------------------------- Lever (GoTo)
LEVER_SLUGS = {"goto": ("GoToGroup", "GoTo")}


def adapter_lever(ctx: RunContext, q: dict):
    slug, company = LEVER_SLUGS.get(ctx.source, (ctx.source, ctx.source.title()))
    res = ctx.get(f"https://api.lever.co/v0/postings/{slug}?mode=json",
                  extra_headers={"Accept": "application/json"})
    data = _load_json(ctx, res)
    if not isinstance(data, list):
        return []
    out = []
    for j in data:
        cats = j.get("categories") or {}
        loc = cats.get("location") or ", ".join(cats.get("allLocations") or []) or "Indonesia"
        posted = None
        c = j.get("createdAt")
        if isinstance(c, (int, float)):
            try:
                posted = datetime.datetime.fromtimestamp(c / 1000.0, tz=WIB)
            except Exception:
                posted = None
        extra = " | ".join(x for x in [j.get("workplaceType"), cats.get("department"), cats.get("team")] if x)
        desc = j.get("descriptionPlain") or ""
        out.append(_rec(
            ctx.source, j.get("id"), j.get("text"), company, loc,
            cats.get("commitment") or "", j.get("hostedUrl") or "",
            "", extra=extra, description=(desc[:15000] or None), posted_at=posted,
        ))
    return out


# ---------------------------------------------------------------- Blibli
def adapter_blibli(ctx: RunContext, q: dict):
    res = ctx.get("https://careers.blibli.com/ext/api/fetch-jobs",
                  extra_headers={"Accept": "application/json"})
    data = _load_json(ctx, res)
    out = []
    for j in data.get("responseObject") or []:
        title = (j.get("jobName") or "").strip()
        if not title or "TEST_JOB" in title.upper():
            continue
        if str(j.get("active")).lower() not in ("true", "1"):
            continue
        code = j.get("jobCode") or title
        loc = (j.get("locations") or "").strip() or "Indonesia"
        y = j.get("experience") or ""
        out.append(_rec(
            "blibli", code, title, j.get("companyName") or "Blibli Group", loc,
            j.get("employmentType") or "",
            "https://careers.blibli.com/job-detail?jobCode=" + urllib.parse.quote(str(code)),
            "",
            extra=" | ".join(x for x in [j.get("department"), y, j.get("companyCode")] if x),
        ))
    return out


# ---------------------------------------------------------------- Maganghub (Kemnaker)
def adapter_maganghub(ctx: RunContext, q: dict):
    pages = int(ctx.params.get("pages", 3) or 3)
    out = []
    seen = set()
    for page in range(1, pages + 1):
        url = "https://maganghub.kemnaker.go.id/magang-nasional/lowongan"
        if page > 1:
            url += f"?page={page}"
        try:
            res = ctx.get(url)
        except Exception:
            break
        h = res.text
        cards = re.findall(
            r'<a[^>]*href="(/magang-nasional/lowongan/[^"]+)"[^>]*>(.*?)</a>', h, re.S,
        )
        added = 0
        for path, body in cards:
            if path in seen:
                continue
            tm = re.search(r"<h3[^>]*>(.*?)</h3>", body, re.S)
            if not tm:
                continue
            title = html_lib.unescape(re.sub(r"<[^>]+>", "", tm.group(1))).strip()
            ps = re.findall(r"<p[^>]*>(.*?)</p>", body, re.S)
            company = html_lib.unescape(re.sub(r"<[^>]+>", "", ps[0])).strip() if ps else ""
            category = html_lib.unescape(re.sub(r"<[^>]+>", "", ps[1])).strip() if len(ps) > 1 else ""
            seen.add(path)
            added += 1
            out.append(_rec(
                "maganghub", path.rsplit("/", 1)[-1], title, company, "Indonesia", "Magang",
                "https://maganghub.kemnaker.go.id" + path, "",
                extra=category,
            ))
        if added == 0:
            break
    return out


# ---------------------------------------------------------------- BCA Careers
def adapter_bca(ctx: RunContext, q: dict):
    res = ctx.get("https://karir.bca.co.id/candidate/api/job-information",
                  extra_headers={"Accept": "application/json"})
    data = _load_json(ctx, res)
    items = ((data.get("output_schema") or {}).get("job_information_list") or [])
    out = []
    for it in items:
        title = (it.get("job_title") or "").strip()
        if not title:
            continue
        locs = it.get("placement_location") or []
        loc = ", ".join(str(x) for x in locs if x) or "Indonesia"
        link = it.get("job_link") or ""
        out.append(_rec(
            "bca", it.get("job_information_id"), title, "BCA", loc,
            it.get("experience_level") or "",
            "https://karir.bca.co.id/candidate/id/career/" + link, "",
            extra=it.get("job_function_name") or "",
        ))
    return out


# ---------------------------------------------------------------- Karir.com
def adapter_karircom(ctx: RunContext, q: dict):
    url = "https://gateway2-beta.karir.com/v2/search/opportunities"
    payload = {
        "keyword": "", "location_ids": [], "company_ids": [], "industry_ids": [],
        "job_function_ids": [], "degree_ids": [], "locale": "id", "limit": 20,
        "offset": 0, "level": "", "min_employee": 0, "max_employee": 50,
        "is_opportunity": True, "sort_order": "newest", "is_recomendation": False,
        "is_preference": False, "is_choice_opportunity": False,
    }
    out = []
    offset = 0
    for _ in range(10):
        payload["offset"] = offset
        res = ctx.get(url, method="POST", data=json.dumps(payload).encode(),
                      extra_headers={"Content-Type": "application/json", "Accept": "application/json",
                                     "Origin": "https://karir.com", "Referer": "https://karir.com/"})
        data = _load_json(ctx, res)
        d = data.get("data") or {}
        items = d.get("opportunities") or []
        for it in items:
            title = (it.get("job_position") or "").strip()
            oid = it.get("id")
            if not title or oid is None:
                continue
            lo, hi = it.get("salary_lower"), it.get("salary_upper")
            sal = ""
            if lo and hi:
                sal = f"Rp {int(lo):,} - {int(hi):,}".replace(",", ".")
            elif lo:
                sal = f"Rp {int(lo):,}".replace(",", ".")
            exp = None
            for key in ("expires_at", "expired_at", "valid_through", "validThrough"):
                if it.get(key):
                    exp = _wib_dt(it.get(key))
                    if exp:
                        break
            out.append(_rec(
                "karircom", oid, title, it.get("company_name") or "", it.get("description") or "",
                "", f"https://karir.com/search-lowongan/job/{oid}", sal,
                extra=it.get("salary_info") or "",
                posted_at=_wib_dt(it.get("posted_at")),
                expires_at=exp,
            ))
        total = int(d.get("total_opportunities") or 0)
        offset += len(items)
        if not items or offset >= total:
            break
    return out


# ---------------------------------------------------------------- HN Who's Hiring (Algolia)
HN_SEARCH_URL = (
    "https://hn.algolia.com/api/v1/search?"
    "query=Ask%20HN%3A%20Who%20is%20hiring%3F&tags=story&hitsPerPage=1"
)
HN_ITEM_URL = "https://hn.algolia.com/api/v1/items/{story_id}"


def _hn_lines(text: str) -> list[str]:
    raw = re.sub(r"</p\s*>|<br\s*/?>|<p[^>]*>", "\n", text or "", flags=re.I)
    raw = html_lib.unescape(re.sub(r"<[^>]+>", " ", raw))
    return [re.sub(r"\s+", " ", line).strip() for line in raw.splitlines() if line.strip()]


def adapter_hn_whoishiring(ctx: RunContext, q: dict):
    search = _load_json(ctx, ctx.get(HN_SEARCH_URL))
    hits = (search or {}).get("hits") or []
    if not hits:
        return []
    story_id = hits[0].get("objectID")
    if not story_id:
        return []
    story = _load_json(ctx, ctx.get(HN_ITEM_URL.format(story_id=story_id)))
    out = []
    for comment in (story or {}).get("children") or []:
        cid = comment.get("id")
        lines = _hn_lines(comment.get("text") or "")
        if not cid or not lines:
            continue
        header = lines[0]
        parts = [p.strip() for p in header.split("|") if p.strip()]
        if len(parts) < 2:
            continue
        company = parts[0][:120]
        title = parts[1][:140]
        if not title:
            continue
        line_low = header.lower()
        remote = any(x in line_low for x in ("remote", "anywhere", "worldwide", "distributed"))
        location = parts[2][:80] if len(parts) > 2 else ("Remote" if remote else "")
        url_m = re.search(r"https?://[^\s|<>]+", header + " " + " ".join(lines[1:3]))
        url = url_m.group(0).rstrip(".,);") if url_m else ""
        if not url:
            url = f"https://news.ycombinator.com/item?id={cid}"
        salary = next(
            (p for p in parts[3:] if re.search(r"[$€£]|\b(?:usd|idr|eur|sgd|salary)\b", p, re.I)),
            "",
        )
        extra = " | ".join(parts[3:])[:200]
        posted = None
        ts = comment.get("created_at_i")
        if isinstance(ts, (int, float)):
            try:
                posted = datetime.datetime.fromtimestamp(ts, tz=WIB)
            except Exception:
                posted = None
        out.append(_rec(
            "hn_whoishiring", cid, title, company, location,
            "REMOTE" if remote else "", url, salary, extra=extra,
            description=("\n".join(lines)[:15000] or None), posted_at=posted,
        ))
    return out


# ---------------------------------------------------------------- Tech in Asia Jobs (Algolia)
def adapter_techinasia(ctx: RunContext, q: dict):
    app_id = os.environ.get("TIA_ALGOLIA_APP_ID", "")
    api_key = os.environ.get("TIA_ALGOLIA_API_KEY", "")
    if not app_id or not api_key:
        return []
    url = f"https://{app_id.lower()}-dsn.algolia.net/1/indexes/job_postings/query"
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "X-Algolia-Application-Id": app_id,
        "X-Algolia-API-Key": api_key,
    }
    out = []
    page = 0
    for _ in range(10):
        body = {"query": "", "hitsPerPage": 200, "page": page,
                "facetFilters": [["city.country_name:Indonesia"]]}
        res = ctx.get(url, method="POST", data=json.dumps(body).encode(), extra_headers=headers)
        data = _load_json(ctx, res)
        hits = data.get("hits") or []
        for hit in hits:
            oid = hit.get("objectID")
            title = (hit.get("title") or "").strip()
            if not oid or not title:
                continue
            city = hit.get("city") or {}
            company = hit.get("company") or {}
            jt = hit.get("job_type") or {}
            pos = hit.get("position") or {}
            loc = city.get("name") or city.get("work_country_name") or "Indonesia"
            desc = _strip_tags(hit.get("description") or "")
            wt = jt.get("name") or ""
            arr = hit.get("work_arrangement") or ""
            exp_min, exp_max = hit.get("experience_min"), hit.get("experience_max")
            extra = " | ".join(str(x) for x in [arr, pos.get("name"),
                                               (f"exp {exp_min}-{exp_max}" if exp_min is not None else None)] if x)
            sal = ""
            if hit.get("is_salary_visible"):
                lo, hi = hit.get("salary_min"), hit.get("salary_max")
                cur = (hit.get("currency") or {}).get("currency_symbol") or ""
                if lo and hi:
                    sal = f"{cur}{int(lo):,} - {cur}{int(hi):,}".replace(",", ".")
                elif lo:
                    sal = f"{cur}{int(lo):,}".replace(",", ".")
            exp = None
            for key in ("expires_at", "expired_at", "valid_through", "validThrough", "expiry_date"):
                if hit.get(key):
                    exp = _wib_dt(hit.get(key))
                    if exp:
                        break
            out.append(_rec(
                "techinasia", oid, title, company.get("name") or "Tech in Asia",
                loc, wt, f"https://www.techinasia.com/jobs/{oid}", sal,
                extra=extra, description=(desc[:15000] if desc else None),
                posted_at=_wib_dt(hit.get("published_at")),
                work_arrangement=arr,
                expires_at=exp,
            ))
        nb = int(data.get("nbHits") or 0)
        if len(hits) < 200 or (page + 1) * 200 >= nb:
            break
        page += 1
    return out


REGISTRY = {
    "glints": adapter_glints,
    "kalibrr": adapter_kalibrr,
    "remoteok": adapter_remoteok,
    "remotive": adapter_remotive,
    "dealls": adapter_dealls,
    "talentics": adapter_talentics,
    "himalayas": adapter_himalayas,
    "jobicy": adapter_jobicy,
    "arbeitnow": adapter_arbeitnow,
    "weworkremotely": adapter_weworkremotely,
    "consulting_j2w": adapter_consulting_j2w,
    "pwc": adapter_pwc,
    "linkedin_guest": adapter_linkedin_guest,
    "jobstreet_cdp": adapter_jobstreet_cdp,
    "lokerid": adapter_lokerid,
    "disnakerja": adapter_disnakerja,
    "karirhub": adapter_karirhub,
    "kitalulus": adapter_kitalulus,
    "workday_cxs": adapter_workday_cxs,
    "smartrecruiters": adapter_smartrecruiters,
    "workable": adapter_workable,
    "dana": adapter_dana,
    "traveloka": adapter_traveloka,
    "lever": adapter_lever,
    "blibli": adapter_blibli,
    "maganghub": adapter_maganghub,
    "bca": adapter_bca,
    "karircom": adapter_karircom,
    "techinasia": adapter_techinasia,
    "hn_whoishiring": adapter_hn_whoishiring,
}
