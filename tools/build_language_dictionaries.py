"""Build compact offline <language> -> Russian word dictionaries.

Covers every source language offered by the GUI:
en, ja, ru, es, fr, de, zh, ko, it, pt, ar, hi, th, vi.

Word lists come from `wordfreq` (most frequent words per language), Russian
glosses are obtained once at build time from Google Translate's public no-key
endpoint and stored as gzipped JSON in dict/lang_<code>_ru.json.gz.

These dictionaries are used at runtime for:
  * offline word-by-word fallback when all online engines fail;
  * plausibility filtering of suspicious machine translations.
"""

from __future__ import annotations

import gzip
import json
import re
import sys
import time
from pathlib import Path

import requests
from wordfreq import top_n_list

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "dict"
GOOGLE_URL = "https://translate.googleapis.com/translate_a/single"
LANGUAGES = ("en", "ja", "ru", "es", "fr", "de", "zh", "ko", "it", "pt", "ar", "hi", "th", "vi")
WORD_COUNT = 3000
BATCH = 100
SESSION = requests.Session()

_CYRILLIC_RE = re.compile(r"[А-Яа-яЁё]")
_NON_RU_SCRIPT_RE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff]")
_BAD_GLOSSES = re.compile(r"(?m)^\s*\d+\)|\(\(|MYMEMORY|QUOTA")


def translate_batch(words: list[str], source: str, target: str) -> list[str]:
    if not words:
        return []
    params = {
        "client": "gtx",
        "sl": source,
        "tl": target,
        "dt": "t",
        "q": "\n".join(words),
    }
    for attempt in range(4):
        try:
            resp = SESSION.get(GOOGLE_URL, params=params, timeout=30)
            resp.raise_for_status()
            parts = resp.json()[0]
            result = "".join(p[0] for p in parts if p and p[0]).split("\n")
            if len(result) < len(words):
                result.extend([""] * (len(words) - len(result)))
            return [item.strip() for item in result[:len(words)]]
        except (requests.RequestException, ValueError, IndexError, TypeError):
            time.sleep(1.5 * (attempt + 1))
    return [""] * len(words)


def translate_all(words: list[str], source: str, target: str) -> list[str]:
    out: list[str] = []
    for start in range(0, len(words), BATCH):
        out.extend(translate_batch(words[start:start + BATCH], source, target))
    return out


def clean_gloss(term: str, meaning: str) -> str:
    if not meaning or meaning.lower() == term.lower():
        return ""
    if not _CYRILLIC_RE.search(meaning):
        return ""
    if _NON_RU_SCRIPT_RE.search(meaning) or _BAD_GLOSSES.search(meaning):
        return ""
    meaning = " ".join(meaning.split()).strip(" .,;:!?—-")
    if not (2 <= len(meaning) <= 60):
        return ""
    return meaning


def collect_words(lang: str) -> list[str]:
    if lang == "th":
        # wordfreq has no Thai list: translate frequent English words to Thai.
        english = top_n_list("en", WORD_COUNT)
        thai = translate_all(english, "en", "th")
        return list(dict.fromkeys(w.strip() for w in thai if w.strip()))
    return list(dict.fromkeys(w.strip() for w in top_n_list(lang, WORD_COUNT) if w.strip()))


def build(lang: str) -> dict[str, str]:
    words = collect_words(lang)
    if lang == "ru":
        entries = {w: w for w in words}
    else:
        glosses = translate_all(words, lang, "ru")
        entries = {}
        for word, gloss in zip(words, glosses):
            clean = clean_gloss(word, gloss)
            if clean:
                entries[word] = clean
    out_path = OUT_DIR / f"lang_{lang}_ru.json.gz"
    payload = json.dumps(entries, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    with open(out_path, "wb") as raw, gzip.GzipFile(
        filename="", mode="wb", fileobj=raw, compresslevel=6, mtime=0
    ) as archive:
        archive.write(payload)
    print(
        f"{lang}: {len(words)} source words -> {len(entries)} Russian entries "
        f"({out_path.stat().st_size / 1024:.0f} KB)",
        flush=True,
    )
    return entries


def main() -> None:
    started = time.time()
    for lang in LANGUAGES:
        build(lang)
    print(f"Done in {time.time() - started:.1f}s")


if __name__ == "__main__":
    main()
