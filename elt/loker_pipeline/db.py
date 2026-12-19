"""Database helpers (psycopg v3)."""
from __future__ import annotations

import contextlib
import os

import psycopg
from psycopg.rows import dict_row

ADVISORY_KEY = 7391462


def connect(dsn: str | None = None, autocommit: bool = False) -> psycopg.Connection:
    dsn = dsn or os.environ.get("LOKER_PG_DSN")
    if not dsn:
        raise RuntimeError("LOKER_PG_DSN not set (load_env belum dipanggil?)")
    return psycopg.connect(dsn, connect_timeout=10, row_factory=dict_row, autocommit=autocommit)


@contextlib.contextmanager
def advisory_lock(conn: psycopg.Connection, key: int = ADVISORY_KEY):
    with conn.cursor() as cur:
        cur.execute("SELECT pg_try_advisory_lock(%s) AS ok", (key,))
        row = cur.fetchone()
        ok = bool(row and row["ok"])
    conn.commit()
    if not ok:
        raise RuntimeError("another loker-pipeline run holds the advisory lock")
    try:
        yield
    finally:
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT pg_advisory_unlock(%s)", (key,))
            conn.commit()
        except Exception:
            pass


def one(conn, sql: str, params=None):
    with conn.cursor() as cur:
        cur.execute(sql, params or ())
        return cur.fetchone()


def all_rows(conn, sql: str, params=None) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(sql, params or ())
        return cur.fetchall()
