"""Пути и настройки по умолчанию."""
from __future__ import annotations

import json
import os
import shutil
import socket
from pathlib import Path

APP_NAME = "Тропка"
DONATE_URL = "https://dalink.to/olegche"  # «Помощь проекту»
CONTACT_URL = "https://t.me/ZeroCool77"  # «Контакты»
DEFAULT_PORT = 47321

# GUID папки «Загрузки» в реестре Windows
_DOWNLOADS_GUID = "{374DE290-123F-4565-9164-39C4925E467B}"


def data_dir() -> Path:
    """Папка для базы, сертификата и настроек: %APPDATA%\\Tropka.

    Данные старого имени (%APPDATA%\\Most) переносятся, если новой папки ещё нет."""
    base = Path(os.environ.get("APPDATA") or str(Path.home()))
    path, old = base / "Tropka", base / "Most"
    if not path.exists() and old.is_dir():
        try:
            old.rename(path)
        except OSError:  # старая программа держит файлы — копируем
            shutil.copytree(old, path, dirs_exist_ok=True)
    path.mkdir(parents=True, exist_ok=True)
    return path


def downloads_dir() -> Path:
    """Куда складывать принятые файлы: «Загрузки\\Tropka»."""
    return _system_downloads() / "Tropka"


def _system_downloads() -> Path:
    try:
        import winreg

        key = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            value, _ = winreg.QueryValueEx(k, _DOWNLOADS_GUID)
        return Path(os.path.expandvars(value))
    except (ImportError, OSError):
        return Path.home() / "Downloads"


def load_settings(folder: Path) -> dict:
    """Настройки из settings.json (нет файла или испорчен — пусто)."""
    try:
        data = json.loads((folder / "settings.json").read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_setting(folder: Path, key: str, value) -> None:
    data = load_settings(folder)
    data[key] = value
    try:
        (folder / "settings.json").write_text(json.dumps(data, ensure_ascii=False),
                                              encoding="utf-8")
    except OSError:
        pass


def pc_name() -> str:
    return socket.gethostname()
