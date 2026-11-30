"""Минимальный асинхронный клиент VK API (community / user token)."""
from __future__ import annotations

import asyncio
import logging
import random
from typing import Any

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
            # 1 unknown, 6 too many requests, 9 flood, 10 internal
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
    ) -> int:
        """Отправить сообщение. Возвращает message_id."""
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

        return await self.api("messages.send", **params)

    async def upload_photo(self, peer_id: int, file_path: str) -> str:
        """Загрузить фото и вернуть attachment-строку."""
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

    async def upload_doc(self, peer_id: int, file_path: str, title: str | None = None) -> str:
        """Загрузить документ и вернуть attachment-строку."""
        server = await self.api(
            "docs.getMessagesUploadServer",
            type="doc",
            peer_id=peer_id,
        )
        upload_url = server["upload_url"]

        filename = title or file_path.rsplit("/", 1)[-1]
        with open(file_path, "rb") as f:
            form = aiohttp.FormData()
            form.add_field("file", f, filename=filename)
            async with self.session.post(upload_url, data=form) as resp:
                result = await resp.json(content_type=None)

        saved = await self.api(
            "docs.save",
            file=result["file"],
            title=filename,
        )
        doc = saved["doc"]
        return f"doc{doc['owner_id']}_{doc['id']}"
