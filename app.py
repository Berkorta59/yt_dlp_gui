import sys
from pathlib import Path

# When started as "python app.py" from inside this folder, prioritize the local
# package path so imports resolve to workspace files instead of an installed copy.
if __package__ in (None, ""):
    package_root = Path(__file__).resolve().parent
    parent_dir = package_root.parent
    if str(parent_dir) not in sys.path:
        sys.path.insert(0, str(parent_dir))

from PySide6.QtWidgets import QApplication

from yt_dlp_gui.i18n.translator import Translator
from yt_dlp_gui.ui.main_window import MainWindow


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("yt-dlp GUI")

    # Ensure the singleton translator is created (auto-detects system locale)
    Translator.instance()

    window = MainWindow()
    window.show()
    return app.exec()
