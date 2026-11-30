"""
Двусторонний мост:
  Telegram (конкретный топик супергруппы) ↔ VK (peer_id беседы/диалога)

- Работает только в указанной группе и (если задан) конкретном топике.
- Синхронизирует текст, медиа, reply, правки и удаления.
- SQLite-хранилище связей сообщений.
- Polling свежих сообщений (5–10 мин) для обнаружения удалений без события TG.
- Более устойчивая загрузка медиа с ретраями и проверкой размера.
"""
from __future__ import annotations

import asyncio
import logging
import os
import shutil
import tempfile
from pathlib import Path

import aiohttp
from aiogram import Bot, Dispatcher, F, Router
from aiogram.enums import ChatType, ContentType
from aiogram.filters import ChatMemberUpdatedFilter, Command, IS_MEMBER, IS_NOT_MEMBER
from aiogram.types import Message, ChatMemberUpdated, BufferedInputFile
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError

import config
from store import Store
from vk_client import VKClient, VKError

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
log = logging.getLogger("bridge")

router = Router(name="main")

bot: Bot
vk: VKClient
http: aiohttp.ClientSession
store: Store

MAX_BYTES = config.MAX_MEDIA_MB * 1024 * 1024


def _topic_ok(message: Message) -> bool:
    if message.chat.id != config.TG_GROUP_ID:
        return False
    if config.TG_TOPIC_ID is None:
        return True
    thread = message.message_thread_id
    if thread is None:
        return config.TG_TOPIC_ID in (0, 1)
    return thread == config.TG_TOPIC_ID


def _build_tg_header(message: Message) -> str:
    if not config.ADD_HEADER:
        return ""
    parts = [config.HEADER_PREFIX]
    if message.from_user:
        name = message.from_user.full_name or message.from_user.username or str(message.from_user.id)
        parts.append(name)
    if message.message_thread_id:
        parts.append(f"#{message.message_thread_id}")
    return " · ".join(parts)


def _build_vk_header(vk_msg: dict) -> str:
    if not config.ADD_HEADER:
        return ""
    from_id = vk_msg.get("from_id") or vk_msg.get("user_id") or "?"
    return f"{config.VK_HEADER_PREFIX} · id{from_id}"


async def _download_tg_file(file_id: str, dest: Path) -> Path:
    last_err: Exception | None = None
    for attempt in range(config.MEDIA_RETRIES):
        try:
            path = await bot.download(file_id, destination=dest)
            if path and path.exists() and path.stat().st_size > 0:
                if path.stat().st_size > MAX_BYTES:
                    raise RuntimeError(
                        f"файл слишком большой: {path.stat().st_size} > {MAX_BYTES}"
                    )
                return path
            raise RuntimeError("пустой файл после скачивания")
        except Exception as e:
            last_err = e
            if attempt < config.MEDIA_RETRIES - 1:
                await asyncio.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"не удалось скачать из TG: {last_err}")


async def _upload_tg_media_to_vk(message: Message) -> str | None:
    file_id = None
    is_photo = False
    filename = "file.bin"

    if message.photo:
        file_id = message.photo[-1].file_id
        is_photo = True
        filename = "photo.jpg"
    elif message.document:
        file_id = message.document.file_id
        filename = message.document.file_name or "document.bin"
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
        filename = "circle.mp4"
    elif message.sticker and getattr(message.sticker, "is_static", True):
        file_id = message.sticker.file_id
        filename = "sticker.webp"
    elif message.animation:
        file_id = message.animation.file_id
        filename = message.animation.file_name or "animation.mp4"
    else:
        return None

    if not file_id:
        return None

    tmp = tempfile.mkdtemp(prefix="tg2vk-")
    try:
        path = await _download_tg_file(file_id, Path(tmp) / filename)
        path_str = str(path)

        if is_photo:
            return await vk.upload_photo(config.VK_PEER_ID, path_str)

        doc_type = "audio_message" if message.voice else "doc"
        try:
            return await vk.upload_doc(
                config.VK_PEER_ID, path_str, title=filename, doc_type=doc_type
            )
        except VKError as e:
            if "wrong_music_file" in str(e) or doc_type == "audio_message":
                return await vk.upload_doc(
                    config.VK_PEER_ID,
                    path_str,
                    title=filename + ".bin",
                    doc_type="doc",
                )
            raise
    except Exception as e:
        log.warning("Медиа TG→VK не переслано: %s", e)
        return None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


async def _download_vk_attachment(att: dict, tmp_dir: str) -> tuple[str, str] | None:
    atype = att.get("type")
    obj = att.get(atype) or {}
    url = None
    filename = f"{atype}.bin"
    kind = atype or "doc"

    if atype == "photo":
        sizes = obj.get("sizes") or []
        if sizes:
            best = max(sizes, key=lambda s: s.get("width", 0) * s.get("height", 0))
            url = best.get("url")
            filename = "photo.jpg"
            kind = "photo"
    elif atype == "doc":
        url = obj.get("url")
        filename = obj.get("title") or "document.bin"
        kind = "doc"
    elif atype == "audio_message":
        url = (obj.get("link_ogg") or obj.get("link_mp3"))
        filename = "voice.ogg"
        kind = "voice"
    elif atype == "audio":
        url = obj.get("url")
        filename = f"{obj.get('artist', 'audio')}-{obj.get('title', 'track')}.mp3"
        kind = "audio"
    elif atype in ("video", "sticker"):
        return None

    if not url:
        return None

    path = os.path.join(tmp_dir, filename)
    try:
        async with http.get(url) as resp:
            if resp.status != 200:
                return None
            data = await resp.read()
            if len(data) > MAX_BYTES:
                log.warning("VK attachment too large (%s bytes), skip", len(data))
                return None
            with open(path, "wb") as f:
                f.write(data)
        return path, kind
    except Exception as e:
        log.warning("Failed to download VK attachment: %s", e)
        return None


@router.message(
    F.chat.id == config.TG_GROUP_ID,
    F.chat.type.in_({ChatType.SUPERGROUP, ChatType.GROUP}),
)
async def on_tg_message(message: Message) -> None:
    if not _topic_ok(message):
        return
    if message.from_user and message.from_user.is_bot:
        return
    if message.text and message.text.startswith("/"):
        return

    try:
        header = _build_tg_header(message)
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
            attachment = await _upload_tg_media_to_vk(message)

        if not body and not attachment:
            return

        reply_to = None
        if config.SYNC_REPLIES and message.reply_to_message:
            link = store.vk_for_tg(message.reply_to_message.message_id)
            if link:
                reply_to = link.get("vk_mid")

        mid = await vk.send_message(
            peer_id=config.VK_PEER_ID,
            text=body,
            attachment=attachment,
            reply_to=reply_to,
        )
        cmid = None
        try:
            cmid = await vk.get_cmid(mid)
        except Exception:
            pass

        store.link(
            message.message_id,
            mid,
            vk_cmid=cmid,
            topic_id=message.message_thread_id,
            chat_id=message.chat.id,
            peer_id=config.VK_PEER_ID,
            direction="tg_to_vk",
        )
        log.info(
            "TG→VK: tg=%s topic=%s → vk_mid=%s",
            message.message_id,
            message.message_thread_id,
            mid,
        )
    except VKError as e:
        log.error("VK error (TG→VK): %s", e)
    except Exception:
        log.exception("TG→VK failed for msg %s", message.message_id)


@router.edited_message(F.chat.id == config.TG_GROUP_ID)
async def on_tg_edit(message: Message) -> None:
    if not config.SYNC_EDITS or not _topic_ok(message):
        return
    link = store.vk_for_tg(message.message_id)
    if not link:
        return
    try:
        header = _build_tg_header(message)
        text = message.text or message.caption or ""
        body = (header + "\n" + text if header else text) + "  (ред.)"
        await vk.edit_message(
            peer_id=config.VK_PEER_ID,
            message_id=link["vk_mid"],
            text=body,
        )
        log.info("TG→VK edit: tg=%s → vk=%s", message.message_id, link["vk_mid"])
    except Exception as e:
        log.warning("TG→VK edit failed: %s", e)


async def _delete_pair_from_tg(tg_msg_id: int) -> bool:
    if not config.SYNC_DELETES:
        return False
    data = store.delete_by_tg(tg_msg_id)
    if not data:
        return False
    vk_mid = data["vk_mid"]
    peer = data["vk_peer_id"] or config.VK_PEER_ID
    try:
        await vk.delete_message(peer_id=peer, message_ids=vk_mid, delete_for_all=True)
        log.info("Delete TG→VK: tg=%s vk=%s", tg_msg_id, vk_mid)
    except Exception as e:
        log.warning("Failed to delete VK message %s: %s", vk_mid, e)
    try:
        await bot.delete_message(chat_id=config.TG_GROUP_ID, message_id=tg_msg_id)
    except Exception:
        pass
    return True


async def _delete_pair_from_vk(vk_mid: int) -> bool:
    if not config.SYNC_DELETES:
        return False
    data = store.delete_by_vk(vk_mid)
    if not data:
        return False
    tg_id = data["tg_msg_id"]
    chat_id = data["chat_id"] or config.TG_GROUP_ID
    try:
        await bot.delete_message(chat_id=chat_id, message_id=tg_id)
        log.info("Delete VK→TG: vk=%s tg=%s", vk_mid, tg_id)
    except Exception as e:
        log.warning("Failed to delete TG message %s: %s", tg_id, e)
    return True


@router.message(
    F.chat.id == config.TG_GROUP_ID,
    Command("del", "delete", "удалить"),
)
async def cmd_delete(message: Message) -> None:
    """Удалить сообщение в TG и VK. Ответьте /del на нужное сообщение."""
    if not _topic_ok(message):
        return
    if not config.SYNC_DELETES:
        await message.reply("Синхронизация удалений выключена (SYNC_DELETES=false).")
        return

    target = message.reply_to_message
    if not target:
        await message.reply("Ответьте командой /del на сообщение, которое нужно удалить.")
        return

    ok = await _delete_pair_from_tg(target.message_id)
    if ok:
        try:
            await message.delete()
        except Exception:
            pass
        try:
            note = await message.answer("Сообщение удалено в TG и VK.")
            await asyncio.sleep(2)
            await note.delete()
        except Exception:
            pass
    else:
        await message.reply("Это сообщение не связано с VK или уже удалено.")


async def _send_to_tg_topic(
    text: str | None,
    *,
    reply_to_tg: int | None = None,
    photo_path: str | None = None,
    document_path: str | None = None,
    voice_path: str | None = None,
) -> Message | None:
    kwargs: dict = {"chat_id": config.TG_GROUP_ID}
    if config.TG_TOPIC_ID is not None:
        kwargs["message_thread_id"] = config.TG_TOPIC_ID
    if reply_to_tg:
        kwargs["reply_to_message_id"] = reply_to_tg

    try:
        if photo_path:
            with open(photo_path, "rb") as f:
                data = f.read()
            return await bot.send_photo(
                photo=BufferedInputFile(data, filename="photo.jpg"),
                caption=text,
                **kwargs,
            )
        if voice_path:
            with open(voice_path, "rb") as f:
                data = f.read()
            return await bot.send_voice(
                voice=BufferedInputFile(data, filename="voice.ogg"),
                caption=text,
                **kwargs,
            )
        if document_path:
            fname = os.path.basename(document_path)
            with open(document_path, "rb") as f:
                data = f.read()
            return await bot.send_document(
                document=BufferedInputFile(data, filename=fname),
                caption=text,
                **kwargs,
            )
        if text:
            return await bot.send_message(text=text, **kwargs)
    except (TelegramBadRequest, TelegramNetworkError) as e:
        log.warning("TG send failed: %s", e)
    return None


async def handle_vk_message(event_obj: dict) -> None:
    msg = event_obj.get("message") or event_obj
    if not msg:
        return

    from_id = msg.get("from_id") or 0
    if from_id < 0 and abs(from_id) == config.VK_GROUP_ID:
        return

    peer_id = msg.get("peer_id")
    if peer_id and peer_id != config.VK_PEER_ID:
        return

    vk_mid = msg.get("id")
    if not vk_mid:
        return
    if store.tg_for_vk(vk_mid):
        return

    header = _build_vk_header(msg)
    text = msg.get("text") or ""
    body_parts = []
    if header:
        body_parts.append(header)
    if text:
        body_parts.append(text)
    body = "\n".join(body_parts) if body_parts else None

    reply_to_tg = None
    if config.SYNC_REPLIES:
        reply_msg = msg.get("reply_message")
        if reply_msg:
            rmid = reply_msg.get("id")
            if rmid:
                link = store.tg_for_vk(rmid)
                if link:
                    reply_to_tg = link.get("tg_msg_id")

    attachments = msg.get("attachments") or []
    tmp = tempfile.mkdtemp(prefix="vk2tg-")
    photo_path = doc_path = voice_path = None
    extra_links: list[str] = []

    try:
        for att in attachments:
            downloaded = await _download_vk_attachment(att, tmp)
            if not downloaded:
                atype = att.get("type")
                obj = att.get(atype) or {}
                if atype == "video":
                    owner = obj.get("owner_id")
                    vid = obj.get("id")
                    if owner and vid:
                        extra_links.append(f"https://vk.com/video{owner}_{vid}")
                elif atype == "link":
                    url = obj.get("url")
                    if url:
                        extra_links.append(url)
                continue
            path, kind = downloaded
            if kind == "photo" and not photo_path:
                photo_path = path
            elif kind == "voice" and not voice_path:
                voice_path = path
            elif not doc_path:
                doc_path = path

        if extra_links:
            body = (body or "") + "\n" + "\n".join(extra_links)

        tg_msg = await _send_to_tg_topic(
            body,
            reply_to_tg=reply_to_tg,
            photo_path=photo_path,
            document_path=doc_path,
            voice_path=voice_path,
        )
        if tg_msg:
            store.link(
                tg_msg.message_id,
                vk_mid,
                vk_cmid=msg.get("conversation_message_id"),
                topic_id=config.TG_TOPIC_ID,
                chat_id=config.TG_GROUP_ID,
                peer_id=config.VK_PEER_ID,
                direction="vk_to_tg",
            )
            log.info("VK→TG: vk_mid=%s → tg=%s", vk_mid, tg_msg.message_id)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


async def handle_vk_edit(event_obj: dict) -> None:
    if not config.SYNC_EDITS:
        return
    msg = event_obj.get("message") or event_obj
    vk_mid = msg.get("id")
    if not vk_mid:
        return
    link = store.tg_for_vk(vk_mid)
    if not link:
        return
    tg_id = link["tg_msg_id"]
    text = msg.get("text") or ""
    header = _build_vk_header(msg)
    body = (header + "\n" + text if header else text) + "  (ред.)"
    try:
        await bot.edit_message_text(
            chat_id=config.TG_GROUP_ID,
            message_id=tg_id,
            text=body,
        )
        log.info("VK→TG edit: vk=%s → tg=%s", vk_mid, tg_id)
    except Exception as e:
        log.warning("VK→TG edit failed: %s", e)


async def vk_longpoll_loop() -> None:
    log.info("Starting VK Long Poll loop (peer=%s)", config.VK_PEER_ID)
    async for event in vk.longpoll_events():
        try:
            etype = event.get("type")
            obj = event.get("object") or {}
            if etype == "message_new":
                await handle_vk_message(obj)
            elif etype == "message_edit":
                await handle_vk_edit(obj)
            elif etype in ("message_delete", "message_delete_for_all"):
                mid = None
                if isinstance(obj, dict):
                    mid = obj.get("message_id") or obj.get("id")
                if mid:
                    await _delete_pair_from_vk(int(mid))
        except Exception:
            log.exception("Error handling VK event %s", event.get("type"))


@router.my_chat_member(ChatMemberUpdatedFilter(IS_NOT_MEMBER >> IS_MEMBER))
async def on_bot_added(event: ChatMemberUpdated) -> None:
    chat = event.chat
    log.info("Bot added to chat id=%s title=%r", chat.id, chat.title)
    if chat.id != config.TG_GROUP_ID:
        log.warning("This is not the target group (%s)", config.TG_GROUP_ID)


async def _tg_message_exists(tg_msg_id: int, chat_id: int | None = None) -> bool:
    """Проверить, что сообщение ещё есть в чате (copy + сразу удалить копию)."""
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


async def message_watch_loop() -> None:
    """
    Первые MESSAGE_WATCH_MINUTES минут после появления связи
    периодически проверяем, не удалили ли сообщение в TG.
    Если удалили — синхронизируем удаление в VK.
    """
    if not config.SYNC_DELETES or config.MESSAGE_WATCH_MINUTES <= 0:
        log.info("Message watch disabled")
        return
    interval = max(10.0, config.MESSAGE_WATCH_INTERVAL)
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
                exists = await _tg_message_exists(tg_id, chat_id)
                if exists:
                    continue
                log.info(
                    "Watch: TG message %s gone (created %s) → delete on VK",
                    tg_id,
                    row.get("created_at"),
                )
                await _delete_pair_from_tg(tg_id)
                await asyncio.sleep(0.35)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("message_watch_loop error")


async def main() -> None:
    global bot, vk, http, store

    os.makedirs(config.DATA_DIR, exist_ok=True)
    store = Store(os.path.join(config.DATA_DIR, "bridge.db"))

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
    log.info("Bot @%s (id=%s)", me.username, me.id)
    log.info("TG group=%s topic=%s", config.TG_GROUP_ID, config.TG_TOPIC_ID or "ALL")
    log.info("VK peer=%s group=%s", config.VK_PEER_ID, config.VK_GROUP_ID)
    log.info("Store: %s (%s)", os.path.join(config.DATA_DIR, "bridge.db"), store.stats())

    await bot.delete_webhook(drop_pending_updates=True)

    lp_task = asyncio.create_task(vk_longpoll_loop())
    watch_task = asyncio.create_task(message_watch_loop())
    try:
        await dp.start_polling(bot)
    finally:
        lp_task.cancel()
        watch_task.cancel()
        for t in (lp_task, watch_task):
            try:
                await t
            except asyncio.CancelledError:
                pass
        await http.close()
        await bot.session.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        log.info("Stopped")
