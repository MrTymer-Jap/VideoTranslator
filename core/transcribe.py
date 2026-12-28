"""Local speech recognition with faster-whisper (no Google services)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, List, Optional

from .audio import get_ffmpeg


@dataclass
class Segment:
    start: float
    end: float
    text: str


_SENTENCE_END = (".", "!", "?", "…", "。", "！", "？")
_QUOTES = "\"'”’»)]}"
_CLOSING_PUNCT = set(_QUOTES + ".,!?;:。！？、…")


def _word_text(word) -> str:
    return str(getattr(word, "word", "") or "")


def _word_time(word, attr: str, fallback: float) -> float:
    """Whisper can leave word timestamps as None when alignment fails."""
    try:
        return float(getattr(word, attr, None))
    except (TypeError, ValueError):
        return fallback


def _split_segment(seg, max_chars: int = 65, pause: float = 0.35) -> list[Segment]:
    """Split one ASR segment at pauses / sentence ends so two speakers don't merge."""
    seg_start = _word_time(seg, "start", 0.0)
    seg_end = _word_time(seg, "end", seg_start)
    words = getattr(seg, "words", None) or []
    if words:
        pieces: list[Segment] = []
        current = []
        prev_end = seg_start
        for word in words:
            word_text = _word_text(word)
            start = _word_time(word, "start", prev_end)
            end = _word_time(word, "end", max(start, prev_end))
            if current:
                so_far = "".join(_word_text(w) for w in current).strip()
                gap = start - prev_end
                stripped_next = word_text.strip()
                split = (
                    gap >= pause
                    or len(so_far) + len(word_text) > max_chars
                    or so_far.rstrip(_QUOTES).endswith(_SENTENCE_END)
                )
                # A standalone closing quote/punctuation belongs to the
                # previous fragment, never to the start of a new cue.
                if split and stripped_next and all(
                    ch in _CLOSING_PUNCT for ch in stripped_next
                ):
                    split = False
                if split:
                    pieces.append(
                        Segment(
                            start=_word_time(current[0], "start", seg_start),
                            end=_word_time(current[-1], "end", seg_end),
                            text=so_far,
                        )
                    )
                    current = []
            current.append(word)
            prev_end = end
        if current:
            text = "".join(_word_text(w) for w in current).strip()
            if text:
                pieces.append(
                    Segment(
                        start=_word_time(current[0], "start", seg_start),
                        end=_word_time(current[-1], "end", seg_end),
                        text=text,
                    )
                )
        pieces = [piece for piece in pieces if piece.text]
        if pieces:
            return pieces

    # Fallback when word timestamps are unavailable.
    text = str(getattr(seg, "text", "") or "").strip()
    if not text:
        return []
    if len(text) <= max_chars:
        return [Segment(start=seg_start, end=seg_end, text=text)]
    parts: list[str] = []
    buf = ""
    for token in text.split():
        if buf and len(buf) + len(token) + 1 > max_chars:
            parts.append(buf)
            buf = token
        else:
            buf = f"{buf} {token}".strip()
    if buf:
        parts.append(buf)
    span = max(0.05, seg_end - seg_start)
    step = span / max(1, len(parts))
    return [
        Segment(start=seg_start + i * step, end=seg_start + (i + 1) * step, text=part)
        for i, part in enumerate(parts)
    ]


class Transcriber:
    """Lazy-loading wrapper around faster-whisper."""

    def __init__(self, model_size: str = "small", device: str = "cpu") -> None:
        self.model_size = model_size
        self.device = device
        self._model = None
        self.last_language_probability = 1.0

    def _load_model(self):
        if self._model is None:
            from faster_whisper import WhisperModel

            self._model = WhisperModel(
                self.model_size,
                device=self.device,
                compute_type="int8" if self.device == "cpu" else "float16",
                download_root=None,
            )
        return self._model

    def transcribe(
        self,
        wav_path: str,
        language: Optional[str] = None,
        progress_cb: Optional[Callable[[str], None]] = None,
        cancelled_cb: Optional[Callable[[], bool]] = None,
    ) -> tuple[List[Segment], str]:
        """Transcribe WAV audio.

        Returns (segments, detected_language).
        """
        def log(msg: str) -> None:
            if progress_cb:
                progress_cb(msg)

        log(f"Loading Whisper model '{self.model_size}' (first run downloads it)...")
        model = self._load_model()
        log("Recognizing speech...")

        # Set ffmpeg path so faster-whisper's PyAV can locate it on Windows.
        try:
            import os

            os.environ.setdefault("IMAGEIO_FFMPEG_EXE", get_ffmpeg())
        except RuntimeError:
            pass

        kwargs = dict(
            beam_size=5,
            # Permissive VAD: quiet speech and dialogue over music are kept.
            vad_filter=True,
            vad_parameters={
                "min_silence_duration_ms": 1000,
                "speech_pad_ms": 500,
            },
            condition_on_previous_text=False,
            word_timestamps=True,
        )
        if language and language != "auto":
            kwargs["language"] = language

        segment_iter, info = model.transcribe(wav_path, **kwargs)
        detected = language if language and language != "auto" else info.language
        self.last_language_probability = float(
            getattr(info, "language_probability", 1.0) or 1.0
        )

        segments: List[Segment] = []
        for seg in segment_iter:
            if cancelled_cb and cancelled_cb():
                raise InterruptedError("Cancelled")
            for piece in _split_segment(seg):
                segments.append(piece)
                log(f"  recognized {len(segments)} fragments...")
        log(
            f"Detection complete: {len(segments)} fragments, language={detected} "
            f"(confidence={self.last_language_probability:.2f})"
        )
        return segments, detected
