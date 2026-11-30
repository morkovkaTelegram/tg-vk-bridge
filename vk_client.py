"""Асинхронный клиент VK API + Bot Long Poll."""
from __future__ import annotations

import asyncio
import logging
import random
from typing import Any, AsyncIterator

import aiohttp

log = logging.getLogger("vk")

API_URL = "https://api.vk.com/method/"
API_VERSION = "5.199"


class VKError(Exception):
    def __init__(self, message: str, code: int | None = None):
        super().__init__(message)
        self.code = code


class VKClient:
    def __init__(
        self,
        token: str,
        group_id: int,
        session: aiohttp.ClientSession,
    ):
        self.token = token
        self.group_id = abs(int(group_id))
        self.session = session
        self._lp: dict | None = None

    async def api(self, method: str, **params: Any) -> Any:
        params = {k: v for k, v in params.items() if v is not None}
        params["access_token"] = self.token
        params["v"] = API_VERSION

        for attempt in range(4):
            async with self.session.post(API_URL + method, data=params) as resp:
                data = await resp.json(content_type=None)

            if "error" not in data:
                return data["response"]

            err = data["error"]
            code = err.get("error_code")
            if code in (1, 6, 9, 10) and attempt < 3:
                await asyncio.sleep(0.4 * (2 ** attempt))
                continue
            raise VKError(
                f"{method}: {err.get('error_msg')} (code {code})",
                code=code,
            )
        raise VKError(f"{method}: retry limit exceeded")

    async def send_message(
        self,
        peer_id: int,
        text: str | None = None,
        attachment: str | None = None,
        reply_to: int | None = None,
        forward_messages: str | None = None,
    ) -> int:
        params: dict[str, Any] = {
            "peer_id": peer_id,
            "random_id": random.randint(1, 2**31 - 1),
        }
        if text:
            params["message"] = text
        if attachment:
            params["attachment"] = attachment
        if reply_to is not None:
            params["reply_to"] = reply_to
        if forward_messages:
            params["forward_messages"] = forward_messages

        return await self.api("messages.send", **params)

    async def edit_message(
        self,
        peer_id: int,
        message_id: int,
        text: str,
    ) -> Any:
        return await self.api(
            "messages.edit",
            peer_id=peer_id,
            message_id=message_id,
            message=text,
            keep_forward_messages=1,
            keep_snippets=1,
        )

    async def get_by_id(self, message_ids: list[int]) -> list[dict]:
        if not message_ids:
            return []
        r = await self.api(
            "messages.getById",
            message_ids=",".join(str(x) for x in message_ids),
        )
        return r.get("items") or []

    async def get_cmid(self, message_id: int) -> int | None:
        items = await self.get_by_id([message_id])
        if not items:
            return None
        return items[0].get("conversation_message_id")

    async def get_users(self, user_ids: list[int] | int) -> list[dict]:
        if isinstance(user_ids, int):
            user_ids = [user_ids]
        if not user_ids:
            return []
        r = await self.api(
            "users.get",
            user_ids=",".join(str(abs(int(x))) for x in user_ids),
            fields="screen_name",
        )
        return r if isinstance(r, list) else []

    async def delete_message(
        self,
        peer_id: int,
        message_ids: list[int] | int,
        *,
        delete_for_all: bool = True,
    ) -> Any:
        if isinstance(message_ids, int):
            message_ids = [message_ids]
        return await self.api(
            "messages.delete",
            peer_id=peer_id,
            message_ids=",".join(str(x) for x in message_ids),
            delete_for_all=1 if delete_for_all else 0,
        )

    async def upload_photo(self, peer_id: int, file_path: str) -> str:
        server = await self.api(
            "photos.getMessagesUploadServer",
            peer_id=peer_id,
        )
        upload_url = server["upload_url"]

        with open(file_path, "rb") as f:
            form = aiohttp.FormData()
            form.add_field("photo", f, filename="photo.jpg")
            async with self.session.post(upload_url, data=form) as resp:
                result = await resp.json(content_type=None)

        saved = await self.api(
            "photos.saveMessagesPhoto",
            photo=result["photo"],
            server=result["server"],
            hash=result["hash"],
        )
        photo = saved[0]
        return f"photo{photo['owner_id']}_{photo['id']}"

    async def upload_doc(
        self,
        peer_id: int,
        file_path: str,
        title: str | None = None,
        doc_type: str = "doc",
    ) -> str:
        server = await self.api(
            "docs.getMessagesUploadServer",
            type=doc_type,
            peer_id=peer_id,
        )
        upload_url = server["upload_url"]
        filename = title or file_path.rsplit("/", 1)[-1]

        with open(file_path, "rb") as f:
            form = aiohttp.FormData()
            form.add_field("file", f, filename=filename)
            async with self.session.post(upload_url, data=form) as resp:
                result = await resp.json(content_type=None)

        if "error" in result:
            raise VKError(f"upload error: {result['error']}")

        saved = await self.api(
            "docs.save",
            file=result["file"],
            title=filename,
        )
        doc = saved.get("doc") if isinstance(saved, dict) else saved
        if isinstance(saved, dict) and "type" in saved:
            doc = saved.get(saved["type"]) or saved.get("doc")
        if not doc:
            doc = saved
        return f"doc{doc['owner_id']}_{doc['id']}"

    async def _init_longpoll(self) -> None:
        data = await self.api(
            "groups.getLongPollServer",
            group_id=self.group_id,
        )
        self._lp = {
            "server": data["server"],
            "key": data["key"],
            "ts": data["ts"],
        }
        log.info("VK Long Poll initialized")

    async def longpoll_events(self) -> AsyncIterator[dict]:
        while True:
            try:
                if not self._lp:
                    await self._init_longpoll()

                assert self._lp is not None
                url = (
                    f"{self._lp['server']}?act=a_check&key={self._lp['key']}"
                    f"&ts={self._lp['ts']}&wait=25"
                )
                async with self.session.get(
                    url, timeout=aiohttp.ClientTimeout(total=35)
                ) as resp:
                    data = await resp.json(content_type=None)

                if "failed" in data:
                    log.warning("Long Poll failed=%s, reinit", data["failed"])
                    self._lp = None
                    continue

                self._lp["ts"] = data["ts"]
                for event in data.get("updates") or []:
                    yield event

            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.warning("Long Poll error: %s, retry in 3s", e)
                self._lp = None
                await asyncio.sleep(3)
