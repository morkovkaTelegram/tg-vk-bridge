"""Команды и хелперы профилей TG/VK."""
from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import Message

import config
from store import Store

log = logging.getLogger("bridge.profiles")

router = Router(name="profiles")

store: Store
vk = None


def setup(store_obj: Store, vk_client=None) -> None:
    global store, vk
    store = store_obj
    vk = vk_client


def _topic_ok(message: Message) -> bool:
    if message.chat.id != config.TG_GROUP_ID:
        return False
    if config.TG_TOPIC_ID is None:
        return True
    thread = message.message_thread_id
    if thread is None:
        return config.TG_TOPIC_ID in (0, 1)
    return thread == config.TG_TOPIC_ID


def note_tg_user(message: Message) -> str:
    u = message.from_user
    if not u:
        return "?"
    try:
        store.upsert_tg_profile(u.id, tg_name=u.full_name, tg_username=u.username)
    except Exception:
        pass
    return store.resolve_display_name(
        tg_user_id=u.id,
        fallback=u.full_name or u.username or str(u.id),
    )


async def ensure_vk_name(vk_user_id: int) -> str | None:
    vk_user_id = abs(int(vk_user_id))
    prof = store.profile_by_vk(vk_user_id)
    if prof and prof.get("vk_name"):
        return prof["vk_name"]
    if vk is None:
        return None
    try:
        users = await vk.get_users(vk_user_id)
        if not users:
            return None
        u = users[0]
        name = f"{u.get('first_name', '')} {u.get('last_name', '')}".strip()
        if name:
            store.upsert_vk_profile(vk_user_id, vk_name=name)
            return name
    except Exception as e:
        log.debug("users.get failed for %s: %s", vk_user_id, e)
    return None


def name_for_vk(from_id: int) -> str:
    if int(from_id) < 0:
        return f"club{abs(int(from_id))}"
    try:
        store.upsert_vk_profile(int(from_id))
    except Exception:
        pass
    return store.resolve_display_name(
        vk_user_id=int(from_id),
        fallback=f"id{from_id}",
    )


@router.message(F.chat.id == config.TG_GROUP_ID, Command("link"))
async def cmd_link(message: Message) -> None:
    if not _topic_ok(message):
        return
    text = (message.text or "").split(maxsplit=1)
    args = text[1] if len(text) > 1 else ""
    tg_id = None
    vk_id = None
    for part in args.replace(",", " ").split():
        p = part.strip().lower()
        if p.startswith("tg:"):
            tg_id = int(p[3:].lstrip("@"))
        elif p.startswith("vk:"):
            vk_id = int(p[3:].lstrip("@"))

    if message.reply_to_message and message.reply_to_message.from_user:
        if tg_id is None:
            tg_id = message.reply_to_message.from_user.id

    if tg_id is None and vk_id is None:
        await message.reply(
            "Использование:\n"
            "`/link tg:111 vk:222`\n"
            "`/link vk:222`\n"
            "Ответ на сообщение + `/link vk:222`",
            parse_mode="Markdown",
        )
        return

    tg_name = tg_username = None
    if message.reply_to_message and message.reply_to_message.from_user:
        u = message.reply_to_message.from_user
        if tg_id == u.id:
            tg_name = u.full_name
            tg_username = u.username

    try:
        prof = store.link_profiles(
            tg_user_id=tg_id,
            vk_user_id=vk_id,
            tg_name=tg_name,
            tg_username=tg_username,
        )
        await message.reply(
            "Профиль сохранён:\n"
            f"TG: `{prof.get('tg_user_id')}` {prof.get('tg_name') or ''}\n"
            f"VK: `{prof.get('vk_user_id')}` {prof.get('vk_name') or ''}\n"
            f"Имя: *{prof.get('display_name') or prof.get('tg_name') or prof.get('vk_name') or '—'}*",
            parse_mode="Markdown",
        )
    except Exception as e:
        await message.reply(f"Ошибка: {e}")


@router.message(F.chat.id == config.TG_GROUP_ID, Command("setname"))
async def cmd_setname(message: Message) -> None:
    if not _topic_ok(message):
        return
    raw = (message.text or "").split(maxsplit=1)
    rest = raw[1] if len(raw) > 1 else ""
    tg_id = vk_id = None
    name_parts = []
    for part in rest.split():
        pl = part.lower()
        if pl.startswith("tg:") and part[3:].lstrip("-").isdigit():
            tg_id = int(part[3:])
        elif pl.startswith("vk:") and part[3:].lstrip("-").isdigit():
            vk_id = int(part[3:])
        else:
            name_parts.append(part)
    display = " ".join(name_parts).strip()

    if message.reply_to_message and message.reply_to_message.from_user and tg_id is None and vk_id is None:
        tg_id = message.reply_to_message.from_user.id

    if not display or (tg_id is None and vk_id is None):
        await message.reply(
            "Использование:\n"
            "`/setname tg:111 Имя`\n"
            "`/setname vk:222 Имя`\n"
            "Ответ + `/setname Имя`",
            parse_mode="Markdown",
        )
        return

    try:
        store.link_profiles(tg_user_id=tg_id, vk_user_id=vk_id, display_name=display)
        await message.reply(f"Отображаемое имя: *{display}*", parse_mode="Markdown")
    except Exception as e:
        await message.reply(f"Ошибка: {e}")


@router.message(F.chat.id == config.TG_GROUP_ID, Command("unlink"))
async def cmd_unlink(message: Message) -> None:
    if not _topic_ok(message):
        return
    raw = (message.text or "").split(maxsplit=1)
    rest = raw[1] if len(raw) > 1 else ""
    tg_id = vk_id = None
    for part in rest.replace(",", " ").split():
        pl = part.lower()
        if pl.startswith("tg:"):
            tg_id = int(pl[3:])
        elif pl.startswith("vk:"):
            vk_id = int(pl[3:])
    if message.reply_to_message and message.reply_to_message.from_user and tg_id is None:
        tg_id = message.reply_to_message.from_user.id
    if tg_id is None and vk_id is None:
        await message.reply("Укажите `/unlink tg:ID` или `/unlink vk:ID`", parse_mode="Markdown")
        return
    ok = store.unlink_profile(tg_user_id=tg_id, vk_user_id=vk_id)
    await message.reply("Удалено." if ok else "Профиль не найден.")


@router.message(F.chat.id == config.TG_GROUP_ID, Command("profiles", "профили"))
async def cmd_profiles(message: Message) -> None:
    if not _topic_ok(message):
        return
    rows = store.list_profiles(40)
    if not rows:
        await message.reply("Профилей пока нет.")
        return
    lines = []
    for p in rows:
        dn = p.get("display_name") or p.get("tg_name") or p.get("vk_name") or "—"
        bits = [f"*{dn}*"]
        if p.get("tg_user_id"):
            bits.append(f"tg:`{p['tg_user_id']}`")
        if p.get("vk_user_id"):
            bits.append(f"vk:`{p['vk_user_id']}`")
        lines.append(" · ".join(bits))
    await message.reply("\n".join(lines[:40]), parse_mode="Markdown")
