"""Regression tests for Russian translation quality on short fragments."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout.reconfigure(encoding="utf-8")

from core.multidict import LANGUAGES, MultilingualDictionary  # noqa: E402
from core.pipeline import _infer_language_by_script  # noqa: E402
from core.translate import Translator, _is_garbage  # noqa: E402


def check(label, cond):
    print(f"[{'OK' if cond else 'FAIL'}] {label}")
    if not cond:
        raise AssertionError(label)


def main():
    # Garbage that MyMemory returned instead of a translation.
    check("reject numbered dictionary entry",
          _is_garbage("注意", "1) внимание", "ru"))
    check("reject dictionary gloss with kanji",
          _is_garbage("手を打った", "1) ((тж.) 撲つ) бить, ударять; хлопать", "ru"))
    check("reject quota warning",
          _is_garbage("Attention!", "MYMEMORY WARNING: QUOTA FINISHED", "ru"))
    check("reject unchanged text",
          _is_garbage("Attention!", "attention!", "ru"))
    check("reject untranslated English",
          _is_garbage("Attention!", "Attention!", "ru"))
    check("accept normal Russian",
          not _is_garbage("Attention!", "Внимание!", "ru"))
    check("accept Russian with a Latin acronym",
          not _is_garbage("NHK", "Национальный оркестр NHK", "ru"))

    t = Translator()
    if t._google("Attention!", "en", "ru"):
        attention = t.translate_text("Attention!", "en", "ru")
        check("en->ru Attention", attention == "Внимание!")
        print("   Attention! ->", attention)

        peanut = t.translate_text("Peanut butter and pineapple.", "en", "ru")
        check("en->ru peanut butter and pineapple",
              "арахис" in peanut.lower() and "ананас" in peanut.lower())
        print("   Peanut butter and pineapple. ->", peanut)

        greeting = t.translate_text("Hello, how are you today?", "en", "ru")
        check("en->ru greeting is coherent",
              "сегодня" in greeting.lower() and "собака" not in greeting.lower())
        print("   Hello, how are you today? ->", greeting)

        japanese = t.translate_text("今日はいい天気ですね。", "ja", "ru")
        check("ja->ru weather",
              "погода" in japanese.lower() and "сегодня" in japanese.lower())
        print("   今日はいい天気ですね。 ->", japanese)
    else:
        print("SKIP live MT checks (online provider unavailable / rate-limited)")

    # Offline dictionaries for every GUI language.
    multi = MultilingualDictionary()
    for lang in LANGUAGES:
        check(f"dictionary {lang}", multi.size(lang) > 1000)
    check("en gloss", multi.meanings("hello", "en") == ["привет"])
    check("es gloss", multi.meanings("casa", "es") == ["дом"])
    check("zh gloss", multi.meanings("视频", "zh") == ["видео"])
    check("reject unrelated MT",
          not multi.is_plausible("Hello, how are you today?",
                                 "Не переживай моя собака добрая", "en"))
    check("accept coherent MT",
          multi.is_plausible("Hello, how are you today?", "Привет, как ты сегодня?", "en"))
    check("garbage filter uses dictionary",
          _is_garbage("Hello, how are you today?", "Не переживай моя собака добрая",
                      "ru", "en", multi))
    check("primary MT is not dropped by idiomatic gloss mismatch",
          t._check("i m a dog", "Я пёс.", "en", "ru", plausibility=False) == "Я пёс."
          and t._check("i m a dog", "Я пёс.", "en", "ru") == "")
    check("infer Arabic script", _infer_language_by_script("مرحبا بالعالم هذا اختبار") == "ar")
    check("infer Korean script", _infer_language_by_script("안녕하세요 오늘 날씨가 좋습니다") == "ko")

    offline = Translator()
    offline._google = lambda *a: ""
    offline._mymemory = lambda *a: ""
    offline._libretranslate = lambda *a: ""
    es_fallback = offline.translate_text("casa agua amigo", "es", "ru")
    check("offline es->ru fallback", "дом" in es_fallback and "вода" in es_fallback)
    check("offline engine label",
          offline.last_engine in ("dictionary", "phrase-tm", "cache"))
    print("   es offline ->", es_fallback)

    print("\nALL TRANSLATION QUALITY TESTS PASSED")


if __name__ == "__main__":
    main()
