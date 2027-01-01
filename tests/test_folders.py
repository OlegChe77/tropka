"""Папки с ПК, «Скачать всё», выбор получателя."""
import asyncio
import io
import json
import os
import struct
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from aiohttp.test_utils import TestClient, TestServer

from most import server, zips
from most.server import Bridge
from tests import test_server


class Case(unittest.IsolatedAsyncioTestCase):
    """Сервер, вошедший телефон и журнал событий — как в test_server."""

    login, second_phone = test_server.BridgeTest.login, test_server.BridgeTest.second_phone
    device_ids, feed = test_server.BridgeTest.device_ids, test_server.BridgeTest.feed
    asyncTearDown = test_server.BridgeTest.asyncTearDown

    async def asyncSetUp(self):
        await test_server.BridgeTest.asyncSetUp(self)
        self.outbox = self.bridge.outbox = self.dir / "outbox"
        await self.login()
        self.dev = self.device_ids()[0]

    def make_folder(self, name="Фото"):
        root = self.dir / name
        (root / "лето" / "море").mkdir(parents=True)
        (root / "пусто").mkdir()
        (root / "a.txt").write_text("привет", encoding="utf-8")
        (root / "лето" / "море" / "b.bin").write_bytes(os.urandom(300_000))
        return root

    def of(self, kind):
        return [d for k, d in self.log if k == kind]

    async def wait_for(self, kind, count=1):
        for _ in range(300):
            if len(self.of(kind)) >= count:
                return self.of(kind)[count - 1]
            await asyncio.sleep(0.02)
        self.fail(f"нет события {kind}: {[k for k, _ in self.log]}")

    async def wait_packs(self):
        for _ in range(300):
            if not self.bridge._packs:
                return
            await asyncio.sleep(0.02)
        self.fail("упаковка не закончилась")

    async def open_events(self):
        ev = await self.client.get("/api/events")
        await asyncio.wait_for(ev.content.readline(), 3)  # retry:
        self.addCleanup(ev.close)
        return ev

    async def messages_until(self, ev, kind, state):
        out = []
        while not out or (out[-1]["type"], out[-1].get("state")) != (kind, state):
            line = await asyncio.wait_for(ev.content.readline(), 5)
            if line.startswith(b"data: "):
                out.append(json.loads(line[6:]))
        return out


class FolderTest(Case):
    async def test_folder_goes_as_zip(self):
        root = self.make_folder()
        pack = self.bridge.offer_folder(root)
        d = await self.wait_for("file_offered")
        self.assertEqual((d["name"], d["pack"]), ("Фото.zip", pack))
        self.assertEqual(self.of("pack_started")[0]["id"], pack)
        self.assertGreater(self.of("pack_progress")[0]["total"], 300_000)
        body = await (await self.client.get(f"/api/file/{d['item']}")).read()
        with zipfile.ZipFile(io.BytesIO(body)) as z:
            self.assertIsNone(z.testzip())
            self.assertEqual(sorted(z.namelist()),
                             ["Фото/a.txt", "Фото/лето/море/b.bin", "Фото/пусто/"])
            self.assertEqual(z.read("Фото/лето/море/b.bin"),
                             (root / "лето/море/b.bin").read_bytes())

    async def test_clear_removes_only_archive(self):
        root = self.make_folder()
        self.bridge.offer(root)
        d = await self.wait_for("file_offered")
        await self.wait_packs()
        self.assertTrue(Path(d["path"]).is_file())
        # перезапуск программы нужный архив не трогает
        Bridge(self.store, self.inbox, outbox=self.outbox)
        self.assertTrue(Path(d["path"]).is_file())
        self.assertEqual((await self.client.post("/api/clear")).status, 200)
        self.assertEqual(list(self.outbox.iterdir()), [])
        self.assertTrue((root / "a.txt").is_file())

    async def test_start_removes_orphans(self):
        (self.outbox / "старый").mkdir(parents=True)
        (self.outbox / "старый" / "x.zip").write_bytes(b"x")
        Bridge(self.store, self.inbox, outbox=self.outbox)
        self.assertEqual(list(self.outbox.iterdir()), [])

    async def test_cleared_while_downloading(self):
        root = self.make_folder()
        (root / "big.bin").write_bytes(os.urandom(30_000_000))
        self.bridge.offer(root)
        d = await self.wait_for("file_offered")
        await self.wait_packs()
        r = await self.client.get(f"/api/file/{d['item']}")
        await r.content.readexactly(1000)
        self.bridge.clear_feed()
        rest = await r.read()
        self.assertEqual(len(rest) + 1000, d["size"])  # начатое скачалось до конца
        for _ in range(100):
            if not list(self.outbox.iterdir()):
                break
            await asyncio.sleep(0.02)
        self.assertEqual(list(self.outbox.iterdir()), [])

    async def test_cancel(self):
        root = self.make_folder()
        gate = threading.Event()
        real = zips.scan_folder

        def slow(folder, cancel):
            gate.wait(5)
            return real(folder, cancel)

        with mock.patch("most.server.scan_folder", slow):
            pack = self.bridge.offer_folder(root)
            self.bridge.cancel_pack(pack)
            gate.set()
            d = await self.wait_for("pack_failed")
        await self.wait_packs()
        self.assertEqual((d["id"], d["reason"]), (pack, "отменено"))
        self.assertEqual(self.store.history(), [])
        self.assertFalse(self.outbox.exists() and list(self.outbox.iterdir()))

    async def test_empty_folder_and_no_space(self):
        (self.dir / "пустая").mkdir()
        self.bridge.offer_folder(self.dir / "пустая")
        self.assertIn("нет файлов", (await self.wait_for("pack_failed"))["reason"])
        with mock.patch("most.server.shutil.disk_usage", return_value=mock.Mock(free=10)):
            self.bridge.offer_folder(self.make_folder())
            self.assertIn("мало места", (await self.wait_for("pack_failed", 2))["reason"])
        await self.wait_packs()
        self.assertEqual(list(self.outbox.iterdir()), [])

    async def test_unreadable_file_is_reported(self):
        root = self.make_folder()
        real = open

        def deny(path, *a, **kw):
            if str(path).endswith("b.bin"):
                raise PermissionError(13, "нет доступа")
            return real(path, *a, **kw)

        with mock.patch("most.zips.open", deny, create=True):
            self.bridge.offer_folder(root)
            d = await self.wait_for("file_offered")
        self.assertEqual(self.of("pack_skipped")[0]["count"], 1)
        with zipfile.ZipFile(d["path"]) as z:
            self.assertEqual(sorted(z.namelist()), ["Фото/a.txt", "Фото/пусто/"])


class DownloadAllTest(Case):
    def offer(self, folder, name, body, device_id=None):
        p = self.dir / folder
        p.mkdir(exist_ok=True)
        (p / name).write_bytes(body)
        return self.bridge.offer_file(p / name, device_id)

    async def test_zip_counts_as_sending(self):
        """Пока отдаётся архив, самообновление не должно перезапустить программу."""
        ids = [self.offer("1", "a.txt", b"one"), self.offer("1", "b.txt", b"two")]
        seen = []
        bridge = self.bridge

        class Spy(server.ZipStream):
            def begin(self, *a):
                seen.append(bridge.sending)
                super().begin(*a)

        with mock.patch.object(server, "ZipStream", Spy):
            await (await self.client.get("/api/zip?ids=" + ",".join(map(str, ids)))).read()
        self.assertEqual((seen, bridge.sending), ([1, 1], 0))

    async def test_one_zip(self):
        big = os.urandom(700_000)
        ids = [self.offer("1", "отчёт.txt", b"one"), self.offer("2", "Отчёт.txt", b"two"),
               self.offer("1", "big.bin", big), self.offer("1", "пусто", b"")]
        ev = await self.open_events()
        r = await self.client.get("/api/zip?ids=" + ",".join(map(str, ids)))
        self.assertEqual((r.status, r.headers["Content-Type"]), (200, "application/zip"))
        body = await r.read()
        with zipfile.ZipFile(io.BytesIO(body)) as z:
            self.assertIsNone(z.testzip())
            self.assertEqual(z.namelist(), ["отчёт.txt", "Отчёт (1).txt", "big.bin", "пусто"])
            self.assertEqual(z.read("Отчёт (1).txt"), b"two")
            self.assertEqual(z.read("big.bin"), big)
        # размер после данных + «без сжатия» открывают не все телефоны: метод должен быть deflate
        flags, method = struct.unpack("<HH", body[6:10])
        self.assertTrue(flags & 8)
        self.assertEqual(method, 8)
        msgs = await self.messages_until(ev, "zip", "done")
        self.assertEqual(msgs[0]["state"], "start")
        self.assertEqual((msgs[-1]["ids"], msgs[-1]["done"]), (ids, 700_006))
        self.assertEqual([d["item"] for d in self.of("delivered")], ids)
        self.assertEqual(self.store.pending_for(self.dev), [])

    async def test_broken_download_marks_nothing(self):
        ids = [self.offer("1", "a.txt", b"small"), self.offer("1", "big.bin", os.urandom(40_000_000))]
        ev = await self.open_events()
        r = await self.client.get(f"/api/zip?ids={ids[0]},{ids[1]}")
        await r.content.readexactly(200_000)  # a.txt уже отдан целиком
        r.close()
        msgs = await self.messages_until(ev, "zip", "error")
        self.assertEqual(msgs[-1]["ids"], ids)
        self.assertEqual(self.of("delivered"), [])
        self.assertEqual(len(self.store.pending_for(self.dev)), 2)

    async def test_missing_foreign_and_bad(self):
        other = await self.second_phone()
        b = self.device_ids()[1]
        ok, gone = self.offer("1", "a.txt", b"a"), self.offer("1", "b.txt", b"b")
        foreign = self.offer("1", "c.txt", b"c", device_id=b)
        (self.dir / "1" / "b.txt").unlink()
        ev = await self.open_events()
        r = await self.client.get(f"/api/zip?ids={ok},{gone},{foreign}")
        with zipfile.ZipFile(io.BytesIO(await r.read())) as z:
            self.assertEqual(z.namelist(), ["a.txt"])
        msgs = await self.messages_until(ev, "zip", "done")
        self.assertEqual((msgs[0]["id"], msgs[0]["gone"]), (gone, True))
        self.assertEqual([d["item"] for d in self.of("delivered")], [ok])
        self.assertEqual((await self.client.get(f"/api/zip?ids={gone}")).status, 410)
        for bad in ("", "1;2", "x", "1,", "9" * 40):
            self.assertEqual((await self.client.get(f"/api/zip?ids={bad}")).status, 400, bad)
        self.assertEqual((await self.feed(other))[foreign]["name"], "c.txt")

    async def test_needs_pin(self):
        hid = self.offer("1", "a.txt", b"a")
        async with TestClient(TestServer(self.bridge.make_app())) as stranger:
            self.assertEqual((await stranger.get(f"/api/zip?ids={hid}")).status, 401)

    async def test_not_collected_in_memory(self):
        """Готовое уходит сразу: в буфере не больше куска и заголовков."""
        z = zips.ZipStream()
        z.begin("a", 10_000_000, time.time())
        for _ in range(40):
            z.feed(b"x" * 256 * 1024)
            self.assertLess(len(z.take()), 400_000)
        z.end()
        z.close()


class RecipientTest(Case):
    async def test_events_and_feed_name_the_phone(self):
        other = await self.second_phone()
        a, b = self.device_ids()
        root = self.make_folder()
        self.bridge.offer_text("всем")
        self.bridge.offer_text("лично", b)
        self.bridge.offer_folder(root, b)
        d = await self.wait_for("file_offered")
        await self.wait_packs()
        self.assertEqual([t["to_id"] for t in self.of("text_offered")], [None, b])
        name = self.store.device_name(b)
        self.assertEqual((d["to_id"], d["to"]), (b, name))
        self.assertEqual(self.of("pack_started")[0]["to_id"], b)
        mine, theirs = await self.feed(), await self.feed(other)
        self.assertEqual([i["text"] for i in mine.values()], ["всем"])
        self.assertEqual(len(theirs), 3)
        self.assertEqual([i["personal"] for i in theirs.values()], [False, True, True])
        rows = self.store.history()
        self.assertEqual([r["device_id"] for r in rows], [None, b, b])


if __name__ == "__main__":
    unittest.main()
