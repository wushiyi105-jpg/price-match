"""SQLite persistence for price-match reviews."""
from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS reviews (
    review_id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL,
    input_sha256 TEXT NOT NULL,
    status TEXT NOT NULL,
    edited INTEGER NOT NULL DEFAULT 0,
    final_sha256 TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (case_id, input_sha256)
);
"""


def db_path() -> Path:
    return Path(os.environ.get("PRICE_MATCH_DB", "price-match.sqlite3"))


def connect(path: Path | str) -> sqlite3.Connection:
    target = str(path)
    if target != ":memory:":
        Path(target).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target)
    conn.row_factory = sqlite3.Row
    conn.execute(SCHEMA)
    conn.commit()
    return conn


def save_review(conn: sqlite3.Connection, review: dict[str, Any]) -> None:
    """Upsert by (case_id, input_sha256); the row always mirrors the newest version."""
    conn.execute(
        """
        INSERT INTO reviews (review_id, case_id, input_sha256, status, edited,
                             final_sha256, payload, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (case_id, input_sha256) DO UPDATE SET
            review_id = excluded.review_id,
            status = excluded.status,
            edited = excluded.edited,
            final_sha256 = excluded.final_sha256,
            payload = excluded.payload,
            created_at = excluded.created_at
        """,
        (
            review["review_id"],
            review["case_id"],
            review["input_sha256"],
            review["status"],
            1 if review.get("edited") else 0,
            review["final_sha256"],
            json.dumps(review, ensure_ascii=False, sort_keys=True),
            review.get("updated_at") or review["created_at"],
        ),
    )
    conn.commit()


def get_review(conn: sqlite3.Connection, review_id: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT payload FROM reviews WHERE review_id = ?", (review_id,)).fetchone()
    return None if row is None else json.loads(row["payload"])


def get_by_input(conn: sqlite3.Connection, input_sha256: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT payload FROM reviews WHERE input_sha256 = ?", (input_sha256,)
    ).fetchone()
    return None if row is None else json.loads(row["payload"])


def list_reviews(conn: sqlite3.Connection, limit: int = 20) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT review_id, case_id, status, edited, final_sha256, created_at, payload "
        "FROM reviews ORDER BY created_at DESC LIMIT ?",
        (limit,),
    ).fetchall()
    items: list[dict[str, Any]] = []
    for row in rows:
        payload = json.loads(row["payload"])
        items.append(
            {
                "review_id": row["review_id"],
                "case_id": row["case_id"],
                "status": row["status"],
                "edited": bool(row["edited"]),
                "final_sha256": row["final_sha256"],
                "created_at": row["created_at"],
                "pool": payload["hard_facts"]["counts"]["pool"],
                "pick": (payload.get("model_output", {}).get("comparison") or {})
                .get("pick", {})
                .get("offer_id"),
            }
        )
    return items


def count_reviews(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT COUNT(*) AS n FROM reviews").fetchone()["n"])
