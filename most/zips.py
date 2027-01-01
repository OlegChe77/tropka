"""ZIP: папка с ПК одним архивом (на диск) и «Скачать всё» (потоком, без сборки в памяти)."""
from __future__ import annotations

import os
import time
import zipfile
from pathlib import Path
from threading import Event
from typing import Callable, Iterable

CHUNK = 1024 * 1024
PROGRESS_EVERY = 0.25


class Cancelled(Exception):
    def __str__(self) -> str:
        return "отменено"


def scan_folder(folder: Path, cancel: Event) -> tuple[list[tuple[Path, int]], list[Path], int]:
    """Файлы с размерами, пустые папки и общий размер. Ссылки на другие папки не обходим."""
    files, empty, total = [], [], 0
    for root, dirs, names in os.walk(folder):
        if cancel.is_set():
            raise Cancelled
        if not dirs and not names:
            empty.append(Path(root))
        for name in names:
            path = Path(root, name)
            try:
                size = path.stat().st_size
            except OSError:  # битая ссылка или нет доступа: при упаковке попадёт в пропущенные
                size = 0
            files.append((path, size))
            total += size
    return files, empty, total


def pack_folder(folder: Path, title: str, target: Path, files: list[tuple[Path, int]],
                empty: list[Path], cancel: Event, progress: Callable[[int], None]) -> int:
    """Упаковать папку в target. Без сжатия: по домашней сети так быстрее, а фото и видео
    всё равно не сжимаются. Возвращает, сколько файлов не удалось открыть."""
    done, last, skipped = 0, time.monotonic(), 0
    with zipfile.ZipFile(target, "w", zipfile.ZIP_STORED, strict_timestamps=False) as z:
        for path in empty:
            rel = path.relative_to(folder).as_posix()
            z.writestr(zipfile.ZipInfo(f"{title}/" if rel == "." else f"{title}/{rel}/"), b"")
        for path, _ in files:
            if cancel.is_set():
                raise Cancelled
            try:
                src = open(path, "rb")
            except OSError:  # занят другой программой или нет доступа
                skipped += 1
                continue
            with src:
                info = zipfile.ZipInfo.from_file(
                    path, f"{title}/{path.relative_to(folder).as_posix()}",
                    strict_timestamps=False)
                with z.open(info, "w") as dst:
                    while chunk := src.read(CHUNK):
                        if cancel.is_set():
                            raise Cancelled
                        dst.write(chunk)
                        done += len(chunk)
                        now = time.monotonic()
                        if now - last >= PROGRESS_EVERY:
                            last = now
                            progress(done)
    return skipped


def unique_names(names: Iterable[str]) -> list[str]:
    """Одинаковые имена внутри архива: «a.txt», «a (1).txt» (регистр не различаем)."""
    used: set[str] = set()
    out = []
    for name in names:
        stem, ext = os.path.splitext(name)
        candidate, n = name, 0
        while candidate.lower() in used:
            n += 1
            candidate = f"{stem} ({n}){ext}"
        used.add(candidate.lower())
        out.append(candidate)
    return out


class ZipStream:
    """ZIP по кускам: begin(имя) → feed(данные)… → end(), готовое забирает take().

    Размеры и CRC идут после данных (файл читаем один раз). С методом «без сжатия» такие
    записи часть распаковщиков на Android не открывает, поэтому метод — deflate уровня 0:
    данные не сжимаются, но формат понимают все."""

    def __init__(self) -> None:
        self._buf = bytearray()
        self._zip = zipfile.ZipFile(self, "w", zipfile.ZIP_DEFLATED, compresslevel=0)
        self._entry = None

    # zipfile пишет сюда; seek/tell нет — значит, поток
    def write(self, data) -> int:
        self._buf += data
        return len(data)

    def flush(self) -> None:
        pass

    def begin(self, name: str, size: int, mtime: float) -> None:
        stamp = time.localtime(max(mtime, 315619200))[:6]  # в ZIP даты только с 1980 года
        info = zipfile.ZipInfo(name, stamp)
        info.compress_type = zipfile.ZIP_DEFLATED
        info._compresslevel = 0  # у готового ZipInfo уровень архива не наследуется
        info.file_size = size  # от него зависит, нужен ли ZIP64
        self._entry = self._zip.open(info, "w")

    def feed(self, data: bytes) -> None:
        self._entry.write(data)

    def end(self) -> None:
        self._entry.close()
        self._entry = None

    def close(self) -> None:
        """Дописать оглавление. При обрыве — просто закрыть, чтобы zipfile не ругался."""
        if self._entry:
            self.end()
        self._zip.close()

    def take(self) -> bytes:
        data = bytes(self._buf)
        self._buf.clear()
        return data
