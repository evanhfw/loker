from __future__ import annotations

import datetime
import json

from loker_pipeline import emit

CANDIDATE = {
    "job_key": 11,
    "source": "glints",
    "external_id": "g11",
    "url": "https://example.invalid/jobs/11",
    "title": "Data Analyst",
    "company": "Example Corp",
    "location": "Jakarta",
    "work_type": "Full time",
    "salary_text": "",
    "extra": "",
    "score": 7,
    "first_seen": datetime.datetime(2026, 12, 18, 1, 0, tzinfo=datetime.timezone.utc),
    "last_seen": datetime.datetime(2026, 12, 19, 1, 0, tzinfo=datetime.timezone.utc),
    "content_hash": "h11",
}

RUN = {
    "run_id": "20261219-080000-discovery",
    "started_at": "2026-12-19T08:00:00+07:00",
    "fetched": 25,
    "meta": {"kept": 9, "kept_seen": 4, "dupes": 2},
}


class EmitCursor:
    def __init__(self, conn):
        self.conn = conn
        self.result = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql, params=None):
        self.conn.calls.append((" ".join(sql.split()), params))
        norm = " ".join(sql.split())
        if norm.startswith("SELECT job_key, source, external_id, url") and "FROM gold.digest_candidate" in norm:
            self.result = list(self.conn.candidates)
        elif norm.startswith("SELECT * FROM ops.run"):
            self.result = [self.conn.run] if self.conn.run else []
        elif norm.startswith("SELECT source, sum(parsed) AS n FROM ops.run_query_stat"):
            self.result = [{"source": "glints", "n": 25}]
        elif norm.startswith("SELECT title, company, source, location, canonical_url AS url"):
            self.result = list(self.conn.filtered)
        elif norm.startswith("INSERT INTO ops.session ("):
            self.conn.session_inserts.append(params)
            self.result = []
        elif norm.startswith("INSERT INTO ops.session_emit"):
            self.conn.emit_inserts.append(params)
            self.result = []
        else:
            self.result = []
        return self

    def fetchall(self):
        return list(self.result)

    def fetchone(self):
        return self.result[0] if self.result else None


class EmitConn:
    def __init__(self, candidates=None, run=RUN, filtered=None):
        self.candidates = candidates if candidates is not None else [CANDIDATE]
        self.run = run
        self.filtered = filtered or [{
            "title": "Chef", "company": "Example", "source": "glints",
            "location": "Jakarta", "url": "https://example.invalid/jobs/99",
            "reject_reason": "bukan peran data/AI",
        }]
        self.calls: list[tuple] = []
        self.session_inserts: list[tuple] = []
        self.emit_inserts: list[tuple] = []
        self.commits = 0

    def cursor(self):
        return EmitCursor(self)

    def commit(self):
        self.commits += 1


def _stdout_lines(capsys) -> tuple[dict, list[str]]:
    lines = [line for line in capsys.readouterr().out.splitlines() if line]
    return json.loads(lines[0]), lines[1:]


def test_emit_dry_run_reads_candidates_without_db_or_file_writes(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LOKER_STATE_DIR", str(tmp_path))
    conn = EmitConn()

    result = emit.emit(conn, dry_run=True, limit=5)

    assert result["dry_run"] is True
    assert result["baru"] == 1
    assert result["stats"] == {
        "total_diperiksa": 25,
        "kandidat_layak": 9,
        "baru": 1,
        "layak_sudah_pernah": 4,
        "duplikat": 2,
    }
    assert conn.session_inserts == []
    assert conn.emit_inserts == []
    assert conn.commits == 0
    assert not (tmp_path / "sessions").exists()

    header, candidate_lines = _stdout_lines(capsys)
    assert header["session_id"] == result["session_id"]
    assert header["baru_per_sumber"] == {"glints": 1}
    assert len(candidate_lines) == 1
    assert "Data Analyst @ Example Corp" in candidate_lines[0]
    assert "src=glints" in candidate_lines[0]

    candidate_sql, candidate_params = conn.calls[0]
    assert "FROM gold.digest_candidate" in candidate_sql
    assert candidate_params == (5,)


def test_emit_writes_session_emit_rows_and_state_file(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LOKER_STATE_DIR", str(tmp_path))
    conn = EmitConn()

    result = emit.emit(conn, dry_run=False, limit=60)

    assert len(conn.session_inserts) == 1
    session_params = conn.session_inserts[0]
    assert session_params[0] == result["session_id"]
    assert json.loads(session_params[2]) == result["stats"]
    assert json.loads(session_params[3]) == {"glints": 25}
    assert session_params[4] == 1

    assert len(conn.emit_inserts) == 1
    emit_params = conn.emit_inserts[0]
    assert emit_params[0] == 11
    assert emit_params[1] == result["session_id"]
    assert emit_params[3] == 7
    assert emit_params[4] == "h11"
    assert conn.commits == 1

    sessions = list((tmp_path / "sessions").glob("*.json"))
    assert len(sessions) == 1
    state = json.loads(sessions[0].read_text())
    assert state["id"] == result["session_id"]
    assert state["kind"] == "auto"
    assert state["stats"] == result["stats"]
    assert state["source_counts"] == {"glints": 25}
    assert state["candidates"][0]["id"] == "g11"
    assert state["candidates"][0]["score"] == 7
    assert "content_hash" not in state["candidates"][0]
    assert state["filtered"][0]["reason"] == "bukan peran data/AI"
    assert "description" not in json.dumps(state)

    header, candidate_lines = _stdout_lines(capsys)
    assert header["kandidat_layak"] == 9
    assert len(candidate_lines) == 1


def test_emit_handles_missing_run_and_empty_candidates(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LOKER_STATE_DIR", str(tmp_path))
    conn = EmitConn(candidates=[], run=None, filtered=[])

    result = emit.emit(conn, dry_run=True)

    assert result["baru"] == 0
    assert result["stats"] == {
        "total_diperiksa": 0,
        "kandidat_layak": 0,
        "baru": 0,
        "layak_sudah_pernah": 0,
        "duplikat": 0,
    }
    header, candidate_lines = _stdout_lines(capsys)
    assert header["baru_per_sumber"] == {}
    assert candidate_lines == []
    assert len(conn.calls) == 2  # candidate select + latest run select only
