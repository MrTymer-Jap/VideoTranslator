"""Offline fallback dictionary: Kolobok 400k (Japanese -> Russian).

The original Yomitan package is bundled unchanged (dict/kolobok_light.zip) and
indexed at runtime. Kolobok is distributed under CC BY-SA 4.0:

    Jitendex (C) Stephen Kraus 2023-2026, CC BY-SA 4.0
    JMdict (C) EDRDG, Tatoeba (C) contributors, CC BY 2.0 FR
    Russian edition: Yuri Katkov

Attribution is given in the README and the GUI footer. The package contains
~434 000 entries; it fills gaps left by JMdict and Warodai.
"""

from __future__ import annotations

import gzip
import json
import re
import threading
import zipfile
from pathlib import Path
from typing import Dict, List, Optional

_CYRILLIC_RE = re.compile(r"[А-Яа-яЁё]")
_JUNK_PREFIX = ("⟶", "Формы:", "вариант написания", "см.")
_JUNK_SPLIT = re.compile(r"\s+(?:Формы:|⟶)")


class KolobokDictionary:
    """Read-only term/reading index over the bundled Kolobok package."""

    def __init__(self, archive_path: str | Path | None = None) -> None:
        if archive_path is None:
            base = Path(__file__).resolve().parent.parent / "dict"
            archive_path = base / "kolobok_light.zip"
        self.archive_path = Path(archive_path)
        self.index_path = self.archive_path.with_name("kolobok_ru_index.json.gz")
        self._index: Dict[str, List[str]] = {}
        self._loaded = False
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ load
    def _load(self) -> None:
        """Load the compact index once, even if several threads ask for it."""
        if self._loaded:
            return
        with self._lock:
            if self._loaded:
                return
            self._index = self._read_index()
            self._loaded = True

    def _read_index(self) -> Dict[str, List[str]]:
        """Read the prebuilt gzip index, falling back to parsing the package."""
        if self.index_path.exists():
            try:
                with gzip.open(self.index_path, "rt", encoding="utf-8") as handle:
                    return json.load(handle)
            except (OSError, ValueError, UnicodeError):
                pass
        return self.build_index(self.archive_path)

    @classmethod
    def build_index(cls, archive_path: str | Path | None = None) -> Dict[str, List[str]]:
        """Build the full term/reading index from the original Yomitan package."""
        return cls(archive_path)._parse()

    @staticmethod
    def _meanings(value) -> List[str]:
        """Flatten Yomitan glossaries and keep up to three Russian senses."""
        parts: List[str] = []

        def flatten(item) -> None:
            if isinstance(item, str):
                text = " ".join(item.split())
                if text:
                    parts.append(text)
            elif isinstance(item, list):
                for child in item:
                    flatten(child)

        flatten(value)
        meanings: List[str] = []
        for part in parts:
            if not _CYRILLIC_RE.search(part) or part.startswith(_JUNK_PREFIX):
                continue
            part = _JUNK_SPLIT.split(part, maxsplit=1)[0].strip().rstrip(";").strip()
            if len(part) < 2 or part in meanings:
                continue
            meanings.append(part)
            if len(meanings) >= 3:
                break
        return meanings

    def _parse(self) -> Dict[str, List[str]]:
        index: Dict[str, List[str]] = {}
        if not self.archive_path.exists():
            return index
        try:
            with zipfile.ZipFile(self.archive_path) as archive:
                for name in archive.namelist():
                    if not name.startswith("term_bank") or not name.endswith(".json"):
                        continue
                    for row in json.loads(archive.read(name)):
                        term = str(row[0]).strip()
                        reading = str(row[1]).strip()
                        meanings = self._meanings(row[5] if len(row) > 5 else [])
                        if not term or not meanings:
                            continue
                        for form in dict.fromkeys((term, reading)):
                            if not form:
                                continue
                            existing = index.get(form)
                            if existing is None:
                                index[form] = meanings
                                continue
                            for meaning in meanings:
                                if meaning not in existing and len(existing) < 3:
                                    existing.append(meaning)
        except (OSError, zipfile.BadZipFile, ValueError, UnicodeError):
            return {}
        return index

    # ---------------------------------------------------------------- lookup
    def lookup(self, word: str) -> Optional[List[str]]:
        self._load()
        return self._index.get(word.strip())

    def size(self) -> int:
        self._load()
        return len(self._index)
