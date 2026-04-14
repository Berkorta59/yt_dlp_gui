from __future__ import annotations

import datetime as dt
import shutil
import subprocess
import threading
import urllib.request
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QCloseEvent, QDesktopServices, QDragEnterEvent, QDropEvent, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QMenu,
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
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from yt_dlp_gui.core.models import DownloadProgress, DownloadTask, HistoryItem
from yt_dlp_gui.core.settings import AppSettings
from yt_dlp_gui.downloader.download_worker import DownloadWorker
from yt_dlp_gui.downloader.yt_dlp_client import YtDlpClient, extract_formats
from yt_dlp_gui.i18n.translator import Translator
from yt_dlp_gui.utils.formatting import human_bytes, human_duration, human_eta, human_speed
from yt_dlp_gui.utils.history_store import HistoryStore


_DARK_STYLESHEET = """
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

_LIGHT_STYLESHEET = """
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


class MainWindow(QMainWindow):
    metadata_ready = Signal(str, object, str)

    def __init__(self) -> None:
        super().__init__()
        self.resize(1350, 860)
        self.setAcceptDrops(True)

        self._settings_store = AppSettings()
        self._settings = self._settings_store.load()
        self._history_store = HistoryStore(self._settings_store.config_dir)
        self._history_items = self._history_store.load()
        self._client = YtDlpClient()

        # i18n: initialize translator with saved language (or auto-detect)
        self._tr = Translator.instance()
        saved_lang = self._settings.get("language", "")
        if saved_lang:
            try:
                self._tr.set_language(str(saved_lang))
            except ValueError:
                pass
        self._tr.language_changed.connect(self._on_language_changed)

        self._queue_counter = 0
        self._queue_map: dict[int, dict[str, Any]] = {}
        self._active_queue_id: int | None = None

        self._download_thread: QThread | None = None
        self._download_worker: DownloadWorker | None = None
        self._paused = False
        self._tray_icon: QSystemTrayIcon | None = None
        self._tray_menu: QMenu | None = None
        self._closing_to_tray = False

        self._build_ui()
        self._load_initial_values()
        self._populate_history()
        self._update_toolbar_health()
        self._init_system_tray_notifications()
        self._apply_layout_direction()
        QTimer.singleShot(0, self._show_onboarding_if_needed)

        self.metadata_ready.connect(self._on_metadata_ready)

    def _build_ui(self) -> None:
        self._build_menu()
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
        self._retranslate_ui()

    def _build_menu(self) -> None:
        menubar = self.menuBar()
        self.help_menu = menubar.addMenu("")

        self.action_onboarding = QAction(self)
        self.action_onboarding.triggered.connect(self._open_onboarding)
        self.help_menu.addAction(self.action_onboarding)

    def _build_toolbar(self) -> None:
        toolbar = QToolBar("Main")
        toolbar.setMovable(False)
        self.addToolBar(toolbar)

        self.action_dark = QAction(self)
        self.action_dark.setCheckable(True)
        self.action_dark.toggled.connect(self._toggle_theme)
        toolbar.addAction(self.action_dark)

        self.action_settings = QAction(self)
        self.action_settings.triggered.connect(self._open_settings_dialog)
        toolbar.addAction(self.action_settings)

    def _build_left_panel(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)

        self.queue_box = QGroupBox()
        queue_layout = QVBoxLayout(self.queue_box)

        self.url_input = QPlainTextEdit()
        self.url_input.setMaximumHeight(90)

        controls_row = QHBoxLayout()
        self.btn_add_queue = QPushButton()
        self.btn_add_queue.clicked.connect(self._add_urls_to_queue)
        self.btn_remove_queue = QPushButton()
        self.btn_remove_queue.clicked.connect(self._remove_selected_queue_item)
        controls_row.addWidget(self.btn_add_queue)
        controls_row.addWidget(self.btn_remove_queue)

        self.queue_list = QListWidget()
        self.queue_list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.queue_list.currentItemChanged.connect(self._queue_selection_changed)

        queue_layout.addWidget(self.url_input)
        queue_layout.addLayout(controls_row)
        queue_layout.addWidget(self.queue_list)

        self.format_box = QGroupBox()
        format_layout = QVBoxLayout(self.format_box)

        self.radio_best = QRadioButton()
        self.radio_audio = QRadioButton()
        self.radio_custom = QRadioButton()
        self.radio_best.setChecked(True)

        group = QButtonGroup(self)
        group.addButton(self.radio_best)
        group.addButton(self.radio_audio)
        group.addButton(self.radio_custom)

        self.audio_format = QComboBox()
        self.audio_format.addItems(["mp3", "m4a", "opus", "wav"])

        self.video_quality = QComboBox()
        self.video_quality.addItem("", "best")
        self.video_quality.addItem("2160p (4K)", "2160")
        self.video_quality.addItem("1440p", "1440")
        self.video_quality.addItem("1080p", "1080")
        self.video_quality.addItem("720p", "720")
        self.video_quality.addItem("480p", "480")
        self.video_quality.addItem("360p", "360")

        self.video_format = QComboBox()
        self.video_format.addItem("", "auto")
        self.video_format.addItem("MP4", "mp4")
        self.video_format.addItem("WEBM", "webm")
        self.video_format.addItem("MKV", "mkv")

        self.formats_table = QTableWidget(0, 6)
        self.formats_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.formats_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.formats_table.setSelectionMode(QTableWidget.SingleSelection)

        self.lbl_video_quality = QLabel()
        self.lbl_video_format = QLabel()
        self.lbl_audio_format = QLabel()

        format_layout.addWidget(self.radio_best)
        format_layout.addWidget(self.lbl_video_quality)
        format_layout.addWidget(self.video_quality)
        format_layout.addWidget(self.lbl_video_format)
        format_layout.addWidget(self.video_format)
        format_layout.addWidget(self.radio_audio)
        format_layout.addWidget(self.lbl_audio_format)
        format_layout.addWidget(self.audio_format)
        format_layout.addWidget(self.radio_custom)
        format_layout.addWidget(self.formats_table)

        self.download_box = QGroupBox()
        download_layout = QVBoxLayout(self.download_box)

        row1 = QHBoxLayout()
        self.btn_start = QPushButton()
        self.btn_start.clicked.connect(self._start_download)
        self.btn_pause = QPushButton()
        self.btn_pause.clicked.connect(self._pause_or_resume_download)
        self.btn_cancel = QPushButton()
        self.btn_cancel.clicked.connect(self._cancel_download)
        row1.addWidget(self.btn_start)
        row1.addWidget(self.btn_pause)
        row1.addWidget(self.btn_cancel)

        self.lbl_state = QLabel()
        self.lbl_state.setWordWrap(True)

        download_layout.addLayout(row1)
        download_layout.addWidget(self.lbl_state)

        layout.addWidget(self.queue_box)
        layout.addWidget(self.format_box)
        layout.addWidget(self.download_box)

        return panel

    def _build_right_panel(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)

        self.metadata_box = QGroupBox()
        metadata_layout = QVBoxLayout(self.metadata_box)

        self.btn_fetch_meta = QPushButton()
        self.btn_fetch_meta.clicked.connect(self._load_metadata_for_selected)

        meta_form = QFormLayout()
        self.lbl_title = QLabel("-")
        self.lbl_duration = QLabel("-")
        self.lbl_uploader = QLabel("-")
        self.lbl_thumb = QLabel("-")
        self.thumb_preview = QLabel()
        self.thumb_preview.setFixedHeight(170)
        self.thumb_preview.setAlignment(Qt.AlignCenter)

        self.meta_row_title = QLabel()
        self.meta_row_duration = QLabel()
        self.meta_row_uploader = QLabel()
        self.meta_row_thumb_url = QLabel()

        meta_form.addRow(self.meta_row_title, self.lbl_title)
        meta_form.addRow(self.meta_row_duration, self.lbl_duration)
        meta_form.addRow(self.meta_row_uploader, self.lbl_uploader)
        meta_form.addRow(self.meta_row_thumb_url, self.lbl_thumb)

        metadata_layout.addWidget(self.btn_fetch_meta)
        metadata_layout.addLayout(meta_form)
        metadata_layout.addWidget(self.thumb_preview)

        self.output_box = QGroupBox()
        output_layout = QFormLayout(self.output_box)

        dir_row = QWidget()
        dir_layout = QHBoxLayout(dir_row)
        dir_layout.setContentsMargins(0, 0, 0, 0)
        self.edit_output_dir = QLineEdit()
        self.btn_browse_dir = QPushButton()
        self.btn_browse_dir.clicked.connect(self._choose_output_dir)
        dir_layout.addWidget(self.edit_output_dir)
        dir_layout.addWidget(self.btn_browse_dir)

        self.edit_template = QLineEdit()
        self.chk_subtitles = QCheckBox()
        self.chk_embed_thumb = QCheckBox()

        self.out_row_dir = QLabel()
        self.out_row_template = QLabel()

        output_layout.addRow(self.out_row_dir, dir_row)
        output_layout.addRow(self.out_row_template, self.edit_template)
        output_layout.addRow(self.chk_subtitles)
        output_layout.addRow(self.chk_embed_thumb)

        self.tabs = QTabWidget()
        history_tab = QWidget()
        history_layout = QVBoxLayout(history_tab)

        self.history_table = QTableWidget(0, 5)
        self.history_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.history_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.history_table.setSelectionMode(QTableWidget.SingleSelection)

        history_buttons = QHBoxLayout()
        self.btn_open_location = QPushButton()
        self.btn_open_location.clicked.connect(self._open_history_file_location)
        self.btn_redownload = QPushButton()
        self.btn_redownload.clicked.connect(self._redownload_history_item)
        self.btn_delete_history = QPushButton()
        self.btn_delete_history.clicked.connect(self._delete_selected_history_item)
        self.btn_clear_history = QPushButton()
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

        self._history_tab_widget = history_tab
        self._logs_tab_widget = logs_tab

        self.tabs.addTab(history_tab, "")
        self.tabs.addTab(logs_tab, "")

        layout.addWidget(self.metadata_box)
        layout.addWidget(self.output_box)
        layout.addWidget(self.tabs)

        return panel

    # ------------------------------------------------------------------
    # i18n helpers
    # ------------------------------------------------------------------
    def _retranslate_ui(self) -> None:
        """Apply translated strings to every labelled widget."""
        t = self._tr.t
        self.setWindowTitle(t("app_title"))
        self.statusBar().showMessage(t("ready"))

        self.action_dark.setText(t("dark_mode"))
        self.action_settings.setText(t("settings"))
        self.help_menu.setTitle(t("menu_help"))
        self.action_onboarding.setText(t("onboarding_guide"))

        # Left panel
        self.queue_box.setTitle(t("queue"))
        self.url_input.setPlaceholderText(t("url_placeholder"))
        self.btn_add_queue.setText(t("add_to_queue"))
        self.btn_remove_queue.setText(t("remove_selected"))

        self.format_box.setTitle(t("format_selection"))
        self.radio_best.setText(t("best_quality"))
        self.radio_audio.setText(t("audio_only"))
        self.radio_custom.setText(t("custom_format"))
        self.lbl_video_quality.setText(t("video_quality"))
        self.lbl_video_format.setText(t("video_format"))
        self.lbl_audio_format.setText(t("audio_format"))

        # Update the "best available" combo entry (index 0)
        self.video_quality.setItemText(0, t("best_available"))

        self.formats_table.setHorizontalHeaderLabels([
            t("fmt_id"), t("fmt_resolution"), t("fmt_ext"),
            t("fmt_vcodec"), t("fmt_acodec"), t("fmt_size"),
        ])

        self.download_box.setTitle(t("download_controls"))
        self.btn_start.setText(t("start"))
        self.btn_cancel.setText(t("cancel"))
        if self._paused:
            self.btn_pause.setText(t("resume"))
        else:
            self.btn_pause.setText(t("pause"))
        if self._download_thread is None and self._active_queue_id is None:
            self.lbl_state.setText(t("state_idle"))

        # Right panel – metadata
        self.metadata_box.setTitle(t("video_metadata"))
        self.btn_fetch_meta.setText(t("load_metadata"))
        self.meta_row_title.setText(t("title"))
        self.meta_row_duration.setText(t("duration"))
        self.meta_row_uploader.setText(t("uploader"))
        self.meta_row_thumb_url.setText(t("thumbnail_url"))
        if self.thumb_preview.pixmap() is None or self.thumb_preview.pixmap().isNull():
            self.thumb_preview.setText(t("no_thumbnail"))

        # Right panel – output settings
        self.output_box.setTitle(t("output_settings"))
        self.out_row_dir.setText(t("download_directory"))
        self.out_row_template.setText(t("file_naming_template"))
        self.btn_browse_dir.setText(t("browse"))
        self.chk_subtitles.setText(t("download_subtitles"))
        self.chk_embed_thumb.setText(t("embed_thumbnail"))

        # Tabs
        self.tabs.setTabText(0, t("history_tab"))
        self.tabs.setTabText(1, t("logs_tab"))

        # History table headers
        self.history_table.setHorizontalHeaderLabels([
            t("col_date"), t("col_title"), t("col_status"),
            t("col_path"), t("col_url"),
        ])

        # History buttons
        self.btn_open_location.setText(t("open_file_location"))
        self.btn_redownload.setText(t("redownload_selected"))
        self.btn_delete_history.setText(t("delete_selected"))
        self.btn_clear_history.setText(t("clear_all_history"))

    def _apply_layout_direction(self) -> None:
        """Switch the whole window between LTR and RTL layout."""
        from PySide6.QtCore import Qt as _Qt
        if self._tr.is_rtl:
            self.setLayoutDirection(_Qt.RightToLeft)
        else:
            self.setLayoutDirection(_Qt.LeftToRight)

    def _on_language_changed(self) -> None:
        self._apply_layout_direction()
        self._retranslate_ui()
        if self._tray_icon:
            self._tray_icon.setToolTip(self._tr.t("app_title"))

    def _init_system_tray_notifications(self) -> None:
        app = QApplication.instance()
        if app is None:
            return

        app_icon = app.windowIcon()
        if app_icon.isNull():
            return

        self._tray_icon = QSystemTrayIcon(app_icon, self)
        self._tray_icon.setToolTip(self._tr.t("app_title"))
        self._tray_icon.activated.connect(self._on_tray_icon_activated)
        self._setup_tray_menu()
        self._tray_icon.show()

    def _setup_tray_menu(self) -> None:
        if self._tray_icon is None:
            return

        self._tray_menu = QMenu(self)
        open_action = self._tray_menu.addAction(self._tr.t("app_title"))
        open_action.triggered.connect(self._show_from_tray)

        close_action = self._tray_menu.addAction(self._tr.t("close"))
        close_action.triggered.connect(self._quit_from_tray)

        self._tray_icon.setContextMenu(self._tray_menu)

    def _on_tray_icon_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick, QSystemTrayIcon.MiddleClick):
            self._show_from_tray()

    def _show_from_tray(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _quit_from_tray(self) -> None:
        self._closing_to_tray = True
        if self._tray_icon:
            self._tray_icon.hide()

        app = QApplication.instance()
        if app is not None:
            app.quit()
            return

        self.close()

    def _show_download_completed_notification(self) -> None:
        title = self._tr.t("app_title")
        message = self._tr.t("download_completed")

        if shutil.which("notify-send"):
            cmd = ["notify-send", "-a", "yt-dlp GUI", title, message]
            try:
                result = subprocess.run(cmd, check=False, capture_output=True, text=True)
                if result.returncode == 0:
                    return
            except Exception:
                pass

        if self._tray_icon and QSystemTrayIcon.supportsMessages():
            self._tray_icon.showMessage(title, message, QSystemTrayIcon.Information, 4000)
            return

        QMessageBox.information(self, title, message)

    def _open_settings_dialog(self) -> None:
        dlg = SettingsDialog(self._tr, self._client, self)
        dlg.exec()

    def _show_onboarding_if_needed(self) -> None:
        if bool(self._settings.get("onboarding_completed", False)):
            return
        self._open_onboarding()
        self._settings["onboarding_completed"] = True
        self._settings_store.save(self._settings)

    def _open_onboarding(self) -> None:
        dlg = OnboardingDialog(self._tr, self)
        dlg.exec()

    # ------------------------------------------------------------------
    def _load_initial_values(self) -> None:
        self.edit_output_dir.setText(self._settings.get("download_dir", str(Path.home() / "Downloads")))
        self.edit_template.setText(self._settings.get("naming_template", "%(title)s.%(ext)s"))
        self.chk_subtitles.setChecked(bool(self._settings.get("subtitles", False)))
        self.chk_embed_thumb.setChecked(bool(self._settings.get("embed_thumbnail", False)))
        self._set_combo_index_by_text(self.audio_format, self._settings.get("audio_format", "mp3"))
        self._set_combo_index_by_data(self.video_quality, str(self._settings.get("video_quality", "best")))
        self._set_combo_index_by_data(self.video_format, str(self._settings.get("video_format", "auto")))

        dark_mode = bool(self._settings.get("dark_mode", True))
        self.action_dark.blockSignals(True)
        self.action_dark.setChecked(dark_mode)
        self.action_dark.blockSignals(False)
        self._toggle_theme(dark_mode)

    def _update_toolbar_health(self) -> None:
        ok, details = self._client.check_available()
        if ok:
            self.statusBar().showMessage(self._tr.t("yt_dlp_detected", details=details))
        else:
            self.statusBar().showMessage(self._tr.t("yt_dlp_not_found"))
            self._append_log(f"ERROR: Could not locate yt-dlp: {details}")

    def _toggle_theme(self, dark_mode: bool) -> None:
        self.setStyleSheet(_DARK_STYLESHEET if dark_mode else _LIGHT_STYLESHEET)

    def _set_combo_index_by_text(self, combo: QComboBox, text: object) -> None:
        index = combo.findText(str(text))
        if index >= 0:
            combo.setCurrentIndex(index)

    def _set_combo_index_by_data(self, combo: QComboBox, data: object) -> None:
        index = combo.findData(data)
        if index >= 0:
            combo.setCurrentIndex(index)

    def _append_log(self, message: str) -> None:
        timestamp = dt.datetime.now().strftime("%H:%M:%S")
        self.log_output.append(f"[{timestamp}] {message}")

    def _add_urls_to_queue(self) -> None:
        urls = [line.strip() for line in self.url_input.toPlainText().splitlines() if line.strip()]
        if not urls:
            QMessageBox.information(self, self._tr.t("no_urls"), self._tr.t("no_urls_msg"))
            return

        for url in urls:
            self._queue_counter += 1
            queue_id = self._queue_counter
            self._queue_map[queue_id] = {"url": url, "status": "Queued", "metadata": None}

            item = QListWidgetItem(self._tr.t("queued_label", url=url))
            item.setData(Qt.UserRole, queue_id)
            self.queue_list.addItem(item)

        self.url_input.clear()
        self._append_log(self._tr.t("added_urls", count=len(urls)))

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
            QMessageBox.information(self, self._tr.t("no_selection"), self._tr.t("no_selection_queue"))
            return

        queue_id = item.data(Qt.UserRole)
        row = self._queue_map.get(queue_id)
        if not row:
            return

        url = str(row["url"])
        self._append_log(self._tr.t("fetching_metadata", url=url))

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
            QMessageBox.warning(self, self._tr.t("metadata_error"), message)
            return

        meta = metadata if isinstance(metadata, dict) else {}
        for queue_id, row in self._queue_map.items():
            if row.get("url") == url:
                row["metadata"] = meta
                break

        self._render_metadata(meta)
        self._populate_formats(meta)
        self._append_log(self._tr.t("metadata_loaded"))

    def _render_metadata(self, metadata: dict[str, Any]) -> None:
        title = metadata.get("title") or self._tr.t("unknown")
        uploader = metadata.get("uploader") or self._tr.t("unknown")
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
        self.thumb_preview.setText(self._tr.t("thumbnail_unavailable"))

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
        chosen = QFileDialog.getExistingDirectory(self, self._tr.t("select_dir"), current)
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
            QMessageBox.information(self, self._tr.t("download_running"), self._tr.t("download_running_msg"))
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
            QMessageBox.information(self, self._tr.t("queue_empty"), self._tr.t("queue_empty_msg"))
            return

        queue_id, row, item = candidate
        custom_format = self._selected_custom_format()
        mode = self._current_format_mode()
        if mode == "custom" and not custom_format:
            QMessageBox.warning(self, self._tr.t("custom_format_title"), self._tr.t("custom_format_msg"))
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
        item.setText(self._tr.t("downloading_label", url=row["url"]))

        self._download_thread.start()

    def _pause_or_resume_download(self) -> None:
        if not self._download_worker:
            return
        if not self._paused:
            self._download_worker.pause()
            self.btn_pause.setText(self._tr.t("resume"))
            self._paused = True
        else:
            self._download_worker.resume()
            self.btn_pause.setText(self._tr.t("pause"))
            self._paused = False

    def _cancel_download(self) -> None:
        if self._download_worker:
            self._download_worker.cancel()
            self._append_log(self._tr.t("cancellation_requested"))

    def _on_download_started(self, url: str) -> None:
        self.lbl_state.setText(self._tr.t("state_starting", url=url))
        self.statusBar().showMessage(self._tr.t("downloading", url=url))
        self._append_log(self._tr.t("started_download", url=url))

    def _on_progress(self, progress: object) -> None:
        if not isinstance(progress, DownloadProgress):
            return

        downloaded = progress.downloaded_bytes
        total = progress.total_bytes
        speed = progress.speed_bytes_per_sec
        eta = progress.eta_seconds

        pct = int((downloaded / total) * 100) if total else 0
        total_text = human_bytes(total) if total else "?"
        progress_text = self._tr.t(
            "state_progress",
            pct=pct,
            downloaded=human_bytes(downloaded),
            total=total_text,
            speed=human_speed(speed),
            eta=human_eta(eta),
        )
        self.lbl_state.setText(progress_text)

    def _on_status(self, line: str) -> None:
        self.lbl_state.setText(self._tr.t("state_label", text=line[:80]))

    def _on_stderr(self, line: str) -> None:
        self._append_log(self._tr.t("yt_dlp_stderr", line=line))

    def _on_download_finished(self, ok: bool, message: str, output_path: str) -> None:
        queue_id = self._active_queue_id
        title = self._tr.t("unknown")
        url = ""

        if queue_id and queue_id in self._queue_map:
            row = self._queue_map[queue_id]
            url = str(row.get("url", ""))
            metadata = row.get("metadata") or {}
            title = str(metadata.get("title") or self._tr.t("unknown"))
            row["status"] = "Done" if ok else "Failed"

            item = self._find_item_by_queue_id(queue_id)
            if item:
                label_key = "done_label" if ok else "failed_label"
                item.setText(self._tr.t(label_key, url=url))

        self.lbl_state.setText(self._tr.t("state_idle"))
        self.btn_pause.setText(self._tr.t("pause"))
        self._paused = False

        self._append_log(message)
        friendly = self._friendly_error(message)
        if ok:
            self.statusBar().showMessage(self._tr.t("download_completed"))
            self._show_download_completed_notification()
        else:
            self.statusBar().showMessage(friendly)
            self._append_log(self._tr.t("friendly_error", msg=friendly))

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
            return self._tr.t("err_unsupported_url")
        if "http error 403" in lowered or "forbidden" in lowered:
            return self._tr.t("err_forbidden")
        if "network" in lowered or "timed out" in lowered:
            return self._tr.t("err_network")
        if "not found" in lowered:
            return self._tr.t("err_not_found")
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
            QMessageBox.information(self, self._tr.t("no_path"), self._tr.t("no_path_msg"))
            return

        path = Path(item.output_path)
        target = path.parent if path.suffix else path
        if not target.exists():
            QMessageBox.warning(self, self._tr.t("missing"), self._tr.t("missing_path_msg"))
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
            QMessageBox.information(self, self._tr.t("no_selection"), self._tr.t("no_select_delete"))
            return

        selected = self._history_items[row]
        confirm = QMessageBox.question(
            self,
            self._tr.t("delete_history_title"),
            self._tr.t("delete_history_msg", title=selected.title, url=selected.url),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if confirm != QMessageBox.Yes:
            return

        del self._history_items[row]
        self._history_store.save(self._history_items)
        self._populate_history()
        self._append_log(self._tr.t("deleted_history"))

    def _clear_all_history(self) -> None:
        if not self._history_items:
            QMessageBox.information(self, self._tr.t("history_empty"), self._tr.t("history_empty_msg"))
            return

        confirm = QMessageBox.question(
            self,
            self._tr.t("clear_history_title"),
            self._tr.t("clear_history_msg"),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if confirm != QMessageBox.Yes:
            return

        self._history_items = []
        self._history_store.save(self._history_items)
        self._populate_history()
        self._append_log(self._tr.t("cleared_history"))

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
                self.statusBar().showMessage(self._tr.t("url_dropped"))
                event.acceptProposedAction()
                return
        super().dropEvent(event)

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._tray_icon and self._tray_icon.isVisible() and not self._closing_to_tray:
            self.hide()
            event.ignore()
            return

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
                "language": self._tr.current_language,
                "onboarding_completed": True,
            }
        )
        super().closeEvent(event)


class OnboardingDialog(QDialog):
    def __init__(self, translator: Translator, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._tr = translator
        self._build_ui()
        self._tr.language_changed.connect(self._retranslate)
        self._retranslate()

    def _build_ui(self) -> None:
        self.setModal(True)
        self.setMinimumWidth(540)

        root = QVBoxLayout(self)

        self._intro_label = QLabel()
        self._intro_label.setWordWrap(True)
        root.addWidget(self._intro_label)

        self._step_labels: list[QLabel] = []
        for _ in range(4):
            label = QLabel()
            label.setWordWrap(True)
            root.addWidget(label)
            self._step_labels.append(label)

        btn_box = QDialogButtonBox(QDialogButtonBox.Ok)
        self._btn_ok = btn_box.button(QDialogButtonBox.Ok)
        btn_box.accepted.connect(self.accept)
        root.addWidget(btn_box)

    def _retranslate(self) -> None:
        self.setWindowTitle(self._tr.t("onboarding_title"))
        self._intro_label.setText(self._tr.t("onboarding_intro"))
        self._step_labels[0].setText(self._tr.t("onboarding_step_1"))
        self._step_labels[1].setText(self._tr.t("onboarding_step_2"))
        self._step_labels[2].setText(self._tr.t("onboarding_step_3"))
        self._step_labels[3].setText(self._tr.t("onboarding_step_4"))
        self._btn_ok.setText(self._tr.t("close"))


class SettingsDialog(QDialog):
    """Modal dialog for changing the interface language (and any future global
    settings). Language changes take effect immediately without restart."""

    yt_status_ready = Signal(object)
    yt_action_finished = Signal(object)

    def __init__(self, translator: Translator, client: YtDlpClient, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._tr = translator
        self._client = client
        self._build_ui()
        self._tr.language_changed.connect(self._retranslate)
        self.yt_status_ready.connect(self._on_yt_status_ready)
        self.yt_action_finished.connect(self._on_yt_action_finished)
        self._retranslate()
        self._refresh_yt_status()

    def _build_ui(self) -> None:
        self.setMinimumWidth(340)

        form = QFormLayout()

        self._lang_label = QLabel()
        self._lang_combo = QComboBox()
        langs = Translator.available_languages()
        for code, name in langs.items():
            self._lang_combo.addItem(name, code)

        # Pre-select current language
        idx = self._lang_combo.findData(self._tr.current_language)
        if idx >= 0:
            self._lang_combo.setCurrentIndex(idx)

        form.addRow(self._lang_label, self._lang_combo)

        self._yt_group = QGroupBox()
        yt_layout = QVBoxLayout(self._yt_group)
        yt_form = QFormLayout()

        self._yt_status_label = QLabel("-")
        self._yt_version_label = QLabel("-")
        self._yt_update_label = QLabel("-")
        self._yt_manager_label = QLabel("-")

        self._yt_status_row = QLabel()
        self._yt_version_row = QLabel()
        self._yt_update_row = QLabel()
        self._yt_manager_row = QLabel()

        yt_form.addRow(self._yt_status_row, self._yt_status_label)
        yt_form.addRow(self._yt_version_row, self._yt_version_label)
        yt_form.addRow(self._yt_update_row, self._yt_update_label)
        yt_form.addRow(self._yt_manager_row, self._yt_manager_label)

        yt_buttons = QHBoxLayout()
        self._btn_install = QPushButton()
        self._btn_update = QPushButton()
        self._btn_recheck = QPushButton()
        self._btn_install.clicked.connect(self._install_yt_dlp)
        self._btn_update.clicked.connect(self._update_yt_dlp)
        self._btn_recheck.clicked.connect(self._refresh_yt_status)
        yt_buttons.addWidget(self._btn_install)
        yt_buttons.addWidget(self._btn_update)
        yt_buttons.addWidget(self._btn_recheck)

        self._yt_log = QTextEdit()
        self._yt_log.setReadOnly(True)
        self._yt_log.setMinimumHeight(120)

        yt_layout.addLayout(yt_form)
        yt_layout.addLayout(yt_buttons)
        yt_layout.addWidget(self._yt_log)

        btn_box = QDialogButtonBox()
        self._btn_apply = btn_box.addButton("", QDialogButtonBox.ApplyRole)
        self._btn_close = btn_box.addButton("", QDialogButtonBox.RejectRole)

        self._btn_apply.clicked.connect(self._apply_language)
        self._btn_close.clicked.connect(self.reject)

        root = QVBoxLayout(self)
        root.addLayout(form)
        root.addWidget(self._yt_group)
        root.addWidget(btn_box)

    def _apply_language(self) -> None:
        code = self._lang_combo.currentData()
        if code:
            self._tr.set_language(code)
            # Update dialog direction immediately
            from PySide6.QtCore import Qt as _Qt
            if self._tr.is_rtl:
                self.setLayoutDirection(_Qt.RightToLeft)
            else:
                self.setLayoutDirection(_Qt.LeftToRight)

    def _retranslate(self) -> None:
        self.setWindowTitle(self._tr.t("settings_title"))
        self._lang_label.setText(self._tr.t("lang_label"))
        self._btn_apply.setText(self._tr.t("apply"))
        self._btn_close.setText(self._tr.t("close"))
        self._yt_group.setTitle(self._tr.t("yt_group_title"))
        self._yt_status_row.setText(self._tr.t("yt_status_row"))
        self._yt_version_row.setText(self._tr.t("yt_version_row"))
        self._yt_update_row.setText(self._tr.t("yt_update_row"))
        self._yt_manager_row.setText(self._tr.t("yt_manager_row"))
        self._btn_install.setText(self._tr.t("yt_btn_install"))
        self._btn_update.setText(self._tr.t("yt_btn_update"))
        self._btn_recheck.setText(self._tr.t("yt_btn_recheck"))

    def _append_yt_log(self, text: str) -> None:
        timestamp = dt.datetime.now().strftime("%H:%M:%S")
        self._yt_log.append(f"[{timestamp}] {text}")

    def _set_yt_action_buttons_enabled(self, enabled: bool) -> None:
        self._btn_install.setEnabled(enabled)
        self._btn_update.setEnabled(enabled)
        self._btn_recheck.setEnabled(enabled)

    def _refresh_yt_status(self) -> None:
        self._set_yt_action_buttons_enabled(False)
        self._yt_status_label.setText(self._tr.t("yt_checking"))

        def _worker() -> None:
            state = self._client.detect_system_state()
            update_info = self._client.check_updates() if state.installed else None
            self.yt_status_ready.emit((state, update_info))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_yt_status_ready(self, payload: object) -> None:
        if not isinstance(payload, tuple) or len(payload) != 2:
            self._set_yt_action_buttons_enabled(True)
            return

        state, update_info = payload
        if not hasattr(state, "installed"):
            self._set_yt_action_buttons_enabled(True)
            return

        manager = getattr(state, "package_manager", "pip")
        distro = getattr(state, "distro", self._tr.t("unknown"))
        self._yt_manager_label.setText(f"{manager} ({distro})")

        if state.installed:
            self._yt_status_label.setText(self._tr.t("yt_installed"))
            self._yt_version_label.setText(state.version.strip() or "-")
            self._btn_install.setEnabled(False)
            self._btn_update.setEnabled(True)

            if update_info is None:
                self._yt_update_label.setText("-")
            elif getattr(update_info, "connection_error", False):
                self._yt_update_label.setText(self._tr.t("yt_connection_error"))
            elif getattr(update_info, "update_available", False):
                self._yt_update_label.setText(self._tr.t("yt_update_available"))
            else:
                self._yt_update_label.setText(self._tr.t("yt_up_to_date"))
        else:
            self._yt_status_label.setText(self._tr.t("yt_not_installed"))
            self._yt_version_label.setText("-")
            self._yt_update_label.setText("-")
            self._btn_install.setEnabled(True)
            self._btn_update.setEnabled(False)

        self._btn_recheck.setEnabled(True)

    def _run_yt_action(self, action: str, sudo_password: str | None = None) -> None:
        if action == "install":
            self._append_yt_log(self._tr.t("yt_log_installing"))
        else:
            self._append_yt_log(self._tr.t("yt_log_updating"))

        self._set_yt_action_buttons_enabled(False)

        def _worker() -> None:
            if action == "install":
                result = self._client.install(sudo_password=sudo_password)
            else:
                result = self._client.update(sudo_password=sudo_password)
            self.yt_action_finished.emit((action, result))

        threading.Thread(target=_worker, daemon=True).start()

    def _install_yt_dlp(self) -> None:
        self._run_yt_action("install")

    def _update_yt_dlp(self) -> None:
        self._run_yt_action("update")

    def _prompt_sudo_password(self) -> str | None:
        password, ok = QInputDialog.getText(
            self,
            self._tr.t("auth_required_title"),
            self._tr.t("auth_required_msg"),
            QLineEdit.Password,
        )
        if not ok or not password:
            return None
        return password

    def _on_yt_action_finished(self, payload: object) -> None:
        if not isinstance(payload, tuple) or len(payload) != 2:
            self._set_yt_action_buttons_enabled(True)
            return

        action, result = payload
        if hasattr(result, "log_lines"):
            for line in result.log_lines:
                self._append_yt_log(str(line))

        if not hasattr(result, "success"):
            self._append_yt_log(self._tr.t("yt_log_failed"))
            self._set_yt_action_buttons_enabled(True)
            return

        if result.success:
            self._append_yt_log(self._tr.t("yt_log_success"))
            self._refresh_yt_status()
            return

        if getattr(result, "needs_permission", False):
            self._append_yt_log(self._tr.t("yt_log_permission_required"))
            password = self._prompt_sudo_password()
            if password is None:
                self._append_yt_log(self._tr.t("yt_log_cancelled"))
                self._refresh_yt_status()
                return
            self._append_yt_log(self._tr.t("yt_log_authenticating"))
            self._run_yt_action(action, sudo_password=password)
            return

        if getattr(result, "connection_error", False):
            self._append_yt_log(self._tr.t("yt_connection_error"))
        else:
            all_logs = "\n".join(getattr(result, "log_lines", []))
            if "No such file" in all_logs or "not found" in all_logs.lower():
                self._append_yt_log(self._tr.t("yt_log_command_missing"))
            self._append_yt_log(self._tr.t("yt_log_failed"))

        self._refresh_yt_status()
