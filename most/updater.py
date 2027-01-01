"""Самообновление exe: сверка с последним релизом на GitHub, загрузка, замена файла, перезапуск.

Порядок: check() → download() — пока программа работает; swap() и launch() — в самом конце
выхода (см. gui.run). Раньше менять файл нельзя: PyInstaller догружает модули из exe
по его пути, и после подмены любой отложенный import прочитал бы чужие байты.
"""
from __future__ import annotations

import ctypes
import hashlib
import http.client
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import __version__

REPO = "OlegChe77/tropka"
ASSET = "Tropka.exe"
API_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
# Адрес файла строим по номеру тега, а не берём из ответа: скачается только наш релиз
FILE_URL = f"https://github.com/{REPO}/releases/download/{{tag}}/{ASSET}"
MAX_SIZE = 300 * 1024 * 1024
CHUNK = 256 * 1024


class UpdateError(Exception):
    """Обновить не вышло; текст — для пользователя."""


@dataclass(frozen=True)
class Release:
    version: str
    url: str
    size: int
    sha256: str


def enabled() -> bool:
    """Обновляется только собранный exe, не исходники."""
    return bool(getattr(sys, "frozen", False))


def exe_path() -> Path:
    return Path(sys.executable)


def _side(exe: Path, suffix: str) -> Path:
    return exe.with_name(exe.name + suffix)


def parse_version(text: object) -> tuple[int, ...] | None:
    """«v1.2.3» → (1, 2, 3, 0); не номер версии — None."""
    m = re.fullmatch(r"v?(\d{1,4}(?:\.\d{1,4}){0,3})", str(text or "").strip())
    if not m:
        return None
    parts = [int(p) for p in m.group(1).split(".")]
    return tuple(parts + [0] * (4 - len(parts)))


# --- сеть ---

def _test_base() -> str:
    """Подставной релиз для проверки exe: TROPKA_UPDATE_TEST=http://127.0.0.1:порт.

    Принимается только этот компьютер; там ждём /latest и /Tropka.exe."""
    base = os.environ.get("TROPKA_UPDATE_TEST", "").rstrip("/")
    return base if re.fullmatch(r"http://127\.0\.0\.1:\d{1,5}", base) else ""


class _HttpsOnly(urllib.request.HTTPRedirectHandler):
    """GitHub отдаёт файл через переадресацию — пускаем её только на https."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urllib.parse.urlsplit(newurl).scheme != "https":
            raise urllib.error.URLError("переадресация не на https")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url: str, timeout: float):
    req = urllib.request.Request(url, headers={"User-Agent": "tropka-updater",
                                               "Accept": "application/vnd.github+json, */*"})
    return urllib.request.build_opener(_HttpsOnly).open(req, timeout=timeout)


def parse_release(data: dict, current: str = __version__) -> Release | None:
    """Релиз новее текущего — или None (не новее, нет exe, нет контрольной суммы)."""
    tag = str(data.get("tag_name") or "")
    new, cur = parse_version(tag), parse_version(current)
    if not new or not cur or new <= cur or data.get("draft") or data.get("prerelease"):
        return None
    for a in data.get("assets") or []:
        if a.get("name") != ASSET:
            continue
        digest = re.fullmatch(r"sha256:([0-9a-f]{64})", str(a.get("digest") or "").lower())
        size = a.get("size")
        if not digest or not isinstance(size, int) or not 0 < size <= MAX_SIZE:
            return None
        base = _test_base()
        return Release(tag.lstrip("v"), f"{base}/{ASSET}" if base else FILE_URL.format(tag=tag),
                       size, digest.group(1))
    return None


def check(current: str = __version__) -> Release | None:
    """Есть ли версия новее. Нет сети, GitHub не отвечает, ответ непонятный — молча None."""
    base = _test_base()
    try:
        with _open(f"{base}/latest" if base else API_URL, 15) as r:
            return parse_release(json.loads(r.read(2_000_000)), current)
    except (OSError, ValueError, AttributeError, TypeError, http.client.HTTPException):
        return None


def download(rel: Release, exe: Path, progress: Callable[[int, int], None] | None = None) -> Path:
    """Скачать новый exe рядом с текущим и сверить размер и SHA-256. Текущий не тронут."""
    new = _side(exe, ".new")
    sha, got = hashlib.sha256(), 0
    try:
        try:
            out = open(new, "wb")
        except OSError as e:
            raise UpdateError("нет доступа к папке программы") from e
        with out:
            try:
                with _open(rel.url, 60) as r:
                    while chunk := r.read(CHUNK):
                        got += len(chunk)
                        if got > rel.size:
                            break
                        sha.update(chunk)
                        try:
                            out.write(chunk)
                        except OSError as e:
                            raise UpdateError("не удалось записать файл, проверьте место "
                                              "на диске") from e
                        if progress:
                            progress(got, rel.size)
            except (OSError, http.client.HTTPException) as e:
                raise UpdateError("не удалось скачать с GitHub, проверьте интернет") from e
        if got < rel.size:
            raise UpdateError("файл скачался не полностью")
        if got > rel.size or sha.hexdigest() != rel.sha256:
            raise UpdateError("контрольная сумма не совпала")
    except BaseException:
        _remove(new)
        raise
    return new


# --- замена файла и перезапуск ---

def _remove(path: Path) -> bool:
    try:
        path.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def swap(exe: Path) -> None:
    """Поставить скачанный файл на место exe. Запущенный exe Windows не даёт перезаписать,
    но даёт переименовать. Не вышло — прежний файл остаётся на месте."""
    new, old = _side(exe, ".new"), _side(exe, ".old")
    try:
        os.replace(exe, old)
    except OSError as e:
        _remove(new)
        raise UpdateError("Windows не дала заменить файл программы") from e
    try:
        os.replace(new, exe)
    except OSError as e:
        os.replace(old, exe)
        _remove(new)
        raise UpdateError("Windows не дала заменить файл программы") from e


def launch(exe: Path, args: list[str]) -> None:
    """Запустить exe отдельной программой, а не частью текущей."""
    # без этого загрузчик PyInstaller взял бы распакованные файлы прежней версии
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
    if sys.platform == "win32":
        ctypes.windll.kernel32.SetDllDirectoryW(None)
    subprocess.Popen([str(exe), *args], env=env, cwd=str(exe.parent), close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL)


def install(exe: Path, args: list[str]) -> None:
    """Заменить exe и запустить новый; новый не запускается — вернуть прежний."""
    swap(exe)
    try:
        launch(exe, args)
    except OSError as e:
        os.replace(_side(exe, ".old"), exe)
        raise UpdateError("новая версия не запустилась, возвращена прежняя") from e


def cleanup(exe: Path, wait: float = 30) -> bool:
    """Убрать прежний exe и недокачанный файл. Прежняя версия могла ещё не закрыться — ждём."""
    _remove(_side(exe, ".new"))
    end = time.monotonic() + wait
    while not _remove(_side(exe, ".old")):
        if time.monotonic() >= end:
            return False  # уберём при следующем запуске
        time.sleep(0.5)
    return True
