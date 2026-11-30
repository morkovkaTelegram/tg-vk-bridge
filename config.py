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


def _parse_int_list(raw: str) -> set[int]:
    result = set()
    for part in re.split(r"[,;\s]+", raw.strip()):
        if part and part.lstrip("-").isdigit():
            result.add(int(part))
    return result


# --- Telegram ---
TG_BOT_TOKEN = _require("TG_BOT_TOKEN")
TG_GROUP_ID = int(_require("TG_GROUP_ID"))
TG_ALLOWED_TOPICS = _parse_int_list(os.environ.get("TG_ALLOWED_TOPICS", ""))

# --- VK ---
VK_TOKEN = _require("VK_TOKEN")
VK_GROUP_ID = int(_require("VK_GROUP_ID"))
VK_PEER_ID = int(_require("VK_PEER_ID"))

# --- Behaviour ---
ADD_HEADER = _flag("ADD_HEADER", True)
HEADER_PREFIX = os.environ.get("HEADER_PREFIX", "🔵 TG")
DATA_DIR = os.environ.get("DATA_DIR", ".")
