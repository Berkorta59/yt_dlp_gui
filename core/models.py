from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(slots=True)
class DownloadTask:
    url: str
    output_dir: Path
    naming_template: str
    format_mode: str  # best | audio | custom
    video_quality: str = "best"
    video_format: str = "auto"
    custom_format_id: str | None = None
    audio_format: str = "mp3"
    subtitles: bool = False
    embed_thumbnail: bool = False
    metadata: dict[str, Any] | None = None


@dataclass(slots=True)
class DownloadProgress:
    downloaded_bytes: int = 0
    total_bytes: int = 0
    speed_bytes_per_sec: float = 0.0
    eta_seconds: int = 0


@dataclass(slots=True)
class HistoryItem:
    created_at: str
    url: str
    title: str
    output_path: str
    status: str
    error: str = ""
    extra: dict[str, Any] = field(default_factory=dict)
