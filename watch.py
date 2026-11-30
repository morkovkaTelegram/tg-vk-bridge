"""Polling наличия свежих TG-сообщений для синхронизации удалений."""
from __future__ import annotations

import asyncio
import logging

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest

import config
from store import Store

log = logging.getLogger("bridge.watch")


async def tg_message_exists(
    bot: Bot,
    tg_msg_id: int,
    chat_id: int | None = None,
) -> bool:
    """True, если сообщение ещё есть (проверка через copy + удаление копии)."""
    chat_id = chat_id or config.TG_GROUP_ID
    try:
        kwargs = {
            "chat_id": chat_id,
            "from_chat_id": chat_id,
            "message_id": tg_msg_id,
            "disable_notification": True,
        }
        if config.TG_TOPIC_ID is not None:
            kwargs["message_thread_id"] = config.TG_TOPIC_ID
        copied = await bot.copy_message(**kwargs)
        try:
            await bot.delete_message(chat_id=chat_id, message_id=copied.message_id)
        except Exception:
            pass
        return True
    except TelegramBadRequest as e:
        err = (getattr(e, "message", None) or str(e)).lower()
        if (
            "message to copy not found" in err
            or "message not found" in err
            or "message can't be copied" in err
        ):
            return False
        log.debug("watch check ambiguous for tg=%s: %s", tg_msg_id, e)
        return True
    except Exception as e:
        log.debug("watch check error tg=%s: %s", tg_msg_id, e)
        return True


async def message_watch_loop(bot: Bot, store: Store, on_tg_deleted) -> None:
    """
    Первые MESSAGE_WATCH_MINUTES минут проверяем наличие связанных сообщений в TG.
    on_tg_deleted(tg_msg_id) — coroutine удаления пары.
    """
    if not config.SYNC_DELETES or config.MESSAGE_WATCH_MINUTES <= 0:
        log.info("Message watch disabled")
        return

    interval = max(10.0, float(config.MESSAGE_WATCH_INTERVAL))
    log.info(
        "Message watch started: window=%s min, interval=%ss",
        config.MESSAGE_WATCH_MINUTES,
        interval,
    )

    while True:
        await asyncio.sleep(interval)
        try:
            recent = store.list_recent_for_watch(config.MESSAGE_WATCH_MINUTES)
            if not recent:
                continue
            for row in recent:
                tg_id = row["tg_msg_id"]
                chat_id = row["tg_chat_id"] or config.TG_GROUP_ID
                if await tg_message_exists(bot, tg_id, chat_id):
                    continue
                log.info(
                    "Watch: TG message %s gone (created %s) → delete on VK",
                    tg_id,
                    row.get("created_at"),
                )
                await on_tg_deleted(tg_id)
                await asyncio.sleep(0.35)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("message_watch_loop error")
