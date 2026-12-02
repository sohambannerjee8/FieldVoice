"""Deterministic, conservative arming grammar (server-side).

A match can only ARM a workflow. It never confirms or executes anything.
Evaluated on the FINAL input transcription of a fresh user turn.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

# Multi-token affirmative phrases are matched after normalisation.
AFFIRMATIVE_PHRASES = {
    "yes", "yes please", "yes confirm", "yeah", "yep", "confirm", "confirmed", "i confirm", "correct",
    "that is correct", "thats correct", "haan", "han", "haa", "ha ji", "haan ji", "ji haan", "ji ha",
    "theek hai", "thik hai", "sahi hai", "bilkul", "bilkul sahi", "haan theek hai", "haan sahi hai",
    "हाँ", "हां", "हा", "जी हाँ", "जी हां", "हाँ जी", "हां जी", "ठीक है", "सही है", "बिल्कुल", "बिलकुल",
    "हाँ ठीक है", "हां ठीक है", "हाँ सही है", "हां सही है", "कन्फर्म", "यस", "हाँ कन्फर्म", "हां कन्फर्म",
    "haan confirm", "han confirm", "haan ji confirm", "yes correct", "हाँ जी कन्फर्म", "हां जी कन्फर्म",
}
# Devanagari transcriptions spell "confirm" both with a half-na (कन्फर्म) and with an anusvara (कंफर्म).
AFFIRMATIVE_PHRASES |= {p.replace("कन्फर्म", "कंफर्म") for p in AFFIRMATIVE_PHRASES if "कन्फर्म" in p}
FILLERS = {"ok", "okay", "please", "ji", "जी", "ओके", "sir", "madam", "go", "ahead", "do", "it", "karo", "kar", "do",
           "करो", "कर", "दो"}
NEGATIONS = {"no", "not", "nope", "nah", "dont", "don't", "never", "cancel", "wait", "stop", "hold", "change",
             "wrong", "galat", "nahi", "nahin", "nai", "na", "mat", "ruko", "ruk", "badlo", "rehne", "mana",
             "नहीं", "नही", "ना", "मत", "रुको", "रुकिए", "गलत", "बदलो", "कैंसल", "मना", "but", "lekin", "par",
             "लेकिन", "पर", "maybe", "shayad", "शायद", "?"}
MAX_TOKENS = 6


@dataclass(frozen=True)
class GrammarResult:
    armed: bool
    reason: str  # "affirmative" | "negation" | "ambiguous" | "empty" | "too_long"


def normalise(text: str) -> list[str]:
    t = unicodedata.normalize("NFC", text or "").lower().replace("’", "'")
    if "?" in t:
        return ["?"]
    t = t.replace("\u0964", " ").replace("\u0965", " ")  # Devanagari danda / double danda are punctuation
    t = re.sub(r"[^\w\u0900-\u097F' ]+", " ", t)
    return [w for w in t.split() if w]


def evaluate(final_transcript: str | None) -> GrammarResult:
    tokens = normalise(final_transcript or "")
    if not tokens:
        return GrammarResult(False, "empty")
    if any(tok in NEGATIONS for tok in tokens):
        return GrammarResult(False, "negation")
    if len(tokens) > MAX_TOKENS:
        return GrammarResult(False, "too_long")
    core = [t for t in tokens if t not in FILLERS]
    if not core:
        return GrammarResult(False, "ambiguous")
    phrase = " ".join(core)
    if phrase in AFFIRMATIVE_PHRASES:
        return GrammarResult(True, "affirmative")
    # allow a repeated affirmative ("haan haan", "yes yes")
    if len(set(core)) == 1 and core[0] in AFFIRMATIVE_PHRASES:
        return GrammarResult(True, "affirmative")
    return GrammarResult(False, "ambiguous")


def looks_like_echo(user_text: str, recent_agent_text: str) -> bool:
    """Reject a 'user' transcript that reproduces recent agent speech (speaker echo)."""
    u = " ".join(normalise(user_text))
    a = " ".join(normalise(recent_agent_text))
    if not u or not a:
        return False
    return len(u) >= 8 and u in a
