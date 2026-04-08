from __future__ import annotations

import os
import re
import signal
import subprocess
import threading

from PySide6.QtCore import QObject, Signal

from yt_dlp_gui.core.models import DownloadProgress, DownloadTask

# Standard yt-dlp --newline progress formats emitted to stderr:
#   Size-known : [download]  23.4% of    1.23GiB at    4.56MiB/s ETA 00:42
#   Fragmented : [download]    1.23MiB at  456.78KiB/s  (00:00:12)  (frag 1/10)
_PROGRESS_PCT_RE = re.compile(
    r"\[download\]\s+([\d.]+)%\s+of\s+~?([\d.]+)\s*([\w/]+)\s+at\s+([\d.]+)\s*([\w/]+)\s+ETA\s+([\d:]+|Unknown)",
    re.IGNORECASE,
)
_PROGRESS_FRAG_RE = re.compile(
    r"\[download\]\s+([\d.]+)\s*([\w/]+)\s+at\s+([\d.]+)\s*([\w/]+)",
    re.IGNORECASE,
)
_DEST_LINE = re.compile(
    r"\[(?:download|Merger|ExtractAudio|ffmpeg)\]\s+Destination:\s+(?P<path>.+)$"
)

_UNIT_BYTES: dict[str, int] = {
    "b": 1,
    "kb": 1_000,      "kib": 1_024,
    "mb": 1_000_000,  "mib": 1_048_576,
    "gb": 1_000_000_000, "gib": 1_073_741_824,
    "tb": 1_000_000_000_000, "tib": 1_099_511_627_776,
}


def _unit_to_bytes(val: str, unit: str) -> int:
    key = unit.lower().rstrip("/s")
    return int(float(val) * _UNIT_BYTES.get(key, 1))


def _eta_str_to_seconds(s: str) -> int:
    if not s or s.lower() == "unknown":
        return 0
    parts = [int(p) for p in reversed(s.split(":"))]
    return sum(p * (60 ** i) for i, p in enumerate(parts))


class DownloadWorker(QObject):
    started = Signal(str)
    progress = Signal(object)
    status = Signal(str)
    stderr_line = Signal(str)
    finished = Signal(bool, str, str)

    def __init__(self, task: DownloadTask, command: list[str]) -> None:
        super().__init__()
        self.task = task
        self.command = command
        self._process: subprocess.Popen[str] | None = None
        self._paused = False
        self._cancelled = False

    def run(self) -> None:
        self.started.emit(self.task.url)
        output_path = ""
        try:
            self._process = subprocess.Popen(
                self.command,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
            )

            proc_stdout = self._process.stdout
            proc_stderr = self._process.stderr
            assert proc_stdout is not None
            assert proc_stderr is not None

            def _read_stderr() -> None:
                for err in proc_stderr:
                    clean_err = err.strip()
                    if not clean_err:
                        continue
                    pct_m = _PROGRESS_PCT_RE.search(clean_err)
                    if pct_m:
                        pct = float(pct_m.group(1))
                        total = _unit_to_bytes(pct_m.group(2), pct_m.group(3))
                        speed = _unit_to_bytes(pct_m.group(4), pct_m.group(5))
                        eta = _eta_str_to_seconds(pct_m.group(6))
                        downloaded = int(pct / 100 * total)
                        self.progress.emit(DownloadProgress(
                            downloaded_bytes=downloaded,
                            total_bytes=total,
                            speed_bytes_per_sec=float(speed),
                            eta_seconds=eta,
                        ))
                        continue
                    frag_m = _PROGRESS_FRAG_RE.search(clean_err)
                    if frag_m:
                        downloaded = _unit_to_bytes(frag_m.group(1), frag_m.group(2))
                        speed = _unit_to_bytes(frag_m.group(3), frag_m.group(4))
                        self.progress.emit(DownloadProgress(
                            downloaded_bytes=downloaded,
                            total_bytes=0,
                            speed_bytes_per_sec=float(speed),
                            eta_seconds=0,
                        ))
                        continue
                    dest_m = _DEST_LINE.search(clean_err)
                    if dest_m:
                        nonlocal output_path
                        output_path = dest_m.group("path")
                    self.stderr_line.emit(clean_err)

            stderr_thread = threading.Thread(target=_read_stderr, daemon=True)
            stderr_thread.start()

            for line in proc_stdout:
                clean = line.strip()
                if not clean:
                    continue
                dest_match = _DEST_LINE.search(clean)
                if dest_match:
                    output_path = dest_match.group("path")
                self.status.emit(clean)

            rc = self._process.wait()
            stderr_thread.join(timeout=1.5)
            if rc == 0 and not self._cancelled:
                self.finished.emit(True, "Download completed", output_path)
            elif self._cancelled:
                self.finished.emit(False, "Download cancelled", output_path)
            else:
                self.finished.emit(False, f"yt-dlp exited with code {rc}", output_path)
        except Exception as exc:  # pragma: no cover
            self.finished.emit(False, f"Failed to start yt-dlp: {exc}", output_path)

    def pause(self) -> None:
        if not self._process or self._paused:
            return
        os.kill(self._process.pid, signal.SIGSTOP)
        self._paused = True
        self.status.emit("Paused")

    def resume(self) -> None:
        if not self._process or not self._paused:
            return
        os.kill(self._process.pid, signal.SIGCONT)
        self._paused = False
        self.status.emit("Resumed")

    def cancel(self) -> None:
        if not self._process:
            return
        self._cancelled = True
        self._process.terminate()


