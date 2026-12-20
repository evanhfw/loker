from __future__ import annotations

from loker_pipeline import enrich


def _base_row(**overrides) -> dict:
    row = {
        "title": "Analyst",
        "company": "Example Corp",
        "location": "Jakarta",
        "work_type": "Full time",
        "salary_text": "",
        "extra": "",
        "description": None,
        "content_hash": "old-hash",
    }
    row.update(overrides)
    return row


def test_merge_updates_adds_content_hash_and_filters_short_description():
    row = _base_row()
    desc = "Build reliable data pipelines and document them clearly."
    changes = enrich._merge_updates(row, {
        "description": desc,
        "salary_min": 1000,
        "unknown_field": "ignored",
    })
    assert changes["description"] == desc
    assert changes["salary_min"] == 1000
    assert "unknown_field" not in changes
    assert changes["content_hash"] != row["content_hash"]

    effective = {**row, **changes}
    assert enrich._merge_updates(effective, {"description": desc, "salary_min": 1000}) == {}
    assert enrich._merge_updates(row, {"description": "too short"}) == {}


class FakeCursor:
    def __init__(self):
        self.calls = []
        self._row = None

    def execute(self, sql, params=None):
        self.calls.append((sql, params))
        return self

    def fetchone(self):
        return self._row


def test_apply_update_is_idempotent_and_updates_hash():
    row = _base_row()
    cur = FakeCursor()
    fields = {"description": "Build reliable data pipelines and document them clearly."}
    assert enrich._apply_update(None, cur, 7, fields, row=row) is True
    sql, params = cur.calls[-1]
    assert sql.startswith("UPDATE silver.job SET description = %s, content_hash = %s")
    assert "last_verified_at = now()" in sql
    assert params[-1] == 7

    effective = {**row, **enrich._merge_updates(row, fields)}
    assert enrich._apply_update(None, cur, 7, fields, row=effective) is False
    assert enrich._apply_update(None, cur, 7, {"description": "short"}, row=row) is False
