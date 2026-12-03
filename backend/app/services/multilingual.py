from __future__ import annotations

import re

_HINGLISH_MARKERS = {
    "bhai",
    "kya",
    "nahi",
    "nhi",
    "hai",
    "hain",
    "karna",
    "kar",
    "kro",
    "karo",
    "acha",
    "accha",
    "theek",
    "thik",
    "chahiye",
    "abhi",
    "kal",
    "aaj",
    "bolo",
    "batao",
    "dekho",
    "samjhe",
    "haan",
    "hn",
    "aur",
    "lekin",
    "kyunki",
    "mein",
    "hum",
    "aap",
    "tum",
    "bhej",
    "dena",
    "kr",
    "raha",
    "rhi",
}


def detect_text_language(text: str) -> str:
    """Detect whether transcript text is English ('en'), Hindi ('hi'), or Hinglish ('hi-en')."""
    if not text.strip():
        return "en"

    devanagari_chars = len(re.findall(r"[\u0900-\u097F]", text))
    latin_words = re.findall(r"[A-Za-z]+", text.lower())

    if devanagari_chars > 5 and len(latin_words) > 3:
        return "hi-en"
    if devanagari_chars > 5:
        return "hi"

    if latin_words:
        hinglish_hits = sum(1 for w in latin_words if w in _HINGLISH_MARKERS)
        if hinglish_hits >= 2 or (hinglish_hits / len(latin_words)) >= 0.12:
            return "hi-en"

    return "en"


def map_meeting_language_to_deepgram(language: str | None) -> str:
    """Map VINXA meeting language setting ('auto'|'en'|'hi'|'hinglish') to Deepgram parameter."""
    lang = (language or "auto").strip().lower()
    if lang in {"auto", "hinglish", "hi-en", "multi"}:
        return "multi"
    if lang in {"hi", "hindi"}:
        return "hi"
    return "en"


def build_language_instruction(target_language: str) -> str:
    """Return an LLM instruction for generating output in the user's preferred language."""
    lang = target_language.strip().lower()
    preserve = "Preserve names, numbers and technical terms exactly as spoken."
    if lang in {"hi", "hindi"}:
        return f"Write the output in Hindi (Devanagari script). {preserve}"
    if lang in {"hi-en", "hinglish"}:
        return f"Write the output in natural Hinglish in Roman script. {preserve}"
    return f"Write the output in clear English. {preserve}"
