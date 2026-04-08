from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

from yt_dlp_gui.core.models import DownloadTask


class YtDlpClient:
    def __init__(self, executable: str = "yt-dlp") -> None:
        self.executable = shutil.which(executable) or executable

    def check_available(self) -> tuple[bool, str]:
        try:
            completed = subprocess.run(
                [self.executable, "--version"],
                check=True,
                capture_output=True,
                text=True,
            )
            return True, completed.stdout.strip()
        except (OSError, subprocess.CalledProcessError) as exc:
            return False, str(exc)

    def fetch_metadata(self, url: str) -> dict[str, Any]:
        cmd = [
            self.executable,
            "--dump-single-json",
            "--no-playlist",
            "--no-warnings",
            url,
        ]
        completed = subprocess.run(cmd, check=True, capture_output=True, text=True)
        payload = completed.stdout.strip()
        if not payload:
            raise RuntimeError("yt-dlp returned empty metadata")
        return json.loads(payload)

    def build_download_command(self, task: DownloadTask) -> list[str]:
        cmd = [
            self.executable,
            "--newline",
            "--progress",
            "--no-warnings",
            "-P",
            str(task.output_dir),
            "-o",
            task.naming_template,
        ]

        selected_video_format = (task.video_format or "auto").lower()

        if task.format_mode == "best":
            if task.video_quality == "best":
                cmd.extend(["-f", "bestvideo*+bestaudio/best"])
            else:
                cmd.extend([
                    "-f",
                    f"bestvideo*[height<={task.video_quality}]+bestaudio/best[height<={task.video_quality}]",
                ])
        elif task.format_mode == "audio":
            cmd.extend(["-f", "bestaudio/best", "-x", "--audio-format", task.audio_format])
        elif task.format_mode == "custom" and task.custom_format_id:
            cmd.extend(["-f", task.custom_format_id])

        if task.format_mode != "audio" and selected_video_format != "auto":
            cmd.extend(["--merge-output-format", selected_video_format])

        if task.subtitles:
            cmd.extend(["--write-subs", "--write-auto-subs", "--sub-langs", "all"])

        if task.embed_thumbnail:
            cmd.append("--embed-thumbnail")

        cmd.append(task.url)
        return cmd


def extract_formats(metadata: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "format_id": str(row.get("format_id", "")),
            "ext": str(row.get("ext", "")),
            "resolution": row.get("resolution") or (
                f"{row.get('width', '')}x{row.get('height', '')}".strip("x")
            ),
            "vcodec": str(row.get("vcodec", "")),
            "acodec": str(row.get("acodec", "")),
            "filesize": int(row.get("filesize") or row.get("filesize_approx") or 0),
            "note": str(row.get("format_note", "")),
        }
        for row in metadata.get("formats", [])
    ]
