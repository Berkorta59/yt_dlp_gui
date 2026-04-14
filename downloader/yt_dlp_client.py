from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from yt_dlp_gui.core.models import DownloadTask


@dataclass(slots=True)
class YtDlpSystemState:
    installed: bool
    version: str
    distro: str
    package_manager: str


@dataclass(slots=True)
class YtDlpActionResult:
    success: bool
    message: str
    log_lines: list[str]
    needs_permission: bool = False
    connection_error: bool = False


@dataclass(slots=True)
class YtDlpUpdateState:
    local_version: str
    latest_version: str
    update_available: bool
    connection_error: bool = False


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

    def detect_system_state(self) -> YtDlpSystemState:
        installed, version_or_error = self.check_available()
        distro, package_manager = self.detect_distro_package_manager()
        return YtDlpSystemState(
            installed=installed,
            version=version_or_error if installed else "",
            distro=distro,
            package_manager=package_manager,
        )

    def detect_distro_package_manager(self) -> tuple[str, str]:
        distro_id = "unknown"
        id_like = ""
        os_release = Path("/etc/os-release")
        if os_release.exists():
            try:
                parsed: dict[str, str] = {}
                for line in os_release.read_text(encoding="utf-8").splitlines():
                    if "=" not in line or line.startswith("#"):
                        continue
                    key, value = line.split("=", 1)
                    parsed[key.strip()] = value.strip().strip('"')
                distro_id = parsed.get("ID", "unknown").lower()
                id_like = parsed.get("ID_LIKE", "").lower()
            except OSError:
                pass

        distro_tokens = {distro_id, *id_like.split()}
        if any(token in distro_tokens for token in ("arch", "manjaro")):
            return distro_id, "pacman"
        if any(token in distro_tokens for token in ("ubuntu", "debian")):
            return distro_id, "apt"
        if "fedora" in distro_tokens:
            return distro_id, "dnf"
        if any(token in distro_tokens for token in ("opensuse", "suse")):
            return distro_id, "zypper"
        return distro_id, "pip"

    def check_updates(self) -> YtDlpUpdateState | None:
        state = self.detect_system_state()
        if not state.installed:
            return None

        local_version = self._extract_version(state.version)
        try:
            with urllib.request.urlopen("https://pypi.org/pypi/yt-dlp/json", timeout=6) as response:
                payload = json.loads(response.read().decode("utf-8"))
            latest_version = str(payload.get("info", {}).get("version", ""))
            if not latest_version:
                return YtDlpUpdateState(local_version, "", False)
            return YtDlpUpdateState(
                local_version=local_version,
                latest_version=latest_version,
                update_available=self._version_tuple(latest_version) > self._version_tuple(local_version),
            )
        except OSError:
            return YtDlpUpdateState(local_version, "", False, connection_error=True)

    def install(self) -> YtDlpActionResult:
        return self._run_manager_flow(update=False)

    def update(self) -> YtDlpActionResult:
        return self._run_manager_flow(update=True)

    def _run_manager_flow(self, update: bool) -> YtDlpActionResult:
        distro, manager = self.detect_distro_package_manager()
        log_lines = [f"Detected distro: {distro}", f"Selected manager: {manager}"]

        manager_commands = self._build_manager_commands(manager, update)
        if manager_commands:
            manager_result = self._run_commands(manager_commands, use_sudo=True)
            log_lines.extend(manager_result.log_lines)
            if manager_result.success:
                return YtDlpActionResult(True, "Success", log_lines)
            if manager_result.needs_permission:
                return YtDlpActionResult(False, "Permission required", log_lines, needs_permission=True)
            if manager_result.connection_error:
                return YtDlpActionResult(False, "Connection error", log_lines, connection_error=True)

        log_lines.append("Falling back to pip install -U yt-dlp")
        pip_result = self._run_commands([self._pip_command()], use_sudo=False)
        log_lines.extend(pip_result.log_lines)
        if pip_result.success:
            return YtDlpActionResult(True, "Success", log_lines)
        if pip_result.connection_error:
            return YtDlpActionResult(False, "Connection error", log_lines, connection_error=True)
        return YtDlpActionResult(False, "Failed", log_lines)

    def _build_manager_commands(self, manager: str, update: bool) -> list[list[str]]:
        if manager == "pacman":
            return [["pacman", "-S", "--noconfirm", "yt-dlp"]]
        if manager == "apt":
            if update:
                return [
                    ["apt", "update"],
                    ["apt", "install", "-y", "--only-upgrade", "yt-dlp"],
                ]
            return [
                ["apt", "update"],
                ["apt", "install", "-y", "yt-dlp"],
            ]
        if manager == "dnf":
            if update:
                return [["dnf", "upgrade", "-y", "yt-dlp"]]
            return [["dnf", "install", "-y", "yt-dlp"]]
        if manager == "zypper":
            if update:
                return [["zypper", "--non-interactive", "update", "yt-dlp"]]
            return [["zypper", "--non-interactive", "install", "yt-dlp"]]
        return []

    def _run_commands(self, commands: list[list[str]], use_sudo: bool) -> YtDlpActionResult:
        logs: list[str] = []
        for command in commands:
            full_command = command
            if use_sudo and os.geteuid() != 0:
                full_command = ["sudo", "-n", *command]

            logs.append(f"$ {' '.join(full_command)}")
            try:
                completed = subprocess.run(full_command, check=False, capture_output=True, text=True)
            except OSError as exc:
                logs.append(str(exc))
                return YtDlpActionResult(False, "Failed", logs)

            stdio = "\n".join(part.strip() for part in (completed.stdout, completed.stderr) if part and part.strip())
            if stdio:
                logs.append(stdio)

            if completed.returncode != 0:
                combined = f"{completed.stdout}\n{completed.stderr}".lower()
                if "password" in combined or "permission denied" in combined or "sudo" in combined:
                    return YtDlpActionResult(False, "Permission required", logs, needs_permission=True)
                if any(token in combined for token in ("temporary failure", "resolve", "timed out", "network")):
                    return YtDlpActionResult(False, "Connection error", logs, connection_error=True)
                return YtDlpActionResult(False, "Failed", logs)

        return YtDlpActionResult(True, "Success", logs)

    @staticmethod
    def _extract_version(raw: str) -> str:
        return raw.strip().splitlines()[0].strip()

    @staticmethod
    def _version_tuple(version: str) -> tuple[int, ...]:
        parts = [int(part) for part in re.findall(r"\d+", version)]
        return tuple(parts)

    @staticmethod
    def _pip_command() -> list[str]:
        return [sys.executable, "-m", "pip", "install", "-U", "yt-dlp"]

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
        selected_quality = task.video_quality

        if task.format_mode == "best":
            if selected_quality == "best":
                cmd.extend(["-f", "bestvideo*+bestaudio/best"])
            else:
                format_selector = (
                    f"bestvideo*[height<={selected_quality}]+"
                    f"bestaudio/best[height<={selected_quality}]"
                )
                cmd.extend([
                    "-f",
                    format_selector,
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


def _format_resolution(row: dict[str, Any]) -> Any:
    resolution = row.get("resolution")
    if resolution:
        return resolution
    return f"{row.get('width', '')}x{row.get('height', '')}".strip("x")


def extract_formats(metadata: dict[str, Any]) -> list[dict[str, Any]]:
    formats = metadata.get("formats", [])
    return [
        {
            "format_id": str(row.get("format_id", "")),
            "ext": str(row.get("ext", "")),
            "resolution": _format_resolution(row),
            "vcodec": str(row.get("vcodec", "")),
            "acodec": str(row.get("acodec", "")),
            "filesize": int(row.get("filesize") or row.get("filesize_approx") or 0),
            "note": str(row.get("format_note", "")),
        }
        for row in formats
    ]
