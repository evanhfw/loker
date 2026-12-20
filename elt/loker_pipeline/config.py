"""Config loading (env file, YAML) + YAML -> Postgres config schema sync."""
from __future__ import annotations

import json
import os
import pathlib
import re
from typing import Any

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
_CFG_CACHE: dict | None = None
ENV_FILE_DEFAULT = pathlib.Path.home() / ".config" / "loker-pipeline" / "env"


def load_env(path: pathlib.Path | str | None = None) -> None:
    p = pathlib.Path(
        os.environ.get("LOKER_ENV_FILE")
        or path
        or ENV_FILE_DEFAULT
    )
    if not p.exists():
        return
    for raw in p.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ[k.strip()] = v.strip()
    # uv-managed Python di NixOS tidak punya CA bundle default; pakai cert sistem
    if not os.environ.get("SSL_CERT_FILE"):
        ca = "/etc/ssl/certs/ca-certificates.crt"
        if pathlib.Path(ca).exists():
            os.environ["SSL_CERT_FILE"] = ca


def data_dir() -> pathlib.Path:
    return pathlib.Path(os.environ.get("LOKER_DATA_DIR", "/home/evan/.local/share/loker-pipeline"))


def state_dir() -> pathlib.Path:
    return pathlib.Path(os.environ.get("LOKER_STATE_DIR", "/home/evan/.hermes/profiles/loker/loker_state"))


def load_cfg(force: bool = False) -> dict[str, Any]:
    global _CFG_CACHE
    if _CFG_CACHE is not None and not force:
        return _CFG_CACHE

    def rd(name: str) -> dict:
        return yaml.safe_load((ROOT / "config" / name).read_text())

    _CFG_CACHE = {
        "sources_yaml": rd("sources.yaml"),
        "taxonomy": rd("taxonomy.yaml"),
        "queries": rd("queries.yaml"),
    }
    return _CFG_CACHE


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")


def sources_map(cfg: dict | None = None) -> dict[str, dict]:
    cfg = cfg or load_cfg()
    return cfg["sources_yaml"]["sources"]


def build_config_rows(cfg: dict | None = None) -> dict[str, list[dict]]:
    """Expand YAML into rows for config.source/query/taxonomy/title_rule/location."""
    cfg = cfg or load_cfg()
    srcs = sources_map(cfg)
    rows: dict[str, list[dict]] = {"sources": [], "queries": [], "taxonomy": [], "title_rules": [], "locations": []}

    for name, c in srcs.items():
        zombie_days = int(c.get("zombie_after_days", 14))
        rows["sources"].append({
            "source": name,
            "adapter": c.get("adapter", name),
            "enabled": bool(c.get("enabled", True)),
            "rate_rps": float(c.get("rate_rps", 1.5)),
            "jitter_ms": int(c.get("jitter_ms", 400)),
            "tier": c.get("tier", "keyword"),
            "parser_version": c.get("parser_version", "v1"),
            "bonus": int(c.get("bonus", 0)),
            "zombie_after_days": zombie_days,
            "ttl_days": int(c.get("ttl_days", 7 if zombie_days <= 14 else 14)),
            "detail_strategy": c.get("detail_strategy"),
            "detail_blocked_reason": c.get("detail_blocked_reason"),
            "notes": c.get("notes"),
        })

    tax = cfg["taxonomy"]
    fam_terms: list[tuple[str, str]] = []
    for family, spec in (tax.get("families") or {}).items():
        for mode in ("include", "exclude"):
            for term in spec.get(mode) or []:
                rows["taxonomy"].append({"family": family, "term": str(term).lower(), "mode": mode})
                if mode == "include" and (family, str(term).lower()) not in fam_terms:
                    fam_terms.append((family, str(term).lower()))

    for mode in ("noise", "block", "boost"):
        for term in (tax.get("title_rules") or {}).get(mode) or []:
            rows["title_rules"].append({"term": str(term).lower(), "mode": mode})

    locs = tax.get("locations") or {}
    for kind, key in (("city", "cities"), ("district", "districts"), ("special", "special")):
        for term in locs.get(key) or []:
            rows["locations"].append({"term": str(term).lower(), "kind": kind})

    qrows: list[dict] = []

    def add_q(query_id: str, source: str, *, keyword=None, kw_family=None, location="Indonesia",
              params=None, tier="discovery", shard=None):
        qrows.append({
            "query_id": query_id, "source": source, "keyword": keyword, "kw_family": kw_family,
            "location": location, "params": params or {}, "tier": tier, "shard": shard,
            "enabled": True,
        })

    qy = cfg["queries"]
    for source, kws in (qy.get("discovery") or {}).items():
        if source not in srcs:
            continue
        for kw in kws or [""]:
            suf = slugify(kw) if kw else "all"
            add_q(f"disc.{source}.{suf}", source, keyword=(kw or None), tier="discovery")

    weekly = qy.get("weekly") or {}
    for source, kws in (weekly.get("sources") or {}).items():
        if source not in srcs:
            continue
        shard = weekly.get("shard", "sun")
        for kw in kws or [""]:
            suf = slugify(kw) if kw else "all"
            add_q(f"weekly.{source}.{suf}", source, keyword=(kw or None), tier="weekly", shard=shard)

    nightly = qy.get("nightly") or {}
    shards = nightly.get("shards") or ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
    for source in nightly.get("keyword_sources") or []:
        if source not in srcs:
            continue
        for i, (family, term) in enumerate(fam_terms):
            add_q(
                f"night.{source}.{slugify(term)}", source, keyword=term, kw_family=family,
                tier="nightly", shard=shards[i % len(shards)], params={"pages": 1},
            )
    li = nightly.get("linkedin") or {}
    li_rotate = bool(li.get("rotate"))
    for i, kw in enumerate(li.get("keywords") or []):
        add_q(
            f"night.linkedin.{slugify(kw)}", "linkedin", keyword=kw, tier="nightly",
            shard=shards[i % len(shards)] if li_rotate else None,
            params={"pages": int(li.get("pages", 2))},
        )
    js = nightly.get("jobstreet") or {}
    js_rotate = bool(js.get("rotate"))
    for i, path in enumerate(js.get("paths") or []):
        add_q(
            f"night.jobstreet.{slugify(path)}", "jobstreet", keyword=path, tier="nightly",
            shard=shards[i % len(shards)] if js_rotate else None,
            params={"path": path, "pages": int(js.get("pages", 1))},
        )
    for source, kws in (nightly.get("sources") or {}).items():
        if source not in srcs:
            continue
        for kw in kws or [""]:
            suf = slugify(kw) if kw else "all"
            add_q(f"night.{source}.{suf}", source, keyword=(kw or None), tier="nightly", shard=None)

    # dedupe query_id (kalau ada term kembar) & kasih urutan stabil
    seen_q: set[str] = set()
    uniq_q = []
    for i, q in enumerate(qrows):
        if q["query_id"] in seen_q:
            continue
        seen_q.add(q["query_id"])
        q["sort"] = i
        uniq_q.append(q)
    rows["queries"] = uniq_q
    return rows


def sync_config(conn, cfg: dict | None = None) -> dict:
    """Upsert YAML -> config schema; returns counts."""
    cfg = cfg or load_cfg()
    rows = build_config_rows(cfg)
    with conn.cursor() as cur:
        for s in rows["sources"]:
            cur.execute(
                """
                INSERT INTO config.source (source, adapter, enabled, rate_rps, jitter_ms, tier,
                                           parser_version, bonus, zombie_after_days, ttl_days,
                                           detail_strategy, detail_blocked_reason, notes)
                VALUES (%(source)s, %(adapter)s, %(enabled)s, %(rate_rps)s, %(jitter_ms)s,
                        %(tier)s, %(parser_version)s, %(bonus)s, %(zombie_after_days)s,
                        %(ttl_days)s, %(detail_strategy)s, %(detail_blocked_reason)s,
                        %(notes)s)
                ON CONFLICT (source) DO UPDATE SET
                  adapter=EXCLUDED.adapter, enabled=EXCLUDED.enabled, rate_rps=EXCLUDED.rate_rps,
                  jitter_ms=EXCLUDED.jitter_ms, tier=EXCLUDED.tier,
                  parser_version=EXCLUDED.parser_version, bonus=EXCLUDED.bonus,
                  zombie_after_days=EXCLUDED.zombie_after_days, ttl_days=EXCLUDED.ttl_days,
                  detail_strategy=EXCLUDED.detail_strategy,
                  detail_blocked_reason=EXCLUDED.detail_blocked_reason,
                  notes=EXCLUDED.notes
                """,
                s,
            )
        cur.execute("DELETE FROM config.taxonomy")
        cur.executemany(
            "INSERT INTO config.taxonomy (family, term, mode) VALUES (%(family)s, %(term)s, %(mode)s)",
            rows["taxonomy"],
        )
        cur.execute("DELETE FROM config.title_rule")
        cur.executemany(
            "INSERT INTO config.title_rule (term, mode) VALUES (%(term)s, %(mode)s)",
            rows["title_rules"],
        )
        cur.execute("DELETE FROM config.location")
        cur.executemany(
            "INSERT INTO config.location (term, kind) VALUES (%(term)s, %(kind)s)",
            rows["locations"],
        )
        qids = [q["query_id"] for q in rows["queries"]]
        if qids:
            cur.execute("DELETE FROM config.query WHERE NOT (query_id = ANY(%s))", (qids,))
        src_names = [s["source"] for s in rows["sources"]]
        if src_names:
            cur.execute("DELETE FROM config.source WHERE NOT (source = ANY(%s))", (src_names,))
        for q in rows["queries"]:
            cur.execute(
                """
                INSERT INTO config.query (query_id, source, keyword, kw_family, location, params,
                                          tier, shard, enabled, sort)
                VALUES (%(query_id)s, %(source)s, %(keyword)s, %(kw_family)s, %(location)s,
                        %(params)s::jsonb, %(tier)s, %(shard)s, %(enabled)s, %(sort)s)
                ON CONFLICT (query_id) DO UPDATE SET
                  source=EXCLUDED.source, keyword=EXCLUDED.keyword, kw_family=EXCLUDED.kw_family,
                  location=EXCLUDED.location, params=EXCLUDED.params, tier=EXCLUDED.tier,
                  shard=EXCLUDED.shard, enabled=EXCLUDED.enabled, sort=EXCLUDED.sort
                """,
                {**q, "params": json.dumps(q["params"])},
            )
    conn.commit()
    return {k: len(v) for k, v in rows.items()}
