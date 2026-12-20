# TODO — Loker pipeline + public AI job-finding app (v3)

Status: 19 Des 2026 (disinkronkan dengan kondisi pipeline + issue #29 housekeeping). **Portfolio project** — legal/ToS
bukan blocker; **embedding pakai OVMS z6** (`OpenVINO/Qwen3-Embedding-0.6B-int8-ov`);
detail-page adapter untuk semua sumber aktif. Pipeline data v1 sudah live.

## Snapshot sekarang (19 Des 2026)

- **40 sumber aktif** di `config/sources.yaml` (11 lama + 28 baru + `hn_whoishiring` issue #29);
  **358 query** di `config.query` (LinkedIn 21 keyword & JobStreet 14 path dirotasi shard 7 hari).
- **silver.job**: 4.975 total · 3.266 active · **493 eligible active** · 224 stale · 1.472 zombie · 13 closed.
- **description**: 1.172 active ber-JD (eligible: **291/493**, sisa **202** tanpa JD).
  Sumber yang sudah punya description: amartha, techinasia, ajaib, dana, goto, disnakerja,
  linkedin, lokerid, grab, traveloka, bca, karircom, glints, kalibrr, dealls, kitalulus,
  deloitte, ey, hn_whoishiring.
- **Kolom baru** (migration 0003): `last_verified_at` (4.975 terisi), `expires_at` (78),
  `apply_url` (7), `salary_min/max/currency` (59), `work_arrangement` (2),
  `employment_type` (117). Status `stale` aktif di constraint.
- **Jadwal**: nightly 02:00 ± 90m (`loker-nightly.timer`), digest 08:00 (Hermes cron),
  enrich LinkedIn tiap jam ± 5m (`loker-enrich.timer`, 10 job/jam), reminder 09:00.
- **Lain-lain**: Grafana 13 panel + 3 alert rule; backup harian `pg-shared`; OVMS embedding siap.

## Positioning

- **Portfolio project** — fokus teknis, bukan kepatuhan legal. Tetap tampilkan metadata +
  ringkasan + skill tags + `apply_url`, raw JD disimpan privat di backend (pilihan produk).
- **Niche beta**: Data/AI + Finance/Risk Indonesia + remote; preferensi per user (jangan
  hardcode dual-track Evan).
- **MVP harus punya pembeda**: matching + **CV tailoring**.

## Selesai (reference)

- [x] DB `loker` di `pg-shared`: schema `config` / `bronze` / `silver` / `gold` / `ops`
- [x] Repo monorepo `evanhfw/loker` (`elt/`); old private `evanhfw/loker-pipeline` marked legacy/rollback-only
- [x] Cutover runtime z6: systemd units + CLI virtualenv in `~/developer/personal/loker/elt`; host env unchanged
- [x] Adapter **40 sumber aktif** (19 Des 2026): 11 lama (glints, kalibrr, dealls, talentics,
      pwc, ey, kpmg, deloitte, remotive, linkedin, jobstreet) + 28 baru:
      lokerid, disnakerja, karirhub, maganghub, kitalulus, 13 Workday CWS (accenture,
      pwc_campus, tiket, ntt, mufg, dbs, uob, mastercard, glencore, astrazeneca, erm, jd, bdx),
      grab (SmartRecruiters), amartha + ajaib (Workable), dana, traveloka, goto (Lever),
      blibli, bca, karircom, techinasia + `hn_whoishiring` (issue #29, fixture + offline test)
- [x] Description dari API sudah tersedia: disnakerja, amartha/ajaib (Workable), dana, goto,
      techinasia; LinkedIn lewat `enrich` (bertahap)
- [x] Enrichment LinkedIn (awal P0.1): CLI `loker-pipeline enrich --source linkedin`
      + `loker-enrich.timer` (10 job/jam; rate limit dari config 0.03 rps)
- [x] Migration `0003_job_metadata.sql`: kolom metadata baru + status `stale` + `config.source.ttl_days`
- [x] Enrichment detail multi-sumber (`loker_pipeline/enrich.py`): linkedin, lokerid, grab,
      traveloka, bca, karircom, glints, kalibrr, dealls, kitalulus, deloitte, ey; Workday CWS
      parser siap (akses anonim kena 429; butuh browser/session). Backfill eligible:
      291/493 ber-JD, 202 sisa
- [x] Sweeper P0.2 dasar: 404/410, redirect home/search, soft-404 → `closed` (terbukti 13:
      11 soft-404 + 2 redirect dari sweep 40 URL); 200 → `last_verified_at=now()`;
      `stale_update` (224 stale); `zombie_update` active/stale; budget env LinkedIn/JobStreet
- [x] CLI `loker-pipeline ingest --tier ... --only-source ... --limit-queries ...` (testing)
- [x] Bronze raw gzip content-addressed + manifest `bronze.fetch`
- [x] Silver `job` (grain per portal `source,external_id` + `canonical_url` unik) + `job_query_hit`
- [x] dbt-postgres gold views (`digest_candidate`, `job_cluster`, `overview`, `role_family`,
      `source_funnel`, `source_quality`, `job_freshness`) + 20 tests PASS
- [x] Backfill 169 sesi lama + 133 verdicts; `seen.json`/`seen_sig.json` dibekukan
- [x] Cron digest pagi 08:00 → wrapper `scripts/loker_fetch.py` → `loker-pipeline digest`;
      prompt agen diubah (tanpa browser supplement); digest sore 17:00 di-pause
- [x] Nightly `loker-nightly.timer` (02:00 ± 90m): broad sweep shard + weekly + LinkedIn +
      JobStreet + sweeper pool-driven + zombie update + dbt build + prune raw 21 hari + alerts
- [x] Exception-only Telegram alerts + log `ops.alert_log`
- [x] Grafana `grafana.ehw.my.id`: datasource `loker`, dashboard 13 panel, 3 alert rules
- [x] Backup harian `pg-shared` sudah memasukkan DB `loker`; rollback `loker_fetch_legacy.py` ada
- [x] OVMS z6 sudah melayani embedding: model `OpenVINO/Qwen3-Embedding-0.6B-int8-ov`
      (GPU, 127.0.0.1:18000, `/v1/embeddings` & `/v3/embeddings`, 1024-dim, ~40–50 ms)

---

## P0 — Data readiness (semua sumber, OVMS)

### P0.1 Enrichment JD + metadata — semua sumber

- [x] Kolom baru di `silver.job`: `last_verified_at`, `expires_at`, `apply_url`,
      `salary_min/max/currency`, `work_arrangement` (onsite/hybrid/remote), `employment_type`.
      (Sudah ada; `expires_at` Tech in Asia/Karir.com sudah terisi otomatis saat enrich)
- [x] Detail-page adapter untuk: LinkedIn (timer), lokerid, grab, traveloka, bca, karircom,
      glints, kalibrr, dealls, kitalulus, deloitte, ey
- [x] Detail adapter semua sumber aktif: JSON-LD/microdata/embedded JSON (glints, kalibrr,
      dealls, kitalulus, deloitte, ey, kpmg, lokerid, disnakerja, talentics, karirhub,
      maganghub, blibli, remotive, techinasia), API/HTML (linkedin, grab, traveloka, bca,
      karircom, workable, goto, dana), Workday CWS + pwc/pwc_campus via cookie session +
      browser fallback (`LOKER_ENRICH_BROWSER` / CDP), jobstreet via Chromium CDP detail,
      serta legacy remote boards (jobicy/himalayas/remoteok/weworkremotely/arbeitnow) yang
      masih punya baris active. Prasyarat browser/CDP didokumentasikan di
      `sources.yaml` (`detail_strategy` + `detail_blocked_reason`).
- [x] Backfill pipeline description idempotent + content-hash-aware: two-phase eligible
      active dulu lalu non-eligible active, rerun tidak membuat duplikat, `content_hash`
      diperbarui saat description berubah; jalankan di host dengan env (tanpa akses board
      dari test): `loker-pipeline enrich --source all --limit 500` lalu `coverage`.
      Snapshot host sebelum backfill: eligible **291/493** (sisa 202), active 1.172/3.266.
- [x] JD extractor terstruktur (`skills[]`, `min_years`, `max_years`, `level`,
      `summary_2sent`, `work_arrangement`, `employment_type`, salary source-only) dari
      `description` — rules + taxonomy; cache per `content_hash` (`silver.job_extract`,
      migration `0007_jd_extract.sql`); sample review 40 job; lihat
      [`docs/jd-extraction.md`](../docs/jd-extraction.md)
- [x] Coverage metrics + alert: `loker-pipeline coverage`, `gold.jd_coverage` per source,
      alert exception-only `jd_coverage_low` (<95% target, override `LOKER_JD_COVERAGE_TARGET`)
      dan `jd_coverage_drop` (≥5pp vs `ops.jd_coverage_snapshot`).
- [x] Fallback: **"paste JD manual"** backend `loker-pipeline manual-jd` (raw JD tetap privat
      di `silver.job.description`/backend; produk memakai `custom_jd` di
      `app.tailored_resume`/`app.cover_letter`; tidak pernah mengekspos raw JD di gold/public)

### P0.2 Freshness & expiry (harus terbukti `closed > 0`)

- [ ] 4 status tegas: `active`, `stale`, `closed` (404/410, redirect home/search,
      **soft-404** marker), `zombie` — implementasi ada (`stale_update`, `run_sweep`,
      `zombie_update`); status sekarang: 3.266 active · 224 stale · 13 closed · 1.472 zombie
- [x] TTL per source: portal cepat 7 hari, lainnya 14 hari (`config.source.ttl_days`,
      default dari `zombie_after_days`); re-verify 48–72 jam / job dilihat belum dibuat
      (sweeper masih rotasi pool)
- [ ] Sweeper priority queue: (1) job dilaporkan user (belum ada tabel/laporan),
      (2) job tayang/diklik 7 hari terakhir (belum ada analytics web), (3) `active` dengan
      `last_verified_at` tertua — sweep sekarang: pick verdict → un-emitted → stale/zombie →
      last_verified_at tertua
- [ ] LinkedIn/JobStreet sweeper dengan budget harian ketat + circuit breaker: env budget
      sudah ada (`LOKER_SWEEP_LINKEDIN_BUDGET`, `LOKER_SWEEP_JOBSTREET_BUDGET`, default 0);
      belum diaktifkan (LinkedIn 0.03 rps, JobStreet CDP)
- [ ] UI/API: query publik `status='active'`; bookmark job closed → banner "Lowongan ditutup
      (dicek [tanggal])" + matikan tombol Lamar + 3 job serupa; "Lapor tutup" ≥2 laporan unik
      (atau 1 jika `last_verified_at` >3 hari) → `stale` + antrean sweep
- [ ] Jalankan nightly penuh + validasi manual 20 sampel → `closed` terbukti benar
      (sweep 40 URL menghasilkan 13 closed; validasi manual 20 sampel belum)

### P0.3 Kontrak data & sinkronisasi publik

- [x] `gold.public_job` — kontrak field aman (metadata + summary + skill tags + `apply_url` +
      `last_verified_at`) di [`docs/public-job-contract.md`](../docs/public-job-contract.md);
      hide `closed`/`stale`/`zombie`, dedupe via `job_cluster`, grant `loker_gold_ro` hanya
      `public_job`; kolom extractor (`summary`, `skill_tags`, `level`) diisi dari
      `silver.job_extract`; coverage di `gold.extraction_coverage` / `gold.jd_coverage`.
- [ ] `gold.job_private` (atau kolom privat) — raw `description` + embedding untuk internal
      (view `gold.job_private` untuk raw `description` sudah ada & tidak di-grant ke publik;
      embedding ada di `loker_vectors` app DB, bukan di `gold.job_private`)
- [x] Embedding job & profil via **OVMS z6**: `POST http://127.0.0.1:18000/v1/embeddings`
      model `OpenVINO/Qwen3-Embedding-0.6B-int8-ov` (1024-dim, GPU) — batch offline di z6
      (`loker-pipeline embed`, canonical job/profile text, cache model/version/content_hash)
- [x] **Sync batch `z6 → sumo-jkt`** via Tailnet: schema `loker_vectors` di app DB sumo dengan
      role `loker_embed_sync*` + guard pgvector/array fallback; web/API query lokal, tidak query
      z6 lewat tunnel; lihat [`docs/embeddings.md`](../docs/embeddings.md)
- [ ] Pindahkan query `ops` di Grafana ke view `gold.*`; `loker_web` cukup akses `gold`
- [x] Jadwal sync `loker-embed.timer` tiap 15 menit + retry/fallback/alert + `sync_run` monitoring
      (`counts`, lag, failures, latency); idempoten via content_hash + upsert; detail
      [`docs/embeddings.md`](../docs/embeddings.md)

---

## P1 — Private Beta MVP

### P1.1 Fondasi, auth & guardrails ringan (portfolio)

- [ ] Stack: **FastAPI + HTMX + Jinja2 + Tailwind** di **sumo-jkt** (Docker Compose + Caddy)
- [ ] Auth: Google OAuth atau magic link; email transactional
- [ ] Basic guardrails: max upload CV 2 MB, rate limit endpoint parse/tailor, quota per user,
      global daily LLM spend cap + kill-switch
- [ ] Sanitasi input: escape/plain-text semua JD di UI (anti-XSS); bungkus JD scrape dalam
      `<untrusted_jd>` untuk LLM (anti prompt injection)
- [ ] Hapus akun sederhana (cascade profil/fact bank/CV) + hapus file CV mentah setelah
      parsing (best practice, ringan)
- [ ] Monitoring: error tracking, uptime, backup sumo-jkt + restore test

### P1.2 Profil & onboarding

- [ ] Schema `app` minimal: `user_profile`, `fact_bank_item` (`id,user_id,type,org,role,dates,
      bullets_json,verified`), `tailored_resume`, `llm_usage` (+ auth/user)
- [ ] Form profil terstruktur + preferensi per user (lokasi, remote, level, salary, role family)
- [ ] Upload CV (PDF/DOCX) → parse → draft `fact_bank_item` editable (sumber fakta tunggal)
- [ ] Onboarding utama lewat upload CV (jangan andalkan form panjang)

### P1.3 Matching v1 (OVMS embedding + hybrid, pgvector)

- [ ] Embedding via OVMS z6 `OpenVINO/Qwen3-Embedding-0.6B-int8-ov` (1024-dim, GPU, tanpa
      biaya API)
- [ ] Embed teks kanonik: job (`title | role | skills | requirements`), user (`target_role |
      skills | experience_summary`); re-embed saat `content_hash` berubah
- [ ] Hybrid ranker: hard filter SQL (active, lokasi/remote, level ±1) → top 100 cosine
      pgvector + keyword tsvector → skor `0.50*cosine + 0.30*skill_overlap + 0.15*level_fit +
      0.05*freshness`
- [ ] Explainability tanpa LLM di list: `matched_skills`, `missing_skills`, tier
      `Strong`/`Good`/`Stretch` (pakai persentil, bukan cosine mentah yang numpuk 0.72–0.88)
- [x] Normalisasi sinonim skill ID–EN di `config/taxonomy.yaml` (`skills`: ML/Machine
      Learning, Postgres/PostgreSQL, PowerBI/Power BI, dll)
- [ ] Evaluasi kalibrasi: label manual 30–50 job (profil Evan + 2 dummy), ukur `Precision@10`
- [ ] Halaman match list + filter + sort; job detail (metadata, ringkasan, skill tags, deep
      link `apply_url`, `last_verified_at`, tombol "Lapor tutup")

### P1.4 CV Tailor v1 (pembeda utama)

- [ ] Alur: pilih job (atau paste JD manual) → generate CV dari `fact_bank_item` + requirements
- [ ] Guardrail: LLM hanya parafrase/pilih dari `fact_bank_item`, wajib `fact_id` per bullet;
      verifier deterministik post-LLM (perusahaan, tanggal, angka/persen, skill harus ada di
      fact bank) → tandai kuning/merah kalau ada klaim baru
- [ ] Wajib layar diff/review + konfirmasi user sebelum export/share
- [ ] Render: HTML/CSS ATS 1-kolom → **WeasyPrint** (atau Typst), hindari Chromium di VPS
- [ ] Share link `/r/{random_token}` (128-bit), opsi sembunyikan kontak, tombol revoke;
      default privat
- [ ] Quota beta: 1× parse CV/hari, 5× tailor/hari per user, concurrency lock 1/user;
      `llm_usage` + global cap; model murah
- [ ] Reuse template HTML/CSS `resume.ehw.my.id`, tapi **data layer multi-tenant baru**

### P1.5 Launch beta

- [ ] Beta 5–10 orang niche Data/AI + Finance/Risk
- [ ] Kumpulkan feedback: match relevan?, CV hasil kepakai?, laporan lowongan tutup

---

## P2 — Setelah beta terbukti

- [ ] CV builder lanjutan: template pilihan, cover letter, ATS check lengkap
- [ ] Saved jobs + tracker lamaran (wishlist → tailored → applied → interview → offer/reject)
- [ ] Dedupe tampilan lintas portal (`gold.job_cluster`) + pilih link sumber terbaik
- [ ] Similar jobs ("kamu juga cocok dengan…") dari vektor
- [ ] Alerts lowongan baru per user (Telegram/email, quota) + saved search
- [ ] Feedback loop outcome (apply/interview/offer) → tuning bobot + kualitas source
- [ ] Interview prep per job (JD + CV) + company brief
- [ ] Skill gap roadmap; statistik publik/SEO
- [ ] ML reranker / auto-tuning bobot (jangan sebelum ada data feedback)

## Backlog sumber & coverage (issue #29 selesai; adapters blocked didokumentasikan)

- [x] 28 sumber baru masuk 19 Des 2026 (lihat "Selesai"): termasuk disnakerja, karirhub,
      maganghub, bca, techinasia, karircom, lokerid, kitalulus, 13 Workday CWS, grab,
      amartha/ajaib, dana, traveloka, goto, blibli
- [x] Evaluasi seasonal/blocked sources + alasan keputusan di
      [`docs/source-evaluation.md`](../docs/source-evaluation.md): HN Who's Hiring **ditambahkan**
      (`hn_whoishiring`, public Algolia API, fixture + test); BI/LPS (pengumuman periodik),
      FHCI BUMN (timeout/batch seasonal), SSCASN (landing/SPA seasonal), Ekrut (SPA/auth/reverse
      API), Wantedly (Cloudflare 503) tetap blocked/deferred dengan alasan terdokumentasi.
- [x] Perluas cakupan LinkedIn (5 keyword → rotasi 21 keyword, 3/hari × 2 halaman) & JobStreet
      (4 → 14 path, 2/hari) via `rotate: true`/shard mingguan di `queries.yaml`.
- [x] 5 remote board low-yield dihapus dari config: RemoteOK, Himalayas, Jobicy, Arbeitnow,
      WeWorkRemotely (historical silver rows tetap ada → zombie)
- [ ] Kandidat buang/rotate sumber lain setelah beta (mis. Remotive, atau source yield 0
      seperti jd) — pantau `gold.source_quality`/dashboard source yield sebelum menghapus
- [ ] Perluas taxonomy/lokasi untuk publik (di luar selera Evan)

## Housekeeping (issue #29; manual/reversible, tidak masuk nightly)

- [x] CLI `loker-pipeline housekeeping [--apply]` + migration `0008_housekeeping.sql`:
      audit/apply `silver.ingest_error` (84) + `ops.alert_log` (2) residue, backfill
      `bronze.fetch.parse_ok` sweep (45 null), purge `ops.legacy_seen` (1.876) + manifest
      `bronze.fetch` >180 hari; semua delete/update dibackup ke `ops.housekeeping_backup`
      dan dicatat di `ops.housekeeping_log` — lihat [`docs/housekeeping.md`](../docs/housekeeping.md).
      Audit live di host via `cd elt && uv run loker-pipeline housekeeping [--apply]`.
- [x] Audit lineage `job_query_hit` (3.394 baris untuk 4.975 job; cek legacy 1.889 tanpa
      query_id), legacy materialized relations, dan retensi >180 hari tersedia di output
      `housekeeping` (audit-only, tidak ada drop/delete otomatis untuk lineage/relasi legacy).
- [x] Normalisasi `work_type`/`work_arrangement`/`employment_type` + parse salary lintas
      sumber (`normalize.parse_salary`, diterapkan di adapter/evaluate/enrich; test di
      `test_normalize.py`).
- [x] Dashboard data quality `observability/grafana/dashboards/loker-pipeline.json`:
      description coverage baseline+trend, status mix (`stale_jobs`), duplicate clusters,
      source yield trend+summary; alert `source_yield_drop` ditambahkan di `alerts.py`
      (plus `jd_coverage_low`/`jd_coverage_drop` yang sudah ada). Baseline snapshot 19 Des:
      eligible 291/493, active 1.172/3.266.

---

## Keputusan (status)

**Sudah dikunci:**
1. **Portfolio project** — legal/ToS bukan blocker; UI tampil metadata + ringkasan + skill
   tags + `apply_url`, raw JD tetap privat di backend.
2. Stack web: FastAPI + HTMX + Jinja2 + Tailwind di `sumo-jkt`; pipeline/embedding di z6.
3. Embedding: **OVMS z6 `OpenVINO/Qwen3-Embedding-0.6B-int8-ov`** (1024-dim, GPU,
   `127.0.0.1:18000/v1/embeddings`); vektor disimpan di **pgvector Postgres `sumo-jkt`**;
   data publik di-sync batch dari z6, bukan query tunnel ke z6.
4. **Detail-page adapter untuk semua sumber aktif (40)** — remote board tinggal Remotive weekly.
5. CV: data layer multi-tenant baru (`user_profile`, `fact_bank_item`, `tailored_resume`,
   `llm_usage`), reuse template visual resume.ehw.my.id; CV tailor masuk MVP.

**Masih terbuka:**
- Model LLM untuk CV tailor (vendor + budget) — embedding sudah OVMS.
- TTL final per source & apakah perlu `expires_at` dari source tertentu (Tech in Asia sudah
  menyediakan di payload; belum disimpan).
- ~~Jadwal sync z6 → sumo-jkt~~ → `loker-embed.timer` tiap 15 menit (batch sync z6 local OVMS ->
  `loker_vectors` app DB sumo via Tailscale/SSH; lihat [`docs/embeddings.md`](../docs/embeddings.md)).
- Provider auth (Google OAuth vs magic link) & email.

---

## Rencana 2 minggu (re-baseline 19 Des 2026)

**Minggu 1 — Data readiness + bukti freshness** *(progress 19 Des: #1–#4 jalan sebagian;
kolom baru, enrichment multi-sumber, sweeper dasar, stale/closed sudah aktif)*
- Hari 1–2: tambah kolom baru (`last_verified_at`, `expires_at`, `apply_url`, salary terstruktur,
  `work_arrangement`, `employment_type`) + detail adapter prioritas (Workday CWS, lokerid,
  bca, karircom, traveloka, grab, blibli; LinkedIn timer sudah jalan).
- Hari 3–4: backfill description — 591 eligible active tanpa JD dulu, lalu sisa 2.553 active;
  ukur coverage per source.
- Hari 5: upgrade sweeper (soft-404, priority queue, LinkedIn/JobStreet berbudget,
  `expires_at`); nightly; validasi 20 sampel → `closed > 0`.
- Hari 6–7: JD extractor + embedding OVMS di z6; `gold.public_job`; sync ke pgvector
  sumo-jkt; cek top-20 match pakai profil Evan.

**Minggu 2 — Private beta**
- Hari 8–9: FastAPI + HTMX + Tailwind di sumo-jkt; auth; 4 tabel `app`; upload CV → parse →
  fact bank editable.
- Hari 10–11: halaman match list + job detail (metadata, ringkasan, deep link, timestamp,
  lapor tutup) + hide expired.
- Hari 12–13: CV Tailor v1 (pilih job/paste JD → LLM + verifier + diff + PDF + share link +
  quota).
- Hari 14: guardrails minimum → beta 5–10 orang niche.

**Jangan dibangun dulu:** tracker kanban, similar jobs, cover letter, interview prep, SEO
publik, digest per user, reranker ML, housekeeping.
