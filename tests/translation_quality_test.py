"""Regression tests for Russian translation quality on short fragments."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout.reconfigure(encoding="utf-8")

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

    print("\nALL TRANSLATION QUALITY TESTS PASSED")


if __name__ == "__main__":
    main()
