"""Окно «Лента»: шапка с телефоном и QR, лента сообщений, поле отправки."""
from __future__ import annotations

import sys
import threading
import time
import webbrowser
from datetime import datetime
from pathlib import Path

import qrcode
from PySide6.QtCore import QObject, QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QKeyEvent, QPainter, QPixmap
from PySide6.QtWidgets import (QComboBox, QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel,
                               QLayout, QMainWindow, QMenu, QMessageBox, QPlainTextEdit,
                               QPushButton, QScrollArea, QVBoxLayout, QWidget, QWidgetAction)

from .. import firewall, updater
from ..config import CONTACT_URL, DONATE_URL
from ..service import BridgeService
from ..sounds import Sounds
from . import theme
from .feed import FeedView, FileBubble, TextBubble, Trail
from .sendto import SendTo


class EventRelay(QObject):
    """Переносит события шины из потока сервера в поток окна."""

    event = Signal(str, object)

    def __call__(self, kind: str, data: dict) -> None:
        self.event.emit(kind, data)


def _icon_button(glyph: str, tip: str, name: str = "iconBtn") -> QPushButton:
    b = QPushButton(glyph)
    b.setObjectName(name)
    b.setToolTip(tip)
    b.setCursor(Qt.PointingHandCursor)
    b.setFocusPolicy(Qt.TabFocus)  # щелчок не уводит курсор из поля ввода
    return b


def _round(menu: QMenu) -> None:
    """Без своей рамки и тени Windows — иначе у скруглённого меню чёрные углы."""
    menu.setWindowFlags(menu.windowFlags() | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
    menu.setAttribute(Qt.WA_TranslucentBackground)


def qr_pixmap(text: str, size: int = 248) -> QPixmap:
    qr = qrcode.QRCode(border=2, error_correction=qrcode.constants.ERROR_CORRECT_M)
    qr.add_data(text)
    qr.make(fit=True)
    matrix = qr.get_matrix()
    n = len(matrix)
    scale = max(1, size // n)
    pm = QPixmap(n * scale, n * scale)
    pm.fill(Qt.white)
    p = QPainter(pm)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#000000"))
    for y, row in enumerate(matrix):
        for x, dark in enumerate(row):
            if dark:
                p.drawRect(x * scale, y * scale, scale, scale)
    p.end()
    return pm


SAFE_HINT = ("Телефон и компьютер должны быть в одной сети Wi-Fi. "
             "При первом входе браузер предупредит о сертификате — это нормально: "
             "«Дополнительно» → «Перейти на сайт».")
PLAIN_HINT = ("Простой вход: предупреждения не будет, но и шифрования нет — "
              "только для домашней сети. Всё равно не открывается? Выключите VPN на телефоне "
              "и проверьте, что он в той же сети Wi-Fi.")


def net_problem(status: firewall.Status) -> str:
    """Что мешает телефону подключиться — простыми словами."""
    parts = []
    if status.rule in ("missing", "block"):
        parts.append("Брандмауэр Windows не пускает телефон к «Тропке».")
    for n in status.public:
        parts.append(f"Сеть «{n['name']}» отмечена как общедоступная — "
                     "в ней Windows прячет компьютер от других устройств.")
    return " ".join(parts)


def _link(text: str, tip: str, slot) -> QPushButton:
    b = QPushButton(text)
    b.setObjectName("link")
    b.setToolTip(tip)
    b.setCursor(Qt.PointingHandCursor)
    b.clicked.connect(slot)
    return b


class PairPanel(QWidget):
    """QR и PIN для входа с телефона: в самом окне, пока телефона нет, и в окошке «QR».

    Видна всегда только одна панель: refresh_nets() сообщает о смене сети один раз.
    """

    fix_requested = Signal()

    def __init__(self, service: BridgeService) -> None:
        super().__init__()
        self.service = service
        self.setObjectName("pairPanel")
        self.setAttribute(Qt.WA_StyledBackground)
        self.setFixedWidth(330)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(8)
        way = QHBoxLayout()
        way.setSpacing(10)
        trail = Trail("accent", dot=2.5, step=12)
        trail.setFixedWidth(112)
        way.addStretch(1)
        for w in (QLabel(theme.I_PHONE), trail, QLabel(theme.I_PC)):
            if isinstance(w, QLabel):
                w.setObjectName("wayIcon")
            way.addWidget(w)
        way.addStretch(1)
        box.addLayout(way)
        title = QLabel("Наведите камеру телефона на код")
        title.setObjectName("pairTitle")
        title.setAlignment(Qt.AlignCenter)
        box.addWidget(title)
        self.qr = QLabel()
        self.qr.setObjectName("qrBox")
        self.qr.setAlignment(Qt.AlignCenter)
        self.qr.setWordWrap(True)
        self.qr.setFixedSize(240, 240)
        box.addWidget(self.qr, 0, Qt.AlignHCenter)
        self.ip = QComboBox()
        self.ip.setToolTip("Сеть, к которой подключён телефон")
        self.ip.currentIndexChanged.connect(self.refresh)
        box.addWidget(self.ip)
        self.pin = QLabel()
        self.pin.setObjectName("pin")
        self.pin.setAlignment(Qt.AlignCenter)
        self.pin.setTextInteractionFlags(Qt.TextSelectableByMouse)
        box.addWidget(self.pin)
        self.url = QLabel()
        self.url.setObjectName("hint")
        self.url.setAlignment(Qt.AlignCenter)
        self.url.setWordWrap(True)
        self.url.setTextInteractionFlags(Qt.TextSelectableByMouse)
        box.addWidget(self.url)
        self.hint = QLabel()
        self.hint.setObjectName("hint")
        self.hint.setWordWrap(True)
        self.hint.setAlignment(Qt.AlignCenter)
        box.addWidget(self.hint)
        self.net_warn = QLabel()
        self.net_warn.setObjectName("netWarn")
        self.net_warn.setWordWrap(True)
        self.net_warn.setAlignment(Qt.AlignCenter)
        self.net_fix = QPushButton("Разрешить доступ телефону")
        self.net_fix.setObjectName("textBtn")
        self.net_fix.setToolTip("Windows попросит подтверждение администратора")
        self.net_fix.clicked.connect(self.fix_requested.emit)
        box.addWidget(self.net_warn)
        box.addWidget(self.net_fix, 0, Qt.AlignHCenter)
        self.plain = _link("", "", self.toggle_plain)
        self.plain.setVisible(service.bridge.ssl_context is not None)
        box.addWidget(self.plain, 0, Qt.AlignHCenter)
        box.addWidget(_link("Новый PIN", "Старый QR и PIN перестанут работать; "
                            "вошедшие телефоны останутся", self.new_pin), 0, Qt.AlignHCenter)
        self.set_net(None)
        self._watch = QTimer(self)  # сеть сменилась при открытом QR — сразу новый
        self._watch.setInterval(3000)
        self._watch.timeout.connect(self._check_nets)
        self._fill_nets()
        self.refresh()

    def showEvent(self, e) -> None:
        self.service.refresh_nets()
        self._fill_nets()  # сеть или PIN могла сменить другая панель
        self.refresh()
        self._watch.start()
        super().showEvent(e)

    def hideEvent(self, e) -> None:
        self._watch.stop()
        super().hideEvent(e)

    def _check_nets(self) -> None:
        if self.service.refresh_nets():
            self._fill_nets()
            self.refresh()

    def _fill_nets(self) -> None:
        nets = self.service.nets
        chosen = self.ip.currentData()
        self.ip.blockSignals(True)
        self.ip.clear()
        for n in nets:
            self.ip.addItem(f"{n.ip} — {n.name}" if n.name else n.ip, n.ip)
        self.ip.setCurrentIndex(max(0, self.ip.findData(chosen)) if nets else -1)
        self.ip.blockSignals(False)
        self.ip.setVisible(len(nets) > 1)

    def refresh(self) -> None:
        bridge = self.service.bridge
        ip = self.ip.currentData()
        if ip:
            self.qr.setPixmap(qr_pixmap(bridge.pair_url(ip), 236))
            self.url.setText(f"PIN для входа вручную: {bridge.url(ip)}")
        else:
            self.qr.setText("Компьютер не подключён к сети")
            self.url.setText("Подключите его к той же сети, что и телефон")
        pin = bridge.pin
        self.pin.setText(f"{pin[:3]} {pin[3:]}")
        on = bool(bridge.plain_port)
        self.hint.setText(PLAIN_HINT if on else SAFE_HINT)
        self.plain.setText("Вернуть защищённый вход" if on
                           else "Не открывается? Вход без шифрования")

    def toggle_plain(self) -> None:
        try:
            self.service.set_plain(not self.service.bridge.plain_port)
        except (OSError, TimeoutError) as e:
            QMessageBox.warning(self, "Тропка", f"Не получилось переключить вход:\n{e}")
        self.refresh()

    def new_pin(self) -> None:
        self.service.bridge.regenerate_pin()
        self.refresh()

    def set_net(self, status: firewall.Status | None) -> None:
        bad = status is not None and not status.ok
        self.net_warn.setText(net_problem(status) if bad else "")
        self.net_warn.setVisible(bad)
        self.net_fix.setVisible(bad)


class QrDialog(QDialog):
    """Тот же QR отдельным окошком — подключить ещё один телефон."""

    def __init__(self, service: BridgeService, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Подключить телефон")
        box = QVBoxLayout(self)
        box.setContentsMargins(24, 20, 24, 20)
        box.setSpacing(12)
        box.setSizeConstraint(QLayout.SetFixedSize)  # окно само подгоняется под подсказки
        self.panel = PairPanel(service)
        box.addWidget(self.panel)
        done = QPushButton("Готово")
        done.setObjectName("textBtn")
        done.clicked.connect(self.accept)
        box.addWidget(done)


class UpdateBar(QFrame):
    """Плашка под шапкой: «Доступна версия X, обновить?», ход загрузки, ошибка."""

    accepted = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("update")
        row = QHBoxLayout(self)
        row.setContentsMargins(14, 6, 8, 6)
        row.setSpacing(8)
        self.text = QLabel()
        self.text.setWordWrap(True)
        self.go = QPushButton("Обновить")
        self.go.setObjectName("updateBtn")
        self.go.setCursor(Qt.PointingHandCursor)
        self.go.clicked.connect(self.accepted.emit)
        self.later = _icon_button(theme.I_CLOSE, "Не сейчас", "closeBtn")
        self.later.clicked.connect(self.hide)
        row.addWidget(self.text, 1)
        row.addWidget(self.go)
        row.addWidget(self.later)
        self.hide()

    def offer(self, text: str, button: str = "Обновить") -> None:
        self.text.setText(text)
        self.go.setText(button)
        self.go.show()
        self.later.show()
        self.show()

    def busy(self, text: str) -> None:
        self.text.setText(text)
        self.go.hide()
        self.later.hide()
        self.show()


class InputEdit(QPlainTextEdit):
    """Поле ввода: Enter — отправить, Shift+Enter — новая строка; растёт до 5 строк."""

    submit = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("input")
        self.setPlaceholderText("Текст или перетащите файлы")
        self.setTabChangesFocus(True)
        self.setAcceptDrops(False)  # файлы ловит окно целиком
        self.textChanged.connect(self._fit)
        self._fit()

    def keyPressEvent(self, e: QKeyEvent) -> None:
        if e.key() in (Qt.Key_Return, Qt.Key_Enter) and not e.modifiers() & Qt.ShiftModifier:
            self.submit.emit()
            return
        super().keyPressEvent(e)

    def _fit(self) -> None:
        lines = int(self.document().size().height())
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded if lines > 5 else Qt.ScrollBarAlwaysOff)
        h = self.fontMetrics().lineSpacing() * max(1, min(5, lines)) + 22
        self.setFixedHeight(h)


class MainWindow(QMainWindow):
    show_requested = Signal()   # из трея и второго экземпляра программы
    qr_requested = Signal()
    quit_requested = Signal()
    net_checked = Signal(object, bool)  # firewall.Status, после ли исправления
    update_found = Signal(object)      # updater.Release
    update_progress = Signal(int)      # проценты
    update_loaded = Signal(str)        # текст ошибки; пусто — скачано

    def __init__(self, service: BridgeService) -> None:
        super().__init__()
        self.service = service
        self.bridge = service.bridge
        self.tray = None  # ставит gui.run()
        self.online: dict[int, str] = {}
        self._offline_at: dict[int, float] = {}  # короткий обрыв связи — без звука
        self.target: int | None = None  # кому отправлять: id телефона, None — всем
        self._target_name = ""
        self.sendto = SendTo()
        self.sendto.refresh()
        self.sounds = Sounds(service.data_dir)
        self._quitting = False
        self._hint_shown = False
        self._qr: QrDialog | None = None
        self._qr_skip: set[int] = set()
        self.net: firewall.Status | None = None
        self._net_busy = False
        self.release: updater.Release | None = None
        self.install_update = False  # заменить exe после выхода (делает gui.run())
        self.setWindowTitle("Тропка")
        self.resize(520, 720)
        self.setMinimumSize(380, 480)
        self.setAcceptDrops(True)

        root = QWidget()
        root.setObjectName("root")
        col = QVBoxLayout(root)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        col.addWidget(self._header())
        self.update_bar = UpdateBar()
        self.update_bar.accepted.connect(self.start_update)
        col.addWidget(self.update_bar)
        col.addWidget(self._offline_strip())
        self.feed = FeedView()
        col.addWidget(self.feed, 1)
        col.addWidget(self._pair_page(), 1)
        col.addWidget(self._composer())
        self.setCentralWidget(root)
        self.drop_hint = QLabel("Отпустите, чтобы отправить на телефон", root)
        self.drop_hint.setObjectName("dropHint")
        self.drop_hint.setAlignment(Qt.AlignCenter)
        self.drop_hint.hide()

        self.relay = EventRelay()
        self.relay.event.connect(self.on_event)
        service.events.subscribe(self.relay)
        self.show_requested.connect(self.bring_up)
        self.qr_requested.connect(self.show_qr)
        self.quit_requested.connect(self.quit_app)
        self.net_checked.connect(self.on_net_checked)
        self.update_found.connect(self.on_update_found)
        self.update_progress.connect(
            lambda p: self.update_bar.busy(f"Скачиваю версию {self.release.version}: {p}%"))
        self.update_loaded.connect(self.on_update_loaded)
        for r in service.store.history():
            self.feed.add_row(r, self.bridge.pc_name)
        self.feed.changed.connect(self._update_view)
        self.input.setFocus()
        self._update_header()

    # --- части окна ---

    def _header(self) -> QWidget:
        w = QFrame()
        w.setObjectName("header")
        row = QHBoxLayout(w)
        row.setContentsMargins(14, 10, 10, 10)
        row.setSpacing(10)
        avatar = QLabel(theme.I_PHONE)
        avatar.setObjectName("avatar")
        avatar.setFixedSize(40, 40)
        avatar.setAlignment(Qt.AlignCenter)
        row.addWidget(avatar)
        col = QVBoxLayout()
        col.setSpacing(0)
        self.title = QLabel()
        self.title.setObjectName("title")
        self.status = QLabel()
        self.status.setObjectName("status")
        col.addWidget(self.title)
        col.addWidget(self.status)
        row.addLayout(col, 1)
        folder = _icon_button(theme.I_FOLDER, "Открыть папку с принятыми файлами")
        folder.clicked.connect(self.open_downloads)
        self.qr_btn = _icon_button(theme.I_QR, "Подключить телефон: QR-код и PIN")
        self.qr_btn.clicked.connect(self.show_qr)
        more = _icon_button(theme.I_MORE, "Ещё: звук, очистка ленты, контакты")
        menu = self._more_menu()
        more.clicked.connect(lambda: menu.popup(more.mapToGlobal(
            QPoint(more.width() - menu.sizeHint().width(), more.height() + 4))))
        row.setSpacing(4)
        row.insertSpacing(1, 6)
        row.addWidget(folder)
        row.addWidget(self.qr_btn)
        row.addWidget(more)
        return w

    def _more_menu(self) -> QMenu:
        menu = QMenu(self)
        menu.setObjectName("more")
        _round(menu)
        panel = QWidget()
        panel.setObjectName("morePanel")
        col = QVBoxLayout(panel)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(2)

        gap = "\u2002"  # просвет между значком и подписью: в стилях Qt его не задать

        def button(text: str, name: str, slot, tip: str = "") -> QPushButton:
            b = QPushButton(text and gap + text)
            b.setObjectName(name)
            b.setToolTip(tip)
            b.setCursor(Qt.PointingHandCursor)
            b.setIconSize(QSize(18, 18))
            b.clicked.connect(menu.close)
            b.clicked.connect(slot)
            col.addWidget(b)
            return b

        self.sound_btn = button("", "menuBtn", self.toggle_sound)
        self.clear_btn = button("Очистить ленту", "menuBtn", self.clear_feed)
        line = QFrame()
        line.setObjectName("moreLine")
        col.addSpacing(5)
        col.addWidget(line)
        col.addSpacing(7)
        self.donate_btn = button("Помощь проекту", "donateBtn", lambda: webbrowser.open(DONATE_URL))
        col.addSpacing(4)
        self.contact_btn = button("Контакты", "contactBtn", lambda: webbrowser.open(CONTACT_URL),
                                  "Написать автору в Telegram")
        panel.setFixedWidth(230)
        act = QWidgetAction(menu)
        act.setDefaultWidget(panel)
        menu.addAction(act)
        menu.aboutToShow.connect(self._fill_menu)
        self._fill_menu()
        self.more_menu = menu
        return menu

    def _fill_menu(self) -> None:
        """Подписи и значки: зависят от звука, ленты и темы."""
        c = theme.colors()
        on = self.sounds.enabled
        self.sound_btn.setText("\u2002Звук включён" if on else "\u2002Звук выключен")
        self.sound_btn.setIcon(theme.glyph_icon(theme.I_SOUND if on else theme.I_MUTE, c["text"]))
        self.sound_btn.setToolTip("Выключить звук" if on else "Включить звук")
        feed = getattr(self, "feed", None)
        self.clear_btn.setEnabled(bool(feed and feed.bubbles))
        self.clear_btn.setIcon(theme.glyph_icon(theme.I_CLEAR, c["text"]))
        self.donate_btn.setIcon(theme.glyph_icon(theme.I_HEART, c["accent"]))
        self.contact_btn.setIcon(theme.glyph_icon(theme.I_CONTACT, "#ffffff"))

    def toggle_sound(self) -> None:
        self.sounds.set_enabled(not self.sounds.enabled)
        self._fill_menu()
        self.sounds.play("text")

    def _offline_strip(self) -> QWidget:
        """Телефона нет, но в ленте уже что-то есть: QR по кнопке, лента на месте."""
        self.offline = QFrame()
        self.offline.setObjectName("offline")
        row = QHBoxLayout(self.offline)
        row.setContentsMargins(16, 4, 10, 4)
        row.addWidget(QLabel("Телефон не подключён"), 1)
        row.addWidget(_link("Показать QR", "Подключить телефон: QR-код и PIN", self.show_qr))
        self.offline.hide()
        return self.offline

    def _pair_page(self) -> QWidget:
        """Пустая лента и нет телефона: QR прямо в окне."""
        self.pair = PairPanel(self.service)
        self.pair.fix_requested.connect(self.fix_network)
        page = QWidget()
        page.setObjectName("pairPage")
        col = QVBoxLayout(page)
        col.setContentsMargins(8, 16, 8, 16)
        col.addStretch(1)
        row = QHBoxLayout()  # не AlignHCenter: тот считает высоту подсказок по ширине окна
        row.addStretch(1)
        row.addWidget(self.pair)
        row.addStretch(1)
        col.addLayout(row)
        col.addStretch(1)
        self.pair_page = QScrollArea()
        self.pair_page.setWidgetResizable(True)
        self.pair_page.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.pair_page.setWidget(page)
        self.pair_page.hide()
        return self.pair_page

    def _update_view(self) -> None:
        """Что под шапкой: QR, лента с полоской «не подключён» или просто лента."""
        pairing = not self.online and not self.feed.bubbles
        if pairing and self._qr:
            self._qr.close()  # две панели QR сразу не нужны
        self.feed.setVisible(not pairing)
        self.pair_page.setVisible(pairing)
        self.offline.setVisible(not self.online and not pairing)
        self.qr_btn.setVisible(not pairing)

    def _composer(self) -> QWidget:
        w = QFrame()
        w.setObjectName("composer")
        col = QVBoxLayout(w)
        col.setContentsMargins(8, 8, 10, 10)
        col.setSpacing(4)
        self.toast = QLabel()
        self.toast.setObjectName("toast")
        self.toast.hide()
        col.addWidget(self.toast)
        self.to_row = QWidget()
        to = QHBoxLayout(self.to_row)
        to.setContentsMargins(4, 0, 0, 2)
        to.setSpacing(8)
        cap = QLabel("Кому:")
        cap.setObjectName("hint")
        self.to_box = QComboBox()
        self.to_box.setToolTip("Какому телефону отправлять файлы и текст")
        self.to_box.currentIndexChanged.connect(self._on_target)
        to.addWidget(cap)
        to.addWidget(self.to_box, 1)
        self.to_row.hide()
        col.addWidget(self.to_row)
        row = QHBoxLayout()
        row.setSpacing(4)
        attach = _icon_button(theme.I_ATTACH, "Выбрать файлы или папку")
        self.attach_menu = self._attach_menu()
        attach.clicked.connect(lambda: self.attach_menu.popup(attach.mapToGlobal(
            QPoint(0, -self.attach_menu.sizeHint().height() - 4))))
        self.input = InputEdit()
        self.input.submit.connect(self.send_text)
        clip = _icon_button(theme.I_PASTE, "Отправить буфер обмена: скопированный на компьютере "
                            "текст, картинку или файлы")
        clip.clicked.connect(self.send_clipboard)
        send = _icon_button(theme.I_SEND, "Отправить (Enter)", "sendBtn")
        send.clicked.connect(self.send_text)
        row.addWidget(attach, 0, Qt.AlignBottom)
        row.addWidget(self.input, 1)
        row.addWidget(clip, 0, Qt.AlignBottom)
        row.addWidget(send, 0, Qt.AlignBottom)
        col.addLayout(row)
        return w

    def _attach_menu(self) -> QMenu:
        menu = QMenu(self)
        menu.setObjectName("attach")
        _round(menu)
        menu.addAction("Файлы…", self.pick_files)
        menu.addAction("Папку…", self.pick_folder)
        menu.addSeparator()
        self.sendto_act = menu.addAction("«Тропка» в меню проводника «Отправить»")
        self.sendto_act.setCheckable(True)
        self.sendto_act.triggered.connect(self.toggle_sendto)
        self.sendto_act.setVisible(self.sendto.available)
        # ярлык могли удалить и без нас — галочку сверяем при каждом открытии
        menu.aboutToShow.connect(lambda: self.sendto_act.setChecked(self.sendto.enabled))
        return menu

    def toggle_sendto(self, on: bool) -> None:
        try:
            self.sendto.set_enabled(on)
        except OSError as e:
            self.say(f"Не получилось: {e}", bad=True)
            return
        self.say("Готово: правый щелчок по файлу → «Отправить» → «Тропка»" if on
                 else "Пункт «Тропка» убран из меню «Отправить»")

    # --- кому отправлять ---

    def phone_labels(self) -> dict[int, str]:
        """Телефоны на связи; у одинаковых имён — номера, иначе их не различить."""
        names = list(self.online.values())
        labels, seen = {}, {}
        for dev in sorted(self.online):
            name = self.online[dev]
            seen[name] = seen.get(name, 0) + 1
            labels[dev] = f"{name} №{seen[name]}" if names.count(name) > 1 else name
        return labels

    def _update_targets(self) -> None:
        labels = self.phone_labels()
        box = self.to_box
        box.blockSignals(True)
        box.clear()
        box.addItem("Всем телефонам", None)
        for dev, label in labels.items():
            box.addItem(label, dev)
        # выбранный телефон отключился — выбор держим: иначе личное ушло бы всем
        if self.target is not None and self.target not in labels:
            box.addItem(f"{self._target_name} (не на связи)", self.target)
        box.setCurrentIndex(max(0, box.findData(self.target)))
        box.blockSignals(False)
        self.to_row.setVisible(len(labels) > 1 or self.target is not None)

    def _on_target(self) -> None:
        self.target = self.to_box.currentData()
        self._target_name = self.to_box.currentText() if self.target is not None else ""
        self._update_targets()

    def _update_header(self) -> None:
        self._update_targets()
        names = list(dict.fromkeys(self.online.values()))
        self.title.setText(", ".join(names) if names else "Телефон")
        online = bool(names)
        self.status.setText("на связи" if online else "не подключён")
        self.status.setProperty("online", "true" if online else "false")
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
        self._update_view()

    def say(self, text: str, bad: bool = False) -> None:
        self.toast.setText(text)
        self.toast.setProperty("state", "bad" if bad else "")
        self.toast.style().unpolish(self.toast)
        self.toast.style().polish(self.toast)
        self.toast.show()
        QTimer.singleShot(4000, lambda: self.toast.text() == text and self.toast.hide())

    def clear_feed(self) -> None:
        ask = QMessageBox(QMessageBox.Question, "Тропка",
                          "Очистить ленту?\n\nОна очистится у всех: здесь и на телефонах. "
                          "Файлы останутся в папках.", parent=self)
        yes = ask.addButton("Очистить", QMessageBox.AcceptRole)
        ask.addButton("Отмена", QMessageBox.RejectRole)
        ask.exec()
        if ask.clickedButton() is yes:
            self.bridge.clear_feed()  # ленту очистит событие feed_cleared

    # --- отправка ---

    def send_files(self, paths: list[str]) -> None:
        """Файлы и папки; папка сначала упаковывается в архив."""
        for p in paths:
            try:
                self.bridge.offer(p, self.target)
            except OSError as e:
                self.say(f"Не удалось отправить: {e}", bad=True)

    def send_text(self) -> None:
        text = self.input.toPlainText().strip()
        if not text:
            return
        self.bridge.offer_text(text, self.target)
        self.input.clear()

    def pick_files(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, "Отправить на телефон")
        if files:
            self.send_files(files)

    def pick_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Отправить папку на телефон")
        if folder:
            self.send_files([folder])

    def send_clipboard(self) -> None:
        mime = QGuiApplication.clipboard().mimeData()
        files = [u.toLocalFile() for u in mime.urls() if u.isLocalFile()] if mime.hasUrls() else []
        if files:
            self.send_files(files)
        elif mime.hasImage():
            folder = self.service.data_dir / "Буфер"
            folder.mkdir(exist_ok=True)
            path = folder / f"Снимок {datetime.now():%Y-%m-%d %H-%M-%S}.png"
            QGuiApplication.clipboard().image().save(str(path), "PNG")
            self.send_files([str(path)])
        elif mime.hasText() and mime.text().strip():
            self.bridge.offer_text(mime.text(), self.target)
        else:
            self.say("В буфере обмена ничего нет")

    # --- перетаскивание файлов ---

    def dragEnterEvent(self, e) -> None:
        if e.mimeData().hasUrls() and any(u.isLocalFile() for u in e.mimeData().urls()):
            e.acceptProposedAction()
            self.drop_hint.setText("Отпустите, чтобы отправить "
                                   + (f"только на {self._target_name}" if self.target is not None
                                      else "на телефон"))
            area = self.pair_page if self.feed.isHidden() else self.feed
            self.drop_hint.setGeometry(area.geometry().adjusted(12, 12, -12, -12))
            self.drop_hint.raise_()
            self.drop_hint.show()

    def dragLeaveEvent(self, e) -> None:
        self.drop_hint.hide()

    def dropEvent(self, e) -> None:
        self.drop_hint.hide()
        files = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if files:
            e.acceptProposedAction()
            self.send_files(files)

    # --- события сервера (уже в потоке окна) ---

    def on_event(self, kind: str, d: dict) -> None:
        feed = self.feed
        pc = self.bridge.pc_name
        if (kind in ("device_joined", "device_online") and d["id"] not in self._qr_skip
                and self._qr and self._qr.isVisible()):
            self._qr.accept()  # подключился новый телефон — QR больше не нужен
        if kind == "device_joined":
            self.say(f"Подключился телефон: {d['name']}")
        elif kind == "feed_cleared":
            feed.clear()
            if d["device"]:
                self.say(f"Ленту очистили с телефона {d['device']}")
        elif kind == "device_online":
            if time.monotonic() - self._offline_at.get(d["id"], -1e9) > 30:
                self.sounds.play("online")
            self.online[d["id"]] = d["name"]
            self._update_header()
        elif kind == "device_offline":
            self.online.pop(d["id"], None)
            self._offline_at[d["id"]] = time.monotonic()
            self._update_header()
        elif kind == "upload_started":
            b = FileBubble(False, d["device"], datetime.now().timestamp(), d["name"], d["size"])
            b.set_progress(0, d["size"])
            feed.transfers[d["id"]] = b
            feed.add(b, False)
        elif kind == "upload_progress":
            if b := feed.transfers.get(d["id"]):
                b.set_progress(d["done"], d["total"])
        elif kind == "upload_failed":
            if b := feed.transfers.pop(d["id"], None):
                b.set_failed(d["reason"])
        elif kind == "file_received":
            b = feed.transfers.pop(d["id"], None)
            if b is None:
                b = FileBubble(False, d["device"], datetime.now().timestamp(), d["name"], d["size"])
                feed.add(b, False)
            b.set_name(d["name"])
            b.set_done(d["path"])
            feed.items[d["item"]] = b
            self.sounds.play("file")
            self._notify(f"{d['device']}: {d['name']}")
        elif kind == "text_received":
            feed.add(TextBubble(False, d["device"], datetime.now().timestamp(), d["text"]),
                     False, item=d["item"])
            self.sounds.play("text")
            self._notify(f"{d['device']}: {d['text'][:200]}")
        elif kind == "pack_started":
            b = FileBubble(True, pc, datetime.now().timestamp(), d["name"], None,
                           to=self._to_label(d))
            b.on_cancel = lambda pack=d["id"]: self.bridge.cancel_pack(pack)
            b.set_packing(0, 0)
            feed.transfers[d["id"]] = b
            feed.add(b, True)
        elif kind == "pack_progress":
            if b := feed.transfers.get(d["id"]):
                b.set_packing(d["done"], d["total"])
        elif kind == "pack_failed":
            if b := feed.transfers.pop(d["id"], None):
                b.set_failed(d["reason"])
        elif kind == "pack_skipped":
            self.say(f"{d['name']}: не вошло файлов — {d['count']} (заняты или нет доступа)",
                     bad=True)
        elif kind == "file_offered":
            if b := feed.transfers.pop(d["pack"], None):  # папка упакована
                b.size = d["size"]
                b.set_done(d["path"])
                feed.items[d["item"]] = b
            else:
                b = FileBubble(True, pc, datetime.now().timestamp(), d["name"], d["size"],
                               d["path"], self._to_label(d))
                feed.add(b, True, item=d["item"])
        elif kind == "text_offered":
            feed.add(TextBubble(True, pc, datetime.now().timestamp(), d["text"],
                                self._to_label(d)), True, item=d["item"])
        elif kind == "delivered":
            b = feed.items.get(d["item"])
            if isinstance(b, FileBubble):
                b.set_done(b.path, device=d["device"])
            self.sounds.play("delivered")

    def _to_label(self, d: dict) -> str | None:
        """Адресат для подписи в ленте; всем — без подписи."""
        if d["to_id"] is None:
            return None
        return self.phone_labels().get(d["to_id"]) or d["to"] or "один телефон"

    def _notify(self, text: str) -> None:
        if self.tray and not (self.isVisible() and self.isActiveWindow()):
            self.tray.notify(text)

    # --- брандмауэр и тип сети ---

    def check_network(self) -> None:
        """Проверка в фоне (netsh и PowerShell — около секунды)."""
        program = sys.executable
        threading.Thread(target=lambda: self.net_checked.emit(
            firewall.check(program, self.service.ips), False), daemon=True).start()

    def on_net_checked(self, status: firewall.Status, after_fix: bool) -> None:
        self.net = status
        self.pair.set_net(status)
        if self._qr:
            self._qr.panel.set_net(status)
        if after_fix:
            self._net_busy = False
            if status.ok:
                self.say("Доступ для телефона открыт")
            else:
                self.say("Не получилось открыть доступ для телефона", bad=True)
            return
        if status.ok:
            return
        ask = QMessageBox(QMessageBox.Warning, "Тропка",
                          net_problem(status) + "\n\nТелефон не сможет подключиться. Разрешить?\n"
                          "Windows попросит подтверждение администратора. "
                          "Делайте это только в домашней сети.", parent=self)
        yes = ask.addButton("Разрешить", QMessageBox.AcceptRole)
        ask.addButton("Не сейчас", QMessageBox.RejectRole)
        ask.exec()
        if ask.clickedButton() is yes:
            self.fix_network()

    def fix_network(self) -> None:
        if self._net_busy or self.net is None:
            return
        self._net_busy = True
        program, public, ips = sys.executable, self.net.public, self.service.ips

        def work() -> None:
            firewall.fix(program, public)  # ждёт, пока пользователь ответит в окне UAC
            self.net_checked.emit(firewall.check(program, ips), True)

        threading.Thread(target=work, daemon=True).start()

    # --- обновление программы (только exe, см. updater.py) ---

    def check_update(self) -> None:
        """Фоном: убрать прежний exe и спросить GitHub. Нет сети — ничего не показываем."""
        def work() -> None:
            updater.cleanup(updater.exe_path())
            if rel := updater.check():
                self.update_found.emit(rel)

        threading.Thread(target=work, daemon=True).start()

    def on_update_found(self, rel: updater.Release) -> None:
        self.release = rel
        self.update_bar.offer(f"Доступна версия {rel.version}, обновить?")

    def start_update(self) -> None:
        rel, exe = self.release, updater.exe_path()
        self.update_bar.busy(f"Скачиваю версию {rel.version}…")
        last = -1

        def progress(got: int, size: int) -> None:
            nonlocal last
            if (p := got * 100 // size) != last:
                last = p
                self.update_progress.emit(p)

        def work() -> None:
            try:
                updater.download(rel, exe, progress)
                self.update_loaded.emit("")
            except updater.UpdateError as e:
                self.update_loaded.emit(str(e))

        threading.Thread(target=work, daemon=True).start()

    def on_update_loaded(self, error: str) -> None:
        if error:
            self.update_bar.offer(f"Не получилось обновить: {error}", "Повторить")
            return
        self._restart_when_idle()

    def _restart_when_idle(self) -> None:
        """Перезапуск оборвал бы передачу файла — ждём её конца."""
        if self.feed.transfers or self.bridge.sending:
            self.update_bar.busy("Обновление скачано. Перезапущусь, когда закончится передача файла")
            QTimer.singleShot(1000, self._restart_when_idle)
            return
        # Окно остаётся на экране до запуска новой версии: Windows проверяет
        # незнакомый exe секунд 15, и всё это время пользователь видел бы пустоту
        self.install_update = self._quitting = True
        self.update_bar.busy(f"Устанавливаю версию {self.release.version}. "
                             "Окно закроется и откроется само, это до минуты")
        if self._qr:
            self._qr.close()
        self.setEnabled(False)
        QGuiApplication.instance().exit(0)  # quit() закрыл бы окно

    # --- окно, трей, выход ---

    def show_qr(self) -> None:
        self.bring_up()
        if not self.pair_page.isHidden():
            return  # QR уже в самом окне
        if self._qr is None:
            self._qr = QrDialog(self.service, self)
            self._qr.panel.fix_requested.connect(self.fix_network)
        self._qr.panel.set_net(self.net)
        self._qr_skip = set(self.online)  # их переподключение QR не закрывает
        self._qr.show()
        self._qr.raise_()
        self._qr.activateWindow()

    def open_downloads(self) -> None:
        from .feed import open_file
        open_file(str(self.bridge.downloads))

    def bring_up(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, e) -> None:
        if self._quitting:
            e.accept()
            return
        e.ignore()
        self.hide()
        if self.tray and not self._hint_shown:
            self._hint_shown = True
            self.tray.notify("Тропка работает в фоне. Открыть или выйти — через значок в трее.")

    def quit_app(self) -> None:
        self._quitting = True
        if self._qr:
            self._qr.close()
        self.close()
        QGuiApplication.instance().quit()
