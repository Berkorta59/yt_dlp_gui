from __future__ import annotations

import locale
from typing import Callable

from PySide6.QtCore import QObject, Signal

from yt_dlp_gui.i18n.translations import LANGUAGE_NAMES, RTL_LANGUAGES, TRANSLATIONS


class Translator(QObject):
    """Singleton-style translator that emits ``language_changed`` whenever the
    active locale is switched so that widgets can refresh their labels."""

    language_changed = Signal()

    _instance: Translator | None = None

    # ------------------------------------------------------------------
    # Singleton access
    # ------------------------------------------------------------------
    @classmethod
    def instance(cls) -> "Translator":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    # ------------------------------------------------------------------
    def __init__(self) -> None:
        super().__init__()
        self._lang: str = self._detect_system_language()
        self._listeners: list[Callable[[], None]] = []

    # ------------------------------------------------------------------
    # Language detection
    # ------------------------------------------------------------------
    @staticmethod
    def _normalize_language_code(lang: str) -> str:
        code = (lang or "").strip().replace("-", "_")
        if not code:
            return "en"

        # Keep canonical casing for region suffixes, e.g. pt_BR.
        if "_" in code:
            base, region = code.split("_", 1)
            code = f"{base.lower()}_{region.upper()}"
        else:
            code = code.lower()

        compatibility_map = {
            "zh": "zh_CN",
            "es": "es_ES",
            "pt": "pt_BR",
        }

        if code in TRANSLATIONS:
            return code

        mapped = compatibility_map.get(code)
        if mapped and mapped in TRANSLATIONS:
            return mapped

        if "_" in code:
            base = code.split("_", 1)[0]
            mapped_base = compatibility_map.get(base, "")
            if mapped_base and mapped_base in TRANSLATIONS:
                return mapped_base
            if base in TRANSLATIONS:
                return base

        return "en"

    @staticmethod
    def _detect_system_language() -> str:
        """Return the best-matching supported language code for the current
        system locale, falling back to English."""
        try:
            loc, _ = locale.getlocale()
            if loc:
                return Translator._normalize_language_code(loc)
        except Exception:
            pass

        try:
            loc = locale.getdefaultlocale()[0]
            if loc:
                return Translator._normalize_language_code(loc)
        except Exception:
            pass

        return "en"

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    @property
    def current_language(self) -> str:
        return self._lang

    @property
    def is_rtl(self) -> bool:
        return self._lang in RTL_LANGUAGES

    def set_language(self, lang: str) -> None:
        """Switch to *lang* and notify all listeners."""
        normalized = self._normalize_language_code(lang)
        if normalized not in TRANSLATIONS:
            raise ValueError(f"Unsupported language: {lang!r}")
        if normalized == self._lang:
            return
        self._lang = normalized
        self.language_changed.emit()

    def t(self, key: str, **kwargs: object) -> str:
        """Return the translated string for *key*, with optional format args.

        Falls back to English if the key is missing in the active language.
        """
        table = TRANSLATIONS.get(self._lang, {})
        text = table.get(key) or TRANSLATIONS["en"].get(key, key)
        if kwargs:
            try:
                return text.format(**kwargs)
            except (KeyError, IndexError):
                return text
        return text

    @staticmethod
    def available_languages() -> dict[str, str]:
        """Return ``{code: display_name}`` for all supported languages."""
        return dict(LANGUAGE_NAMES)
