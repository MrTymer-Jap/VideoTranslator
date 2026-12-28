"""User-editable glossary and Russian spelling/post-correction rules.

dict/custom_glossary.json structure:
  {
    "en": {"Mika": "Майкл", ...},          # source term -> exact Russian
    "russian_fixes": {"унимание": "внимание", ...}
  }

Source terms are protected with placeholder tokens before MT so names are not
mangled, then restored; Russian fixes clean up recurring ASR/MT errors.
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Dict, Tuple

# No word boundaries: MT sometimes joins two adjacent placeholders
# ("ZZGLOSS0ZZZZGLOSS1ZZ") or inserts spaces/hyphens inside them.
_TOKEN_RE = re.compile(r"(?i)zz\s*-?\s*gloss\s*-?\s*(\d+)\s*-?\s*zz")


class Glossary:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = (
            Path(path)
            if path is not None
            else Path(__file__).resolve().parent.parent / "dict" / "custom_glossary.json"
        )
        self._data: Dict[str, dict] = {}
        self._loaded = False
        self._lock = threading.Lock()

    def _load(self) -> Dict[str, dict]:
        if self._loaded:
            return self._data
        with self._lock:
            if self._loaded:
                return self._data
            try:
                self._data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self._data = {}
            self._loaded = True
            return self._data

    def protect(self, text: str, source: str) -> Tuple[str, Dict[str, str]]:
        """Replace glossary source terms with MT-safe placeholder tokens."""
        rules = self._load().get(source) or {}
        if not rules:
            return text, {}
        tokens: Dict[str, str] = {}
        result = text
        for index, (term, russian) in enumerate(
            sorted(rules.items(), key=lambda item: -len(item[0]))
        ):
            if not term or not russian:
                continue
            pattern = re.compile(r"(?<!\w)" + re.escape(term) + r"(?!\w)", re.I)
            marker = f"ZZGLOSS{index}ZZ"
            matches = list(pattern.finditer(result))
            if matches:
                capitalized = any(match.group(0)[0].isupper() for match in matches)
                tokens[marker] = (
                    russian[0].upper() + russian[1:] if capitalized else russian
                )
                result = pattern.sub(marker, result)
        return result, tokens

    @staticmethod
    def restore(text: str, tokens: Dict[str, str]) -> str:
        for marker, russian in tokens.items():
            text = text.replace(marker, russian)
        # MT sometimes lowercases or inserts spaces into placeholder tokens;
        # restore those too and strip any leftover token so ZZGLOSS never leaks
        # into subtitles.
        def replace_leftover(match: re.Match[str]) -> str:
            marker = f"ZZGLOSS{int(match.group(1))}ZZ"
            return tokens.get(marker, "")

        return _TOKEN_RE.sub(replace_leftover, text)

    @staticmethod
    def mask_tokens(text: str) -> str:
        """Strip placeholder tokens before MT output sanity checks.

        Tokens are 10 Latin letters, so leaving them in would make the
        "untranslated English" ratio reject perfectly good Russian sentences
        that contain a protected name.
        """
        return _TOKEN_RE.sub(" ", text)

    @staticmethod
    def is_only_tokens(text: str, tokens: Dict[str, str]) -> bool:
        """True when every word in the protected text is a glossary placeholder."""
        if not tokens:
            return False
        remainder = text
        for marker in tokens:
            remainder = remainder.replace(marker, "")
        return not any(ch.isalnum() for ch in remainder)

    def fix_russian(self, text: str) -> str:
        """Apply case-preserving corrections to recurring Russian errors."""
        fixes = self._load().get("russian_fixes") or {}
        result = text
        for wrong, right in fixes.items():
            if not wrong or not right:
                continue
            # Capitalized keys are case-sensitive so "Майка" (a name) is fixed
            # without breaking the common noun "майка" (T-shirt).
            flags = 0 if wrong[0].isupper() else re.I
            pattern = re.compile(r"(?<!\w)" + re.escape(wrong) + r"(?!\w)", flags)

            def replace(match: re.Match[str]) -> str:
                return (
                    right[0].upper() + right[1:]
                    if match.group(0)[0].isupper()
                    else right
                )

            result = pattern.sub(replace, result)
        return result
