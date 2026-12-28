"""Grow offline <lang> -> Russian dictionaries by aligning Tatoeba parallel sentences.

No translation API is used: word translations are inferred from co-occurrence
across hundreds of thousands of human-translated sentence pairs. Existing
FreeDict / wordfreq glosses always take priority; aligned pairs only fill gaps,
up to TARGET_WORDS entries per language.

Sources: Tatoeba (CC BY 2.0 FR), https://downloads.tatoeba.org/exports/
"""

from __future__ import annotations

import bz2
import collections
import gzip
import json
import re
import sys
import time
from pathlib import Path

import requests

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parent.parent
DICT_DIR = ROOT / "dict"
CACHE = Path(r"C:\Users\pokty\AppData\Local\Temp\opencode\tatoeba_cache")
CACHE.mkdir(parents=True, exist_ok=True)
BASE = "https://downloads.tatoeba.org/exports/per_language"
LANGUAGES = {
    "en": "eng", "ja": "jpn", "es": "spa", "fr": "fra", "de": "deu",
    "zh": "cmn", "it": "ita", "pt": "por", "ar": "ara", "vi": "vie",
    "ko": "kor", "hi": "hin", "th": "tha",
}
TARGET_WORDS = 100000
MAX_PAIRS = 250000
MAX_SRC_WORDS = 9
MAX_RU_WORDS = 12

_CYRILLIC_RE = re.compile(r"[А-Яа-яЁё]")
_WORD_PATTERNS = {
    "en": re.compile(r"[a-z']{3,}"),
    "es": re.compile(r"[a-záéíóúüñ']{3,}"),
    "fr": re.compile(r"[a-zàâçéèêëîïôùûüÿœ']{3,}"),
    "de": re.compile(r"[a-zäöüß']{3,}"),
    "it": re.compile(r"[a-zàèéìòù']{3,}"),
    "pt": re.compile(r"[a-záàâãéêíóôõúç']{3,}"),
    "vi": re.compile(r"[a-zàáảãạăắằẳẵặâấầẩẫậđèéẻẽẹêếềểễệìíỉĩịòóỏõọôốồổỗộơớờởỡợùúủũụưứừửữựỳýỷỹỵ]{3,}"),
    "ru": re.compile(r"[а-яё]{3,}"),
    "ar": re.compile(r"[\u0600-\u06ff]{3,}"),
    "hi": re.compile(r"[\u0900-\u097f]{3,}"),
    "th": re.compile(r"[\u0e00-\u0e7f]{3,}"),
    "ja": re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]{2,}"),
    "zh": re.compile(r"[\u3400-\u9fff]{2,}"),
    "ko": re.compile(r"[\uac00-\ud7af]{2,}"),
}


def fetch(iso: str, name: str) -> list[str]:
    url = f"{BASE}/{iso}/{name}"
    local = CACHE / f"{iso}_{name}"
    if not local.exists():
        resp = requests.get(url, timeout=240)
        resp.raise_for_status()
        local.write_bytes(bz2.decompress(resp.content))
    return local.read_text(encoding="utf-8", errors="replace").splitlines()


def load_sentences(iso: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in fetch(iso, f"{iso}_sentences.tsv.bz2"):
        parts = line.split("\t", 2)
        if len(parts) == 3 and parts[2].strip():
            out[parts[0]] = parts[2].strip()
    return out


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
    print(f"{lang}: {len(data)} entries ({path.stat().st_size / 1024:.0f} KB)", flush=True)


def build(lang: str, iso: str) -> None:
    started = time.time()
    src_re = _WORD_PATTERNS[lang]
    ru_re = _WORD_PATTERNS["ru"]
    src_sentences = load_sentences(iso)
    ru_sentences = load_sentences("rus")
    links = fetch(iso, f"{iso}-rus_links.tsv.bz2")

    cooc: dict[str, collections.Counter[str]] = collections.defaultdict(collections.Counter)
    ru_freq: collections.Counter[str] = collections.Counter()
    pairs = 0
    for line in links:
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        src = src_sentences.get(parts[0], "")
        ru = ru_sentences.get(parts[1], "")
        if not src or not ru:
            continue
        src_words = list(dict.fromkeys(w.lower() for w in src_re.findall(src)))
        ru_words = list(dict.fromkeys(w.lower() for w in ru_re.findall(ru)))
        if not (1 <= len(src_words) <= MAX_SRC_WORDS and 1 <= len(ru_words) <= MAX_RU_WORDS):
            continue
        weight = 1.0 / len(ru_words)
        for sw in src_words:
            bucket = cooc[sw]
            for rw in ru_words:
                bucket[rw] += weight
                ru_freq[rw] += weight
        pairs += 1
        if pairs >= MAX_PAIRS:
            break

    existing = load_existing(lang)
    aligned = 0
    for sw, counts in cooc.items():
        best = sorted(
            counts.items(),
            key=lambda item: item[1] / (ru_freq[item[0]] ** 0.6),
            reverse=True,
        )
        glosses = [rw for rw, _ in best[:2] if counts[rw] >= 1.5 and len(rw) >= 3]
        if glosses and sw not in existing:
            existing[sw] = glosses[0] if len(glosses) == 1 else glosses
            aligned += 1
        if len(existing) >= TARGET_WORDS:
            break
    save(lang, existing)
    print(f"  pairs={pairs}, aligned_new={aligned}, {time.time() - started:.1f}s", flush=True)


def main() -> None:
    for lang, iso in LANGUAGES.items():
        build(lang, iso)


if __name__ == "__main__":
    main()
