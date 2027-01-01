"""Лента сообщений: пузыри с текстом, файлами и ходом передачи."""
from __future__ import annotations

import html
import os
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from pathlib import Path

from PySide6.QtCore import QFileInfo, QObject, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QGuiApplication, QImage, QImageReader, QPainter,
                           QPainterPath)
from PySide6.QtWidgets import (QFileIconProvider, QFrame, QHBoxLayout, QLabel, QPushButton,
                               QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from . import theme

BUBBLE_WIDTH = 440
MONTHS = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа",
          "сентября", "октября", "ноября", "декабря")
_URL = re.compile(r"(https?://[^\s<]+)")


def human_size(n: int | None) -> str:
    if n is None:
        return ""
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if n < 1024 or unit == "ГБ":
            return f"{n:.0f} {unit}" if unit == "Б" else f"{n:.1f} {unit}".replace(".", ",")
        n /= 1024
    return ""


def day_label(d: date) -> str:
    today = date.today()
    if d == today:
        return "Сегодня"
    if (today - d).days == 1:
        return "Вчера"
    text = f"{d.day} {MONTHS[d.month - 1]}"
    return text if d.year == today.year else f"{text} {d.year}"


def open_file(path: str) -> None:
    os.startfile(path)  # noqa: S606 — открыть программой по умолчанию


def show_in_folder(path: str) -> None:
    subprocess.Popen(f'explorer /select,"{os.path.normpath(path)}"')


def _action(text: str, slot, name: str = "action") -> QPushButton:
    b = QPushButton(text)
    b.setObjectName(name)
    b.setCursor(Qt.PointingHandCursor)
    b.clicked.connect(slot)
    return b


class Trail(QWidget):
    """Точечная «тропка»: вся одного цвета или пройденная на долю part (ход передачи)."""

    def __init__(self, color: str = "trail", dot: float = 2, step: int = 10) -> None:
        super().__init__()
        self.color, self.dot, self.step = color, dot, step
        self.part: float | None = None
        self.setFixedHeight(int(dot * 2) + 2)

    def set_part(self, part: float) -> None:
        self.part = part
        self.update()

    def paintEvent(self, _e) -> None:
        c = theme.colors()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        n = max(1, self.width() // self.step)
        left = (self.width() - (n - 1) * self.step) / 2
        for i in range(n):
            passed = self.part is not None and i < round(self.part * n)
            p.setBrush(QColor(c["accent" if passed else self.color]))
            p.drawEllipse(QRectF(left + i * self.step - self.dot, self.height() / 2 - self.dot,
                                 self.dot * 2, self.dot * 2))
        p.end()


class DaySeparator(QWidget):
    def __init__(self, text: str) -> None:
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 6, 0, 4)
        row.setSpacing(10)
        label = QLabel(text)
        label.setObjectName("dateSep")
        row.addWidget(Trail(dot=1.5), 1)
        row.addWidget(label)
        row.addWidget(Trail(dot=1.5), 1)


PIC_TYPES = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}
PIC_MAX = 60 * 1024 * 1024
PIC_HEIGHT = 140


class _Pics(QObject):
    """Миниатюры читаются в фоне: в истории может быть две сотни фото."""

    ready = Signal(str, QImage)

    def __init__(self) -> None:
        super().__init__()
        self.pool = ThreadPoolExecutor(2, "tropka-pic")

    def load(self, path: str) -> None:
        self.pool.submit(self._read, path)

    def _read(self, path: str) -> None:
        reader = QImageReader(path)
        reader.setAutoTransform(True)  # фото с телефона повёрнуты меткой EXIF
        size = reader.size()
        if size.isValid() and max(size.width(), size.height()) > 1000:
            reader.setScaledSize(size.scaled(1000, 1000, Qt.KeepAspectRatio))
        image = reader.read()
        try:
            self.ready.emit(path, image)
        except RuntimeError:  # программа закрывается
            pass


_pics: _Pics | None = None


def pics() -> _Pics:
    global _pics
    if _pics is None:
        _pics = _Pics()
    return _pics


class Picture(QWidget):
    """Миниатюра во всю ширину пузыря; щелчок открывает файл."""

    def __init__(self) -> None:
        super().__init__()
        self.path = ""
        self.image: QImage | None = None
        self.setFixedHeight(PIC_HEIGHT)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Открыть")
        self.hide()

    def load(self, path: str) -> None:
        if path == self.path:
            return
        self.path = path
        self.show()
        pics().ready.connect(self._ready)
        pics().load(path)

    def _ready(self, path: str, image: QImage) -> None:
        if path != self.path:
            return
        pics().ready.disconnect(self._ready)
        if image.isNull():
            self.hide()
            return
        self.image = image
        self.update()

    def mouseReleaseEvent(self, e) -> None:
        if e.button() == Qt.LeftButton and Path(self.path).is_file():
            open_file(self.path)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        box = QRectF(self.rect())
        clip = QPainterPath()
        clip.addRoundedRect(box, 10, 10)
        p.setClipPath(clip)
        p.fillRect(box, QColor(theme.colors()["soft"]))
        if self.image:
            w, h = self.image.width(), self.image.height()
            k = max(box.width() / w, box.height() / h)  # заполнить, лишнее обрезать
            p.drawImage(QRectF((box.width() - w * k) / 2, (box.height() - h * k) / 2, w * k, h * k),
                        self.image)
        p.end()


class Bubble(QFrame):
    """Пузырь сообщения. outgoing — отправлено с ПК (справа)."""

    def __init__(self, outgoing: bool, sender: str, ts: float, to: str | None = None) -> None:
        super().__init__()
        self.outgoing = outgoing
        self.setObjectName("bubbleOut" if outgoing else "bubbleIn")
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(12, 10, 12, 8)
        self.box.setSpacing(6)
        clock = f"{datetime.fromtimestamp(ts):%H:%M}"
        # у отправленного с ПК имя не нужно; to — только если отправлено не всем
        who = (f"→ {to}" if to else "") if outgoing else sender
        self.meta = QLabel(f"{who} · {clock}" if who else clock)
        self.meta.setObjectName("meta")
        self.meta.setTextFormat(Qt.PlainText)

    def fit(self, width: int) -> None:
        """Ширина пузыря зависит от ширины окна."""
        self.setMaximumWidth(width)

    def add_meta(self, *before: QWidget) -> None:
        """Нижняя строка: кнопки (если есть), кто и когда прислал."""
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        for w in before:
            row.addWidget(w)
        if self.outgoing:
            row.insertStretch(len(before), 1)
        row.addWidget(self.meta)
        if not self.outgoing:
            row.addStretch(1)
        self.box.addLayout(row)


class TextBubble(Bubble):
    def __init__(self, outgoing: bool, sender: str, ts: float, text: str,
                 to: str | None = None) -> None:
        super().__init__(outgoing, sender, ts, to)
        self.text = text
        body = QLabel(_URL.sub(r'<a href="\1">\1</a>', html.escape(text)).replace("\n", "<br>"))
        body.setObjectName("body")
        body.setWordWrap(True)
        body.setTextFormat(Qt.RichText)
        body.setTextInteractionFlags(Qt.TextBrowserInteraction)
        body.setOpenExternalLinks(True)
        self.body = body
        self.box.addWidget(body)
        self.copy_btn = _action("Копировать", self.copy, "link")
        self.add_meta(self.copy_btn)

    def fit(self, width: int) -> None:
        super().fit(width)
        # иначе QLabel с переносом сжимается до узкой колонки;
        # шрифт из стилей известен только после ensurePolished()
        self.body.ensurePolished()
        fm = self.body.fontMetrics()
        natural = max(fm.horizontalAdvance(line) for line in self.text.splitlines() or [""])
        self.body.setMinimumWidth(min(natural + 4, width - 26))

    def copy(self) -> None:
        QGuiApplication.clipboard().setText(self.text)
        self.copy_btn.setText("Скопировано")
        QTimer.singleShot(1500, lambda: self.copy_btn.setText("Копировать"))


class FileBubble(Bubble):
    """Файл: идёт передача (полоса) → готов (Открыть / Показать в папке) или ошибка."""

    def __init__(self, outgoing: bool, sender: str, ts: float, name: str,
                 size: int | None, path: str | None = None, to: str | None = None) -> None:
        super().__init__(outgoing, sender, ts, to)
        self.size = size
        self.path = path
        self.pic = Picture()
        self.box.addWidget(self.pic)
        row = QHBoxLayout()
        row.setSpacing(10)
        self.icon = QLabel()
        self.icon.setFixedSize(32, 32)
        row.addWidget(self.icon, 0, Qt.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(1)
        self.name = QLabel()
        self.name.setObjectName("fileName")
        self.name.setWordWrap(True)
        self.name.setTextFormat(Qt.PlainText)
        self.info = QLabel()
        self.info.setObjectName("fileInfo")
        self.info.setWordWrap(True)
        col.addWidget(self.name)
        col.addWidget(self.info)
        row.addLayout(col, 1)
        self.box.addLayout(row)
        self.bar = Trail(dot=2.5, step=11)
        self.bar.hide()
        self.box.addWidget(self.bar)
        self.open_btn = _action("Открыть", lambda: open_file(self.path))
        self.folder_btn = _action("В папке", lambda: show_in_folder(self.path))
        self.folder_btn.setToolTip("Показать файл в папке")
        self.cancel_btn = _action("Отменить", lambda: self.on_cancel())
        self.cancel_btn.hide()
        self.on_cancel = lambda: None  # ставит окно для упаковки папки
        acts = QHBoxLayout()
        acts.setSpacing(8)
        for b in (self.open_btn, self.folder_btn, self.cancel_btn):
            acts.addWidget(b, 1)
        self.box.addLayout(acts)
        self.add_meta()
        self.name.setText(name)
        self.set_done(path, delivered=None)

    def fit(self, width: int) -> None:
        super().fit(width)
        self.setMinimumWidth(min(260, width))

    def set_name(self, name: str) -> None:
        self.name.setText(name)

    def _set_icon(self) -> None:
        info = QFileInfo(self.path or self.name.text())
        icon = QFileIconProvider().icon(info)
        self.icon.setPixmap(icon.pixmap(QSize(32, 32)))

    def _set_info(self, text: str, state: str = "") -> None:
        self.info.setText(text)
        self.info.setProperty("state", state)
        self.info.style().unpolish(self.info)
        self.info.style().polish(self.info)

    def set_packing(self, done: int, total: int) -> None:
        """Папка собирается в архив; пока размер не посчитан, total = 0."""
        self.set_progress(done, total)
        self.cancel_btn.show()
        self._set_info(f"Упаковываю папку: {human_size(done)} из {human_size(total)}"
                       if total else "Упаковываю папку…")

    def set_progress(self, done: int, total: int) -> None:
        self.bar.show()
        self.bar.set_part(done / total if total else 0)
        self._set_info(f"{human_size(done)} из {human_size(total)}")
        self.open_btn.hide()
        self.folder_btn.hide()

    def set_done(self, path: str | None, delivered: bool | None = None,
                 device: str | None = None) -> None:
        self.path = path
        self.bar.hide()
        self.cancel_btn.hide()
        exists = bool(path) and Path(path).is_file()
        self.open_btn.setVisible(exists)
        self.folder_btn.setVisible(exists)
        self._set_icon()
        if exists and Path(path).suffix.lower() in PIC_TYPES and (self.size or 0) <= PIC_MAX:
            self.pic.load(path)
        elif not exists:
            self.pic.hide()
        size = human_size(self.size)
        if not exists and path:
            self._set_info(f"{size} · файла больше нет", "bad")
        elif self.outgoing and device:
            self._set_info(f"{size} · ✓ скачал {device}", "ok")
        elif self.outgoing and delivered:
            self._set_info(f"{size} · ✓ скачано", "ok")
        elif self.outgoing:
            self._set_info(f"{size} · ждёт, пока телефон скачает")
        else:
            self._set_info(size)

    def set_failed(self, reason: str) -> None:
        self.bar.hide()
        self.open_btn.hide()
        self.folder_btn.hide()
        self.cancel_btn.hide()
        self._set_info(f"{'Не отправлено' if self.outgoing else 'Не принят'}: {reason}", "bad")


class FeedView(QScrollArea):
    """Прокручиваемая лента; новые сообщения внизу."""

    changed = Signal()  # лента стала пустой или перестала быть пустой

    def __init__(self) -> None:
        super().__init__()
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.verticalScrollBar().rangeChanged.connect(self._on_range)
        self.clear()

    def clear(self) -> None:
        """Пустая лента. При очистке старый виджет со всеми пузырями удаляет Qt."""
        inner = QWidget()
        inner.setObjectName("feed")
        self.box = QVBoxLayout(inner)
        self.box.setContentsMargins(16, 12, 16, 12)
        self.box.setSpacing(8)
        self.box.addStretch(1)
        self.empty = QLabel("Телефон подключён.\nПеретащите сюда файлы или напишите сообщение.")
        self.empty.setObjectName("empty")
        self.empty.setAlignment(Qt.AlignCenter)
        self.box.addWidget(self.empty)
        self.box.addStretch(1)
        self.setWidget(inner)
        self._last_day: date | None = None
        self.transfers: dict[str, FileBubble] = {}  # передачи с телефона по id
        self.items: dict[int, Bubble] = {}          # сообщения по id в истории
        self._stick = True
        self.bubbles: list[Bubble] = []
        self.changed.emit()

    def _bubble_width(self) -> int:
        return min(BUBBLE_WIDTH, int(self.viewport().width() * 0.8))

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        width = self._bubble_width()
        for b in self.bubbles:
            b.fit(width)

    def _on_range(self, _min: int, maximum: int) -> None:
        if self._stick:
            self.verticalScrollBar().setValue(maximum)

    def add(self, bubble: Bubble, outgoing: bool, ts: float | None = None,
            item: int | None = None) -> Bubble:
        bar = self.verticalScrollBar()
        self._stick = outgoing or bar.value() >= bar.maximum() - 40
        if not self.empty.isHidden():
            self.empty.hide()
            self.box.takeAt(self.box.count() - 1)  # нижний отступ пустой ленты
        day = datetime.fromtimestamp(ts or time.time()).date()
        if day != self._last_day:
            self._last_day = day
            self.box.addWidget(DaySeparator(day_label(day)))
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        if outgoing:
            row.addStretch(1)
        row.addWidget(bubble)
        if not outgoing:
            row.addStretch(1)
        self.box.addLayout(row)
        bubble.fit(self._bubble_width())
        self.bubbles.append(bubble)
        if item is not None:
            self.items[item] = bubble
        if len(self.bubbles) == 1:
            self.changed.emit()
        return bubble

    # --- из истории и событий ---

    def add_row(self, r: dict, pc_name: str) -> None:
        out = r["direction"] == "out"
        sender = pc_name if out else (r["device"] or "Телефон")
        to = (r["device"] or "один телефон") if out and r["device_id"] is not None else None
        if r["kind"] == "text":
            self.add(TextBubble(out, sender, r["ts"], r["text"] or "", to), out, r["ts"], r["id"])
        else:
            b = FileBubble(out, sender, r["ts"], r["name"] or "файл", r["size"], r["path"], to)
            b.set_done(r["path"], delivered=bool(r.get("delivered")))
            self.add(b, out, r["ts"], r["id"])
