"""Wake-phrase detection for Alfred.

Google STT mangles names, so matching is fuzzy:
  - A greeting word ("hey", "hi", "okay", "yo", "ok") followed by
    a name variant (alfred, alfie, elfred, alfrid, alford, alfredo)
    or a fuzzy match above WAKE_THRESHOLD.
  - A bare name variant only counts when a session is already active.
"""

import difflib
import re

import config

PUNCT = ".,!?:;'\""


def _clean(word: str) -> str:
    return word.strip(PUNCT).lower()


def _name_score(word: str) -> float:
    """Best similarity of `word` to any configured name variant."""
    word = _clean(word)
    if not word:
        return 0.0
    return max(
        difflib.SequenceMatcher(None, word, v).ratio()
        for v in config.NAME_VARIANTS
    )


def _is_name(word: str) -> bool:
    word = _clean(word)
    return word in config.NAME_VARIANTS or _name_score(word) >= config.WAKE_THRESHOLD


def detect_wake(text: str, session_active: bool = False):
    """Check whether `text` contains the wake phrase.

    Returns (matched: bool, remainder: str).
    `remainder` is the utterance with the wake phrase stripped.

    Rules:
      - greeting + name variant  -> wake (any context)
      - bare name variant         -> wake only if session_active
      - anything else             -> not a wake phrase
    """
    words = [_clean(w) for w in text.split() if _clean(w)]
    if not words:
        return False, text

    # Pattern 1: greeting followed by name variant.
    if len(words) >= 2 and words[0] in config.GREETINGS and _is_name(words[1]):
        remainder = " ".join(words[2:]).strip()
        return True, remainder

    # Pattern 2: bare name variant alone — only inside an active session.
    if session_active and len(words) == 1 and _is_name(words[0]):
        return True, ""

    return False, text


def contains_wake(text: str, session_active: bool = False) -> bool:
    return detect_wake(text, session_active)[0]
