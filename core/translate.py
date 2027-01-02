"""Sentence translation through free online services.

Primary engine: Google Translate's public no-key endpoint (accurate MT for
short subtitle fragments). Fallbacks: MyMemory Translation API and
LibreTranslate public API. Every engine's output is checked for dictionary
fragments and untranslated text before it is accepted.

Japanese support additionally uses the Jisho/JMdict/Warodai/Kolobok
dictionaries (see ``dictionary.py``) to build an offline word-level fallback.
"""

from __future__ import annotations

import atexit
import gzip
import html
import json
import os
import re
from pathlib import Path
from typing import List, Optional

import requests

from .dictionary import JapaneseDictionary
from .glossary import Glossary
from .multidict import LANGUAGES, MultilingualDictionary
from .phrasetm import PhraseTM, normalize

_GOOGLE_URL = "https://translate.googleapis.com/translate_a/single"
_GOOGLE_ALT_URL = "https://clients5.google.com/translate_a/t"
_MYMEMORY_URL = "https://api.mymemory.translated.net/get"
_LIBRETRANSLATE_URL = "https://libretranslate.com/translate"
_MAX_CHARS = 450  # MyMemory accepts at most 500 characters per request.
_CACHE_LIMIT = 20000
_CACHE_PATH = (
    Path(os.environ.get("LOCALAPPDATA") or Path.home())
    / "AiTranslator"
    / "mt_cache.json.gz"
)
_CACHE_REGISTERED = False

_SENTENCE_SPLIT = re.compile(r"(?<=[.!?。！？])\s+")
_CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff]")
_CYRILLIC_RE = re.compile(r"[А-Яа-яЁё]")
_LATIN_RE = re.compile(r"[A-Za-z]")
# MyMemory often returns dictionary entries ("1) ((тж.) ...) бить; ударять")
# instead of an actual translation for short fragments.
_DICT_MARKERS = re.compile(r"(?m)^\s*\d+\)|\(\(|\(тж\.|\bсм\.\s|^\s*【")


_CACHE: dict[str, str] = {}
_CACHE_LOADED = False
_CACHE_DIRTY = False


def _load_cache() -> dict[str, str]:
    global _CACHE_LOADED
    if _CACHE_LOADED:
        return _CACHE
    _CACHE_LOADED = True
    if _CACHE_PATH.exists():
        try:
            with gzip.open(_CACHE_PATH, "rt", encoding="utf-8") as handle:
                data = json.load(handle)
            if isinstance(data, dict):
                _CACHE.update(
                    (key, value)
                    for key, value in data.items()
                    if "ZZGLOSS" not in value.upper()
                )
        except (OSError, ValueError, UnicodeError):
            pass
    return _CACHE


def _cache_store(key: str, value: str) -> None:
    global _CACHE_DIRTY
    _CACHE[key] = value
    _CACHE_DIRTY = True
    if len(_CACHE) > _CACHE_LIMIT:
        for _ in range(len(_CACHE) - _CACHE_LIMIT):
            _CACHE.pop(next(iter(_CACHE)), None)


def _save_cache() -> None:
    if not _CACHE_DIRTY:
        return
    try:
        _CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = _CACHE_PATH.with_suffix(".tmp")
        with gzip.open(tmp, "wt", encoding="utf-8") as handle:
            json.dump(_CACHE, handle, ensure_ascii=False)
        tmp.replace(_CACHE_PATH)
    except OSError:
        pass


atexit.register(_save_cache)


def _cache_key(text: str, source: str, target: str) -> str:
    return f"{source}|{target}|{normalize(text)}"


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
    clean_source = Glossary.mask_tokens(html.unescape(source))
    clean_translated = Glossary.mask_tokens(translated)
    if clean_translated.strip().lower() == clean_source.strip().lower():
        return True
    if target != "ja" and _CJK_RE.search(clean_translated):
        return True
    if _DICT_MARKERS.search(clean_translated):
        return True
    if target == "ru" and not _CYRILLIC_RE.search(clean_translated):
        return True
    if target == "ru" and source.lower() in ("en", "es", "fr", "de", "it", "pt", "vi"):
        latin = len(_LATIN_RE.findall(clean_translated))
        cyrillic = len(_CYRILLIC_RE.findall(clean_translated))
        if latin > cyrillic:
            return True
    if (
        target == "ru"
        and multidict is not None
        and not multidict.is_plausible(clean_source, clean_translated, source_lang)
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
        self.glossary = Glossary()
        self.phrases = PhraseTM()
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
            return self.glossary.fix_russian(text) if source == "ru" else text
        cache = _load_cache()
        results: List[str] = []
        for chunk in chunk_text(text):
            protected, tokens = self.glossary.protect(chunk, source)
            if tokens and self.glossary.is_only_tokens(protected, tokens):
                # MT would see only placeholder tokens and reject its own
                # unchanged reply; restore the glossary directly instead.
                translated = self.glossary.restore(protected, tokens)
                self.last_engine = "glossary"
                results.append(translated)
                continue

            phrase = ""
            if target == "ru":
                # Try the original chunk first: protected names would not match
                # a phrase-TM entry stored with the real name.
                phrase = self._phrase_lookup(chunk, source) or self._phrase_lookup(
                    protected, source
                )
            if phrase:
                translated = phrase
                self.last_engine = "phrase-tm"
            else:
                key = _cache_key(chunk, source, target)
                cached = cache.get(key)
                if cached:
                    translated = cached
                    self.last_engine = "cache"
                else:
                    translated = self._translate_chunk(protected, source, target)
                    if translated and not tokens:
                        # Never cache placeholder tokens: their numeric indices
                        # depend on the current glossary and would break later.
                        _cache_store(key, translated)
            if translated:
                translated = self.glossary.restore(
                    self.glossary.fix_russian(translated), tokens
                )
            results.append(translated)
        return " ".join(results).strip()

    def _phrase_lookup(self, protected: str, source: str) -> str:
        """Return a human-verified phrase-TM hit only when it looks trustworthy."""
        phrase = self.phrases.lookup(protected, source)
        if not phrase:
            return ""
        key = normalize(protected)
        min_chars = 4 if source in ("ja", "zh", "ko", "th") else 8
        # Single-word Tatoeba pairs are often context-bound interjections
        # ("die" -> "Умри!"), so require a longer exact match for them.
        if len(key.split()) < 2 and len(key) < min_chars:
            return ""
        if _is_garbage(protected, phrase, "ru"):
            return ""
        return phrase

    def _check(
        self,
        source: str,
        translated: str,
        source_lang: str,
        target: str,
        plausibility: bool = True,
    ) -> str:
        multidict = self.multidict if plausibility else None
        if _is_garbage(source, translated, target, source_lang, multidict):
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
        if target == "ru":
            phrase = self._phrase_lookup(text, source)
            if phrase:
                self.last_engine = "phrase-tm"
                return phrase
        # Word-by-word glosses are only readable for very short fragments;
        # for full sentences they produce the "внимание, образец, рука, чтобы"
        # word salad that ruined subtitles, so drop the cue instead.
        if len(text) <= 24 and len(text.split()) <= 4:
            fallback = self._short_gloss(text, source, target)
            if fallback:
                self.last_engine = "dictionary"
                return fallback
        return ""

    def _short_gloss(self, text: str, source: str, target: str) -> str:
        if target != "ru":
            return ""
        if source == "ja":
            values = []
            for word in self.dictionary.extract_content_words(text):
                russian = self.dictionary.russian_meanings(word)
                if russian:
                    values.append(russian[0])
            return ", ".join(values[:3])
        if source in LANGUAGES:
            return ", ".join(self.multidict.content_meanings(text, source, limit=3))
        return ""

    def _google(self, text: str, source: str, target: str, plausibility: bool = False) -> str:
        """Translate via public no-key Google endpoints (primary + backup host).

        Google is the primary engine; its accurate but sometimes idiomatic
        output is not filtered by the offline word-gloss plausibility heuristic
        (that guard exists for random MyMemory/LibreTranslate TM hits).
        """
        params = {"client": "gtx", "sl": source, "tl": target, "dt": "t", "q": text}
        translated = ""
        try:
            resp = self._session.get(
                _GOOGLE_URL, params=params, timeout=self.timeout
            )
            resp.raise_for_status()
            data = resp.json()
            translated = "".join(
                part[0] for part in data[0] if part and part[0]
            )
        except (requests.RequestException, ValueError, IndexError, TypeError):
            translated = ""
        if not translated:
            # Separate Google host/endpoint with its own rate-limit bucket.
            try:
                resp = self._session.get(
                    _GOOGLE_ALT_URL,
                    params={
                        "client": "dict-chrome-ex",
                        "sl": source,
                        "tl": target,
                        "q": text,
                    },
                    timeout=self.timeout,
                )
                resp.raise_for_status()
                data = resp.json()
                if isinstance(data, list) and data:
                    head = data[0]
                    if isinstance(head, str):
                        translated = head
                    elif isinstance(head, list):
                        translated = "".join(
                            str(part[0] if isinstance(part, list) else part)
                            for part in head
                            if part
                        )
            except (requests.RequestException, ValueError, IndexError, TypeError):
                translated = ""
        translated = html.unescape(translated).strip()
        if not self._check(source, translated, source, target, plausibility=plausibility):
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

