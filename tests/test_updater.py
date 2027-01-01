"""Самообновление: сверка версий, загрузка с подставного сервера, замена файла."""
import hashlib
import http.server
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from most import updater

NEW = b"new exe " * 100_000


def release(tag="v9.0.0", data=NEW, **asset):
    a = {"name": "Tropka.exe", "size": len(data),
         "digest": "sha256:" + hashlib.sha256(data).hexdigest()}
    return {"tag_name": tag, "assets": [{"name": "notes.txt"}, {**a, **asset}]}


class ParseTest(unittest.TestCase):
    def test_versions(self):
        v = updater.parse_version
        self.assertEqual(v("v0.2"), v("0.2.0"))
        self.assertGreater(v("0.10.0"), v("0.9.9"))
        for bad in ("", None, "latest", "1.2-beta", "1.2.3.4.5", "v1/../x"):
            self.assertIsNone(v(bad), bad)

    def test_only_newer(self):
        self.assertIsNone(updater.parse_release(release("v0.2.0"), "0.2.0"))
        self.assertIsNone(updater.parse_release(release("v0.1.0"), "0.2.0"))
        rel = updater.parse_release(release("v0.3.0"), "0.2.0")
        self.assertEqual((rel.version, rel.size), ("0.3.0", len(NEW)))
        self.assertEqual(rel.url, "https://github.com/OlegChe77/tropka/releases/download/"
                                  "v0.3.0/Tropka.exe")

    def test_url_from_answer_ignored(self):
        rel = updater.parse_release(release(browser_download_url="https://evil.example/x.exe"), "0.2.0")
        self.assertTrue(rel.url.startswith("https://github.com/OlegChe77/tropka/"))

    def test_unusable_release(self):
        for data in (release(digest=None), release(digest="md5:1"), release(size=0),
                     release(size=updater.MAX_SIZE + 1), release(name="Other.exe"),
                     {**release(), "prerelease": True}, {"tag_name": "v9"}, {}):
            self.assertIsNone(updater.parse_release(data, "0.2.0"), data)

    def test_test_server_only_local(self):
        for url, ok in (("http://127.0.0.1:8000", True), ("http://127.0.0.1:8000/", True),
                        ("http://evil.example:80", False), ("http://127.0.0.1:80@evil.example", False),
                        ("http://127.0.0.1.evil.example:80", False)):
            with mock.patch.dict(os.environ, {"TROPKA_UPDATE_TEST": url}):
                self.assertEqual(bool(updater._test_base()), ok, url)

    def test_redirect_only_https(self):
        req = urllib.request.Request("https://github.com/a")
        h = updater._HttpsOnly()
        with self.assertRaises(urllib.error.URLError):
            h.redirect_request(req, None, 302, "", {}, "http://example.com/a")
        self.assertIsNotNone(h.redirect_request(req, None, 302, "", {}, "https://example.com/a"))

    def test_sources_do_not_update(self):
        self.assertFalse(updater.enabled())


class DownloadTest(unittest.TestCase):
    def setUp(self):
        self.pages = {"/latest": json.dumps(release()).encode(), "/Tropka.exe": NEW}
        pages = self.pages

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                body = pages.get(self.path)
                self.send_response(200 if body is not None else 404)
                self.send_header("Content-Length", str(len(body or b"")))
                self.end_headers()
                self.wfile.write(body or b"")

            def log_message(self, *a):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        env = mock.patch.dict(os.environ, {
            "TROPKA_UPDATE_TEST": f"http://127.0.0.1:{self.server.server_port}"})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.exe = Path(tmp.name) / "Тропка (1).exe"  # имя могли поменять
        self.exe.write_bytes(b"old exe")
        self.new = self.exe.with_name(self.exe.name + ".new")
        self.old = self.exe.with_name(self.exe.name + ".old")

    def fails(self, text):
        rel = updater.parse_release(release(), "0.2.0")
        with self.assertRaisesRegex(updater.UpdateError, text):
            updater.download(rel, self.exe)
        self.assertEqual(self.exe.read_bytes(), b"old exe")
        self.assertFalse(self.new.exists())

    def test_full_update(self):
        rel = updater.check("0.2.0")
        seen = []
        updater.download(rel, self.exe, lambda got, size: seen.append((got, size)))
        self.assertEqual(seen[-1], (len(NEW), len(NEW)))
        self.assertEqual(self.exe.read_bytes(), b"old exe")  # до перезапуска не тронут
        with mock.patch.object(updater, "launch") as launch:
            updater.install(self.exe, ["--port", "1"])
        launch.assert_called_once_with(self.exe, ["--port", "1"])
        self.assertEqual(self.exe.read_bytes(), NEW)
        self.assertEqual(self.old.read_bytes(), b"old exe")
        self.assertTrue(updater.cleanup(self.exe, wait=0))
        self.assertEqual(os.listdir(self.exe.parent), [self.exe.name])

    def test_check_silent(self):
        for body in (b"<html>", b"[]", b"null", b'{"tag_name": 5, "assets": 7}', None):
            self.pages["/latest"] = body
            self.assertIsNone(updater.check("0.2.0"), body)
        with mock.patch.dict(os.environ, {"TROPKA_UPDATE_TEST": "http://127.0.0.1:9"}):
            self.assertIsNone(updater.check("0.2.0"))

    def test_wrong_sum(self):
        self.pages["/Tropka.exe"] = b"X" + NEW[1:]
        self.fails("сумма")

    def test_too_long(self):
        self.pages["/Tropka.exe"] = NEW + b"1"
        self.fails("сумма")

    def test_too_short(self):
        self.pages["/Tropka.exe"] = NEW[:-1]
        self.fails("не полностью")

    def test_no_file(self):
        del self.pages["/Tropka.exe"]
        self.fails("GitHub")

    def test_swap_failed_keeps_old(self):
        with self.assertRaises(updater.UpdateError):  # .new пропал (например, антивирус)
            updater.swap(self.exe)
        self.assertEqual(self.exe.read_bytes(), b"old exe")

    def test_launch_failed_returns_old(self):
        self.new.write_bytes(NEW)
        with mock.patch.object(updater, "launch", side_effect=OSError):
            with self.assertRaises(updater.UpdateError):
                updater.install(self.exe, [])
        self.assertEqual(self.exe.read_bytes(), b"old exe")

    def test_cleanup_busy_file(self):
        self.old.write_bytes(b"old exe")
        with open(self.old, "rb"):  # прежняя версия ещё не закрылась
            self.assertFalse(updater.cleanup(self.exe, wait=0))
        self.assertTrue(updater.cleanup(self.exe, wait=0))


if __name__ == "__main__":
    unittest.main()
