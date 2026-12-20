# ELT source backlog evaluation

Issue #29 evaluation of seasonal/blocked sources (19 Dec 2026). Portfolio-project
ToS judgment applies: no auth bypass, no scraping behind login, fixtures only with
sanitized data, and add a source only when a stable public listing surface exists
with a useful data/AI/finance signal and acceptable request cost.

| Candidate | Endpoint / shape | Yield & cadence | Decision | Reason |
| --- | --- | --- | --- | --- |
| BI `bi.go.id/id/karier` | Careers page / periodic announcements | Low; periodic, mixed PDF/announcement pages | **Deferred (blocked)** | No stable per-role listing JSON/HTML; announcements are seasonal and not a reliable nightly source. Monitor manually. |
| LPS `lps.go.id/karier` | Careers page / periodic announcements | Low; periodic, mixed announcements | **Deferred (blocked)** | Same announcement-style surface as BI; no stable listing API/fixture, low role volume. |
| FHCI BUMN `rekrutmenbersama.fhcibumn.id` | Seasonal batch recruitment portal | Very low nightly utility; large seasonal batch, timeouts | **Deferred (blocked)** | Timeout/anti-bot behavior, seasonal batch overwhelming the nightly budget and poor match signal for niche data/AI roles; revisit only if a stable public listing API appears. |
| SSCASN `sscasn.bkn.go.id` | Seasonal government ASN portal | Low for target market; landing/SPA + login | **Deferred (blocked)** | Seasonal ASN registration, not private-sector data/AI/finance roles; login/SPA semantics and low yield do not justify an adapter. |
| Ekrut | SPA listing behind auth/reverse API | Unknown; SPA | **Blocked** | No stable unauthenticated public API; reverse engineering/auth handling is disproportionate and outside portfolio ToS judgment. |
| Wantedly | Cloudflare 503 / anti-bot | Unknown; blocked | **Blocked** | Cloudflare challenge/503 prevents anonymous listing; no browser/CDP requirement justified for low yield. |
| HN Who's Hiring | Public Algolia HN API (monthly thread + nested story items) | Low volume but cheap; remote/global data/AI roles | **Added: `hn_whoishiring`** | Stable public API, no auth, monthly thread; adapter parses top-level comments, includes description and remote metadata, and ships with sanitized fixtures + offline tests. |

## HN Who's Hiring adapter

- Source: `hn_whoishiring`, adapter `hn_whoishiring`, nightly tier, fixture files
  `elt/tests/fixtures/hn_whoishiring_search.json` and
  `elt/tests/fixtures/hn_whoishiring_item.json`.
- Listing flow: Algolia search for the latest `Ask HN: Who is hiring?` story,
  then fetch story items; parse top-level comments with `Company | Role | ...`
  headers. Description comes from the comment HTML (already available at listing
  time), URL falls back to the HN item permalink, and remote markers normalize to
  `work_type`/`work_arrangement`.
- Tests are offline/mocked; no live HN/network requests and no real PII.

Remaining blocked/deferred sources and reasons above are also tracked in
[`elt/TODO.md`](../elt/TODO.md) and [`elt/README.md`](../elt/README.md).
