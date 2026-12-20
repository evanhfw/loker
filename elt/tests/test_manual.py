from __future__ import annotations

import pytest

from loker_pipeline import manual


def test_prepare_manual_jd_normalizes_and_validates():
    assert manual.prepare_manual_jd("  Baris satu\r\nBaris dua dengan detail.  ") == (
        "Baris satu\nBaris dua dengan detail."
    )
    with pytest.raises(ValueError):
        manual.prepare_manual_jd("short text")
    assert len(manual.prepare_manual_jd("x" * 20000)) == manual.MAX_MANUAL_JD_LENGTH


class FakeCursor:
    def __init__(self, row):
        self.row = row
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql, params=None):
        self.calls.append((sql, params))

    def fetchone(self):
        return self.row


class FakeConn:
    def __init__(self, row):
        self.cur = FakeCursor(row)
        self.commits = 0

    def cursor(self):
        return self.cur

    def commit(self):
        self.commits += 1


def test_set_manual_jd_updates_once_and_is_idempotent():
    row = {
        "job_key": 42,
        "title": "Analyst",
        "company": "Example",
        "location": "Jakarta",
        "work_type": "Full time",
        "salary_text": "",
        "extra": "",
        "description": None,
        "content_hash": "old",
    }
    conn = FakeConn(row)
    text = "Paste a sanitized job description manually when detail fetch fails."
    result = manual.set_manual_jd(conn, text, job_key=42)
    assert result["changed"] is True
    assert result["job_key"] == 42
    assert result["content_hash"] != "old"
    assert conn.commits == 1
    update_sql = conn.cur.calls[-1][0]
    assert "SET description = %s, content_hash = %s" in update_sql

    row = {**row, "description": text, "content_hash": result["content_hash"]}
    conn2 = FakeConn(row)
    again = manual.set_manual_jd(conn2, text, job_key=42)
    assert again["changed"] is False
    assert conn2.commits == 0
