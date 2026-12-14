"""SQLite persistence: transcripts, feedback, unanswered queue, FAQ table.

The gateway owns this store (the Rasa tracker store is separate). One connection
per thread keeps it safe under Flask's threaded dev server and gunicorn threads.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    last_seen  TEXT NOT NULL,
    user_agent TEXT
);

CREATE TABLE IF NOT EXISTS messages (
    id            TEXT PRIMARY KEY,
    session_id    TEXT NOT NULL,
    role          TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    text          TEXT NOT NULL,
    source        TEXT,
    intent        TEXT,
    intent_confidence REAL,
    confidence    REAL,
    citations     TEXT,
    provider      TEXT,
    latency_ms    INTEGER,
    injection_suspected INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, created_at);
CREATE INDEX IF NOT EXISTS idx_messages_created ON messages(created_at);

CREATE TABLE IF NOT EXISTS feedback (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id TEXT NOT NULL,
    rating     TEXT NOT NULL CHECK (rating IN ('up', 'down')),
    comment    TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (message_id)
);

CREATE TABLE IF NOT EXISTS unanswered (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id  TEXT,
    session_id  TEXT NOT NULL,
    question    TEXT NOT NULL,
    intent      TEXT,
    confidence  REAL,
    best_score  REAL,
    status      TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'promoted', 'dismissed')),
    created_at  TEXT NOT NULL,
    resolved_at TEXT
);

CREATE TABLE IF NOT EXISTS faqs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    intent     TEXT NOT NULL,
    question   TEXT NOT NULL,
    answer     TEXT NOT NULL,
    citations  TEXT NOT NULL DEFAULT '[]',
    keywords   TEXT NOT NULL DEFAULT '',
    curated    INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_faqs_intent ON faqs(intent);
"""


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Store:
    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        self._init_lock = threading.Lock()
        self._initialise()

    # -- connection management -------------------------------------------
    @property
    def conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self.db_path, timeout=15, isolation_level=None)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA busy_timeout=15000")
            self._local.conn = conn
        return conn

    def _initialise(self) -> None:
        with self._init_lock:
            self.conn.executescript(SCHEMA)

    def close(self) -> None:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
            self._local.conn = None

    # -- sessions --------------------------------------------------------
    def touch_session(self, session_id: str, user_agent: str | None = None) -> None:
        now = utc_now()
        self.conn.execute(
            """
            INSERT INTO sessions (session_id, created_at, last_seen, user_agent)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(session_id) DO UPDATE SET last_seen = excluded.last_seen
            """,
            (session_id, now, now, (user_agent or "")[:200]),
        )

    # -- messages --------------------------------------------------------
    def save_message(self, message: dict[str, Any]) -> None:
        payload = dict(message)
        payload.setdefault("created_at", utc_now())
        citations = payload.get("citations")
        payload["citations"] = json.dumps(citations or [], ensure_ascii=False)
        payload["injection_suspected"] = int(bool(payload.get("injection_suspected", False)))
        columns = (
            "id, session_id, role, text, source, intent, intent_confidence, confidence, "
            "citations, provider, latency_ms, injection_suspected, created_at"
        )
        values = (
            payload["id"],
            payload["session_id"],
            payload["role"],
            payload["text"],
            payload.get("source"),
            payload.get("intent"),
            payload.get("intent_confidence"),
            payload.get("confidence"),
            payload["citations"],
            payload.get("provider"),
            payload.get("latency_ms"),
            payload["injection_suspected"],
            payload["created_at"],
        )
        self.conn.execute(
            f"INSERT OR REPLACE INTO messages ({columns}) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", values
        )

    def get_message(self, message_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM messages WHERE id = ?", (message_id,)).fetchone()
        return dict(row) if row else None

    def recent_user_messages(self, session_id: str, limit: int = 5) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT text, created_at FROM messages
            WHERE session_id = ? AND role = 'user'
            ORDER BY created_at DESC LIMIT ?
            """,
            (session_id, limit),
        ).fetchall()
        return [dict(row) for row in rows]

    def recent_messages(self, session_id: str, limit: int = 6) -> list[dict[str, Any]]:
        """Most recent conversation turns (both roles), oldest first."""
        rows = self.conn.execute(
            """
            SELECT role, text, created_at FROM messages
            WHERE session_id = ?
            ORDER BY created_at DESC LIMIT ?
            """,
            (session_id, limit),
        ).fetchall()
        return [dict(row) for row in reversed(rows)]

    def get_messages_by_session(self, session_id: str) -> list[dict[str, Any]]:
        """All messages for a session (both roles), oldest first, for transcript export."""
        rows = self.conn.execute(
            """
            SELECT role, text, created_at, source, intent, confidence, citations
            FROM messages
            WHERE session_id = ?
            ORDER BY created_at ASC
            """,
            (session_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    # -- feedback --------------------------------------------------------
    def add_feedback(self, message_id: str, rating: str, comment: str | None = None) -> None:
        self.conn.execute(
            """
            INSERT INTO feedback (message_id, rating, comment, created_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(message_id) DO UPDATE SET
                rating = excluded.rating,
                comment = excluded.comment,
                created_at = excluded.created_at
            """,
            (message_id, rating, (comment or "")[:500], utc_now()),
        )

    # -- unanswered ------------------------------------------------------
    def add_unanswered(
        self,
        *,
        session_id: str,
        question: str,
        message_id: str | None = None,
        intent: str | None = None,
        confidence: float | None = None,
        best_score: float | None = None,
    ) -> int:
        cursor = self.conn.execute(
            """
            INSERT INTO unanswered (message_id, session_id, question, intent, confidence, best_score, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (message_id, session_id, question, intent, confidence, best_score, utc_now()),
        )
        return int(cursor.lastrowid)

    def list_unanswered(self, status: str = "open", limit: int = 100) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM unanswered WHERE status = ? ORDER BY created_at DESC LIMIT ?",
            (status, limit),
        ).fetchall()
        return [dict(row) for row in rows]

    def get_unanswered(self, unanswered_id: int) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM unanswered WHERE id = ?", (unanswered_id,)).fetchone()
        return dict(row) if row else None

    def resolve_unanswered(self, unanswered_id: int, status: str) -> None:
        self.conn.execute(
            "UPDATE unanswered SET status = ?, resolved_at = ? WHERE id = ?",
            (status, utc_now(), unanswered_id),
        )

    # -- FAQs ------------------------------------------------------------
    def upsert_faq(
        self,
        *,
        intent: str,
        question: str,
        answer: str,
        citations: Iterable[dict[str, str]] = (),
        keywords: str = "",
        curated: bool = False,
    ) -> None:
        self.conn.execute(
            """
            INSERT INTO faqs (intent, question, answer, citations, keywords, curated, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(intent) DO UPDATE SET
                question = excluded.question,
                answer = excluded.answer,
                citations = excluded.citations,
                keywords = excluded.keywords,
                curated = excluded.curated
            """,
            (
                intent,
                question,
                answer,
                json.dumps(list(citations), ensure_ascii=False),
                keywords,
                int(curated),
                utc_now(),
            ),
        )

    def get_faq(self, intent: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM faqs WHERE intent = ?", (intent,)).fetchone()
        if not row:
            return None
        faq = dict(row)
        faq["citations"] = json.loads(faq["citations"] or "[]")
        return faq

    def all_faqs(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM faqs ORDER BY id").fetchall()
        faqs = []
        for row in rows:
            faq = dict(row)
            faq["citations"] = json.loads(faq["citations"] or "[]")
            faqs.append(faq)
        return faqs

    def clear_faqs(self, curated_only: bool = False) -> None:
        if curated_only:
            self.conn.execute("DELETE FROM faqs WHERE curated = 1")
        else:
            self.conn.execute("DELETE FROM faqs")

    # -- stats -----------------------------------------------------------
    def stats(self) -> dict[str, Any]:
        chats = self.conn.execute("SELECT COUNT(*) AS c FROM messages WHERE role = 'user'").fetchone()["c"]
        sessions = self.conn.execute("SELECT COUNT(*) AS c FROM sessions").fetchone()["c"]
        unanswered_count = self.conn.execute(
            "SELECT COUNT(*) AS c FROM unanswered WHERE status = 'open'"
        ).fetchone()["c"]
        rating_row = self.conn.execute(
            """
            SELECT COUNT(*) AS total,
                   SUM(CASE WHEN rating = 'up' THEN 1 ELSE 0 END) AS ups
            FROM feedback
            """
        ).fetchone()
        total_ratings = rating_row["total"] or 0
        ups = rating_row["ups"] or 0
        avg_rating = round(ups / total_ratings, 3) if total_ratings else None
        intent_rows = self.conn.execute(
            """
            SELECT intent, COUNT(*) AS c FROM messages
            WHERE role = 'user' AND intent IS NOT NULL AND intent != ''
            GROUP BY intent ORDER BY c DESC LIMIT 5
            """
        ).fetchall()
        source_rows = self.conn.execute(
            """
            SELECT source, COUNT(*) AS c FROM messages
            WHERE role = 'assistant' AND source IS NOT NULL
            GROUP BY source ORDER BY c DESC
            """
        ).fetchall()
        return {
            "chats": chats,
            "sessions": sessions,
            "top_intents": [{"intent": r["intent"], "count": r["c"]} for r in intent_rows],
            "source_breakdown": {r["source"]: r["c"] for r in source_rows},
            "unanswered_count": unanswered_count,
            "avg_rating": avg_rating,
            "ratings_count": total_ratings,
        }

    def top_questions(self, limit: int = 10) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT text AS question, COUNT(*) AS count FROM messages
            WHERE role = 'user' GROUP BY LOWER(text)
            ORDER BY count DESC LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(row) for row in rows]

    # -- admin review ----------------------------------------------------
    def list_feedback(self, rating: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        """Feedback joined with the reviewed answer (negative-feedback review)."""
        query = """
            SELECT f.id, f.message_id, f.rating, f.comment, f.created_at,
                   m.session_id, m.text AS message_text, m.source, m.intent
            FROM feedback f
            LEFT JOIN messages m ON m.id = f.message_id
        """
        params: list[Any] = []
        if rating in {"up", "down"}:
            query += " WHERE f.rating = ?"
            params.append(rating)
        query += " ORDER BY f.created_at DESC LIMIT ?"
        params.append(limit)
        return [dict(row) for row in self.conn.execute(query, params).fetchall()]

    def list_faqs(self, limit: int = 500) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM faqs ORDER BY id LIMIT ?", (limit,)).fetchall()
        faqs = []
        for row in rows:
            faq = dict(row)
            faq["citations"] = json.loads(faq["citations"] or "[]")
            faqs.append(faq)
        return faqs

    def delete_faq(self, faq_id: int) -> bool:
        cursor = self.conn.execute("DELETE FROM faqs WHERE id = ?", (faq_id,))
        return cursor.rowcount > 0
