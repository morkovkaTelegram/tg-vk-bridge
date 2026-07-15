"""Ретраи загрузки вложений в VK — сценарии из реальных логов:

- сервер загрузки отдал {'error': 'unknown error'} -> повтор помогает;
- сервер отдал photo='' -> раньше это доезжало до saveMessagesPhoto
  и падало "photo is undefined (code 100)"; теперь ловим и повторяем;
- wrong_music_file -> постоянный отказ, повторять бессмысленно.
"""
import asyncio
import sys
import types
import unittest

try:
    import aiohttp  # noqa: F401
except ModuleNotFoundError:
    aiohttp = types.ModuleType("aiohttp")
    aiohttp.ClientSession = object
    aiohttp.ClientError = Exception
    aiohttp.FormData = object
    sys.modules["aiohttp"] = aiohttp

import vk as vk_mod
from vk import VK, VKError


async def _no_sleep(_):
    pass


class UploadRetryTests(unittest.TestCase):
    def setUp(self):
        self._real_sleep = vk_mod.asyncio.sleep
        vk_mod.asyncio.sleep = _no_sleep

    def tearDown(self):
        vk_mod.asyncio.sleep = self._real_sleep

    def _vk(self, upload_responses):
        """VK с подменёнными api/_upload_file; каждая попытка загрузки
        берёт следующий ответ из upload_responses."""
        v = VK("token", 1, session=None)
        v.calls = {"api": [], "uploads": 0}
        responses = list(upload_responses)

        async def api(method, **params):
            v.calls["api"].append(method)
            if method == "photos.getMessagesUploadServer":
                return {"upload_url": "http://up"}
            if method == "photos.saveMessagesPhoto":
                return [{"owner_id": 20, "id": 5}]
            if method == "docs.getMessagesUploadServer":
                return {"upload_url": "http://up"}
            if method == "docs.save":
                return {"type": "doc", "doc": {"owner_id": 20, "id": 7}}
            raise AssertionError(f"unexpected api call: {method}")

        async def upload_file(url, field, path, filename=None):
            r = responses[v.calls["uploads"]]
            v.calls["uploads"] += 1
            return r

        v.api = api
        v._upload_file = upload_file
        return v

    def test_photo_empty_field_is_retried_with_fresh_upload_url(self):
        v = self._vk([
            {"server": 1, "photo": "", "hash": "h"},  # кейс "photo is undefined"
            {"server": 1, "photo": "ok", "hash": "h"},
        ])
        result = asyncio.run(v.upload_photo(2000000001, "pic.jpg"))
        self.assertEqual(result, "photo20_5")
        self.assertEqual(v.calls["uploads"], 2)
        # на каждую попытку запрашивается свежий upload_url
        self.assertEqual(
            v.calls["api"].count("photos.getMessagesUploadServer"), 2)

    def test_doc_unknown_error_is_retried(self):
        v = self._vk([
            {"error": "unknown error", "error_descr": ""},  # кейс из логов
            {"file": "file-token"},
        ])
        result = asyncio.run(v.upload_doc(20, "v.oga", doc_type="audio_message"))
        self.assertEqual(result, "doc20_7")
        self.assertEqual(v.calls["uploads"], 2)

    def test_wrong_music_file_is_not_retried(self):
        v = self._vk([
            {"error": "wrong_music_file", "error_descr": "wrong_music_file"},
        ] * 4)
        with self.assertRaises(VKError) as ctx:
            asyncio.run(v.upload_doc(20, "v.oga"))
        self.assertIn("wrong_music_file", str(ctx.exception))
        self.assertEqual(v.calls["uploads"], 1)  # без бессмысленных повторов

    def test_persistent_transient_error_gives_up_after_retries(self):
        v = self._vk([{"error": "unknown error", "error_descr": ""}] * 4)
        with self.assertRaises(VKError):
            asyncio.run(v.upload_doc(20, "v.oga"))
        self.assertEqual(v.calls["uploads"], 4)


if __name__ == "__main__":
    unittest.main()
