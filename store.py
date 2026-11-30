"""Простое персистентное хранилище связей сообщений TG ↔ VK."""
from __future__ import annotations

import json
import os
import threading
from typing import Any


class Store:
    def __init__(self, path: str):
        self.path = path
        self._lock = threading.Lock()
        self.data: dict[str, Any] = {
            # tg_msg_id (str) -> {"vk_mid": int, "vk_cmid": int | None}
            "tg_to_vk": {},
            # vk_mid (str) -> {"tg_msg_id": int, "topic_id": int | None}
            "vk_to_tg": {},
            # conversation_message_id -> vk global message id (для reply)
            "cmid_to_mid": {},
        }
        self._load()

    def _load(self) -> None:
        if os.path.exists(self.path):
            try:
                with open(self.path, encoding="utf-8") as f:
                    loaded = json.load(f)
                self.data.update(loaded)
            except Exception:
                pass

    def _save(self) -> None:
        tmp = self.path + ".tmp"
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=0)
        os.replace(tmp, self.path)

    def link(
        self,
        tg_msg_id: int,
        vk_mid: int,
        *,
        vk_cmid: int | None = None,
        topic_id: int | None = None,
    ) -> None:
        with self._lock:
            self.data["tg_to_vk"][str(tg_msg_id)] = {
                "vk_mid": vk_mid,
                "vk_cmid": vk_cmid,
            }
            self.data["vk_to_tg"][str(vk_mid)] = {
                "tg_msg_id": tg_msg_id,
                "topic_id": topic_id,
            }
            if vk_cmid is not None:
                self.data["cmid_to_mid"][str(vk_cmid)] = vk_mid
            self._save()

    def vk_for_tg(self, tg_msg_id: int) -> dict | None:
        return self.data["tg_to_vk"].get(str(tg_msg_id))

    def tg_for_vk(self, vk_mid: int) -> dict | None:
        return self.data["vk_to_tg"].get(str(vk_mid))

    def mid_for_cmid(self, cmid: int) -> int | None:
        val = self.data["cmid_to_mid"].get(str(cmid))
        return int(val) if val is not None else None
