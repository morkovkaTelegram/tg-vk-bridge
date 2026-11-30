"""Хранилище связей сообщений TG ↔ VK на SQLite."""
from __future__ import annotations

import os
import sqlite3
import threading
from contextlib import contextmanager
from typing import Any, Iterator


class Store:
    def __init__(self, path: str):
        self.path = path
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = self._connect()
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def _init_db(self) -> None:
        with self._db() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS messages (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    tg_msg_id       INTEGER NOT NULL,
                    tg_chat_id      INTEGER,
                    tg_topic_id     INTEGER,
                    vk_mid          INTEGER NOT NULL,
                    vk_cmid         INTEGER,
                    vk_peer_id      INTEGER,
                    direction       TEXT,
                    created_at      TEXT DEFAULT (datetime('now')),
                    UNIQUE(tg_msg_id),
                    UNIQUE(vk_mid)
                );

                CREATE INDEX IF NOT EXISTS idx_messages_tg
                    ON messages(tg_msg_id);
                CREATE INDEX IF NOT EXISTS idx_messages_vk
                    ON messages(vk_mid);
                CREATE INDEX IF NOT EXISTS idx_messages_cmid
                    ON messages(vk_cmid);
                """
            )

    def link(
        self,
        tg_msg_id: int,
        vk_mid: int,
        *,
        vk_cmid: int | None = None,
        topic_id: int | None = None,
        chat_id: int | None = None,
        peer_id: int | None = None,
        direction: str = "tg_to_vk",
    ) -> None:
        with self._db() as conn:
            conn.execute(
                """
                INSERT INTO messages (
                    tg_msg_id, tg_chat_id, tg_topic_id,
                    vk_mid, vk_cmid, vk_peer_id, direction
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(tg_msg_id) DO UPDATE SET
                    vk_mid = excluded.vk_mid,
                    vk_cmid = COALESCE(excluded.vk_cmid, messages.vk_cmid),
                    tg_topic_id = COALESCE(excluded.tg_topic_id, messages.tg_topic_id),
                    direction = excluded.direction
                """,
                (
                    tg_msg_id,
                    chat_id,
                    topic_id,
                    vk_mid,
                    vk_cmid,
                    peer_id,
                    direction,
                ),
            )

    def vk_for_tg(self, tg_msg_id: int) -> dict[str, Any] | None:
        with self._db() as conn:
            row = conn.execute(
                "SELECT * FROM messages WHERE tg_msg_id = ?",
                (tg_msg_id,),
            ).fetchone()
            if not row:
                return None
            return {
                "vk_mid": row["vk_mid"],
                "vk_cmid": row["vk_cmid"],
                "vk_peer_id": row["vk_peer_id"],
                "topic_id": row["tg_topic_id"],
            }

    def tg_for_vk(self, vk_mid: int) -> dict[str, Any] | None:
        with self._db() as conn:
            row = conn.execute(
                "SELECT * FROM messages WHERE vk_mid = ?",
                (vk_mid,),
            ).fetchone()
            if not row:
                return None
            return {
                "tg_msg_id": row["tg_msg_id"],
                "topic_id": row["tg_topic_id"],
                "chat_id": row["tg_chat_id"],
            }

    def mid_for_cmid(self, cmid: int) -> int | None:
        with self._db() as conn:
            row = conn.execute(
                "SELECT vk_mid FROM messages WHERE vk_cmid = ?",
                (cmid,),
            ).fetchone()
            return int(row["vk_mid"]) if row else None

    def delete_by_tg(self, tg_msg_id: int) -> dict[str, Any] | None:
        with self._db() as conn:
            row = conn.execute(
                "SELECT * FROM messages WHERE tg_msg_id = ?",
                (tg_msg_id,),
            ).fetchone()
            if not row:
                return None
            data = dict(row)
            conn.execute("DELETE FROM messages WHERE tg_msg_id = ?", (tg_msg_id,))
            return data

    def delete_by_vk(self, vk_mid: int) -> dict[str, Any] | None:
        with self._db() as conn:
            row = conn.execute(
                "SELECT * FROM messages WHERE vk_mid = ?",
                (vk_mid,),
            ).fetchone()
            if not row:
                return None
            data = dict(row)
            conn.execute("DELETE FROM messages WHERE vk_mid = ?", (vk_mid,))
            return data

    def stats(self) -> dict[str, int]:
        with self._db() as conn:
            total = conn.execute("SELECT COUNT(*) AS c FROM messages").fetchone()["c"]
            return {"messages": total}

    def list_recent_for_watch(self, minutes: float) -> list[dict]:
        """Сообщения не старше N минут (для polling удаления в TG)."""
        with self._db() as conn:
            rows = conn.execute(
                """
                SELECT tg_msg_id, tg_chat_id, tg_topic_id, vk_mid, vk_peer_id, created_at
                FROM messages
                WHERE created_at >= datetime('now', ?)
                ORDER BY created_at DESC
                """,
                (f"-{minutes} minutes",),
            ).fetchall()
            return [dict(r) for r in rows]
