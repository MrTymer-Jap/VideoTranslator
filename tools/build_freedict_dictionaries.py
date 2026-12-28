"""Merge FreeDict <lang>-Russian dictionaries into the app's offline glosses.

FreeDict / WikDict TEI sources (GPL/CC-BY-SA, see freedict.org):
https://download.freedict.org/generated/<iso3>-rus/<iso3>-rus.tei

Adds 10k-60k human-reviewed headwords per language on top of the compact
wordfreq dictionaries built by tools/build_language_dictionaries.py.
"""

from __future__ import annotations

import gzip
import html
import json
import re
import sys
import time
import unicodedata
from pathlib import Path

import requests

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parent.parent
DICT_DIR = ROOT / "dict"
BASE = "https://download.freedict.org/generated"
PAIRS = {
    "en": "eng-rus",
    "de": "deu-rus",
    "fr": "fra-rus",
    "es": "spa-rus",
    "it": "ita-rus",
    "pt": "por-rus",
    "zh": "zho-rus",
}

ENTRY_RE = re.compile(r"<entry>(.*?)</entry>", re.S)
ORTH_RE = re.compile(r"<orth[^>]*>(.*?)</orth>", re.S)
CIT_RE = re.compile(r'<cit type="trans" xml:lang="ru"[^>]*>(.*?)</cit>', re.S)
QUOTE_RE = re.compile(r"<quote[^>]*>(.*?)</quote>", re.S)
TAG_RE = re.compile(r"<[^>]+>")
CYRILLIC_RE = re.compile(r"[А-Яа-яЁё]")
BAD_RE = re.compile(r"(?m)^\s*\d+\)|\(\(|MYMEMORY|QUOTA")


def plain(text: str) -> str:
    text = html.unescape(TAG_RE.sub("", text))
    return " ".join(unicodedata.normalize("NFC", text).split()).strip(" .,;:!?—-")


def parse_tei(xml_text: str) -> dict[str, list[str]]:
    entries: dict[str, list[str]] = {}
    for match in ENTRY_RE.finditer(xml_text):
        block = match.group(1)
        orth = ORTH_RE.search(block)
        if not orth:
            continue
        word = plain(orth.group(1))
        if not word or len(word) > 80:
            continue
        glosses: list[str] = []
        for cit in CIT_RE.finditer(block):
            for quote in QUOTE_RE.finditer(cit.group(1)):
                gloss = plain(quote.group(1))
                if (
                    not gloss
                    or not (2 <= len(gloss) <= 60)
                    or not CYRILLIC_RE.search(gloss)
                    or BAD_RE.search(gloss)
                    or gloss.lower() == word.lower()
                    or gloss in glosses
                ):
                    continue
                glosses.append(gloss)
                if len(glosses) >= 3:
                    break
            if len(glosses) >= 3:
                break
        if glosses:
            existing = entries.get(word)
            if existing is None:
                entries[word] = glosses
            else:
                for gloss in glosses:
                    if gloss not in existing and len(existing) < 3:
                        existing.append(gloss)
    return entries


def load_existing(lang: str) -> dict:
    path = DICT_DIR / f"lang_{lang}_ru.json.gz"
    if not path.exists():
        return {}
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        return json.load(handle)


def save(lang: str, data: dict) -> None:
    path = DICT_DIR / f"lang_{lang}_ru.json.gz"
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    with open(path, "wb") as raw, gzip.GzipFile(
        filename="", mode="wb", fileobj=raw, compresslevel=6, mtime=0
    ) as archive:
        archive.write(payload)
    print(
        f"{lang}: {len(data)} entries "
        f"({path.stat().st_size / 1024:.0f} KB)",
        flush=True,
    )


def main() -> None:
    started = time.time()
    for lang, pair in PAIRS.items():
        url = f"{BASE}/{pair}/{pair}.tei"
        print(f"Downloading {url} ...", flush=True)
        resp = requests.get(url, timeout=180)
        resp.raise_for_status()
        freedict = parse_tei(resp.text)
        merged = load_existing(lang)
        for word, glosses in freedict.items():
            if word not in merged:
                merged[word] = glosses[0] if len(glosses) == 1 else glosses
        save(lang, merged)
    print(f"Done in {time.time() - started:.1f}s")


if __name__ == "__main__":
    main()
