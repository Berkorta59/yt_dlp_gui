from __future__ import annotations

import json
from pathlib import Path
from typing import Any


class AppSettings:
    def __init__(self, app_name: str = "yt-dlp-gui") -> None:
        self._dir = Path.home() / ".config" / app_name
        self._dir.mkdir(parents=True, exist_ok=True)
        self._file = self._dir / "settings.json"
        self._defaults: dict[str, Any] = {
            "download_dir": str(Path.home() / "Downloads"),
            "naming_template": "%(title)s.%(ext)s",
            "dark_mode": True,
            "subtitles": False,
            "embed_thumbnail": False,
            "audio_format": "mp3",
            "video_quality": "best",
            "language": "",
            "onboarding_completed": False,
        }

    def _with_defaults(self, values: dict[str, Any] | None = None) -> dict[str, Any]:
        if not values:
            return dict(self._defaults)
        return {**self._defaults, **values}

    @property
    def config_dir(self) -> Path:
        return self._dir

    def load(self) -> dict[str, Any]:
        if not self._file.exists():
            return self._with_defaults()
        try:
            data = json.loads(self._file.read_text(encoding="utf-8"))
            return self._with_defaults(data)
        except (OSError, ValueError, TypeError):
            return self._with_defaults()

    def save(self, values: dict[str, Any]) -> None:
        self._file.write_text(json.dumps(self._with_defaults(values), indent=2), encoding="utf-8")
