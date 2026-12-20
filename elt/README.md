# loker-pipeline (monorepo `elt/`)

Pipeline data lowongan Loker: **bronze → silver → gold** di PostgreSQL (`pg-shared`, DB `loker`),
config-driven, dengan dbt untuk layer gold. Runtime live z6 berjalan dari monorepo
`~/developer/personal/loker/elt`; repo lama `evanhfw/loker-pipeline` hanya legacy-private/rollback.
Lihat `loker_fetch.py` lama (`~/.hermes/profiles/loker/scripts/loker_fetch_legacy.py`) untuk rollback.

## Arsitektur

```
sumber (40 aktif: portal Indonesia, Workday CWS, Lever/Workable/SmartRecruiters, Algolia/Tech in Asia, HN Who's Hiring, LinkedIn, JobStreet)
        │  loker-pipeline digest / nightly
        ▼
  Fetcher (rate limit + jitter + circuit breaker 429)
        ├─ raw gzip content-addressed  →  ~/.local/share/loker-pipeline/raw/<sha[:2]>/<sha>.gz
        └─ manifest                    →  bronze.fetch
        ▼
  Adapter parse → normalize/evaluate → upsert  →  silver.job, silver.job_query_hit
        ▼
  dbt build (sql di dbt/models/gold)  →  gold.* views + tables (tests)
        ▼
  emit → stdout format lama + loker_state/sessions/<id>.json  →  agen Hermes → Telegram
        ▼
  verdicts JSON → ops.session_verdict → gold.source_funnel / source_quality
```

## Jadwal

| Waktu (WIB) | Pemicu | Perintah | Efek |
|---|---|---|---|
| 02:00 ± 90m | systemd user timer `loker-nightly.timer` | `loker-pipeline nightly` | query tier nightly (shard weekday) + weekly (Minggu), LinkedIn (guest API, ~33s/req) & JobStreet (CDP), sweeper pool-driven (404/redirect/soft-404 → closed), stale_update, zombie update, dbt build, prune raw, check-alerts. Tanpa Telegram saat sukses. |
| tiap jam ± 5m | systemd user timer `loker-enrich.timer` | `loker-pipeline enrich --source linkedin --limit 10` | isi `description` + metadata LinkedIn dari guest jobPosting API (10 job/jam via rate limit 0.03 rps di config) |
| 08:00 | Hermes cron `2022dec24780` (`scripts/loker_fetch.py` wrapper) | `loker-pipeline digest` | sync config, load verdicts baru, ingest tier discovery, dbt build, emit (tulis `sessions/<id>.json` + stdout), check-alerts. Agen Hermes lalu menulis digest & verdicts. |
| 09:00 | Hermes cron `6e95883a7e72` | `lokerctl watch list --due --json` | reminder daftar (tidak berubah). |
| tiap 15 menit | systemd user timer `loker-embed.timer` | `loker-pipeline embed` | batch embedding job publik aktif + profil via OVMS lokal z6 (`127.0.0.1:18000`), cache by `content_hash`/model/version, upsert idempoten ke `loker_vectors` di app DB sumo lewat `LOKER_VECTORS_DSN` (Tailscale/SSH), alert Telegram saat gagal. Detail: [`docs/embeddings.md`](../docs/embeddings.md). |

Digest sore 17:00 (`9031706b1376`) sudah di-pause. Prompt digest pagi tidak lagi menyuruh
supplement browser; semua sumber (LinkedIn & JobStreet) sudah masuk dari pipeline.

## Database (Postgres 16 `pg-shared`, DB `loker`)

Role: `loker_etl` (owner, ditulis pipeline), `loker_web` (SELECT gold + ops, untuk Grafana),
`loker_gold_ro` / `loker_gold_ro_staging` (SELECT `gold.public_job` saja untuk public reads;
lihat [`docs/public-job-contract.md`](../docs/public-job-contract.md) dan
[`docs/database.md`](../docs/database.md)).
Env/DSN: `~/.config/loker-pipeline/env` (host-local, mode 600, tidak di-commit; berisi `LOKER_PG_*`,
`LOKER_WEB_PASSWORD`, `LOKER_VECTORS_DSN`, `OVMS_MODEL`, `OVMS_MODEL_VERSION`,
`TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `TIA_ALGOLIA_APP_ID`, `TIA_ALGOLIA_API_KEY`,
`SSL_CERT_FILE`). Unit systemd user memuat file ini lewat
`EnvironmentFile=%h/.config/loker-pipeline/env` (mode 600). Tidak ada
`.env`, `dbt/.user.yml`, `dbt/target`, atau `dbt/logs` yang disimpan di repo; handling secret
`pg-shared` tidak berubah. `TIA_ALGOLIA_API_KEY` hanya host-side/server-side; jangan taruh di
`web/`/`app/` atau commit, dan key search-only browser (jika ada) harus terpisah tanpa hak admin.

Schema:
- `config`: `source` (termasuk `detail_strategy` + `detail_blocked_reason`), `query`, `taxonomy`,
  `title_rule`, `location` (disinkron satu arah dari YAML)
- `bronze.fetch`: satu baris per request HTTP (run_id, source, query_id, url, status, bytes,
  sha256, body_path, parse_ok, error)
- `silver.job`: grain per listing portal — `UNIQUE(source, external_id)` + `UNIQUE(canonical_url)`;
  kolom `role_family`, `location_focus`, `is_remote`, `fresh_flag`, `score`, `eligible`,
  `reject_reason`, `first_seen`, `last_seen`, `status` (active/zombie/closed), `content_hash`
  (`content_hash` dihitung ulang saat enrichment mengubah `description`/metadata)
- `silver.job_query_hit`: lineage job ↔ query (`hit_count`, first/last seen)
- `silver.job_extract`: cache JD extractor per `content_hash` (`payload` JSON publik,
  `evidence` internal; migration `0007_jd_extract.sql`); lihat
  [`docs/jd-extraction.md`](../docs/jd-extraction.md)
- `silver.ingest_error`
- `gold`: hasil dbt — `public_job` (kontrak publik aman; aktif/fresh/dedupe via
  `job_cluster`; `summary`/`skill_tags`/`level` dari `silver.job_extract`), `job_private`
  (raw JD internal saja), `digest_candidate`, `job_cluster`, `role_family`, `source_funnel`,
  `source_quality`, `job_freshness`, `overview`, `jd_coverage`, `extraction_coverage`
  (agregat coverage per source; raw `description` tetap privat di `silver.job`, tidak pernah
  masuk view/table gold yang dibaca publik)
- Migration `0005_public_job_contract.sql`: kolom aman internal (`summary`, `skill_tags`,
  `level`, `company_domain`, `company_logo_url`, `company_verified`) + grant
  `loker_gold_ro` hanya `gold.public_job` (default privileges dicabut; hook dbt
  `gold.grant_public_job_read()` / `gold.protect_job_private()`)
- Migration `0006_jd_enrichment.sql`: strategi detail + snapshot coverage; migration
  `0007_jd_extract.sql`: cache extractor `silver.job_extract` (keyed by `content_hash`)
- `gold.source_yield`: tren yield harian per source dari `ops.run_query_stat` + `ops.run`
  (fetched/parsed/new/kept/error_queries); `gold.job_freshness` menyertakan `stale_jobs`.
- Migration `0008_housekeeping.sql`: `ops.housekeeping_backup` (JSONB backup per row),
  `ops.housekeeping_log`, index retensi (`bronze.fetch.requested_at`,
  `silver.ingest_error.at`, `ops.alert_log.at`).
- `ops`: `run`, `run_query_stat`, `session`, `session_emit` (penanda emitted), `session_verdict`,
  `verdict_raw`, `legacy_seen`, `alert_log`, `jd_coverage_snapshot` (riwayat coverage untuk alert drop),
  `housekeeping_backup`, `housekeeping_log`

## Config (`config/`)

- `sources.yaml` — **40 sumber aktif** (19 Des 2026, issue #29): 11 lama (glints, kalibrr, dealls,
  talentics, pwc, ey, kpmg, deloitte, remotive, linkedin, jobstreet) + 28 baru:
  `lokerid`, `disnakerja`, `karirhub`, `maganghub`, `kitalulus`, 13 Workday CWS (`accenture`,
  `pwc_campus`, `tiket`, `ntt`, `mufg`, `dbs`, `uob`, `mastercard`, `glencore`,
  `astrazeneca`, `erm`, `jd`, `bdx`), `grab` (SmartRecruiters), `amartha` + `ajaib`
  (Workable), `dana`, `traveloka`, `goto` (Lever), `blibli`, `bca`, `karircom`, `techinasia`,
  plus `hn_whoishiring` (HN Who's Hiring via public Algolia API; fixture + offline test).
  Adapter: per-source (`lokerid`, `disnakerja`, `karirhub`, `maganghub`, `kitalulus`, `dana`,
  `traveloka`, `blibli`, `bca`, `karircom`, `techinasia`, `hn_whoishiring`), generic
  `workday_cxs`, `smartrecruiters`, `workable`, `lever`.
  `jd` tetap dijadwalkan meski yield lolos filter 0; `uob`/`jd` dibatasi 10 halaman.
  Description tersedia: disnakerja, workable (amartha/ajaib), dana, goto, techinasia,
  hn_whoishiring; karircom/bca/maganghub/blibli/lokerid/Workday/Grab/Traveloka belum.
  catatan: 5 remote board low-yield sudah tidak ada (RemoteOK, Himalayas, Jobicy, Arbeitnow,
  WeWorkRemotely dihapus sebelumnya; Remotive masih weekly). LinkedIn `rate_rps: 0.03`.
  Disabled source tidak dipakai; adapter lama tetap ada di kode. Evaluasi sumber
  seasonal/blocked (BI/LPS, FHCI BUMN, SSCASN, Ekrut, Wantedly, HN Who's Hiring) dan
  alasan keputusan ada di [`docs/source-evaluation.md`](../docs/source-evaluation.md).
- `taxonomy.yaml` — 4 family (`data_ai`, `risk_aml`, `programs`, `finance_audit`), title rules
  noise/block/boost, lokasi city/district/special.
- `queries.yaml` — expansion query: `discovery` (08:00: keyword lama + `lokerid` &
  `disnakerja` 11 keyword masing-masing), `weekly` (Remotive, Minggu), `nightly`
  (semua term taxonomy di-shard 7 hari untuk glints/kalibrr/dealls/talentics + LinkedIn
  21 keyword dirotasi 3/hari × 2 halaman + JobStreet 14 path dirotasi 2/hari + `sources:`
  27 query non-keyword/API/ATS termasuk `hn_whoishiring`; total 358 query).
  Rotasi LinkedIn/JobStreet memakai `rotate: true` di `queries.yaml` sehingga tiap
  keyword/path punya `shard` hari; keyword lama tetap tercakup tiap minggu tanpa menambah
  beban request per malam.

Ubah config = edit YAML, lalu jalankan `uv run loker-pipeline config-sync` (otomatis juga di
digest/nightly). Jangan edit tabel `config.*` manual.

## Enrichment & freshness (19 Des 2026)

- Migration `0003_job_metadata.sql`: `last_verified_at`, `expires_at`, `apply_url`,
  `salary_min/max/currency`, `work_arrangement`, `employment_type`; status `stale` diizinkan;
  `config.source.ttl_days` (default 7 untuk zombie<=14 hari, 14 untuk lainnya).
- `loker-pipeline enrich --source <source|all|a,b> --limit N [--eligible-only]` —
  detail multi-sumber lewat `loker_pipeline/enrich.py` untuk semua sumber aktif:
  - JSON-LD/microdata + embedded JSON: Glints, Kalibrr, Dealls, Kitalulus, Deloitte, EY, KPMG,
    Loker.id, Disnakerja, Talentics, Karirhub, Maganghub, Blibli, Remotive, Tech in Asia, dan
    legacy remote boards (Jobicy/Himalayas/RemoteOK/WeWorkRemotely/Arbeitnow) yang masih punya
    baris `active` sampai tersapu;
  - LinkedIn guest jobPosting API, Grab SmartRecruiters detail API, Traveloka/BCA HTML detail,
    Karir.com detail API, Workable/GoTo/DANA;
  - Workday CWS (13 tenant + PwC): cookie session dari landing site, retry cxs detail API,
    fallback browser Playwright via CDP `127.0.0.1:9222` (atau launch headless jika
    `LOKER_ENRICH_BROWSER=1`), mencatat raw response di `bronze.fetch`;
  - JobStreet: detail via Chromium CDP (`LOKER_BROWSER_CDP_URL`, default
    `http://127.0.0.1:9222`) dengan parser JSON-LD/`data-automation="jobAdDetails"`.
  Backfill berjalan dua phase global: semua `eligible AND status='active'` yang belum ber-JD dulu,
  baru `NOT eligible` active; phase non-eligible dilewati bila masih ada gap eligible. Idempotent:
  rerun tidak membuat duplikat, `content_hash` ikut diperbarui saat description berubah, dan
  404/410 menutup baris. Detail yang tetap gagal punya fallback manual:
  `loker-pipeline manual-jd --job-key <id> --file -`.
- Normalisasi lintas sumber (`loker_pipeline.normalize`): `work_type` mentah tetap disimpan,
  tetapi `work_arrangement` (`remote`/`hybrid`/`onsite`), `employment_type` (`full_time`,
  `part_time`, `contract`, `temporary`, `freelance`, `internship`) dan `salary_min/max/currency`
  diisi saat adapter/evaluate (`parse_salary`: `Rp 7.000.000`, `Rp 10-15 juta`, `8000000-10000`
  `IDR`, `$90k-$120k`, dan format serupa; nilai invalid/tidak jelas → null). Enrichment juga
  menormalkan nilai update metadata; `gold.public_job` tetap memvalidasi enum/range.
- `loker-pipeline coverage` — metrik per source (`active`/`eligible`, ber-JD, coverage ratio,
  `detail_strategy`, `detail_blocked_reason`) dan ringkasan gap; juga tersedia sebagai
  `gold.jd_coverage` untuk Grafana/monitoring. Raw JD tetap privat di backend; produk publik
  memakai metadata/ringkasan + `apply_url`, dan fallback paste JD user memakai kolom
  `custom_jd` di `app.tailored_resume`/`app.cover_letter` (bukan mengekspos `silver.job.description`).
- `run_sweep` P0.2: 404/410, redirect ke home/search, atau soft-404 marker → `closed`;
  200 valid → `last_verified_at=now()`; `stale_update` active lewat TTL → `stale`;
  `zombie_update` active/stale lama → `zombie`. Budget LinkedIn/JobStreet lewat env
  `LOKER_SWEEP_LINKEDIN_BUDGET` / `LOKER_SWEEP_JOBSTREET_BUDGET` (default 0: LinkedIn 0.03 rps,
  JobStreet butuh CDP).
- **Freshness lifecycle v2 (issue #11)**: `expires_at` lewat → `closed`;
  TTL portal 7 hari / lainnya 14 hari (`config.source.ttl_days`); `last_checked_at`,
  `status_reason`, `closed_at` tercatat. Priority sweeper: (1) user close reports,
  (2) active paling lama belum diverifikasi, (3) stale/zombie. Budget harian LinkedIn/
  JobStreet disimpan di `ops.sweep_budget` (tidak pernah melebihi limit, atomic reserve),
  circuit breaker 429 Fetcher tetap aktif; budget & hasil sweep masuk `ops.run.meta`.
- Close report user: tabel `ops.close_report` (hash reporter, tanpa PII) + API Go/app
  `close_report`; threshold ≥2 laporan unik atau 1 bila `last_verified_at` >3 hari →
  `stale` + antrean priority sweep. Metrik freshness: `loker-pipeline metrics [--path]`
  (env `LOKER_ELT_METRICS_PATH`); alert Telegram `sweep_failures`, `closed_spike`,
  `stale_ratio_high`. Audit sampel closed: `loker-pipeline audit-closed --sample 20`.
- Snapshot: 4.975 job · 3.266 active · 493 eligible active (291 ber-JD) · 224 stale ·
  1.472 zombie · 13 closed (11 soft-404 + 2 redirect); 1.172 active ber-description.

## Perintah CLI

```bash
cd ~/developer/personal/loker/elt
uv run loker-pipeline status
uv run loker-pipeline extract              # ekstrak JD terstruktur (cache per content_hash)
uv run loker-pipeline extract --source linkedin --limit 50 --force
uv run loker-pipeline config-sync
uv run loker-pipeline migrate            # jalankan sql/migrations/*.sql (idempotent)
uv run loker-pipeline digest --dry-run   # preview tanpa menandai emitted / tanpa nulis sesi
uv run loker-pipeline nightly            # sama seperti timer 02:00
uv run loker-pipeline emit --dry-run
uv run loker-pipeline ingest --tier nightly --only-source bca --limit-queries 1
uv run loker-pipeline enrich --source linkedin --limit 10   # isi JD + metadata detail
uv run loker-pipeline enrich --source all --eligible-only --limit 500
uv run loker-pipeline coverage                             # coverage JD per source
uv run loker-pipeline manual-jd --job-key 123 --file -     # fallback tempel JD manual (stdin)
uv run loker-pipeline sweep --budget 20
uv run loker-pipeline load-verdicts
uv run loker-pipeline prune --days 21
uv run loker-pipeline housekeeping          # audit residue/lineage/retensi (dry-run)
uv run loker-pipeline housekeeping --apply  # backup ke ops.housekeeping_backup + cleanup
uv run loker-pipeline check-alerts
uv run loker-pipeline alert-test         # kirim 1 pesan Telegram test
uv run loker-pipeline embed              # sync embedding job publik + profil -> loker_vectors (sumo)
uv run loker-pipeline embed --scope jobs # hanya job / --scope profiles
uv run loker-pipeline embed-benchmark --samples 5 --batch-size 1  # health + sample latency OVMS
```

Env file dibaca otomatis oleh CLI. uv-managed Python di NixOS butuh
`SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt` (sudah ada di env file; `uv sync` juga
butuh `SSL_CERT_FILE=...`).

## dbt

Project di `dbt/` (profile `loker`, target schema `gold`, env var `LOKER_PG_*`).
Dari root `elt/`: `uv run dbt build --project-dir dbt --profiles-dir dbt` (atau dari `dbt/`:
`uv run dbt build --profiles-dir .`), atau lewat CLI `digest`/`nightly`.
Test command (jalankan model + semua data test kontrak/freshness/coverage):

```bash
cd elt
uv run dbt parse --project-dir dbt --profiles-dir dbt
uv run dbt build --project-dir dbt --profiles-dir dbt
# atau hanya test setelah build:
uv run dbt test --project-dir dbt --profiles-dir dbt
```

Untuk bukti test tidak vakum, seed fixture sanitized ke Postgres ephemeral lalu build:

```bash
psql "$LOKER_PG_DSN" -v ON_ERROR_STOP=1 -f tests/fixtures/dbt_seed.sql
uv run dbt build --project-dir dbt --profiles-dir dbt
```

(Fixture bisa di-seed sebelum build pertama; test tetap deterministik.) Fixture memuat source aktif/fresh, duplikat cluster, stale/closed/zombie, expired, lewat TTL,
company kosong, dan raw JD sentinel. CI menjalankan seed yang sama lalu sengaja menghapus filter
status `public_job` untuk memastikan `public_job_fresh_active` gagal (acceptance).
Model gold: `job_cluster` (table), `public_job` (view kontrak publik), `job_private` (view
raw JD internal), `digest_candidate`, `role_family`, `source_funnel`, `source_quality`,
`job_freshness` (termasuk `stale_jobs`), `source_yield`, `jd_coverage`, `extraction_coverage`;
tests di `models/schema.yml` + `tests/`
(required/URL/domain/salary/enum, freshness/TTL + status aktif/stale/closed/zombie, dedupe,
coverage per source, raw JD boundary). Kontrak field/tipe/policy:
[`docs/public-job-contract.md`](../docs/public-job-contract.md). dbt-postgres dipin `<1.11`
(dbt-core 1.12.8; hindari build `dbt-core-experimental-parser` yang gagal SSL).

## Testing offline

```bash
cd elt
uv sync --frozen
uv run ruff check .
uv run python -m compileall -q loker_pipeline
LOKER_MOCK=1 uv run pytest -q
```

- `pytest` tidak membuka network, tidak memuat `~/.config/loker-pipeline/env`, dan tidak
  membuka koneksi Postgres. Adapter, normalize, config, sweeper, emit, sanitizer, dan kontrak
  `gold.public_job` diuji dengan fakes + fixture sanitized di `tests/fixtures/`.
- **Jangan pernah** menjalankan pytest dengan `LOKER_PG_DSN`/`LOKER_PG_*` yang menunjuk produksi
  atau staging. Test suite tidak menulis ke database; jangan menambah test yang connect ke DB
  selain Postgres ephemeral (mis. service container CI) dan jangan pakai kredensial host.
- Fixture wajib sanitized: tanpa credential/token, tanpa PII, domain pakai `example.invalid`/
  `example.com`, dan tidak menyalin raw JD asli.
- Snapshot/contract test (`tests/test_contract.py`) membandingkan field `gold.public_job` di
  docs, model dbt, `go/cmd/api/jobs.go`, dan sample response `tests/fixtures/public_job_samples.json`.
- Sanitasi error (`fetcher.sanitize_error`) meredaksi bearer/API key/token/password dan memotong
  300 karakter sebelum masuk `bronze.fetch.error`, `silver.ingest_error`, `ops.run_query_stat`,
  atau `ops.run.meta`.

### Tracking non-secret

- Parsed description coverage: `loker-pipeline coverage`, `gold.jd_coverage`,
  `gold.extraction_coverage`, snapshot `ops.jd_coverage_snapshot` (test: `test_coverage.py`,
  `jd_coverage_valid.sql`, `assert_extraction_coverage_rates.sql`).
- Data-quality dashboard (Grafana Postgres datasource `loker`):
  `observability/grafana/dashboards/loker-pipeline.json` — description coverage baseline +
  trend, status mix (`gold.job_freshness`), duplicate clusters (`gold.job_cluster`), source
  yield trend/summary (`gold.source_yield`, `gold.source_quality`). See
  [`docs/observability.md`](../docs/observability.md).
- Housekeeping audit/apply: `loker-pipeline housekeeping [--apply]` + migration
  `0008_housekeeping.sql` (backup `ops.housekeeping_backup`, log
  `ops.housekeeping_log`); criteria/restore in [`docs/housekeeping.md`](../docs/housekeeping.md).
  Source backlog evaluation/reasons in
  [`docs/source-evaluation.md`](../docs/source-evaluation.md).
- Status transitions: `run_sweep` meta (`closed`/`active`/`transient`/`soft404`/`redirect_home`),
  `stale_update`/`zombie_update` counts, `ops.run`; test: `test_sweeper.py`.
- Source adapter errors: `silver.ingest_error` + `ops.run_query_stat.error`, diblokir/parse gagal
  di `bronze.fetch.parse_ok`; test: `test_sweeper.py`, `test_adapters.py`.

## Emit & kompatibilitas

- `gold.digest_candidate`: job `eligible`, `status='active'`, belum pernah emitted (atau
  `content_hash` berubah), dan `first_seen <= 7 hari`.
- `emit` memilih top 60 (score desc, last_seen desc), menulis `ops.session` +
  `ops.session_emit`, menulis `loker_state/sessions/<session_id>.json` (format lama: stats,
  source_counts, candidates, filtered) dan mencetak baris JSON + daftar kandidat format lama ke
  stdout. Superapp/dashboard/importer tidak berubah.
- Semua kandidat lama (169 sesi + verdicts browser finds) sudah di-backfill ke silver dan
  ditandai emitted (1 sesi legacy = session_id lama); `seen.json`/`seen_sig.json` dibekukan.

## Sweeper & lifecycle

- `sweeper` = re-cek URL detail lowongan pool `eligible` + `active/zombie` (kecuali
  linkedin/jobstreet): prioritas pick → belum emitted → sisanya, urut `last_seen ASC`, budget
  default 1500 (pool saat ini orde ratusan → habis tiap malam). 404/410 → `closed`; 200 →
  `last_seen=now()`, aktif kembali; 403/429/5xx transient.
- `zombie_update`: active & `last_seen` lebih tua dari `zombie_after_days` (per source, 14/30)
  → `zombie`.

## Alerting

- Pipeline (Python): Telegram exception-only via `alerts.py` — `digest_failed`,
  `nightly_failed`, `parse_ok_low` (<80% request run), `source_blocked` (circuit breaker 429),
  `top5_zero` (0 listing 48 jam untuk linkedin/jobstreet/glints/kalibrr/dealls), `jd_coverage_low`
  (eligible active coverage < target `LOKER_JD_COVERAGE_TARGET`, default 0.95),
  `jd_coverage_drop` (coverage eligible per source turun ≥5pp vs snapshot sebelumnya, denominator
  minimal 5 job), dan `source_yield_drop` (parsed yield per source turun ≥50% vs rata-rata 7 hari
  sebelumnya, baseline ≥5 parsed; jendela 7 hari menghaluskan rotasi keyword). Snapshot disimpan
  di `ops.jd_coverage_snapshot`; dedupe per kind (beberapa jam) via `ops.alert_log`. Sukses = diam.
- Grafana: datasource `loker` (uid) + dashboard service health `Loker` + dashboard data quality
  `Loker · Pipeline data quality` (`observability/grafana/dashboards/loker-pipeline.json`) di
  folder `Apps`. Sumber file di repo `~/docker/monitoring/grafana/`, deploy rsync ke
  `sumo-jkt:/home/ubuntu/docker/monitoring/grafana/`. Koneksi lewat reverse SSH tunnel
  `loker-pg-tunnel.service` (z6 → jkt `127.0.0.1:5433` → z6 `127.0.0.1:5432`); password
  `LOKER_PG_PASSWORD` ada di `.env` jkt + env compose grafana.

## Backup

`pg-shared/backup/nightly.sh` (repo `~/docker/pg-shared/backup/`) sudah memasukkan DB `loker`
ke daftar dump harian; retensi 14 hari di `~/docker/pg-shared/backup/daily/`.

## Cutover monorepo `elt/` (z6)

- Runtime live: `~/developer/personal/loker/elt` (virtualenv `.venv` dibuat dengan `uv sync`).
- Unit source di `elt/systemd/` (`loker-nightly.service`, `loker-enrich.service`,
  `loker-embed.service`, `loker-nightly.timer`, `loker-enrich.timer`, `loker-embed.timer`,
  `loker-pg-tunnel.service`); salinan terpasang di `~/.config/systemd/user/`.
- Env/DSN tetap host-local `~/.config/loker-pipeline/env` (mode 600); tidak ada config lokal
  yang disalin dari repo lama.
- Repo lama `evanhfw/loker-pipeline` ditandai legacy-private (disimpan selama rollback window);
  tidak ada runtime yang boleh bergantung padanya.
- Prototype ada di `prototype/web/` sebagai referensi saja dan tidak di-serve publik
  (nonaktifkan `loker-prototype.service` dan hapus mapping `tailscale serve :9130` di host).
- Cron digest 08:00 memakai wrapper `~/.hermes/profiles/loker/scripts/loker_fetch.py`; salin
  versi monorepo `elt/scripts/loker_fetch.py` (konstanta `REPO` menunjuk `~/developer/personal/loker/elt`).

Install/update unit di host (backup dulu):

```bash
cd ~/developer/personal/loker/elt
uv sync
mkdir -p ~/.config/systemd/user/loker-units-pre-cutover
cp -a ~/.config/systemd/user/loker-nightly.service \
      ~/.config/systemd/user/loker-enrich.service \
      ~/.config/systemd/user/loker-nightly.timer \
      ~/.config/systemd/user/loker-enrich.timer \
      ~/.config/systemd/user/loker-units-pre-cutover/
cp systemd/loker-nightly.service systemd/loker-enrich.service systemd/loker-embed.service \
   systemd/loker-nightly.timer systemd/loker-enrich.timer systemd/loker-embed.timer \
   ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now loker-nightly.timer loker-enrich.timer loker-embed.timer
systemctl --user list-timers loker-nightly.timer loker-enrich.timer loker-embed.timer
```

Embedding sync butuh `LOKER_VECTORS_DSN` (role `loker_embed_sync*` via Tailscale/SSH) dan
`db/migrations/0003_embeddings.sql` sudah diterapkan di app DB sumo; OVMS tetap lokal
`127.0.0.1:18000`. Lihat [`docs/embeddings.md`](../docs/embeddings.md).

### Safe shard/test sebelum nightly berikutnya

Jangan jalankan `nightly` penuh manual. Muat env host tanpa mencetak nilai secret (`set -x`
off; jangan `env`/echo isi file), lalu jalankan tepat satu source + `--limit-queries 1` + dbt
build + cek status. Command binary adalah `loker-pipeline` (bukan `lokerd-pipeline`):

```bash
cd ~/developer/personal/loker/elt
set -a; . ~/.config/loker-pipeline/env; set +a
uv run loker-pipeline status
uv run dbt parse --project-dir dbt --profiles-dir dbt
uv run loker-pipeline ingest --tier nightly --only-source karirhub --limit-queries 1
uv run dbt build --project-dir dbt --profiles-dir dbt
uv run loker-pipeline status
```

`--only-source` + `--limit-queries 1` membatasi ingest ke satu query source tersebut; jangan
pakai `nightly`/`digest` tanpa batas untuk uji coba, dan jangan pernah arahkan `LOKER_PG_*` test
ke database produksi/staging. Untuk verifikasi lokal dbt tanpa production, pakai Postgres
ephemeral (initdb/pg_ctl di `/tmp` atau service container CI) + `tests/fixtures/dbt_seed.sql`.

Bukti jadwal dan DB (log/timestamp):

```bash
systemctl --user list-timers loker-nightly.timer loker-enrich.timer
systemctl --user cat loker-nightly.service loker-enrich.service
journalctl --user -u loker-enrich.service -n 20 --no-pager
journalctl --user -u loker-nightly.service -n 20 --no-pager
psql "$LOKER_PG_DSN" -c \
  "SELECT run_id, kind, status, started_at, finished_at FROM ops.run ORDER BY started_at DESC LIMIT 5;"
psql "$LOKER_PG_DSN" -c \
  "SELECT 'job_cluster' AS model, count(*) FROM gold.job_cluster
   UNION ALL SELECT 'public_job', count(*) FROM gold.public_job
   UNION ALL SELECT 'job_private', count(*) FROM gold.job_private
   UNION ALL SELECT 'role_family', count(*) FROM gold.role_family
   UNION ALL SELECT 'source_funnel', count(*) FROM gold.source_funnel
   UNION ALL SELECT 'source_quality', count(*) FROM gold.source_quality
   UNION ALL SELECT 'job_freshness', count(*) FROM gold.job_freshness
   UNION ALL SELECT 'overview', count(*) FROM gold.overview;"
```

## Rollback

Cutover path (restore backup unit, lalu reload/restart; repo lama tetap legacy-private selama
rollback window):

1. `cp ~/.config/systemd/user/loker-units-pre-cutover/loker-{nightly,enrich}.{service,timer} ~/.config/systemd/user/`
2. `systemctl --user daemon-reload && systemctl --user restart loker-nightly.timer loker-enrich.timer`
3. `systemctl --user list-timers loker-nightly.timer loker-enrich.timer` dan cek
   `systemctl --user cat loker-nightly.service loker-enrich.service` menunjuk path lama.
4. Restore wrapper Hermes (`loker_fetch.py`) dari backup sebelum cutover jika sudah diubah.

Rollback legacy fetch:

1. `cp ~/.hermes/profiles/loker/scripts/loker_fetch_legacy.py ~/.hermes/profiles/loker/scripts/loker_fetch.py`
2. `systemctl --user disable --now loker-nightly.timer loker-pg-tunnel.service` (opsional)
3. Prompt cron pagi masih kompatibel dengan output lama; kalau mau persis lama, edit prompt
   kembali untuk menyebut browser supplement.
