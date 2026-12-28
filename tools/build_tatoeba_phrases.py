"""Build offline phrase translation memories from Tatoeba sentence pairs.

Sources: https://downloads.tatoeba.org/exports/per_language/<lang>/
CC-BY 2.0 FR (Tatoeba contributors). Only exact normalized sentence pairs are
stored, in dict/phrases_<code>_ru.json.gz.
"""

from __future__ import annotations

import bz2
import gzip
import json
import re
import sys
from pathlib import Path

import requests

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "dict"
BASE = "https://downloads.tatoeba.org/exports/per_language"
LANGUAGES = {
    "en": "eng", "ja": "jpn", "ru": "rus", "es": "spa", "fr": "fra",
    "de": "deu", "zh": "cmn", "ko": "kor", "it": "ita", "pt": "por",
    "ar": "ara", "hi": "hin", "th": "tha", "vi": "vie",
}
CYRILLIC_RE = re.compile(r"[А-Яа-яЁё]")
PUNCT_RE = re.compile(r"[^\w\s]+", re.UNICODE)


def normalize(text: str) -> str:
    return " ".join(PUNCT_RE.sub(" ", text.lower()).split())


def fetch_lines(url: str) -> list[str]:
    resp = requests.get(url, timeout=180)
    resp.raise_for_status()
    return bz2.decompress(resp.content).decode("utf-8", errors="replace").splitlines()


def load_sentences(iso: str) -> dict[str, str]:
    lines = fetch_lines(f"{BASE}/{iso}/{iso}_sentences.tsv.bz2")
    out: dict[str, str] = {}
    for line in lines:
        # Tatoeba *_sentences.tsv: sentence_id \t lang \t text
        parts = line.split("\t", 2)
        if len(parts) == 3 and parts[2].strip():
            out[parts[0]] = parts[2].strip()
    return out


MAX_PHRASES = 25000


def build(lang: str, iso: str) -> None:
    if lang == "ru":
        return
    link_url = f"{BASE}/{iso}/{iso}-rus_links.tsv.bz2"
    try:
        link_lines = fetch_lines(link_url)
    except requests.RequestException as exc:
        print(f"{lang}: links unavailable ({exc})", flush=True)
        return
    source_sentences = load_sentences(iso)
    russian_sentences = load_sentences("rus")
    phrases: dict[str, str] = {}
    for line in link_lines:
        pair = line.split("\t")
        if len(pair) < 2:
            continue
        src = source_sentences.get(pair[0], "")
        ru = russian_sentences.get(pair[1], "")
        if not (2 <= len(src) <= 200 and 2 <= len(ru) <= 220):
            continue
        if not CYRILLIC_RE.search(ru):
            continue
        key = normalize(src)
        if len(key) < 3:
            continue
        phrases.setdefault(key, ru)
    if not phrases:
        return
    if len(phrases) > MAX_PHRASES:
        phrases = dict(
            sorted(phrases.items(), key=lambda item: len(item[0]))[:MAX_PHRASES]
        )
    path = OUT_DIR / f"phrases_{lang}_ru.json.gz"
    payload = json.dumps(phrases, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    with open(path, "wb") as raw, gzip.GzipFile(
        filename="", mode="wb", fileobj=raw, compresslevel=6, mtime=0
    ) as archive:
        archive.write(payload)
    print(f"{lang}: {len(phrases)} phrase pairs ({path.stat().st_size / 1024:.0f} KB)", flush=True)


def main() -> None:
    for lang, iso in LANGUAGES.items():
        build(lang, iso)


if __name__ == "__main__":
    main()
