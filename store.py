"""Хранилище связей сообщений TG ↔ VK и профилей пользователей на SQLite."""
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

                CREATE TABLE IF NOT EXISTS profiles (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    tg_user_id      INTEGER UNIQUE,
                    vk_user_id      INTEGER UNIQUE,
                    tg_username     TEXT,
                    tg_name         TEXT,
                    vk_name         TEXT,
                    display_name    TEXT,
                    note            TEXT,
                    created_at      TEXT DEFAULT (datetime('now')),
                    updated_at      TEXT DEFAULT (datetime('now'))
                );

                CREATE INDEX IF NOT EXISTS idx_profiles_tg
                    ON profiles(tg_user_id);
                CREATE INDEX IF NOT EXISTS idx_profiles_vk
                    ON profiles(vk_user_id);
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

    def upsert_tg_profile(
        self,
        tg_user_id: int,
        *,
        tg_name: str | None = None,
        tg_username: str | None = None,
    ) -> None:
        with self._db() as conn:
            row = conn.execute(
                "SELECT id FROM profiles WHERE tg_user_id = ?",
                (tg_user_id,),
            ).fetchone()
            if row:
                conn.execute(
                    """
                    UPDATE profiles SET
                        tg_name = COALESCE(?, tg_name),
                        tg_username = COALESCE(?, tg_username),
                        updated_at = datetime('now')
                    WHERE tg_user_id = ?
                    """,
                    (tg_name, tg_username, tg_user_id),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO profiles (tg_user_id, tg_name, tg_username)
                    VALUES (?, ?, ?)
                    """,
                    (tg_user_id, tg_name, tg_username),
                )

    def upsert_vk_profile(
        self,
        vk_user_id: int,
        *,
        vk_name: str | None = None,
    ) -> None:
        vk_user_id = abs(int(vk_user_id))
        with self._db() as conn:
            row = conn.execute(
                "SELECT id FROM profiles WHERE vk_user_id = ?",
                (vk_user_id,),
            ).fetchone()
            if row:
                conn.execute(
                    """
                    UPDATE profiles SET
                        vk_name = COALESCE(?, vk_name),
                        updated_at = datetime('now')
                    WHERE vk_user_id = ?
                    """,
                    (vk_name, vk_user_id),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO profiles (vk_user_id, vk_name)
                    VALUES (?, ?)
                    """,
                    (vk_user_id, vk_name),
                )

    def link_profiles(
        self,
        *,
        tg_user_id: int | None = None,
        vk_user_id: int | None = None,
        tg_name: str | None = None,
        tg_username: str | None = None,
        vk_name: str | None = None,
        display_name: str | None = None,
    ) -> dict:
        if tg_user_id is None and vk_user_id is None:
            raise ValueError("нужен tg_user_id и/или vk_user_id")
        if vk_user_id is not None:
            vk_user_id = abs(int(vk_user_id))

        with self._db() as conn:
            by_tg = None
            by_vk = None
            if tg_user_id is not None:
                by_tg = conn.execute(
                    "SELECT * FROM profiles WHERE tg_user_id = ?",
                    (tg_user_id,),
                ).fetchone()
            if vk_user_id is not None:
                by_vk = conn.execute(
                    "SELECT * FROM profiles WHERE vk_user_id = ?",
                    (vk_user_id,),
                ).fetchone()

            if by_tg and by_vk and by_tg["id"] != by_vk["id"]:
                conn.execute(
                    """
                    UPDATE profiles SET
                        vk_user_id = ?,
                        vk_name = COALESCE(?, vk_name, ?),
                        tg_name = COALESCE(?, tg_name, ?),
                        tg_username = COALESCE(?, tg_username, ?),
                        display_name = COALESCE(?, display_name),
                        updated_at = datetime('now')
                    WHERE id = ?
                    """,
                    (
                        vk_user_id,
                        vk_name, by_vk["vk_name"],
                        tg_name, by_tg["tg_name"],
                        tg_username, by_tg["tg_username"],
                        display_name,
                        by_tg["id"],
                    ),
                )
                conn.execute("DELETE FROM profiles WHERE id = ?", (by_vk["id"],))
                row = conn.execute(
                    "SELECT * FROM profiles WHERE id = ?", (by_tg["id"],)
                ).fetchone()
                return dict(row)

            target = by_tg or by_vk
            if target:
                conn.execute(
                    """
                    UPDATE profiles SET
                        tg_user_id = COALESCE(?, tg_user_id),
                        vk_user_id = COALESCE(?, vk_user_id),
                        tg_name = COALESCE(?, tg_name),
                        tg_username = COALESCE(?, tg_username),
                        vk_name = COALESCE(?, vk_name),
                        display_name = COALESCE(?, display_name),
                        updated_at = datetime('now')
                    WHERE id = ?
                    """,
                    (
                        tg_user_id,
                        vk_user_id,
                        tg_name,
                        tg_username,
                        vk_name,
                        display_name,
                        target["id"],
                    ),
                )
                row = conn.execute(
                    "SELECT * FROM profiles WHERE id = ?", (target["id"],)
                ).fetchone()
                return dict(row)

            cur = conn.execute(
                """
                INSERT INTO profiles (
                    tg_user_id, vk_user_id, tg_name, tg_username, vk_name, display_name
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (tg_user_id, vk_user_id, tg_name, tg_username, vk_name, display_name),
            )
            row = conn.execute(
                "SELECT * FROM profiles WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
            return dict(row)

    def unlink_profile(
        self,
        *,
        tg_user_id: int | None = None,
        vk_user_id: int | None = None,
    ) -> bool:
        with self._db() as conn:
            if tg_user_id is not None:
                cur = conn.execute(
                    "DELETE FROM profiles WHERE tg_user_id = ?", (tg_user_id,)
                )
                return cur.rowcount > 0
            if vk_user_id is not None:
                cur = conn.execute(
                    "DELETE FROM profiles WHERE vk_user_id = ?",
                    (abs(int(vk_user_id)),),
                )
                return cur.rowcount > 0
            return False

    def profile_by_tg(self, tg_user_id: int) -> dict | None:
        with self._db() as conn:
            row = conn.execute(
                "SELECT * FROM profiles WHERE tg_user_id = ?",
                (tg_user_id,),
            ).fetchone()
            return dict(row) if row else None

    def profile_by_vk(self, vk_user_id: int) -> dict | None:
        with self._db() as conn:
            row = conn.execute(
                "SELECT * FROM profiles WHERE vk_user_id = ?",
                (abs(int(vk_user_id)),),
            ).fetchone()
            return dict(row) if row else None

    def resolve_display_name(
        self,
        *,
        tg_user_id: int | None = None,
        vk_user_id: int | None = None,
        fallback: str | None = None,
    ) -> str:
        prof = None
        if tg_user_id is not None:
            prof = self.profile_by_tg(tg_user_id)
        if prof is None and vk_user_id is not None:
            prof = self.profile_by_vk(vk_user_id)
        if not prof:
            return fallback or (
                f"id{vk_user_id}" if vk_user_id is not None else (fallback or "?")
            )

        if prof.get("display_name"):
            return prof["display_name"]
        if tg_user_id is not None and prof.get("tg_name"):
            return prof["tg_name"]
        if vk_user_id is not None and prof.get("vk_name"):
            return prof["vk_name"]
        return (
            prof.get("tg_name")
            or prof.get("vk_name")
            or prof.get("tg_username")
            or fallback
            or "?"
        )

    def list_profiles(self, limit: int = 50) -> list[dict]:
        with self._db() as conn:
            rows = conn.execute(
                """
                SELECT * FROM profiles
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]
