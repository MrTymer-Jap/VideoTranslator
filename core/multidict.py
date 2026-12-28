"""Compact offline word dictionaries for all GUI source languages.

Files: dict/lang_<code>_ru.json.gz (built by tools/build_language_dictionaries.py).
Each maps a frequent word of the source language to its Russian gloss. Used for
offline fallback and to reject machine translations unrelated to the source.
"""

from __future__ import annotations

import gzip
import json
import re
import threading
import unicodedata
from pathlib import Path
from typing import Dict, List, Optional

LANGUAGES = ("en", "ja", "ru", "es", "fr", "de", "zh", "ko", "it", "pt", "ar", "hi", "th", "vi")
_SCRIPT_WORDS = {
    "en": re.compile(r"[a-z']+"),
    "es": re.compile(r"[a-záéíóúüñ']+"),
    "fr": re.compile(r"[a-zàâçéèêëîïôùûüÿœ']+"),
    "de": re.compile(r"[a-zäöüß']+"),
    "it": re.compile(r"[a-zàèéìòù']+"),
    "pt": re.compile(r"[a-záàâãéêíóôõúç']+"),
    "vi": re.compile(r"[a-zàáảãạăắằẳẵặâấầẩẫậđèéẻẽẹêếềểễệìíỉĩịòóỏõọôốồổỗộơớờởỡợùúủũụưứừửữựỳýỷỹỵ]+"),
    "ru": re.compile(r"[а-яё]+"),
    "ar": re.compile(r"[\u0600-\u06ff]+"),
    "hi": re.compile(r"[\u0900-\u097f]+"),
}
_TOKENIZE_CHARS = {"zh", "ja", "ko", "th"}
_LATIN_LANGS = {"en", "es", "fr", "de", "it", "pt", "vi"}


class MultilingualDictionary:
    """Lazy, thread-safe loader for per-language Russian word glosses."""

    def __init__(self, dict_dir: str | Path | None = None) -> None:
        self.dict_dir = (
            Path(dict_dir)
            if dict_dir is not None
            else Path(__file__).resolve().parent.parent / "dict"
        )
        self._data: Dict[str, Dict[str, str]] = {}
        self._lock = threading.Lock()

    def _load(self, lang: str) -> Dict[str, str]:
        if lang in self._data:
            return self._data[lang]
        with self._lock:
            if lang in self._data:
                return self._data[lang]
            path = self.dict_dir / f"lang_{lang}_ru.json.gz"
            data: Dict[str, str] = {}
            if path.exists():
                try:
                    with gzip.open(path, "rt", encoding="utf-8") as handle:
                        data = json.load(handle)
                except (OSError, ValueError, UnicodeError):
                    data = {}
            self._data[lang] = data
            return data

    def size(self, lang: str) -> int:
        return len(self._load(lang))

    def tokenize(self, text: str, lang: str) -> List[str]:
        """Split text into words using script-aware rules."""
        if lang in _TOKENIZE_CHARS:
            data = self._load(lang)
            tokens: List[str] = []
            i = 0
            length = len(text)
            while i < length:
                matched = ""
                for size in range(min(8, length - i), 0, -1):
                    candidate = text[i:i + size]
                    if candidate in data:
                        matched = candidate
                        break
                if matched:
                    tokens.append(matched)
                    i += len(matched)
                else:
                    i += 1
            return tokens
        pattern = _SCRIPT_WORDS.get(lang)
        if pattern is None:
            return []
        return pattern.findall(text.lower() if lang != "ru" else text)

    def meanings(self, word: str, lang: str) -> List[str]:
        """Look up a word, trying simple lowercase and stem variants."""
        data = self._load(lang)
        if not data or not word:
            return []
        candidates = [word]
        if lang != "ru":
            lower = word.lower()
            if lower != word:
                candidates.append(lower)
            if lang in _LATIN_LANGS:
                for suffix in ("s", "es", "ed", "ing"):
                    if lower.endswith(suffix) and len(lower) > len(suffix) + 1:
                        candidates.append(lower[:-len(suffix)])
        for candidate in candidates:
            gloss = data.get(candidate)
            if gloss:
                return [gloss] if isinstance(gloss, str) else list(gloss)
        return []

    def content_meanings(self, text: str, lang: str, limit: int = 6) -> List[str]:
        """First Russian gloss for each distinct content word in order."""
        result: List[str] = []
        for word in self.tokenize(text, lang):
            glosses = self.meanings(word, lang)
            if not glosses:
                continue
            gloss = glosses[0]
            if gloss.lower() not in [item.lower() for item in result]:
                result.append(gloss)
            if len(result) >= limit:
                break
        return result

    @staticmethod
    def _stem(word: str) -> str:
        """Fold stress marks and ё/е so dictionary glosses match inflected Russian."""
        folded = unicodedata.normalize("NFKD", word.lower().replace("ё", "е"))
        return "".join(ch for ch in folded if unicodedata.category(ch) != "Mn")

    def is_plausible(self, source: str, translated: str, lang: str) -> bool:
        """Reject Russian text sharing no vocabulary with the source sentence.

        Protects against MyMemory-style random translation-memory hits, e.g.
        "Hello, how are you today?" -> "Не переживай моя собака добрая".
        Only applies when at least four source words are known offline.
        """
        if lang not in LANGUAGES or lang == "ru" or not translated:
            return True
        words = self.tokenize(source, lang)
        if len(words) < 4:
            return True
        glosses = [gloss for w in words for gloss in self.meanings(w, lang)[:1] if gloss]
        if len(glosses) < 4:
            return True
        stems = {self._stem(g)[:4] for g in glosses if len(self._stem(g)) >= 2}
        short_stems = {self._stem(g)[:3] for g in glosses if len(self._stem(g)) >= 3}
        russian_words = re.findall(r"[а-яё]+", translated.lower())
        for word in russian_words:
            stem = self._stem(word)[:4]
            if len(stem) < 2:
                continue
            if any(stem.startswith(s) or s.startswith(stem) for s in stems):
                return True
            if len(stem) >= 3 and stem[:3] in short_stems:
                return True
        return False
