from __future__ import annotations

import yaml
from pathlib import Path

from loker_pipeline.config import build_config_rows, load_cfg, sources_map

ROOT = Path(__file__).resolve().parent.parent


def test_sources_yaml_documents_detail_strategy_and_notes():
    cfg = load_cfg(force=True)
    srcs = sources_map(cfg)
    assert len(srcs) == 39
    for name, spec in srcs.items():
        assert spec.get("notes"), f"{name} missing notes"
        assert spec.get("detail_strategy"), f"{name} missing detail_strategy"
    for name in ("accenture", "pwc", "pwc_campus", "dbs", "jobstreet"):
        assert srcs[name].get("detail_blocked_reason")
    rows = build_config_rows(cfg)["sources"]
    by_source = {r["source"]: r for r in rows}
    assert by_source["accenture"]["detail_strategy"] == "workday_cxs_session_browser"
    assert by_source["jobstreet"]["detail_blocked_reason"]


def test_sources_yaml_is_strict_yaml():
    raw = yaml.safe_load((ROOT / "config" / "sources.yaml").read_text())
    assert "sources" in raw and len(raw["sources"]) == 39
