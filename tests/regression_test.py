"""Regression tests for the subtitle errors reported in December 2026."""

import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout.reconfigure(encoding="utf-8")

from core.glossary import Glossary  # noqa: E402
from core.transcribe import Segment, _split_segment  # noqa: E402
from core.translate import Translator, _is_garbage  # noqa: E402


def check(label, cond):
    print(f"[{'OK' if cond else 'FAIL'}] {label}")
    if not cond:
        raise AssertionError(label)


def word(text, start, end):
    return SimpleNamespace(word=text, start=start, end=end)


def main():
    glossary = Glossary()
    bad = "Унимание, активировался образец 601. Основная функция — рукопашный боист."
    fixed = glossary.fix_russian(bad)
    check("Russian typo and garble fixed",
          fixed == "Внимание, активировался образец 601. Основная функция — рукопашный бой.")
    print("   fixed:", fixed)
    check("name 'Майка' -> 'Майкл'", glossary.fix_russian("Майка!") == "Майкл!")

    protected, tokens = glossary.protect("Mika is here", "en")
    check("glossary protects name", "Mika" not in protected and len(tokens) == 1)
    check("glossary restores name", glossary.restore(protected, tokens) == "Майкл is here")

    # Two speakers inside one Whisper segment, separated by a 0.6s pause.
    words = [
        word(" Hello", 1.0, 1.3), word(" there", 1.3, 1.6),
        word(" Hi", 2.2, 2.5), word(" guys", 2.5, 2.8),
    ]
    seg = SimpleNamespace(text="Hello there Hi guys", start=1.0, end=2.8, words=words)
    pieces = _split_segment(seg)
    check("split at speaker pause", len(pieces) == 2 and pieces[0].text == "Hello there"
          and pieces[1].text == "Hi guys")
    check("split keeps timestamps", pieces[0].start == 1.0 and pieces[1].start == 2.2)

    # Very long segment is split by max length even without pauses.
    long_words = [word(f" w{i}", i * 0.2, i * 0.2 + 0.15) for i in range(40)]
    long_seg = SimpleNamespace(text=" ".join(w.word.strip() for w in long_words),
                               start=0.0, end=8.0, words=long_words)
    check("split long segment", len(_split_segment(long_seg)) >= 3)

    # No online MT: do not emit word-by-word garbage for full sentences.
    offline = Translator()
    offline._google = lambda *a: ""
    offline._mymemory = lambda *a: ""
    offline._libretranslate = lambda *a: ""
    check("no word salad on long sentence",
          offline.translate_text("Attention! Sample 601 activated. Main function — combat.",
                                 "en", "ru") == "")
    check("short fragment still glossed",
          "привет" in offline.translate_text("hello", "en", "ru").lower())

    # Glossary placeholder tokens must never leak into subtitles, even when MT
    # joins or splits them, and must not look like untranslated English.
    tokens = {"ZZGLOSS0ZZ": "Майкл", "ZZGLOSS1ZZ": "Джон"}
    check("concatenated tokens restored",
          glossary.restore("ZZGLOSS0ZZZZGLOSS1ZZ", tokens) == "МайклДжон")
    check("spaced/hyphenated tokens restored",
          glossary.restore("zz gloss 0 zz-здесь", tokens) == "Майкл-здесь")
    check("masked tokens pass sanity check",
          not _is_garbage("ZZGLOSS0ZZ is here", "ZZGLOSS0ZZ здесь",
                          "ru", "en", offline.multidict))
    live = Translator()
    if live._google("ZZGLOSS1ZZ is here", "en", "ru"):
        check("protected sentence translated with name",
              live.translate_text("Mika is here", "en", "ru") == "Майкл здесь")

    with tempfile.TemporaryDirectory() as tmp:
        custom = Path(tmp) / "custom_glossary.json"
        custom.write_text(json.dumps({"en": {"Mika": "Майка"}}), encoding="utf-8")
        custom_t = Translator()
        custom_t.glossary = Glossary(custom)
        check("custom glossary value kept verbatim",
              custom_t.translate_text("Mika", "en", "ru") == "Майка")

    # Whisper word timestamps can be None; alignment may also yield no words.
    none_words = [word(" Hi", None, None), word(" guys", 2.5, 2.8)]
    none_seg = SimpleNamespace(text="Hi guys", start=2.2, end=2.8, words=none_words)
    check("None word timestamps handled",
          len(_split_segment(none_seg)) == 1 and _split_segment(none_seg)[0].text == "Hi guys")
    empty_words = SimpleNamespace(text="Hello there", start=0.0, end=2.0,
                                  words=[SimpleNamespace()])
    check("empty word alignment falls back",
          _split_segment(empty_words) == [Segment(0.0, 2.0, "Hello there")])

    # Phrase-TM as last-resort offline fallback and disk cache reuse.
    offline = Translator()
    calls = []

    def fake_google(text, source, target, plausibility=False):
        calls.append(text)
        if "Zebra quarantine" in text:
            return "Зебра карантинный протокол " + text.split()[-1].rstrip(".") + "."
        return ""

    offline._google = fake_google
    offline._mymemory = lambda *a: ""
    offline._libretranslate = lambda *a: ""
    tm_hit = offline.translate_text("I love you", "en", "ru")
    check("phrase-TM last-resort fallback", "люблю" in tm_hit.lower())
    check("phrase-TM engine label", offline.last_engine == "phrase-tm")

    cached = Translator()
    cached._google = fake_google
    cached._mymemory = lambda *a: ""
    cached._libretranslate = lambda *a: ""
    import uuid

    token = uuid.uuid4().hex[:8]
    unique = f"Zebra quarantine protocol {token}."
    before = len(calls)
    first = cached.translate_text(unique, "en", "ru")
    second = cached.translate_text(unique, "en", "ru")
    check("translation cached", first and first == second and len(calls) == before + 1)
    check("cache engine label", cached.last_engine == "cache")

    print("\nALL REGRESSION TESTS PASSED")


if __name__ == "__main__":
    main()
