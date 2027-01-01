"""Пункт «Тропка» в меню проводника «Отправить»: ярлык в папке SendTo пользователя.

Права администратора не нужны. Включено — значит, ярлык есть; отдельной настройки нет:
пользователь может удалить его и сам. Имя ярлыка и есть надпись в меню, поэтому по-русски.
"""
from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path

from PySide6.QtCore import QFile, QFileInfo

LINK_NAME = "Тропка.lnk"
CSIDL_SENDTO = 9


def folder() -> Path | None:
    """Папка SendTo (её могли перенести, поэтому спрашиваем Windows)."""
    buf = ctypes.create_unicode_buffer(260)
    try:
        if ctypes.windll.shell32.SHGetFolderPathW(None, CSIDL_SENDTO, None, 0, buf) == 0:
            return Path(buf.value)
    except (AttributeError, OSError):  # не Windows
        pass
    return None


class SendTo:
    def __init__(self, where: Path | None = None, program: str | None = None) -> None:
        self.folder = where or folder()
        # из исходников ярлык вёл бы на python.exe, поэтому только для exe
        self.program = program or (sys.executable if getattr(sys, "frozen", False) else None)

    @property
    def available(self) -> bool:
        return bool(self.program and self.folder)

    @property
    def link(self) -> Path:
        return self.folder / LINK_NAME

    @property
    def enabled(self) -> bool:
        return self.available and self.link.is_file()

    def set_enabled(self, on: bool) -> None:
        """Создать или убрать ярлык; OSError — не получилось."""
        self.link.unlink(missing_ok=True)
        if on:
            self.folder.mkdir(parents=True, exist_ok=True)
            if not QFile(self.program).link(str(self.link)):
                raise OSError("Windows не дала создать ярлык")

    def refresh(self) -> None:
        """Программу перенесли или скачали новую в другую папку — поправить ярлык."""
        if not self.enabled:
            return
        target = QFileInfo(str(self.link)).symLinkTarget()
        if os.path.normcase(os.path.normpath(target)) != \
                os.path.normcase(os.path.normpath(self.program)):
            try:
                self.set_enabled(True)
            except OSError:
                pass
