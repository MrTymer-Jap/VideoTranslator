"""Export the full Japanese-Russian dictionary into a single UTF-8 text file.

Sources:
  - JMdict (EDRDG), Russian glosses via jmdict-simplified
  - Warodai (CC BY-NC-ND 3.0), original file parsed at export time

Output: dict/japanese_russian_dictionary.txt
"""

import html
import json
import re
import sys
import zipfile
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parent.parent
JM = ROOT / "dict" / "jmdict_ru_common.json"
WARODAI = ROOT / "dict" / "warodai_txt.zip"
OUT = ROOT / "dict" / "japanese_russian_dictionary.txt"

HEAD_RE = re.compile(r"〔\d{3}-\d{2}-\d{2}〕")
TAG_RE = re.compile(r"<[^>]+>")
CYRILLIC_RE = re.compile(r"[А-Яа-яЁё]")
JAPANESE_RE = re.compile(r"[\u3005-\u30ff\u4e00-\u9fff\uff66-\uff9f]")
NUMERALS = "ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩIVXLCDM0123456789"


def clean_meaning(raw: str) -> str:
    text = raw
    if "<" in text:
        text = TAG_RE.sub("", text)
    if "&" in text:
        text = html.unescape(text)
    match = CYRILLIC_RE.search(text)
    if not match:
        return ""
    fragment = text[match.start():].strip().rstrip(";").strip()
    if JAPANESE_RE.search(fragment):
        fragment = JAPANESE_RE.sub("", fragment)
    fragment = " ".join(fragment.split())
    if len(fragment) < 2 or fragment.lower().startswith("см."):
        return ""
    return fragment


def export_jmdict() -> list[str]:
    data = json.loads(JM.read_text(encoding="utf-8"))
    lines = []
    for entry in data["entries"]:
        kanji = entry.get("k") or []
        kana = entry.get("r") or []
        meanings = entry.get("s") or []
        if not meanings:
            continue
        word = kanji[0] if kanji else (kana[0] if kana else "")
        reading = kana[0] if kana else ""
        if not word:
            continue
        suffix = f" [{reading}]" if reading and reading != word else ""
        lines.append(f"{word}{suffix} — {'; '.join(meanings)}")
    return lines


def export_warodai() -> list[str]:
    with zipfile.ZipFile(WARODAI) as archive:
        names = [n for n in archive.namelist() if n.endswith(".txt")]
        text = archive.read(names[0]).decode("utf-16", errors="replace")
    lines = []
    current_forms: list[str] = []
    current_meanings: list[str] = []
    for raw in text.splitlines():
        if HEAD_RE.search(raw):
            headword = re.split(r"[（(〔【]", raw, maxsplit=1)[0]
            current_forms = [
                part.strip().rstrip(NUMERALS).strip()
                for part in re.split(r"[,、;；]", headword)
                if part.strip().rstrip(NUMERALS).strip()
            ]
            current_meanings = []
            continue
        if not raw.strip():
            if current_forms and current_meanings:
                for form in current_forms:
                    lines.append(f"{form} — {'; '.join(current_meanings)}")
            current_forms = []
            current_meanings = []
            continue
        if not current_forms or len(current_meanings) >= 3:
            continue
        meaning = clean_meaning(raw)
        if meaning and meaning not in current_meanings:
            current_meanings.append(meaning)
    return lines


def flatten_glossary(value) -> list[str]:
    """Flatten Yomitan glossary structures into plain strings."""
    result: list[str] = []
    if isinstance(value, str):
        text = " ".join(value.split())
        if text:
            result.append(text)
    elif isinstance(value, list):
        for item in value:
            result.extend(flatten_glossary(item))
    return result


def export_kolobok() -> list[str]:
    archive_path = ROOT / "dict" / "kolobok_light.zip"
    if not archive_path.exists():
        return []
    lines: list[str] = []
    seen: set[str] = set()
    with zipfile.ZipFile(archive_path) as archive:
        for name in archive.namelist():
            if not name.startswith("term_bank"):
                continue
            for row in json.loads(archive.read(name)):
                term = str(row[0]).strip()
                reading = str(row[1]).strip()
                meanings = flatten_glossary(row[5])
                if not term or not meanings:
                    continue
                suffix = f" [{reading}]" if reading and reading != term else ""
                line = f"{term}{suffix} — {'; '.join(meanings)}"
                if line not in seen:
                    seen.add(line)
                    lines.append(line)
    return lines


def main() -> None:
    jm = export_jmdict()
    print(f"JMdict entries: {len(jm)}")
    wa = export_warodai()
    print(f"Warodai lines: {len(wa)}")
    ko = export_kolobok()
    print(f"Kolobok lines: {len(ko)}")

    OUT.write_text("\n".join(jm + wa + ko) + "\n", encoding="utf-8")
    print(f"Written: {OUT}  {OUT.stat().st_size / 1048576:.1f} MB")


if __name__ == "__main__":
    main()
