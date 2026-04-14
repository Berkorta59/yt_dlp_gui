from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

from yt_dlp_gui.core.models import HistoryItem


class HistoryStore:
    def __init__(self, config_dir: Path) -> None:
        self._file = config_dir / "history.json"

    def _read_rows(self) -> list[dict[str, object]]:
        rows = json.loads(self._file.read_text(encoding="utf-8"))
        if isinstance(rows, list):
            return [row for row in rows if isinstance(row, dict)]
        return []

    def load(self) -> list[HistoryItem]:
        if not self._file.exists():
            return []
        try:
            return [HistoryItem(**row) for row in self._read_rows()]
        except (OSError, ValueError, TypeError):
            return []

    def save(self, items: list[HistoryItem]) -> None:
        serializable = [asdict(item) for item in items]
        self._file.write_text(json.dumps(serializable, indent=2), encoding="utf-8")

    def append(self, item: HistoryItem, max_entries: int = 500) -> list[HistoryItem]:
        items = self.load()
        items.insert(0, item)
        items = items[:max_entries]
        self.save(items)
        return items
