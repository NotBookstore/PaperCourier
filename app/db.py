from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from pathlib import Path
from typing import Any

from .timeutil import iso_now, parse_iso, utc_now


SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id                TEXT PRIMARY KEY,
    title             TEXT NOT NULL DEFAULT '',
    created_at        TEXT NOT NULL,
    last_at           TEXT,
    reply_message_id  TEXT,
    reply_seq         INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS messages (
    id               TEXT PRIMARY KEY,
    conversation_id  TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role             TEXT NOT NULL CHECK (role IN ('user', 'bot', 'system')),
    content          TEXT NOT NULL DEFAULT '',
    kind             TEXT NOT NULL DEFAULT 'text',
    attachment       TEXT,
    created_at       TEXT NOT NULL,
    external_id      TEXT UNIQUE,
    status           TEXT NOT NULL DEFAULT 'sent',
    error            TEXT,
    sender_id        TEXT,
    sender_name      TEXT
);

CREATE INDEX IF NOT EXISTS idx_messages_conversation
    ON messages(conversation_id, created_at);
CREATE INDEX IF NOT EXISTS idx_conversations_last_at
    ON conversations(last_at DESC);

CREATE TABLE IF NOT EXISTS pending_files (
    id             TEXT PRIMARY KEY,
    user_id        TEXT NOT NULL,
    user_name      TEXT NOT NULL DEFAULT '',
    original_name  TEXT NOT NULL,
    stored_name    TEXT NOT NULL,
    mime           TEXT NOT NULL DEFAULT '',
    size           INTEGER NOT NULL DEFAULT 0,
    source         TEXT NOT NULL DEFAULT 'qq',
    created_at     TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_pending_created
    ON pending_files(created_at);

CREATE TABLE IF NOT EXISTS print_jobs (
    id                TEXT PRIMARY KEY,
    requester_id      TEXT NOT NULL DEFAULT '',
    requester_name    TEXT NOT NULL DEFAULT '',
    source            TEXT NOT NULL DEFAULT 'qq',
    status            TEXT NOT NULL DEFAULT 'printing',
    total             INTEGER NOT NULL DEFAULT 0,
    printed           INTEGER NOT NULL DEFAULT 0,
    failed            INTEGER NOT NULL DEFAULT 0,
    options           TEXT,
    created_at        TEXT NOT NULL,
    finished_at       TEXT
);

CREATE INDEX IF NOT EXISTS idx_jobs_created
    ON print_jobs(created_at DESC);

CREATE TABLE IF NOT EXISTS print_items (
    id             TEXT PRIMARY KEY,
    job_id         TEXT NOT NULL REFERENCES print_jobs(id) ON DELETE CASCADE,
    original_name  TEXT NOT NULL,
    stored_name    TEXT NOT NULL,
    mime           TEXT NOT NULL DEFAULT '',
    size           INTEGER NOT NULL DEFAULT 0,
    user_id        TEXT NOT NULL DEFAULT '',
    user_name      TEXT NOT NULL DEFAULT '',
    position       INTEGER NOT NULL,
    status         TEXT NOT NULL DEFAULT 'pending',
    error          TEXT,
    printed_at     TEXT
);

CREATE INDEX IF NOT EXISTS idx_items_job
    ON print_items(job_id, position);

CREATE TABLE IF NOT EXISTS blacklist (
    user_id     TEXT PRIMARY KEY,
    name        TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS web_sessions (
    id          TEXT PRIMARY KEY,
    created_at  TEXT NOT NULL,
    expires_at  TEXT NOT NULL,
    remember    INTEGER NOT NULL DEFAULT 0
);
"""


def _json_load(value: str | None) -> Any:
    if not value:
        return None
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return None


class Database:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.initialize()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=20, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 20000")
        return conn

    def initialize(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
            conn.executescript(SCHEMA)
            self._migrate_locked(conn)
            self._recover_locked(conn)

    @staticmethod
    def _migrate_locked(conn: sqlite3.Connection) -> None:
        columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(messages)").fetchall()
        }
        for name in ("sender_id", "sender_name"):
            if name not in columns:
                conn.execute(f"ALTER TABLE messages ADD COLUMN {name} TEXT")

    @staticmethod
    def _recover_locked(conn: sqlite3.Connection) -> None:
        # A server restart in the middle of a job must not leave a permanently
        # "printing" job behind. Keep the files so they can be requeued.
        rows = conn.execute("SELECT id FROM print_jobs WHERE status = 'printing'").fetchall()
        for row in rows:
            job_id = row["id"]
            conn.execute(
                "UPDATE print_items SET status = 'failed', error = ? "
                "WHERE job_id = ? AND status IN ('pending', 'printing')",
                ("服务重启导致打印中断，可在网页重新加入预打印列表", job_id),
            )
            conn.execute(
                "UPDATE print_jobs SET status = 'interrupted', finished_at = ? WHERE id = ?",
                (iso_now(), job_id),
            )

    # -------------------------------------------------------------- decorators
    @staticmethod
    def _conversation(row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        item = dict(row)
        item["reply_seq"] = int(item.get("reply_seq") or 1)
        return item

    @staticmethod
    def _message(row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        item = dict(row)
        item["attachment"] = _json_load(item.get("attachment"))
        return item

    @staticmethod
    def _pending(row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        item = dict(row)
        item["size"] = int(item.get("size") or 0)
        return item

    @staticmethod
    def _item(row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        item = dict(row)
        item["size"] = int(item.get("size") or 0)
        item["position"] = int(item.get("position") or 0)
        return item

    @classmethod
    def _job(cls, row: sqlite3.Row | None, items: list[sqlite3.Row] | None = None) -> dict[str, Any] | None:
        if row is None:
            return None
        item = dict(row)
        item["total"] = int(item.get("total") or 0)
        item["printed"] = int(item.get("printed") or 0)
        item["failed"] = int(item.get("failed") or 0)
        item["options"] = _json_load(item.get("options")) or {}
        item["items"] = [
            {
                "id": entry["id"],
                "name": entry["original_name"],
                "status": entry["status"],
                "size": int(entry["size"] or 0),
                "mime": entry["mime"],
                "user_id": entry["user_id"],
                "user_name": entry["user_name"],
                "position": int(entry["position"] or 0),
                "error": entry["error"],
                "printed_at": entry["printed_at"],
            }
            for entry in (items or [])
        ]
        return item

    # ------------------------------------------------------------ conversations
    def upsert_conversation(self, conversation_id: str, title: str = "") -> dict[str, Any]:
        now = iso_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO conversations (id, title, created_at, last_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    title = CASE WHEN excluded.title <> '' THEN excluded.title ELSE conversations.title END
                """,
                (conversation_id, str(title or "")[:80], now, now),
            )
        item = self.get_conversation(conversation_id)
        assert item is not None
        return item

    def get_conversation(self, conversation_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM conversations WHERE id = ?", (conversation_id,)
            ).fetchone()
        return self._conversation(row)

    def list_conversations(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT c.*,
                       (SELECT content FROM messages m
                         WHERE m.conversation_id = c.id
                         ORDER BY m.created_at DESC, m.rowid DESC LIMIT 1) AS last_message,
                       (SELECT COUNT(*) FROM messages m
                         WHERE m.conversation_id = c.id) AS message_count
                  FROM conversations c
                 ORDER BY COALESCE(c.last_at, c.created_at) DESC
                """
            ).fetchall()
        return [self._conversation(row) for row in rows]  # type: ignore[misc]

    def set_reply_context(self, conversation_id: str, message_id: str | None) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE conversations SET reply_message_id = ?, reply_seq = 1 WHERE id = ?",
                (message_id or None, conversation_id),
            )

    def claim_reply_context(self, conversation_id: str) -> tuple[str | None, int]:
        """Return a passive-reply id and sequence number.

        QQ allows a handful of passive replies per inbound message. Once the
        counter is exhausted we fall back to an active message (msg_id=None).
        """

        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT reply_message_id, reply_seq FROM conversations WHERE id = ?",
                (conversation_id,),
            ).fetchone()
            if row is None:
                return None, 1
            message_id = str(row["reply_message_id"] or "")
            seq = int(row["reply_seq"] or 1)
            if not message_id or seq > 5:
                return None, 1
            conn.execute(
                "UPDATE conversations SET reply_seq = ? WHERE id = ?",
                (seq + 1, conversation_id),
            )
            return message_id, seq

    def add_message(self, conversation_id: str, message: dict[str, Any]) -> tuple[dict[str, Any] | None, bool]:
        now = str(message.get("created_at") or iso_now())
        message_id = str(message.get("id") or uuid.uuid4().hex)
        attachment = message.get("attachment")
        if isinstance(attachment, (dict, list)):
            attachment = json.dumps(attachment, ensure_ascii=False)
        try:
            with self._lock, self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO messages
                        (id, conversation_id, role, content, kind, attachment,
                         created_at, external_id, status, error,
                         sender_id, sender_name)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        message_id,
                        conversation_id,
                        str(message.get("role") or "user"),
                        str(message.get("content") or ""),
                        str(message.get("kind") or "text"),
                        attachment,
                        now,
                        message.get("external_id"),
                        str(message.get("status") or "sent"),
                        message.get("error"),
                        message.get("sender_id"),
                        message.get("sender_name"),
                    ),
                )
                conn.execute(
                    "UPDATE conversations SET last_at = ? WHERE id = ?",
                    (now, conversation_id),
                )
        except sqlite3.IntegrityError:
            return None, False
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM messages WHERE id = ?", (message_id,)).fetchone()
        return self._message(row), True

    def get_messages(self, conversation_id: str, limit: int = 300) -> list[dict[str, Any]]:
        limit = max(1, min(1000, int(limit)))
        with self._connect() as conn:
            rows = conn.execute(
                """
                WITH recent AS (
                    SELECT rowid AS _rid, * FROM messages
                     WHERE conversation_id = ?
                     ORDER BY created_at DESC, rowid DESC
                     LIMIT ?
                )
                SELECT * FROM recent ORDER BY created_at ASC, _rid ASC
                """,
                (conversation_id, limit),
            ).fetchall()
        items = []
        for row in rows:
            item = self._message(row)
            if item is not None:
                item.pop("_rid", None)
                items.append(item)
        return items

    # ------------------------------------------------------------------ pending
    def count_pending(self) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS n FROM pending_files").fetchone()
        return int(row["n"] if row else 0)

    def list_pending(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM pending_files ORDER BY created_at ASC, rowid ASC"
            ).fetchall()
        return [self._pending(row) for row in rows]  # type: ignore[misc]

    def get_pending(self, file_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM pending_files WHERE id = ?", (file_id,)
            ).fetchone()
        return self._pending(row)

    def add_pending(self, item: dict[str, Any], max_files: int) -> tuple[bool, int]:
        """Atomically check the shared limit and insert one file."""

        now = iso_now()
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT COUNT(*) AS n FROM pending_files").fetchone()
            count = int(row["n"] if row else 0)
            if count >= max_files:
                conn.rollback()
                return False, count
            conn.execute(
                """
                INSERT INTO pending_files
                    (id, user_id, user_name, original_name, stored_name,
                     mime, size, source, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(item.get("id") or uuid.uuid4().hex),
                    str(item.get("user_id") or ""),
                    str(item.get("user_name") or ""),
                    str(item.get("original_name") or "file"),
                    str(item.get("stored_name") or ""),
                    str(item.get("mime") or ""),
                    int(item.get("size") or 0),
                    str(item.get("source") or "qq"),
                    now,
                ),
            )
            conn.commit()
        return True, count + 1

    def delete_pending(self, file_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM pending_files WHERE id = ?", (file_id,)
            ).fetchone()
            if row is None:
                return None
            conn.execute("DELETE FROM pending_files WHERE id = ?", (file_id,))
        return self._pending(row)

    # --------------------------------------------------------------------- jobs
    def active_job(self) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM print_jobs WHERE status = 'printing' ORDER BY created_at DESC LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            items = conn.execute(
                "SELECT * FROM print_items WHERE job_id = ? ORDER BY position ASC",
                (row["id"],),
            ).fetchall()
        return self._job(row, items)

    def create_print_job(
        self,
        *,
        requester_id: str,
        requester_name: str,
        source: str,
        options: dict[str, Any],
    ) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            active = conn.execute(
                "SELECT id FROM print_jobs WHERE status = 'printing' LIMIT 1"
            ).fetchone()
            if active is not None:
                conn.rollback()
                raise RuntimeError("已有打印任务正在进行，请等待完成")
            rows = conn.execute(
                "SELECT * FROM pending_files ORDER BY created_at ASC, rowid ASC"
            ).fetchall()
            if not rows:
                conn.rollback()
                return None
            job_id = uuid.uuid4().hex
            now = iso_now()
            conn.execute(
                """
                INSERT INTO print_jobs
                    (id, requester_id, requester_name, source, status, total,
                     printed, failed, options, created_at)
                VALUES (?, ?, ?, ?, 'printing', ?, 0, 0, ?, ?)
                """,
                (
                    job_id,
                    requester_id,
                    requester_name,
                    source,
                    len(rows),
                    json.dumps(options, ensure_ascii=False),
                    now,
                ),
            )
            for position, row in enumerate(rows, start=1):
                conn.execute(
                    """
                    INSERT INTO print_items
                        (id, job_id, original_name, stored_name, mime, size,
                         user_id, user_name, position, status)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending')
                    """,
                    (
                        uuid.uuid4().hex,
                        job_id,
                        row["original_name"],
                        row["stored_name"],
                        row["mime"],
                        row["size"],
                        row["user_id"],
                        row["user_name"],
                        position,
                    ),
                )
            conn.execute("DELETE FROM pending_files")
            conn.commit()
        job = self.get_job(job_id)
        assert job is not None
        return job

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM print_jobs WHERE id = ?", (job_id,)).fetchone()
            if row is None:
                return None
            items = conn.execute(
                "SELECT * FROM print_items WHERE job_id = ? ORDER BY position ASC",
                (job_id,),
            ).fetchall()
        return self._job(row, items)

    def list_jobs(self, limit: int = 30) -> list[dict[str, Any]]:
        limit = max(1, min(200, int(limit)))
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM print_jobs ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
            jobs = []
            for row in rows:
                items = conn.execute(
                    "SELECT * FROM print_items WHERE job_id = ? ORDER BY position ASC",
                    (row["id"],),
                ).fetchall()
                jobs.append(self._job(row, items))
        return jobs

    def get_job_items(self, job_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM print_items WHERE job_id = ? ORDER BY position ASC",
                (job_id,),
            ).fetchall()
        return [self._item(row) for row in rows]  # type: ignore[misc]

    def get_item(self, item_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM print_items WHERE id = ?", (item_id,)
            ).fetchone()
        return self._item(row)

    def update_item(
        self,
        item_id: str,
        *,
        status: str,
        error: str | None = None,
        printed_at: str | None = None,
    ) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE print_items SET status = ?, error = ?, printed_at = ? WHERE id = ?",
                (status, error, printed_at, item_id),
            )

    def update_job(self, job_id: str, **fields: Any) -> None:
        allowed = {"status", "printed", "failed", "finished_at"}
        updates = {key: value for key, value in fields.items() if key in allowed}
        if not updates:
            return
        columns = ", ".join(f"{key} = ?" for key in updates)
        with self._lock, self._connect() as conn:
            conn.execute(
                f"UPDATE print_jobs SET {columns} WHERE id = ?",
                (*updates.values(), job_id),
            )

    def prune_jobs(self, keep: int = 100) -> None:
        keep = max(1, int(keep))
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT id FROM print_jobs "
                "WHERE status = 'completed' AND failed = 0 "
                "ORDER BY created_at DESC, rowid DESC LIMIT -1 OFFSET ?",
                (keep,),
            ).fetchall()
            for row in rows:
                conn.execute("DELETE FROM print_jobs WHERE id = ?", (row["id"],))

    # ---------------------------------------------------------------- blacklist
    def list_blacklist(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM blacklist ORDER BY created_at ASC"
            ).fetchall()
        return [dict(row) for row in rows]

    def is_blacklisted(self, user_id: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM blacklist WHERE user_id = ?", (str(user_id),)
            ).fetchone()
        return row is not None

    def add_blacklist(self, user_id: str, name: str = "") -> dict[str, Any]:
        user_id = str(user_id or "").strip()
        if not user_id:
            raise ValueError("缺少用户 ID")
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO blacklist (user_id, name, created_at)
                VALUES (?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET name = excluded.name
                """,
                (user_id, str(name or "")[:80], iso_now()),
            )
            row = conn.execute(
                "SELECT * FROM blacklist WHERE user_id = ?", (user_id,)
            ).fetchone()
        return dict(row) if row else {"user_id": user_id, "name": name}

    def remove_blacklist(self, user_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cursor = conn.execute(
                "DELETE FROM blacklist WHERE user_id = ?", (str(user_id),)
            )
            return cursor.rowcount > 0

    # ------------------------------------------------------------- web sessions
    def create_web_session(
        self, session_id: str, *, expires_at: str, remember: bool
    ) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "DELETE FROM web_sessions WHERE expires_at < ?", (iso_now(),)
            )
            conn.execute(
                """
                INSERT OR REPLACE INTO web_sessions
                    (id, created_at, expires_at, remember)
                VALUES (?, ?, ?, ?)
                """,
                (str(session_id), iso_now(), str(expires_at), 1 if remember else 0),
            )

    def get_web_session(self, session_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM web_sessions WHERE id = ?", (str(session_id),)
            ).fetchone()
        if row is None:
            return None
        expires = parse_iso(row["expires_at"])
        if expires is None or expires <= utc_now():
            with self._lock, self._connect() as conn:
                conn.execute(
                    "DELETE FROM web_sessions WHERE id = ?", (str(session_id),)
                )
            return None
        item = dict(row)
        item["remember"] = bool(item.get("remember"))
        return item

    def delete_web_session(self, session_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "DELETE FROM web_sessions WHERE id = ?", (str(session_id),)
            )

    def delete_all_web_sessions(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM web_sessions")
