"""Окно: папки, выбор получателя, ярлык «Отправить». Без экрана, звука и настоящей папки SendTo."""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QFileInfo
from PySide6.QtWidgets import QApplication, QLabel

from most import config
from most.gui.feed import FileBubble
from most.gui.sendto import SendTo, folder
from most.gui.window import MainWindow
from most.service import BridgeService


class WindowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        config.save_setting(self.dir, "sound", False)
        self.service = BridgeService(host="127.0.0.1", port=0, tls=False,
                                     data_dir=self.dir, downloads=self.dir / "in")
        self.service.start()
        self.store = self.service.store
        self.a = self.store.add_device("a", "Pixel 7")
        self.b = self.store.add_device("b", "iPhone")
        self.win = MainWindow(self.service)

    def tearDown(self):
        self.win.deleteLater()
        self.app.processEvents()
        self.service.stop()
        self.tmp.cleanup()

    def online(self, dev, name):
        self.win.on_event("device_online", {"id": dev, "name": name})

    def offline(self, dev, name):
        self.win.on_event("device_offline", {"id": dev, "name": name})

    def choices(self):
        return [self.win.to_box.itemText(i) for i in range(self.win.to_box.count())]

    def choose(self, dev):
        self.win.to_box.setCurrentIndex(self.win.to_box.findData(dev))

    def metas(self):
        return self.recipients(self.win)

    @staticmethod
    def recipients(win):
        """Кому отправлено — подпись перед временем; всем — пусто."""
        return [b.findChild(QLabel, "meta").text().rpartition(" · ")[0] for b in win.feed.bubbles]

    def pump(self, ready):
        end = time.time() + 5
        while not ready() and time.time() < end:
            self.app.processEvents()
            time.sleep(0.01)
        self.assertTrue(ready())

    def test_recipient(self):
        w = self.win
        self.online(self.a, "Pixel 7")
        self.assertTrue(w.to_row.isHidden())  # один телефон — выбирать не из кого
        self.online(self.b, "iPhone")
        self.assertFalse(w.to_row.isHidden())
        self.assertEqual(self.choices(), ["Всем телефонам", "Pixel 7", "iPhone"])
        w.input.setPlainText("всем")
        w.send_text()
        self.choose(self.b)
        w.input.setPlainText("лично")
        w.send_text()
        self.assertEqual([r["device_id"] for r in self.store.history()], [None, self.b])
        self.assertEqual(self.metas(), ["", "→ iPhone"])
        again = MainWindow(self.service)  # после перезапуска адресат тоже подписан
        self.assertEqual(self.recipients(again), ["", "→ iPhone"])
        again.deleteLater()

    def test_recipient_kept_when_offline(self):
        """Выбранный телефон пропал — его файлы не должны уйти всем."""
        self.online(self.a, "Pixel 7")
        self.online(self.b, "iPhone")
        self.choose(self.b)
        self.offline(self.b, "iPhone")
        self.assertFalse(self.win.to_row.isHidden())
        self.assertEqual(self.win.to_box.currentText(), "iPhone (не на связи)")
        self.win.input.setPlainText("лично")
        self.win.send_text()
        self.assertEqual(self.store.history()[-1]["device_id"], self.b)
        self.online(self.b, "iPhone")
        self.assertEqual(self.win.to_box.currentText(), "iPhone")
        self.offline(self.b, "iPhone")
        self.choose(None)
        self.assertTrue(self.win.to_row.isHidden())

    def test_same_names(self):
        c = self.store.add_device("c", "iPhone")
        self.online(self.b, "iPhone")
        self.online(c, "iPhone")
        self.assertEqual(self.choices()[1:], ["iPhone №1", "iPhone №2"])

    def test_folder(self):
        root = self.dir / "Фото"
        root.mkdir()
        (root / "a.txt").write_text("x" * 100)
        self.win.send_files([str(root)])
        self.pump(lambda: self.win.feed.items)
        self.assertEqual(len(self.win.feed.bubbles), 1)  # упаковка и файл — один пузырь
        b = self.win.feed.bubbles[0]
        self.assertIsInstance(b, FileBubble)
        self.assertEqual(b.name.text(), "Фото.zip")
        self.assertIn("ждёт", b.info.text())
        self.assertTrue(b.cancel_btn.isHidden())
        self.assertFalse(b.open_btn.isHidden())


class SendToTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_on_off_and_moved_program(self):
        s = SendTo(self.dir / "SendTo", sys.executable)
        self.assertTrue(s.available)
        self.assertFalse(s.enabled)
        s.set_enabled(True)
        self.assertEqual([p.name for p in (self.dir / "SendTo").iterdir()], ["Тропка.lnk"])

        def target():
            return os.path.normcase(os.path.normpath(QFileInfo(str(s.link)).symLinkTarget()))

        self.assertEqual(target(), os.path.normcase(sys.executable))
        moved = self.dir / "Новая папка"
        moved.mkdir()
        s.program = str(moved / "Tropka.exe")
        Path(s.program).write_bytes(b"MZ")
        s.refresh()
        self.assertEqual(target(), os.path.normcase(os.path.realpath(s.program)))
        s.set_enabled(False)
        self.assertFalse(s.enabled)
        s.refresh()  # выключено — сам не появляется
        self.assertFalse(s.enabled)

    def test_only_in_exe(self):
        self.assertFalse(SendTo(self.dir).available)
        self.assertEqual(folder().name.lower(), "sendto")


if __name__ == "__main__":
    unittest.main()
