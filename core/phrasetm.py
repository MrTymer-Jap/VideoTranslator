"""Offline phrase translation memory built from Tatoeba (CC BY 2.0 FR).

Files: dict/phrases_<lang>_ru.json.gz  (normalized source sentence -> Russian).
Used for exact matches before online MT: human-verified, fast and network-free.
"""

from __future__ import annotations

import gzip
import json
import re
import threading
from pathlib import Path
from typing import Dict

_PUNCT_RE = re.compile(r"[^\w\s]+", re.UNICODE)


def normalize(text: str) -> str:
    return " ".join(_PUNCT_RE.sub(" ", text.lower()).split())


class PhraseTM:
    """Lazy, thread-safe loader for per-language phrase pairs."""

    def __init__(self, dict_dir: str | Path | None = None) -> None:
        self.dict_dir = (
            Path(dict_dir)
            if dict_dir is not None
            else Path(__file__).resolve().parent.parent / "dict"
        )
        self._cache: Dict[str, Dict[str, str]] = {}
        self._lock = threading.Lock()

    def _load(self, lang: str) -> Dict[str, str]:
        if lang in self._cache:
            return self._cache[lang]
        with self._lock:
            if lang in self._cache:
                return self._cache[lang]
            path = self.dict_dir / f"phrases_{lang}_ru.json.gz"
            data: Dict[str, str] = {}
            if path.exists():
                try:
                    with gzip.open(path, "rt", encoding="utf-8") as handle:
                        data = json.load(handle)
                except (OSError, ValueError, UnicodeError):
                    data = {}
            self._cache[lang] = data
            return data

    def size(self, lang: str) -> int:
        return len(self._load(lang))

    def lookup(self, text: str, lang: str) -> str:
        data = self._load(lang)
        if not data:
            return ""
        key = normalize(text)
        return data.get(key, "")
