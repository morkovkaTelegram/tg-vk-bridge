"""Конфигурация из переменных окружения / .env."""
from __future__ import annotations

import os
import re

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass


def _require(name: str) -> str:
    val = os.environ.get(name)
    if not val:
        raise SystemExit(
            f"Не задана переменная окружения {name}. "
            f"Скопируй .env.example в .env и заполни."
        )
    return val


def _flag(name: str, default: bool = False) -> bool:
    return os.environ.get(name, str(default)).strip().lower() in (
        "1", "true", "yes", "on"
    )


def _optional_int(name: str) -> int | None:
    val = os.environ.get(name, "").strip()
    if not val:
        return None
    return int(val)


# --- Telegram ---
TG_BOT_TOKEN = _require("TG_BOT_TOKEN")
TG_GROUP_ID = int(_require("TG_GROUP_ID"))

# Конкретный топик (message_thread_id). Если задан — бот работает ТОЛЬКО в нём.
# Если не задан — обрабатываются все топики (старое поведение).
TG_TOPIC_ID = _optional_int("TG_TOPIC_ID")

# --- VK ---
VK_TOKEN = _require("VK_TOKEN")
VK_GROUP_ID = int(_require("VK_GROUP_ID"))
VK_PEER_ID = int(_require("VK_PEER_ID"))

# --- Behaviour ---
ADD_HEADER = _flag("ADD_HEADER", True)
HEADER_PREFIX = os.environ.get("HEADER_PREFIX", "🔵 TG")
VK_HEADER_PREFIX = os.environ.get("VK_HEADER_PREFIX", "🟣 VK")

# Синхронизация
SYNC_EDITS = _flag("SYNC_EDITS", True)
SYNC_REPLIES = _flag("SYNC_REPLIES", True)
SYNC_DELETES = _flag("SYNC_DELETES", True)

# Медиа
MAX_MEDIA_MB = int(os.environ.get("MAX_MEDIA_MB", "48"))  # лимит Telegram Bot API ~50 МБ
MEDIA_RETRIES = int(os.environ.get("MEDIA_RETRIES", "3"))

DATA_DIR = os.environ.get("DATA_DIR", ".")

# Отслеживание удалений без события TG (polling свежих сообщений)
MESSAGE_WATCH_MINUTES = float(os.environ.get("MESSAGE_WATCH_MINUTES", "10"))
MESSAGE_WATCH_INTERVAL = float(os.environ.get("MESSAGE_WATCH_INTERVAL", "30"))
