"""
Мост Telegram (форум-группа с топиками) → VK-группа/беседа.

Бот работает только в указанной супергруппе с включёнными топиками.
Сообщения из топиков пересылаются в заданный peer_id VK.
"""
from __future__ import annotations

import asyncio
import logging
import os
import tempfile
from pathlib import Path

import aiohttp
from aiogram import Bot, Dispatcher, F, Router
from aiogram.enums import ChatType, ContentType
from aiogram.filters import ChatMemberUpdatedFilter, IS_MEMBER, IS_NOT_MEMBER
from aiogram.types import (
    Message,
    ChatMemberUpdated,
)

import config
from vk_client import VKClient, VKError

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
log = logging.getLogger("bridge")

router = Router(name="main")

# Глобальные объекты, инициализируются в main()
bot: Bot
vk: VKClient
http: aiohttp.ClientSession


def _is_allowed_topic(message: Message) -> bool:
    """Проверить, что сообщение из разрешённого топика."""
    if not config.TG_ALLOWED_TOPICS:
        return True
    thread_id = message.message_thread_id
    if thread_id is None:
        # Сообщение не в топике (General topic иногда приходит без thread_id)
        return 1 in config.TG_ALLOWED_TOPICS or 0 in config.TG_ALLOWED_TOPICS
    return thread_id in config.TG_ALLOWED_TOPICS


def _build_header(message: Message) -> str:
    """Сформировать заголовок: префикс + имя + топик."""
    if not config.ADD_HEADER:
        return ""

    parts = [config.HEADER_PREFIX]

    user = message.from_user
    if user:
        name = user.full_name or user.username or str(user.id)
        parts.append(name)

    # Название топика (если есть)
    thread_id = message.message_thread_id
    if thread_id:
        parts.append(f"#{thread_id}")

    return " · ".join(parts)


async def _download_and_upload_media(message: Message) -> str | None:
    """Скачать медиа из TG и загрузить в VK. Вернуть attachment или None."""
    file_id = None
    is_photo = False
    filename = "file"

    if message.photo:
        file_id = message.photo[-1].file_id
        is_photo = True
        filename = "photo.jpg"
    elif message.document:
        file_id = message.document.file_id
        filename = message.document.file_name or "document"
    elif message.video:
        file_id = message.video.file_id
        filename = message.video.file_name or "video.mp4"
    elif message.audio:
        file_id = message.audio.file_id
        filename = message.audio.file_name or "audio.mp3"
    elif message.voice:
        file_id = message.voice.file_id
        filename = "voice.ogg"
    elif message.video_note:
        file_id = message.video_note.file_id
        filename = "videonote.mp4"
    elif message.sticker and message.sticker.is_static:
        file_id = message.sticker.file_id
        filename = "sticker.webp"
    else:
        return None

    if not file_id:
        return None

    tmp_dir = tempfile.mkdtemp(prefix="tgvk-")
    try:
        path = await bot.download(file_id, destination=Path(tmp_dir) / filename)
        if path is None:
            return None
        path_str = str(path)

        if is_photo:
            return await vk.upload_photo(config.VK_PEER_ID, path_str)
        return await vk.upload_doc(config.VK_PEER_ID, path_str, title=filename)
    except Exception as e:
        log.warning("Не удалось переслать медиа: %s", e)
        return None
    finally:
        import shutil
        shutil.rmtree(tmp_dir, ignore_errors=True)


@router.message(
    F.chat.id == config.TG_GROUP_ID,
    F.chat.type.in_({ChatType.SUPERGROUP, ChatType.GROUP}),
)
async def on_group_message(message: Message) -> None:
    """Основной обработчик: сообщения из разрешённой группы/топиков → VK."""
    # Игнорируем сообщения самого бота
    if message.from_user and message.from_user.id == (await bot.me()).id:
        return

    if not _is_allowed_topic(message):
        return

    try:
        header = _build_header(message)
        text_parts: list[str] = []

        if header:
            text_parts.append(header)

        if message.text:
            text_parts.append(message.text)
        elif message.caption:
            text_parts.append(message.caption)

        body = "\n".join(text_parts) if text_parts else None

        attachment = None
        if message.content_type != ContentType.TEXT:
            attachment = await _download_and_upload_media(message)

        if not body and not attachment:
            log.debug("Пустое сообщение, пропускаю (msg_id=%s)", message.message_id)
            return

        mid = await vk.send_message(
            peer_id=config.VK_PEER_ID,
            text=body,
            attachment=attachment,
        )
        log.info(
            "TG→VK: topic=%s msg=%s → vk_mid=%s",
            message.message_thread_id,
            message.message_id,
            mid,
        )
    except VKError as e:
        log.error("VK error: %s", e)
    except Exception:
        log.exception("Ошибка при пересылке сообщения %s", message.message_id)


@router.my_chat_member(
    ChatMemberUpdatedFilter(IS_NOT_MEMBER >> IS_MEMBER),
)
async def on_bot_added(event: ChatMemberUpdated) -> None:
    """Бот добавлен в чат — логируем."""
    chat = event.chat
    log.info(
        "Бота добавили в чат: id=%s title=%r type=%s",
        chat.id,
        chat.title,
        chat.type,
    )
    if chat.id != config.TG_GROUP_ID:
        log.warning(
            "Это не целевая группа (ожидается %s). "
            "Бот будет игнорировать сообщения из этого чата.",
            config.TG_GROUP_ID,
        )


async def main() -> None:
    global bot, vk, http

    bot = Bot(token=config.TG_BOT_TOKEN)
    dp = Dispatcher()
    dp.include_router(router)

    http = aiohttp.ClientSession()
    vk = VKClient(
        token=config.VK_TOKEN,
        group_id=config.VK_GROUP_ID,
        session=http,
    )

    me = await bot.me()
    log.info("Бот запущен как @%s (id=%s)", me.username, me.id)
    log.info("Целевая TG-группа: %s", config.TG_GROUP_ID)
    log.info("Целевой VK peer_id: %s", config.VK_PEER_ID)
    if config.TG_ALLOWED_TOPICS:
        log.info("Разрешённые топики: %s", sorted(config.TG_ALLOWED_TOPICS))
    else:
        log.info("Разрешены все топики группы")

    try:
        # Удаляем вебхук на всякий случай (работаем через long polling)
        await bot.delete_webhook(drop_pending_updates=True)
        await dp.start_polling(bot)
    finally:
        await http.close()
        await bot.session.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        log.info("Остановка по Ctrl+C")
