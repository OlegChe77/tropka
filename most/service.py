"""Сервер «Тропки» в отдельном потоке со своим asyncio-циклом (для окна)."""
from __future__ import annotations

import asyncio
import threading
from pathlib import Path

from . import config
from .certs import ensure_cert, server_context
from .events import Events
from .netutil import Net, lan_networks
from .server import Bridge
from .store import Store


class BridgeService:
    """Создаёт хранилище, шину и сервер; start() ждёт, пока сервер поднимется."""

    def __init__(self, *, host: str = "0.0.0.0", port: int = config.DEFAULT_PORT,
                 tls: bool = True, data_dir: Path | None = None,
                 downloads: Path | None = None) -> None:
        self.data_dir = data_dir or config.data_dir()
        self._local = host in ("127.0.0.1", "localhost")
        nets = lan_networks()
        # сети для QR (пусто — ПК не в сети); сертификат всегда на адреса в сети,
        # чтобы не пересоздавать его
        self.nets = [Net("127.0.0.1")] if self._local else nets
        ctx = server_context(*ensure_cert(self.data_dir, [n.ip for n in nets])) if tls else None
        self._ctx = ctx
        self.store = Store(self.data_dir / "most.db")
        self.events = Events()
        self.bridge = Bridge(self.store, downloads or config.downloads_dir(), self.events,
                             host=host, port=port, ssl_context=ctx, pc_name=config.pc_name(),
                             outbox=self.data_dir / "outbox")
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop: asyncio.Event | None = None
        self._ready = threading.Event()
        self._error: BaseException | None = None

    @property
    def ips(self) -> list[str]:
        return [n.ip for n in self.nets] or ["127.0.0.1"]

    def refresh_nets(self) -> bool:
        """Перечитать адреса ПК: Wi-Fi могли включить или сменить уже после запуска."""
        nets = [Net("127.0.0.1")] if self._local else lan_networks()
        if nets == self.nets:
            return False
        self.nets = nets
        if nets and self._ctx and self._loop:
            self._loop.call_soon_threadsafe(self._update_cert, self.ips)
        return True

    def _update_cert(self, ips: list[str]) -> None:
        self._ctx.load_cert_chain(*ensure_cert(self.data_dir, ips))

    def set_plain(self, on: bool, timeout: float = 5) -> None:
        """Простой вход (http) вкл/выкл; выбор запоминается."""
        asyncio.run_coroutine_threadsafe(self.bridge.set_plain(on), self._loop).result(timeout)
        config.save_setting(self.data_dir, "plain", on)

    def start(self, timeout: float = 10) -> None:
        self._thread = threading.Thread(target=self._run, name="most-server", daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout):
            raise TimeoutError("Сервер не запустился")
        if self._error:
            raise self._error

    def stop(self, timeout: float = 5) -> None:
        if self._loop and self._stop:
            self._loop.call_soon_threadsafe(self._stop.set)
        if self._thread:
            self._thread.join(timeout)
        self.store.close()

    def _run(self) -> None:
        try:
            asyncio.run(self._main())
        except BaseException as e:  # ошибка запуска — отдаём в start()
            self._error = e
            self._ready.set()

    async def _main(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._stop = asyncio.Event()
        await self.bridge.start()
        if config.load_settings(self.data_dir).get("plain"):
            try:
                await self.bridge.set_plain(True)
            except OSError:  # порты заняты — остаётся обычный вход
                pass
        self._ready.set()
        try:
            await self._stop.wait()
        finally:
            await self.bridge.stop()
