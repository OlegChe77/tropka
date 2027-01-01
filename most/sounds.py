"""Звуки ПК через winsound (без QtMultimedia). Вкл/выкл хранится в settings.json."""
from __future__ import annotations

from pathlib import Path

from .config import load_settings, save_setting

try:
    import winsound
except ImportError:  # не Windows
    winsound = None

SOUND_DIR = Path(__file__).parent / "sounds"
NAMES = ("online", "file", "text", "delivered")


class Sounds:
    def __init__(self, data_dir: Path) -> None:
        self._dir = data_dir
        self.enabled = bool(load_settings(data_dir).get("sound", True))

    def set_enabled(self, on: bool) -> None:
        self.enabled = on
        save_setting(self._dir, "sound", on)

    def play(self, name: str) -> None:
        """Не ждёт конца звука; новый звук прерывает предыдущий."""
        if not self.enabled or winsound is None:
            return
        try:
            winsound.PlaySound(str(SOUND_DIR / f"{name}.wav"),
                               winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        except RuntimeError:
            pass
