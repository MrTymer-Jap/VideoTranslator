"""Expand offline <language> -> Russian word dictionaries for ko, ar, hi, th, vi.

Candidates come from `wordfreq` (top frequent words) plus the kaikki Wiktionary
dumps in the local cache directory (for Thai, which `wordfreq` does not cover,
frequent English words are first translated en->th, then kaikki Thai lemmas
ranked by English gloss frequency are appended).

Russian glosses come from Google Translate's public no-key gtx endpoint.
Requests are deliberately polite: BATCH=100 newline-separated words per call,
~2.5 s pause between calls, exponential backoff on HTTP 429, and graceful stop
if throttling persists. Existing dictionary entries are never overwritten;
each language file is re-written atomically after every batch.
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import re
import sys
import time
from pathlib import Path

import requests
from wordfreq import top_n_list, zipf_frequency

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parent.parent
DICT_DIR = ROOT / "dict"
CACHE_DIR = Path(r"C:\Users\pokty\AppData\Local\Temp\opencode\dict_sources")
GOOGLE_URL = "https://translate.googleapis.com/translate_a/single"

LANGUAGES = ("ko", "ar", "hi", "th", "vi")
KAIKKI_NAMES = {
    "ko": "korean",
    "ar": "arabic",
    "hi": "hindi",
    "th": "thai",
    "vi": "vietnamese",
}

DEFAULT_TARGET = 14000
BATCH = 100
SLEEP = 2.5
MAX_BACKOFFS = 5  # consecutive 429s before stopping gracefully
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "AiTranslatorDictBuilder/1.0"})

# Script whitelists for candidate source words.
_SCRIPTS = {
    "ko": re.compile(r"^[\u1100-\u11ff\u3130-\u318f\uac00-\ud7af]+$"),
    "ar": re.compile(r"^[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff]+$"),
    "hi": re.compile(r"^[\u0900-\u097f]+$"),
    "th": re.compile(r"^[\u0e00-\u0e7f]+$"),
    # Vietnamese: Latin letters, plus optional hyphen/space/apostrophe compounds.
    "vi": re.compile(
        r"^[A-Za-z\u00c0-\u024f\u1e00-\u1eff]+(?:[ '\-][A-Za-z\u00c0-\u024f\u1e00-\u1eff]+)*$"
    ),
}
_CYRILLIC_RE = re.compile(r"[А-Яа-яЁё]")
_NON_RU_SCRIPT_RE = re.compile(
    r"[A-Za-z\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff\uac00-\ud7af"
    r"\u0e00-\u0e7f\u0900-\u097f\u0600-\u06ff]"
)
_BAD_GLOSSES = re.compile(r"(?m)^\s*\d+\)|\(\(|MYMEMORY|QUOTA")
_GLOSS_WORD_RE = re.compile(r"[A-Za-z']+")
_PAREN_RE = re.compile(r"\([^)]*\)")
_STOPWORDS = frozenset(
    "a an the of in to for and or with from by on at as is are be was were been "
    "it its this that these those which who whom whose into over under about "
    "after before between through during not no also etc see cf".split()
)


class RateLimitStop(Exception):
    """Raised when HTTP 429 persists; caller saves progress and stops."""


def dict_path(lang: str) -> Path:
    return DICT_DIR / f"lang_{lang}_ru.json.gz"


def load_entries(lang: str) -> dict[str, str | list[str]]:
    path = dict_path(lang)
    if not path.exists():
        return {}
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        return json.load(fh)


def save_entries(lang: str, entries: dict[str, str | list[str]]) -> None:
    path = dict_path(lang)
    tmp = path.with_suffix(".json.gz.tmp")
    payload = json.dumps(entries, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    with open(tmp, "wb") as raw, gzip.GzipFile(
        filename="", mode="wb", fileobj=raw, compresslevel=6, mtime=0
    ) as archive:
        archive.write(payload)
    os.replace(tmp, path)


def valid_source_word(word: str, lang: str) -> bool:
    if not word or len(word) > 30 or word != word.strip():
        return False
    if any(ord(c) < 32 or ord(c) in (0x200B, 0x200D) for c in word):
        return False
    if lang != "vi" and any(c.isspace() for c in word):
        return False
    pattern = _SCRIPTS[lang]
    return bool(pattern.fullmatch(word))


def gloss_score(senses: list[dict]) -> float:
    """Rank kaikki lemmas by the wordfreq frequency of content words in English glosses."""
    scores: list[float] = []
    for sense in senses[:3]:
        for gloss in (sense.get("glosses") or [])[:2]:
            for token in _GLOSS_WORD_RE.findall(_PAREN_RE.sub("", gloss).lower()):
                if token in _STOPWORDS or len(token) < 2:
                    continue
                z = zipf_frequency(token, "en")
                if z > 0:
                    scores.append(z)
    if not scores:
        return -1.0
    scores.sort(reverse=True)
    # Top content word plus a small bonus for a second informative gloss word.
    return scores[0] + (0.15 * scores[1] if len(scores) > 1 else 0.0)


def kaikki_words(lang: str) -> list[str]:
    path = CACHE_DIR / f"kaikki_{KAIKKI_NAMES[lang]}.jsonl"
    if not path.exists():
        print(f"  kaikki cache missing: {path}", flush=True)
        return []
    scored: dict[str, float] = {}
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            try:
                data = json.loads(line)
            except (ValueError, TypeError):
                continue
            word = (data.get("word") or "").strip()
            if not valid_source_word(word, lang):
                continue
            score = gloss_score(data.get("senses") or [])
            if word not in scored or score > scored[word]:
                scored[word] = score
    # Stable, deterministic order: single-word lemmas by English-gloss frequency
    # first, then multi-word entries (useful for Vietnamese compounds).
    return [
        w
        for w, _ in sorted(
            scored.items(),
            key=lambda kv: ((" " in kv[0]), -kv[1], kv[0]),
        )
    ]


def translate_batch(words: list[str], source: str, target: str, sleep: float) -> list[str] | None:
    """Translate one newline-batched request. Returns None on persistent 429."""
    if not words:
        return []
    params = {
        "client": "gtx",
        "sl": source,
        "tl": target,
        "dt": "t",
        "q": "\n".join(words),
    }
    backoffs = 0
    while True:
        time.sleep(sleep)
        try:
            resp = SESSION.get(GOOGLE_URL, params=params, timeout=30)
            if resp.status_code == 429:
                backoffs += 1
                if backoffs > MAX_BACKOFFS:
                    raise RateLimitStop(
                        f"HTTP 429 persisted after {MAX_BACKOFFS} backoffs ({source}->{target})"
                    )
                wait = min(120.0, 10.0 * (2 ** (backoffs - 1)))
                print(f"  HTTP 429, backing off {wait:.0f}s ({backoffs}/{MAX_BACKOFFS})", flush=True)
                time.sleep(wait)
                continue
            resp.raise_for_status()
            parts = resp.json()[0]
            segments = "".join(p[0] for p in parts if p and p[0]).split("\n")
            if len(segments) < len(words):
                segments.extend([""] * (len(words) - len(segments)))
            if len(segments) != len(words):
                # Misaligned response: skip this batch rather than pollute the dictionary.
                print(f"  misaligned batch: expected {len(words)}, got {len(segments)}", flush=True)
                return ["" for _ in words]
            return [item.strip() for item in segments]
        except RateLimitStop:
            raise
        except (requests.RequestException, ValueError, IndexError, TypeError) as exc:
            backoffs += 1
            if backoffs > MAX_BACKOFFS:
                print(f"  request failed, skipping batch: {exc}", flush=True)
                return ["" for _ in words]
            wait = min(60.0, 3.0 * (2 ** (backoffs - 1)))
            print(f"  request error ({exc}), retry in {wait:.0f}s", flush=True)
            time.sleep(wait)


def clean_gloss(word: str, meaning: str) -> str:
    if not meaning or meaning.lower() == word.lower():
        return ""
    if not _CYRILLIC_RE.search(meaning):
        return ""
    if _NON_RU_SCRIPT_RE.search(meaning) or _BAD_GLOSSES.search(meaning):
        return ""
    meaning = " ".join(meaning.split()).strip(" .,;:!?—-")
    if not (2 <= len(meaning) <= 60):
        return ""
    return meaning


def candidate_pool(lang: str, existing: set[str], needed: int, batch: int, sleep: float) -> list[str]:
    """Build a deduplicated, ordered list of new candidate words."""
    ordered: list[str] = []
    if lang == "th":
        # wordfreq has no Thai list: translate frequent English words to Thai first.
        english = [w for w in top_n_list("en", 3000) if w.isalpha()]
        for start in range(0, len(english), batch):
            thai = translate_batch(english[start:start + batch], "en", "th", sleep)
            if thai is None:
                break
            ordered.extend(w.strip() for w in thai if w.strip())
        print(f"  en->th seeds: {len(ordered)} raw Thai tokens", flush=True)
        ordered.extend(kaikki_words("th"))
    else:
        ordered.extend(top_n_list(lang, 25000))
        ordered.extend(kaikki_words(lang))

    seen = set(existing)
    result: list[str] = []
    for word in ordered:
        word = word.strip()
        if word in seen or not valid_source_word(word, lang):
            continue
        seen.add(word)
        result.append(word)
        if len(result) >= needed:
            break
    return result


def expand_language(lang: str, target: int, batch: int, sleep: float, max_new: int | None) -> int:
    entries = load_entries(lang)
    start_count = len(entries)
    print(f"[{lang}] existing entries: {start_count}", flush=True)
    if start_count >= target:
        print(f"[{lang}] already at target ({target}), nothing to do", flush=True)
        return start_count

    # Allow ~15% extra candidates for glosses rejected by clean_gloss().
    needed = min(max_new or 10**9, int((target - start_count) * 1.15) + 100)
    words = candidate_pool(lang, set(entries), needed, batch, sleep)
    print(f"[{lang}] {len(words)} new candidate words queued", flush=True)

    added = 0
    batches = 0
    started = time.time()
    for start in range(0, len(words), batch):
        chunk = words[start:start + batch]
        try:
            glosses = translate_batch(chunk, lang, "ru", sleep)
        except RateLimitStop as exc:
            print(f"[{lang}] STOP: {exc}", flush=True)
            save_entries(lang, entries)
            print(f"[{lang}] saved progress: {start_count} -> {len(entries)} entries", flush=True)
            raise
        if glosses is None:
            break
        batches += 1
        for word, gloss in zip(chunk, glosses):
            clean = clean_gloss(word, gloss)
            if clean and word not in entries:
                entries[word] = clean
                added += 1
        save_entries(lang, entries)
        if batches % 20 == 0 or len(entries) >= target:
            print(
                f"[{lang}] batches={batches} words={start + len(chunk)} "
                f"added={added} total={len(entries)} elapsed={time.time() - started:.0f}s",
                flush=True,
            )
        if len(entries) >= target:
            break

    print(
        f"[{lang}] DONE {start_count} -> {len(entries)} entries (+{added}), "
        f"{batches} requests in {time.time() - started:.0f}s "
        f"({dict_path(lang).stat().st_size / 1024:.0f} KB)",
        flush=True,
    )
    return len(entries)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--langs", nargs="+", choices=LANGUAGES, default=list(LANGUAGES))
    parser.add_argument("--target", type=int, default=DEFAULT_TARGET)
    parser.add_argument("--batch", type=int, default=BATCH)
    parser.add_argument("--sleep", type=float, default=SLEEP)
    parser.add_argument("--max-new", type=int, default=None, help="Cap on new candidates per language")
    args = parser.parse_args()

    started = time.time()
    try:
        for lang in args.langs:
            expand_language(lang, args.target, args.batch, args.sleep, args.max_new)
    except RateLimitStop:
        print("Stopped gracefully due to persistent HTTP 429; progress saved.", flush=True)
    print(f"Total elapsed: {time.time() - started:.0f}s", flush=True)


if __name__ == "__main__":
    main()
