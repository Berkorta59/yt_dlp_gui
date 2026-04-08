from __future__ import annotations

import datetime as dt
import subprocess
import threading
import urllib.request
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QThread, QUrl, Signal
from PySide6.QtGui import QAction, QCloseEvent, QDesktopServices, QDragEnterEvent, QDropEvent, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QSplitter,
    QStatusBar,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextEdit,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from yt_dlp_gui.core.models import DownloadProgress, DownloadTask, HistoryItem
from yt_dlp_gui.core.settings import AppSettings
from yt_dlp_gui.downloader.download_worker import DownloadWorker
from yt_dlp_gui.downloader.yt_dlp_client import YtDlpClient, extract_formats
from yt_dlp_gui.utils.formatting import human_bytes, human_duration, human_eta, human_speed
from yt_dlp_gui.utils.history_store import HistoryStore


class MainWindow(QMainWindow):
    metadata_ready = Signal(str, object, str)

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("yt-dlp GUI")
        self.resize(1350, 860)
        self.setAcceptDrops(True)

        self._settings_store = AppSettings()
        self._settings = self._settings_store.load()
        self._history_store = HistoryStore(self._settings_store.config_dir)
        self._history_items = self._history_store.load()
        self._client = YtDlpClient()

        self._queue_counter = 0
        self._queue_map: dict[int, dict[str, Any]] = {}
        self._active_queue_id: int | None = None

        self._download_thread: QThread | None = None
        self._download_worker: DownloadWorker | None = None
        self._paused = False

        self._build_ui()
        self._load_initial_values()
        self._populate_history()
        self._update_toolbar_health()

        self.metadata_ready.connect(self._on_metadata_ready)

    def _build_ui(self) -> None:
        self._build_toolbar()

        main_splitter = QSplitter(Qt.Horizontal)
        left_panel = self._build_left_panel()
        right_panel = self._build_right_panel()

        main_splitter.addWidget(left_panel)
        main_splitter.addWidget(right_panel)
        main_splitter.setSizes([470, 880])

        container = QWidget()
        root = QVBoxLayout(container)
        root.addWidget(main_splitter)

        self.setCentralWidget(container)
        self.setStatusBar(QStatusBar())
        self.statusBar().showMessage("Ready")

    def _build_toolbar(self) -> None:
        toolbar = QToolBar("Main")
        toolbar.setMovable(False)
        self.addToolBar(toolbar)

        self.action_dark = QAction("Dark Mode", self)
        self.action_dark.setCheckable(True)
        self.action_dark.toggled.connect(self._toggle_theme)
        toolbar.addAction(self.action_dark)

    def _build_left_panel(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)

        queue_box = QGroupBox("Queue")
        queue_layout = QVBoxLayout(queue_box)

        self.url_input = QPlainTextEdit()
        self.url_input.setPlaceholderText("Paste one or multiple video URLs (one per line)")
        self.url_input.setMaximumHeight(90)

        controls_row = QHBoxLayout()
        self.btn_add_queue = QPushButton("Add to Queue")
        self.btn_add_queue.clicked.connect(self._add_urls_to_queue)
        self.btn_remove_queue = QPushButton("Remove Selected")
        self.btn_remove_queue.clicked.connect(self._remove_selected_queue_item)
        controls_row.addWidget(self.btn_add_queue)
        controls_row.addWidget(self.btn_remove_queue)

        self.queue_list = QListWidget()
        self.queue_list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.queue_list.currentItemChanged.connect(self._queue_selection_changed)

        queue_layout.addWidget(self.url_input)
        queue_layout.addLayout(controls_row)
        queue_layout.addWidget(self.queue_list)

        format_box = QGroupBox("Format Selection")
        format_layout = QVBoxLayout(format_box)

        self.radio_best = QRadioButton("Best quality")
        self.radio_audio = QRadioButton("Audio only")
        self.radio_custom = QRadioButton("Custom format")
        self.radio_best.setChecked(True)

        group = QButtonGroup(self)
        group.addButton(self.radio_best)
        group.addButton(self.radio_audio)
        group.addButton(self.radio_custom)

        self.audio_format = QComboBox()
        self.audio_format.addItems(["mp3", "m4a", "opus", "wav"])

        self.video_quality = QComboBox()
        self.video_quality.addItem("Best available", "best")
        self.video_quality.addItem("2160p (4K)", "2160")
        self.video_quality.addItem("1440p", "1440")
        self.video_quality.addItem("1080p", "1080")
        self.video_quality.addItem("720p", "720")
        self.video_quality.addItem("480p", "480")
        self.video_quality.addItem("360p", "360")

        self.video_format = QComboBox()
        self.video_format.addItem("Auto (source default)", "auto")
        self.video_format.addItem("MP4", "mp4")
        self.video_format.addItem("WEBM", "webm")
        self.video_format.addItem("MKV", "mkv")

        self.formats_table = QTableWidget(0, 6)
        self.formats_table.setHorizontalHeaderLabels(["ID", "Resolution", "Ext", "VCodec", "ACodec", "Size"])
        self.formats_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.formats_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.formats_table.setSelectionMode(QTableWidget.SingleSelection)

        format_layout.addWidget(self.radio_best)
        format_layout.addWidget(QLabel("Video quality:"))
        format_layout.addWidget(self.video_quality)
        format_layout.addWidget(QLabel("Video format:"))
        format_layout.addWidget(self.video_format)
        format_layout.addWidget(self.radio_audio)
        format_layout.addWidget(QLabel("Audio format:"))
        format_layout.addWidget(self.audio_format)
        format_layout.addWidget(self.radio_custom)
        format_layout.addWidget(self.formats_table)

        download_box = QGroupBox("Download Controls")
        download_layout = QVBoxLayout(download_box)

        row1 = QHBoxLayout()
        self.btn_start = QPushButton("Start")
        self.btn_start.clicked.connect(self._start_download)
        self.btn_pause = QPushButton("Pause")
        self.btn_pause.clicked.connect(self._pause_or_resume_download)
        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.clicked.connect(self._cancel_download)
        row1.addWidget(self.btn_start)
        row1.addWidget(self.btn_pause)
        row1.addWidget(self.btn_cancel)

        self.lbl_state = QLabel("State: Idle")
        self.lbl_state.setWordWrap(True)

        download_layout.addLayout(row1)
        download_layout.addWidget(self.lbl_state)

        layout.addWidget(queue_box)
        layout.addWidget(format_box)
        layout.addWidget(download_box)

        return panel

    def _build_right_panel(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)

        metadata_box = QGroupBox("Video Metadata")
        metadata_layout = QVBoxLayout(metadata_box)

        self.btn_fetch_meta = QPushButton("Load Metadata for Selected URL")
        self.btn_fetch_meta.clicked.connect(self._load_metadata_for_selected)

        meta_form = QFormLayout()
        self.lbl_title = QLabel("-")
        self.lbl_duration = QLabel("-")
        self.lbl_uploader = QLabel("-")
        self.lbl_thumb = QLabel("-")
        self.thumb_preview = QLabel("No thumbnail")
        self.thumb_preview.setFixedHeight(170)
        self.thumb_preview.setAlignment(Qt.AlignCenter)

        meta_form.addRow("Title:", self.lbl_title)
        meta_form.addRow("Duration:", self.lbl_duration)
        meta_form.addRow("Uploader:", self.lbl_uploader)
        meta_form.addRow("Thumbnail URL:", self.lbl_thumb)

        metadata_layout.addWidget(self.btn_fetch_meta)
        metadata_layout.addLayout(meta_form)
        metadata_layout.addWidget(self.thumb_preview)

        output_box = QGroupBox("Output Settings")
        output_layout = QFormLayout(output_box)

        dir_row = QWidget()
        dir_layout = QHBoxLayout(dir_row)
        dir_layout.setContentsMargins(0, 0, 0, 0)
        self.edit_output_dir = QLineEdit()
        self.btn_browse_dir = QPushButton("Browse")
        self.btn_browse_dir.clicked.connect(self._choose_output_dir)
        dir_layout.addWidget(self.edit_output_dir)
        dir_layout.addWidget(self.btn_browse_dir)

        self.edit_template = QLineEdit()
        self.chk_subtitles = QCheckBox("Download subtitles")
        self.chk_embed_thumb = QCheckBox("Embed thumbnail")

        output_layout.addRow("Download directory:", dir_row)
        output_layout.addRow("File naming template:", self.edit_template)
        output_layout.addRow(self.chk_subtitles)
        output_layout.addRow(self.chk_embed_thumb)

        tabs = QTabWidget()
        history_tab = QWidget()
        history_layout = QVBoxLayout(history_tab)

        self.history_table = QTableWidget(0, 5)
        self.history_table.setHorizontalHeaderLabels(["Date", "Title", "Status", "Path", "URL"])
        self.history_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.history_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.history_table.setSelectionMode(QTableWidget.SingleSelection)

        history_buttons = QHBoxLayout()
        self.btn_open_location = QPushButton("Open File Location")
        self.btn_open_location.clicked.connect(self._open_history_file_location)
        self.btn_redownload = QPushButton("Re-download Selected")
        self.btn_redownload.clicked.connect(self._redownload_history_item)
        self.btn_delete_history = QPushButton("Delete Selected")
        self.btn_delete_history.clicked.connect(self._delete_selected_history_item)
        self.btn_clear_history = QPushButton("Clear All History")
        self.btn_clear_history.clicked.connect(self._clear_all_history)
        history_buttons.addWidget(self.btn_open_location)
        history_buttons.addWidget(self.btn_redownload)
        history_buttons.addWidget(self.btn_delete_history)
        history_buttons.addWidget(self.btn_clear_history)

        history_layout.addWidget(self.history_table)
        history_layout.addLayout(history_buttons)

        logs_tab = QWidget()
        logs_layout = QVBoxLayout(logs_tab)
        self.log_output = QTextEdit()
        self.log_output.setReadOnly(True)
        logs_layout.addWidget(self.log_output)

        tabs.addTab(history_tab, "History")
        tabs.addTab(logs_tab, "Logs")

        layout.addWidget(metadata_box)
        layout.addWidget(output_box)
        layout.addWidget(tabs)

        return panel

    def _load_initial_values(self) -> None:
        self.edit_output_dir.setText(self._settings.get("download_dir", str(Path.home() / "Downloads")))
        self.edit_template.setText(self._settings.get("naming_template", "%(title)s.%(ext)s"))
        self.chk_subtitles.setChecked(bool(self._settings.get("subtitles", False)))
        self.chk_embed_thumb.setChecked(bool(self._settings.get("embed_thumbnail", False)))
        audio = self._settings.get("audio_format", "mp3")
        index = self.audio_format.findText(audio)
        if index >= 0:
            self.audio_format.setCurrentIndex(index)

        saved_video_quality = str(self._settings.get("video_quality", "best"))
        index = self.video_quality.findData(saved_video_quality)
        if index >= 0:
            self.video_quality.setCurrentIndex(index)

        saved_video_format = str(self._settings.get("video_format", "auto"))
        index = self.video_format.findData(saved_video_format)
        if index >= 0:
            self.video_format.setCurrentIndex(index)

        dark_mode = bool(self._settings.get("dark_mode", True))
        self.action_dark.blockSignals(True)
        self.action_dark.setChecked(dark_mode)
        self.action_dark.blockSignals(False)
        self._toggle_theme(dark_mode)

    def _update_toolbar_health(self) -> None:
        ok, details = self._client.check_available()
        if ok:
            self.statusBar().showMessage(f"yt-dlp detected ({details})")
        else:
            self.statusBar().showMessage("yt-dlp not found. Install yt-dlp and restart.")
            self._append_log(f"ERROR: Could not locate yt-dlp: {details}")

    def _toggle_theme(self, dark_mode: bool) -> None:
        if dark_mode:
            self.setStyleSheet(
                """
                QMainWindow, QWidget { background: #111827; color: #f3f4f6; }
                QGroupBox { border: 1px solid #374151; border-radius: 10px; margin-top: 20px; padding: 10px 8px 8px 8px; font-weight: 600; }
                QGroupBox::title { subcontrol-origin: margin; subcontrol-position: top left; left: 12px; top: -2px; padding: 0 4px; background: #111827; }
                QPushButton { background: #0f766e; color: #ecfeff; border: none; border-radius: 8px; padding: 8px 12px; }
                QPushButton:hover { background: #115e59; }
                QPushButton:disabled { background: #334155; color: #94a3b8; }
                QLineEdit, QPlainTextEdit, QTextEdit, QTableWidget, QListWidget, QComboBox { background: #1f2937; border: 1px solid #374151; border-radius: 8px; padding: 6px; }
                QProgressBar { border: 1px solid #374151; border-radius: 7px; text-align: center; background: #1f2937; }
                QProgressBar::chunk { background: #f97316; border-radius: 7px; }
                QHeaderView::section { background: #374151; color: #f3f4f6; padding: 5px; border: none; }
                QTabBar::tab { background: #1f2937; padding: 8px 12px; border-top-left-radius: 8px; border-top-right-radius: 8px; }
                QTabBar::tab:selected { background: #0f766e; }
                """
            )
        else:
            self.setStyleSheet(
                """
                QMainWindow, QWidget { background: #f8fafc; color: #0f172a; }
                QGroupBox { border: 1px solid #cbd5e1; border-radius: 10px; margin-top: 20px; padding: 10px 8px 8px 8px; font-weight: 600; }
                QGroupBox::title { subcontrol-origin: margin; subcontrol-position: top left; left: 12px; top: -2px; padding: 0 4px; background: #f8fafc; }
                QPushButton { background: #0f766e; color: #f0fdfa; border: none; border-radius: 8px; padding: 8px 12px; }
                QPushButton:hover { background: #0d9488; }
                QLineEdit, QPlainTextEdit, QTextEdit, QTableWidget, QListWidget, QComboBox { background: #ffffff; border: 1px solid #cbd5e1; border-radius: 8px; padding: 6px; }
                QProgressBar { border: 1px solid #cbd5e1; border-radius: 7px; text-align: center; background: #ffffff; }
                QProgressBar::chunk { background: #f97316; border-radius: 7px; }
                QHeaderView::section { background: #e2e8f0; color: #0f172a; padding: 5px; border: none; }
                QTabBar::tab { background: #e2e8f0; padding: 8px 12px; border-top-left-radius: 8px; border-top-right-radius: 8px; }
                QTabBar::tab:selected { background: #14b8a6; color: #052e2b; }
                """
            )

    def _append_log(self, message: str) -> None:
        timestamp = dt.datetime.now().strftime("%H:%M:%S")
        self.log_output.append(f"[{timestamp}] {message}")

    def _add_urls_to_queue(self) -> None:
        urls = [line.strip() for line in self.url_input.toPlainText().splitlines() if line.strip()]
        if not urls:
            QMessageBox.information(self, "No URLs", "Paste at least one URL to add to queue.")
            return

        for url in urls:
            self._queue_counter += 1
            queue_id = self._queue_counter
            self._queue_map[queue_id] = {"url": url, "status": "Queued", "metadata": None}

            item = QListWidgetItem(f"Queued | {url}")
            item.setData(Qt.UserRole, queue_id)
            self.queue_list.addItem(item)

        self.url_input.clear()
        self._append_log(f"Added {len(urls)} URL(s) to queue")

    def _remove_selected_queue_item(self) -> None:
        row = self.queue_list.currentRow()
        if row < 0:
            return
        item = self.queue_list.takeItem(row)
        queue_id = item.data(Qt.UserRole)
        if queue_id in self._queue_map and queue_id != self._active_queue_id:
            del self._queue_map[queue_id]

    def _queue_selection_changed(self, current: QListWidgetItem | None, _previous: QListWidgetItem | None) -> None:
        if not current:
            return
        queue_id = current.data(Qt.UserRole)
        data = self._queue_map.get(queue_id)
        if data and data.get("metadata"):
            self._render_metadata(data["metadata"])
            self._populate_formats(data["metadata"])

    def _load_metadata_for_selected(self) -> None:
        item = self.queue_list.currentItem()
        if not item:
            QMessageBox.information(self, "No Selection", "Select a queue item first.")
            return

        queue_id = item.data(Qt.UserRole)
        row = self._queue_map.get(queue_id)
        if not row:
            return

        url = str(row["url"])
        self._append_log(f"Fetching metadata: {url}")

        def _work() -> None:
            try:
                meta = self._client.fetch_metadata(url)
                self.metadata_ready.emit(url, meta, "")
            except subprocess.CalledProcessError as exc:
                msg = (exc.stderr or exc.stdout or str(exc)).strip()
                self.metadata_ready.emit(url, {}, msg)
            except Exception as exc:  # pragma: no cover
                self.metadata_ready.emit(url, {}, str(exc))

        threading.Thread(target=_work, daemon=True).start()

    def _on_metadata_ready(self, url: str, metadata: object, error: str) -> None:
        if error:
            message = self._friendly_error(error)
            self._append_log(f"ERROR metadata: {message}")
            QMessageBox.warning(self, "Metadata Error", message)
            return

        meta = metadata if isinstance(metadata, dict) else {}
        for queue_id, row in self._queue_map.items():
            if row.get("url") == url:
                row["metadata"] = meta
                break

        self._render_metadata(meta)
        self._populate_formats(meta)
        self._append_log("Metadata loaded successfully")

    def _render_metadata(self, metadata: dict[str, Any]) -> None:
        title = metadata.get("title") or "Unknown"
        uploader = metadata.get("uploader") or "Unknown"
        duration = human_duration(metadata.get("duration"))
        thumb_url = metadata.get("thumbnail") or "-"

        self.lbl_title.setText(str(title))
        self.lbl_uploader.setText(str(uploader))
        self.lbl_duration.setText(duration)
        self.lbl_thumb.setText(str(thumb_url))

        if isinstance(thumb_url, str) and thumb_url.startswith("http"):
            try:
                with urllib.request.urlopen(thumb_url, timeout=5) as response:
                    image_data = response.read()
                pix = QPixmap()
                if pix.loadFromData(image_data):
                    self.thumb_preview.setPixmap(pix.scaledToHeight(160, Qt.SmoothTransformation))
                    return
            except Exception:
                pass

        self.thumb_preview.setPixmap(QPixmap())
        self.thumb_preview.setText("Thumbnail unavailable")

    def _populate_formats(self, metadata: dict[str, Any]) -> None:
        rows = extract_formats(metadata)
        self.formats_table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            self.formats_table.setItem(i, 0, QTableWidgetItem(row["format_id"]))
            self.formats_table.setItem(i, 1, QTableWidgetItem(str(row.get("resolution") or "-")))
            self.formats_table.setItem(i, 2, QTableWidgetItem(row["ext"]))
            self.formats_table.setItem(i, 3, QTableWidgetItem(row["vcodec"]))
            self.formats_table.setItem(i, 4, QTableWidgetItem(row["acodec"]))
            self.formats_table.setItem(i, 5, QTableWidgetItem(human_bytes(row["filesize"]) if row["filesize"] else "-"))

    def _choose_output_dir(self) -> None:
        current = self.edit_output_dir.text().strip() or str(Path.home() / "Downloads")
        chosen = QFileDialog.getExistingDirectory(self, "Select Download Directory", current)
        if chosen:
            self.edit_output_dir.setText(chosen)

    def _current_format_mode(self) -> str:
        if self.radio_audio.isChecked():
            return "audio"
        if self.radio_custom.isChecked():
            return "custom"
        return "best"

    def _selected_custom_format(self) -> str | None:
        current_row = self.formats_table.currentRow()
        if current_row < 0:
            return None
        item = self.formats_table.item(current_row, 0)
        if not item:
            return None
        return item.text().strip() or None

    def _first_queued_item(self) -> tuple[int, dict[str, Any], QListWidgetItem] | None:
        for index in range(self.queue_list.count()):
            item = self.queue_list.item(index)
            queue_id = item.data(Qt.UserRole)
            row = self._queue_map.get(queue_id)
            if row and row.get("status") == "Queued":
                return queue_id, row, item
        return None

    def _start_download(self) -> None:
        if self._download_thread is not None:
            QMessageBox.information(self, "Download Running", "A download is already in progress.")
            return

        selected = self.queue_list.currentItem()
        candidate: tuple[int, dict[str, Any], QListWidgetItem] | None = None
        if selected:
            queue_id = selected.data(Qt.UserRole)
            row = self._queue_map.get(queue_id)
            if row and row.get("status") == "Queued":
                candidate = (queue_id, row, selected)

        if candidate is None:
            candidate = self._first_queued_item()

        if candidate is None:
            QMessageBox.information(self, "Queue Empty", "No queued items to download.")
            return

        queue_id, row, item = candidate
        custom_format = self._selected_custom_format()
        mode = self._current_format_mode()
        if mode == "custom" and not custom_format:
            QMessageBox.warning(self, "Custom Format", "Pick a format row from the table first.")
            return

        output_dir = Path(self.edit_output_dir.text().strip() or str(Path.home() / "Downloads"))
        output_dir.mkdir(parents=True, exist_ok=True)

        task = DownloadTask(
            url=str(row["url"]),
            output_dir=output_dir,
            naming_template=self.edit_template.text().strip() or "%(title)s.%(ext)s",
            format_mode=mode,
            video_quality=str(self.video_quality.currentData() or "best"),
            video_format=str(self.video_format.currentData() or "auto"),
            custom_format_id=custom_format,
            audio_format=self.audio_format.currentText(),
            subtitles=self.chk_subtitles.isChecked(),
            embed_thumbnail=self.chk_embed_thumb.isChecked(),
            metadata=row.get("metadata"),
        )

        command = self._client.build_download_command(task)
        self._download_worker = DownloadWorker(task, command)
        self._download_thread = QThread()
        self._download_worker.moveToThread(self._download_thread)

        self._download_thread.started.connect(self._download_worker.run)
        self._download_worker.started.connect(self._on_download_started)
        self._download_worker.progress.connect(self._on_progress)
        self._download_worker.status.connect(self._on_status)
        self._download_worker.stderr_line.connect(self._on_stderr)
        self._download_worker.finished.connect(self._on_download_finished)
        self._download_worker.finished.connect(self._download_thread.quit)
        self._download_worker.finished.connect(self._download_worker.deleteLater)
        self._download_thread.finished.connect(self._download_thread.deleteLater)
        self._download_thread.finished.connect(self._cleanup_download_handles)

        self._active_queue_id = queue_id
        row["status"] = "Downloading"
        item.setText(f"Downloading | {row['url']}")

        self._download_thread.start()

    def _pause_or_resume_download(self) -> None:
        if not self._download_worker:
            return
        if not self._paused:
            self._download_worker.pause()
            self.btn_pause.setText("Resume")
            self._paused = True
        else:
            self._download_worker.resume()
            self.btn_pause.setText("Pause")
            self._paused = False

    def _cancel_download(self) -> None:
        if self._download_worker:
            self._download_worker.cancel()
            self._append_log("Cancellation requested")

    def _on_download_started(self, url: str) -> None:
        self.lbl_state.setText(f"State: Starting download for {url}")
        self.statusBar().showMessage(f"Downloading {url}")
        self._append_log(f"Started download: {url}")

    def _on_progress(self, progress: object) -> None:
        if not isinstance(progress, DownloadProgress):
            return

        downloaded = progress.downloaded_bytes
        total = progress.total_bytes
        speed = progress.speed_bytes_per_sec
        eta = progress.eta_seconds

        pct = int((downloaded / total) * 100) if total else 0
        total_text = human_bytes(total) if total else "?"
        progress_text = (
            f"State: {pct}% | {human_bytes(downloaded)} / {total_text} | "
            f"{human_speed(speed)} | ETA {human_eta(eta)}"
        )
        self.lbl_state.setText(progress_text)

    def _on_status(self, line: str) -> None:
        self.lbl_state.setText(f"State: {line[:80]}")

    def _on_stderr(self, line: str) -> None:
        self._append_log(f"yt-dlp stderr: {line}")

    def _on_download_finished(self, ok: bool, message: str, output_path: str) -> None:
        queue_id = self._active_queue_id
        title = "Unknown"
        url = ""

        if queue_id and queue_id in self._queue_map:
            row = self._queue_map[queue_id]
            url = str(row.get("url", ""))
            metadata = row.get("metadata") or {}
            title = str(metadata.get("title") or "Unknown")
            row["status"] = "Done" if ok else "Failed"

            item = self._find_item_by_queue_id(queue_id)
            if item:
                item.setText(f"{row['status']} | {url}")

        self.lbl_state.setText("State: Idle")
        self.btn_pause.setText("Pause")
        self._paused = False

        self._append_log(message)
        friendly = self._friendly_error(message)
        if ok:
            self.statusBar().showMessage("Download completed")
        else:
            self.statusBar().showMessage(friendly)
            self._append_log(f"Friendly error: {friendly}")

        item = HistoryItem(
            created_at=dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            url=url,
            title=title,
            output_path=output_path,
            status="success" if ok else "failed",
            error="" if ok else friendly,
        )
        self._history_items = self._history_store.append(item)
        self._populate_history()

        self._active_queue_id = None

        if self._first_queued_item() is not None:
            self._start_download()

    def _cleanup_download_handles(self) -> None:
        self._download_thread = None
        self._download_worker = None

    def _find_item_by_queue_id(self, queue_id: int) -> QListWidgetItem | None:
        for i in range(self.queue_list.count()):
            item = self.queue_list.item(i)
            if item.data(Qt.UserRole) == queue_id:
                return item
        return None

    def _friendly_error(self, message: str) -> str:
        lowered = message.lower()
        if "unsupported url" in lowered:
            return "The URL is not supported by yt-dlp. Check the link and try again."
        if "http error 403" in lowered or "forbidden" in lowered:
            return "Access denied by the source site (HTTP 403). Try cookies or a different format."
        if "network" in lowered or "timed out" in lowered:
            return "Network problem while contacting the source. Check your connection and retry."
        if "not found" in lowered:
            return "Requested media was not found. The video may have been removed or is private."
        return message

    def _populate_history(self) -> None:
        self.history_table.setRowCount(len(self._history_items))
        for i, item in enumerate(self._history_items):
            self.history_table.setItem(i, 0, QTableWidgetItem(item.created_at))
            self.history_table.setItem(i, 1, QTableWidgetItem(item.title))
            self.history_table.setItem(i, 2, QTableWidgetItem(item.status))
            self.history_table.setItem(i, 3, QTableWidgetItem(item.output_path))
            self.history_table.setItem(i, 4, QTableWidgetItem(item.url))

    def _selected_history_item(self) -> HistoryItem | None:
        row = self.history_table.currentRow()
        if row < 0 or row >= len(self._history_items):
            return None
        return self._history_items[row]

    def _open_history_file_location(self) -> None:
        item = self._selected_history_item()
        if not item:
            return

        if not item.output_path:
            QMessageBox.information(self, "No Path", "No output path stored for this download.")
            return

        path = Path(item.output_path)
        target = path.parent if path.suffix else path
        if not target.exists():
            QMessageBox.warning(self, "Missing", "Saved file path does not exist anymore.")
            return

        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target.resolve())))

    def _redownload_history_item(self) -> None:
        item = self._selected_history_item()
        if not item:
            return

        self.url_input.setPlainText(item.url)
        self._add_urls_to_queue()

    def _delete_selected_history_item(self) -> None:
        row = self.history_table.currentRow()
        if row < 0 or row >= len(self._history_items):
            QMessageBox.information(self, "No Selection", "Select a history item to delete.")
            return

        selected = self._history_items[row]
        confirm = QMessageBox.question(
            self,
            "Delete History Item",
            f"Delete selected history entry?\n\nTitle: {selected.title}\nURL: {selected.url}",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if confirm != QMessageBox.Yes:
            return

        del self._history_items[row]
        self._history_store.save(self._history_items)
        self._populate_history()
        self._append_log("Deleted selected history item")

    def _clear_all_history(self) -> None:
        if not self._history_items:
            QMessageBox.information(self, "History Empty", "There are no history entries to clear.")
            return

        confirm = QMessageBox.question(
            self,
            "Clear All History",
            "Delete all history entries? This cannot be undone.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if confirm != QMessageBox.Yes:
            return

        self._history_items = []
        self._history_store.save(self._history_items)
        self._populate_history()
        self._append_log("Cleared all history items")

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasText():
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        if event.mimeData().hasText():
            dropped = event.mimeData().text().strip()
            if dropped:
                previous = self.url_input.toPlainText().strip()
                joined = f"{previous}\n{dropped}" if previous else dropped
                self.url_input.setPlainText(joined)
                self.statusBar().showMessage("URL dropped into input")
                event.acceptProposedAction()
                return
        super().dropEvent(event)

    def closeEvent(self, event: QCloseEvent) -> None:
        self._settings_store.save(
            {
                "download_dir": self.edit_output_dir.text().strip(),
                "naming_template": self.edit_template.text().strip(),
                "dark_mode": self.action_dark.isChecked(),
                "subtitles": self.chk_subtitles.isChecked(),
                "embed_thumbnail": self.chk_embed_thumb.isChecked(),
                "audio_format": self.audio_format.currentText(),
                "video_quality": str(self.video_quality.currentData() or "best"),
                "video_format": str(self.video_format.currentData() or "auto"),
            }
        )
        super().closeEvent(event)
