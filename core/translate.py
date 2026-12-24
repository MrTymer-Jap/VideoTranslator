"""Sentence translation through free online services.

Primary engine: Google Translate's public no-key endpoint (accurate MT for
short subtitle fragments). Fallbacks: MyMemory Translation API and
LibreTranslate public API. Every engine's output is checked for dictionary
fragments and untranslated text before it is accepted.

Japanese support additionally uses the Jisho/JMdict/Warodai/Kolobok
dictionaries (see ``dictionary.py``) to build an offline word-level fallback.
"""

from __future__ import annotations

import html
import re
from typing import List, Optional

import requests

from .dictionary import JapaneseDictionary
from .multidict import LANGUAGES, MultilingualDictionary

_GOOGLE_URL = "https://translate.googleapis.com/translate_a/single"
_MYMEMORY_URL = "https://api.mymemory.translated.net/get"
_LIBRETRANSLATE_URL = "https://libretranslate.com/translate"
_MAX_CHARS = 450  # MyMemory accepts at most 500 characters per request.

_SENTENCE_SPLIT = re.compile(r"(?<=[.!?。！？])\s+")
_CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff]")
_CYRILLIC_RE = re.compile(r"[А-Яа-яЁё]")
_LATIN_RE = re.compile(r"[A-Za-z]")
# MyMemory often returns dictionary entries ("1) ((тж.) ...) бить; ударять")
# instead of an actual translation for short fragments.
_DICT_MARKERS = re.compile(r"(?m)^\s*\d+\)|\(\(|\(тж\.|\bсм\.\s|^\s*【")


def _is_garbage(
    source: str,
    translated: str,
    target: str,
    source_lang: str = "",
    multidict: Optional[MultilingualDictionary] = None,
) -> bool:
    """Reject empty, unchanged, unrelated or dictionary-fragment translations."""
    if not translated:
        return True
    upper = translated.upper()
    if "MYMEMORY WARNING" in upper or "QUOTA" in upper:
        return True
    if translated.lower() == html.unescape(source).strip().lower():
        return True
    if target != "ja" and _CJK_RE.search(translated):
        return True
    if _DICT_MARKERS.search(translated):
        return True
    if target == "ru" and not _CYRILLIC_RE.search(translated):
        return True
    if target == "ru" and source.lower() == "en":
        latin = len(_LATIN_RE.findall(translated))
        cyrillic = len(_CYRILLIC_RE.findall(translated))
        if latin > cyrillic:
            return True
    if (
        target == "ru"
        and multidict is not None
        and not multidict.is_plausible(source, translated, source_lang)
    ):
        return True
    return False


def chunk_text(text: str, limit: int = _MAX_CHARS) -> List[str]:
    """Split text into API-safe chunks, preferring sentence boundaries."""
    text = text.strip()
    if not text:
        return []
    if len(text) <= limit:
        return [text]

    chunks: List[str] = []
    current = ""
    for sentence in _SENTENCE_SPLIT.split(text):
        if len(sentence) > limit:
            if current:
                chunks.append(current)
                current = ""
            # Hard-split very long sentences on whitespace / punctuation.
            pieces = re.split(r"(?<=[,、,:;])\s+", sentence)
            for piece in pieces:
                while len(piece) > limit:
                    chunks.append(piece[:limit])
                    piece = piece[limit:]
                if piece:
                    if current and len(current) + len(piece) + 1 <= limit:
                        current += " " + piece
                    else:
                        if current:
                            chunks.append(current)
                        current = piece
            continue
        if current and len(current) + len(sentence) + 1 > limit:
            chunks.append(current)
            current = sentence
        else:
            current = current + " " + sentence if current else sentence
    if current:
        chunks.append(current)
    return chunks


class Translator:
    """Translate text using Google's public endpoint with fallbacks."""

    def __init__(
        self,
        japanese_dictionary: Optional[JapaneseDictionary] = None,
        email: Optional[str] = None,
        timeout: float = 15.0,
    ) -> None:
        self.dictionary = japanese_dictionary or JapaneseDictionary()
        self.multidict = MultilingualDictionary()
        self.email = email
        self.timeout = timeout
        self.last_engine = ""
        self._session = requests.Session()
        self._session.headers.update(
            {"User-Agent": "AiTranslator/1.0 (video subtitle translator)"}
        )

    def translate_text(self, text: str, source: str, target: str) -> str:
        if not text or not text.strip():
            return ""
        if source == target:
            return text
        results: List[str] = []
        for chunk in chunk_text(text):
            translated = self._translate_chunk(chunk, source, target)
            results.append(translated if translated else chunk)
        return " ".join(results)

    def _check(self, source: str, translated: str, source_lang: str, target: str) -> str:
        if _is_garbage(source, translated, target, source_lang, self.multidict):
            return ""
        return translated

    def _translate_chunk(self, text: str, source: str, target: str) -> str:
        self.last_engine = ""
        translated = self._google(text, source, target)
        if translated:
            self.last_engine = "google"
            return translated
        translated = self._mymemory(text, source, target)
        if translated:
            self.last_engine = "mymemory"
            return translated
        # MyMemory often stores sentences without final punctuation and then
        # returns the input unchanged when a trailing dot/question mark is
        # present. Retry without it before giving up.
        without_punctuation = text.rstrip(".!?,;:。！？、")
        if without_punctuation and without_punctuation != text:
            translated = self._mymemory(without_punctuation, source, target)
            if translated:
                self.last_engine = "mymemory"
                return translated
        translated = self._libretranslate(text, source, target)
        if translated:
            self.last_engine = "libretranslate"
            return translated
        if source == "ja":
            fallback = self._dictionary_fallback(text, target)
            if fallback:
                self.last_engine = "dictionary"
            return fallback
        if target == "ru" and source in LANGUAGES:
            fallback = ", ".join(self.multidict.content_meanings(text, source))
            if fallback:
                self.last_engine = "dictionary"
                return fallback
        return ""

    def _google(self, text: str, source: str, target: str) -> str:
        """Translate via the public no-key Google Translate endpoint."""
        params = {"client": "gtx", "sl": source, "tl": target, "dt": "t", "q": text}
        try:
            resp = self._session.get(
                _GOOGLE_URL, params=params, timeout=self.timeout
            )
            resp.raise_for_status()
            data = resp.json()
        except (requests.RequestException, ValueError):
            return ""
        try:
            translated = "".join(
                part[0] for part in data[0] if part and part[0]
            )
        except (IndexError, TypeError):
            return ""
        translated = html.unescape(translated).strip()
        if not self._check(source, translated, source, target):
            return ""
        return translated

    def _mymemory(self, text: str, source: str, target: str) -> str:
        params = {"q": text, "langpair": f"{source}|{target}"}
        if self.email:
            params["de"] = self.email
        try:
            resp = self._session.get(
                _MYMEMORY_URL, params=params, timeout=self.timeout
            )
            resp.raise_for_status()
            data = resp.json()
        except (requests.RequestException, ValueError):
            return ""
        if str(data.get("responseStatus")) != "200":
            return ""
        if data.get("quotaFinished"):
            return ""
        details = str(data.get("responseDetails") or "").lower()
        if "warning" in details or "quota" in details:
            return ""
        translated = (data.get("responseData") or {}).get("translatedText", "")
        translated = html.unescape(translated).strip()
        if not self._check(source, translated, source, target):
            return ""
        return translated

    def _libretranslate(self, text: str, source: str, target: str) -> str:
        payload = {
            "q": text,
            "source": source,
            "target": target,
            "format": "text",
            "alternatives": 0,
        }
        try:
            resp = self._session.post(
                _LIBRETRANSLATE_URL, json=payload, timeout=self.timeout
            )
            resp.raise_for_status()
            data = resp.json()
        except (requests.RequestException, ValueError):
            return ""
        translated = html.unescape(data.get("translatedText", "")).strip()
        if not self._check(source, translated, source, target):
            return ""
        return translated

    def _dictionary_fallback(self, text: str, target: str) -> str:
        """Translation built from the offline Russian JMdict dictionary.

        Used when online translation services are unavailable or returned the
        Japanese source unchanged. No network request is needed for Russian.
        """
        meanings: List[str] = []
        for word in self.dictionary.extract_content_words(text):
            if target == "ru":
                russian = self.dictionary.russian_meanings(word)
                if russian:
                    meanings.append(russian[0])
                    continue
            entry = self.dictionary.lookup(word)
            if not entry:
                continue
            if entry.russian and target == "ru":
                meanings.append(entry.russian[0])
            elif entry.english:
                gloss = entry.english[0]
                if target not in ("en", "ja"):
                    gloss = self._mymemory(gloss, "en", target) or gloss
                meanings.append(gloss)
        return ", ".join(meanings)
