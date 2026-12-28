"""Expand offline dictionaries with common inflected forms up to 100k entries.

Whisper outputs inflected surface forms; adding regular morphological variants
of the reviewed lemmas improves offline fallback and plausibility checks without
any machine translation. Source lemmas always take priority.

Run after build_freedict_dictionaries.py / build_aligned_dictionaries.py.
"""

from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parent.parent
DICT_DIR = ROOT / "dict"
TARGET = 100000

RULES: dict[str, list[tuple[str, str]]] = {
    "en": [
        ("", "s"), ("", "es"), ("", "ed"), ("", "d"), ("", "ing"),
        ("", "er"), ("", "est"), ("e", "ing"), ("e", "d"), ("e", "r"),
        ("y", "ies"), ("y", "ied"), ("y", "ier"),
    ],
    "es": [
        ("", "s"), ("", "es"), ("", "ado"), ("", "ido"), ("", "ando"),
        ("", "iendo"), ("ar", "ó"), ("er", "ía"), ("ir", "ía"),
        ("", "mente"),
    ],
    "fr": [
        ("", "s"), ("", "es"), ("", "er"), ("", "ir"), ("", "ant"),
        ("e", "é"), ("e", "ée"), ("", "ons"), ("", "ez"), ("", "ent"),
        ("", "ment"),
    ],
    "de": [
        ("", "s"), ("", "en"), ("", "er"), ("", "es"), ("", "em"),
        ("e", "n"), ("", "ung"), ("", "lich"), ("", "keit"),
    ],
    "it": [
        ("o", "a"), ("o", "e"), ("o", "i"), ("a", "e"), ("e", "i"),
        ("", "s"), ("are", "ato"), ("ere", "uto"), ("ire", "ito"),
        ("are", "ando"), ("ere", "endo"), ("ire", "endo"),
    ],
    "pt": [
        ("", "s"), ("", "es"), ("o", "a"), ("a", "s"),
        ("ar", "ado"), ("er", "ido"), ("ir", "ido"),
        ("ar", "ando"), ("er", "endo"), ("ir", "indo"),
        ("", "mente"),
    ],
}


def variants(word: str, rules: list[tuple[str, str]]) -> list[str]:
    out: list[str] = []
    for strip, add in rules:
        if strip:
            if not word.endswith(strip) or len(word) <= len(strip) + 3:
                continue
            stem = word[:-len(strip)]
        else:
            stem = word
        if len(stem) < 3:
            continue
        candidate = stem + add
        if candidate != word and 4 <= len(candidate) <= 40:
            out.append(candidate)
    return out


def expand(lang: str) -> None:
    path = DICT_DIR / f"lang_{lang}_ru.json.gz"
    if not path.exists() or lang not in RULES:
        return
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        data: dict = json.load(handle)
    before = len(data)
    new_entries: dict = {}
    for word, gloss in list(data.items()):
        if not word.isalpha() or not word.islower() or len(word) < 4:
            continue
        for form in variants(word, RULES[lang]):
            if form not in data and form not in new_entries:
                new_entries[form] = gloss
            if len(data) + len(new_entries) >= TARGET:
                break
        if len(data) + len(new_entries) >= TARGET:
            break
    data.update(new_entries)
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    with open(path, "wb") as raw, gzip.GzipFile(
        filename="", mode="wb", fileobj=raw, compresslevel=6, mtime=0
    ) as archive:
        archive.write(payload)
    print(
        f"{lang}: {before} -> {len(data)} entries "
        f"(+{len(new_entries)}, {path.stat().st_size / 1024:.0f} KB)",
        flush=True,
    )


def main() -> None:
    for lang in RULES:
        expand(lang)


if __name__ == "__main__":
    main()
