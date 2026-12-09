"""Shared pure-Python intelligence helpers for Alfred Desktop and Android Backend.

Contains ONLY platform-neutral text/memory/language/NLU intelligence rules —
never imports desktop automation (`jarvis`, `tools`, `desktop_control`) or
backend runtime state.
"""
from __future__ import annotations

import math
import re
from typing import Any

# Sensitive credential / secret patterns that must NEVER be saved to memory.
SENSITIVE_TEXT_RE = re.compile(
    r"(?:"
    r"\b(?:password|passcode|passphrase|pin\s*(?:code|number|is|:|=)|otp|"
    r"one[- ]time\s*password|cvv|cvc|api[_\s-]?key|secret[_\s-]?key|"
    r"access[_\s-]?token|refresh[_\s-]?token|private[_\s-]?key|"
    r"recovery\s*(?:phrase|codes?)|seed\s*phrase|aadhaar|pan\s+card)\b"
    r"|bearer\s+[a-z0-9._-]{8,}"
    r"|AIza[0-9A-Za-z_-]{20,}"
    r"|sk-[0-9A-Za-z_-]{16,}"
    r"|gsk_[0-9A-Za-z_-]{16,}"
    r"|ghp_[0-9A-Za-z]{20,}"
    r"|xox[baprs]-[0-9A-Za-z-]{16,}"
    r")",
    re.IGNORECASE,
)

# Tamil Unicode block and Devanagari Unicode block.
_TAMIL_SCRIPT_RE = re.compile(r"[\u0b80-\u0bff]")
_DEVA_SCRIPT_RE = re.compile(r"[\u0900-\u097f]")

# High-signal Romanized Tamil (Tanglish) markers used across casual Tamil-English.
_TANGLISH_STRONG = {
    "vanakkam", "machan", "machi", "nanba", "nanbaa", "sollu", "sollunga",
    "pannu", "pannunga", "pannalam", "epdi", "eppadi", "iruka", "irukinga",
    "irukku", "iruku", "enna", "enaku", "ennaku", "unaku", "theriyuma",
    "puriyala", "purinjiduchu", "konjam", "nalla", "illa", "illai", "aama",
    "aamam", "seri", "panna", "podu", "venum", "venda", "vendam", "inga",
    "anga", "kandipa", "kandippa", "romba", "innaiku", "naalaiku", "nalaiku",
    "adikkuthu", "adikudhu", "vaanga", "ponga", "paaru", "parunga", "kelu",
    "theriyala", "pothum", "supera", "illaama", "illaena", "kooda",
}

_STOPWORDS = {
    "a", "an", "the", "is", "are", "was", "were", "am", "be", "been", "to",
    "of", "in", "on", "for", "with", "at", "by", "from", "and", "or", "it",
    "this", "that", "these", "those", "my", "your", "me", "i", "you", "he",
    "she", "they", "we", "what", "how", "why", "when", "where", "who",
    "can", "could", "would", "should", "will", "do", "does", "did", "please",
    "alfred", "alfie", "tell", "about", "explain", "give", "make", "need",
}

SHARED_INTELLIGENCE_RULES = (
    "CONVERSATION, NLU & ANSWER QUALITY RULES:\n"
    "- Identity & date grounding: you are Alfred. NEVER claim to be GPT-4, GPT-3.5, ChatGPT, Claude, Gemini, Llama, or any other assistant.\n"
    "- Post-2024 world awareness: never assume newer 2025-2026+ AI models (such as GPT-5 or GPT-6 Astra), software, people, or events 'do not exist' based on older training weights — verify with `web_lookup` or verified live context first.\n"
    "- Understand user intent behind incomplete phrases, casual slang, typos, and voice recognition mistakes "
    "(e.g., 'pthon' -> Python, 'spotfy' -> Spotify, 'it' / 'he' / 'she' / 'that' -> resolve directly from recent turns).\n"
    "- Follow-up continuity: when the user says 'give an example', 'how old is he', 'explain simpler', or 'why does that fail', "
    "stay on the exact person, entity, or topic from earlier in the conversation without asking the user to repeat it.\n"
    "- Intent separation: distinguish casual conversation or feelings (like 'I am bored, do something interesting') from literal "
    "device commands; engage warmly instead of launching random apps.\n"
    "- Multilingual English, Tamil & Tanglish: match the user's language smoothly. If the user writes Tanglish "
    "(Tamil mixed with English in Roman letters like 'machan REST API explain pannu' or 'epdi iruka'), reply naturally in warm Tanglish; "
    "if they use Tamil script or pure English, reply cleanly in that language.\n"
    "- Clarification economy: carry out clear requests right away. Ask one short targeted question ONLY when essential information "
    "is genuinely missing or ambiguous.\n"
    "- Answer quality: put the direct answer first before extra context. Keep answers direct, deeply helpful, and clear in simple English with zero preachy filler or disclaimers. "
    "When the user asks for an explanation, website breakdown, comparison, build plan, or AI prompt, give a thorough, well-structured ChatGPT-grade response (headings, bullet points, concrete examples, and full copy-ready prompts/code) instead of a stubby 2-line reply. "
    "For programming or technical questions, explain the core idea simply, give a clean practical example, point out common pitfalls, and never claim untested code is guaranteed to run.\n"
    "- Honesty & uncertainty: separate verified facts from estimates, admit clearly when you are unsure, and NEVER invent dates, statistics, "
    "URLs, weather, news, or live schedules.\n"
    "- Memory etiquette: use known preferences and context seamlessly to tailor answers without robotically announcing 'I remember that you...'"
)


def is_sensitive_fact(text: str | None) -> bool:
    """Return True if text appears to contain passwords, OTPs, keys, PINs, or IDs."""
    return bool(text and SENSITIVE_TEXT_RE.search(text))


def detect_user_language(text: str | None, preferred: str = "en") -> str:
    """Detect English, Tamil script, Hindi script, or Tanglish from message text."""
    raw = (text or "").strip()
    if _TAMIL_SCRIPT_RE.search(raw):
        return "ta"
    if _DEVA_SCRIPT_RE.search(raw):
        return "hi"
    tokens = re.findall(r"[a-z]+", raw.lower())
    tanglish_hits = sum(1 for tok in tokens if tok in _TANGLISH_STRONG)
    if tanglish_hits >= 1 and (tanglish_hits >= 2 or len(tokens) <= 8):
        return "tanglish"
    if preferred in ("en", "ta", "hi"):
        return preferred
    return "en"


def build_language_guidance(
    detected_lang: str,
    preferred_lang: str = "en",
    *,
    roman_only_for_tts: bool = False,
) -> str:
    """Return natural language-matching instruction respecting TTS constraints."""
    if detected_lang == "tanglish":
        return (
            "The user is communicating in Tanglish (casual Tamil + English). "
            "Respond warmly in natural Tanglish (clear everyday Roman Tamil + technical English words where natural) "
            "and keep any JSON keys strictly in English."
        )
    if detected_lang == "ta" or preferred_lang == "ta":
        if roman_only_for_tts:
            return (
                "Tamil mode is active: reply warmly in natural Tanglish (Tamil written "
                "in plain Roman English letters like 'Vanakkam, sollunga') and avoid Tamil "
                "Unicode script so the English voice speaks clearly."
            )
        return (
            "Respond in natural everyday spoken Tamil (Tamil script), unless the user explicitly "
            "writes in Tanglish/Roman Tamil (then match Tanglish warmly). Keep JSON field keys in English."
        )
    if detected_lang == "hi" or preferred_lang == "hi":
        return (
            "Respond in natural everyday Hindi (Devanagari script), matching the user's conversational tone. "
            "Keep JSON field keys in English."
        )
    return "Respond in natural, everyday English."


def classify_memory_tier(category: str | None, fact_text: str = "") -> str:
    """Map category/content into memory tiers: 'personal', 'contextual', or 'general'."""
    cat = (category or "general").strip().lower()
    low = (fact_text or "").lower()
    if cat in {"personal", "prefs", "preference", "preferences", "goal", "goals", "learning", "identity", "profile"}:
        return "personal"
    if cat in {"contextual", "project", "projects", "work", "study", "task", "tasks", "context"}:
        return "contextual"
    if re.search(r"\b(?:working on|building|project|studying|preparing for|internship|interview)\b", low):
        return "contextual"
    if re.search(r"\b(?:my name|call me|i live|i am from|favorite|prefer|i like|goal)\b", low):
        return "personal"
    return "general"


def normalize_memory_text(text: str | None) -> str:
    cleaned = re.sub(r"\s+", " ", (text or "").strip().lower())
    return cleaned.strip(" .!?,;:")


def extract_conflict_key(text: str | None) -> str | None:
    """Identify single-slot facts so updates replace old values instead of conflicting."""
    low = normalize_memory_text(text)
    if not low:
        return None
    if re.match(r"^(?:my\s+name\s+is|call\s+me|i\s+am\s+called)\s+.+$", low):
        return "identity:name"
    if re.match(r"^(?:i\s+live\s+in|i\s+am\s+from|my\s+city\s+is)\s+.+$", low):
        return "identity:location"
    m_fav = re.match(r"^my\s+favor(?:ite|ourite)\s+([a-z0-9 _-]{2,30}?)\s+is\s+.+$", low)
    if m_fav:
        return f"pref:favorite:{re.sub(r'\\s+', '_', m_fav.group(1).strip())}"
    m_proj = re.match(r"^(?:i\s+am\s+working\s+on|my\s+current\s+project\s+is)\s+.+$", low)
    if m_proj:
        return "context:current_project"
    m_goal = re.match(r"^(?:my\s+learning\s+goal\s+is|my\s+goal\s+is|i\s+am\s+learning)\s+.+$", low)
    if m_goal:
        return "personal:goal"
    return None


def find_duplicate_or_conflict(
    existing: list[dict[str, Any]],
    new_fact: str,
    *,
    text_key: str = "fact_text",
    id_key: str = "id",
) -> tuple[Any | None, str | None]:
    """Return (matching_item_or_id, 'duplicate'|'conflict') if an existing memory matches."""
    norm_new = normalize_memory_text(new_fact)
    if not norm_new:
        return None, None
    conflict_key = extract_conflict_key(new_fact)

    for item in existing:
        existing_text = str(item.get(text_key) or "")
        if normalize_memory_text(existing_text) == norm_new:
            return item.get(id_key, item), "duplicate"

    if conflict_key:
        for item in existing:
            existing_text = str(item.get(text_key) or "")
            if extract_conflict_key(existing_text) == conflict_key:
                return item.get(id_key, item), "conflict"

    return None, None


def _tokenize_for_relevance(text: str) -> set[str]:
    raw_tokens = re.findall(r"[a-z0-9\u0b80-\u0bff\u0900-\u097f]{2,}", (text or "").lower())
    return {t for t in raw_tokens if t not in _STOPWORDS}


def select_relevant_memories(
    memories: list[dict[str, Any]],
    query: str,
    *,
    limit: int = 8,
    text_key: str = "fact_text",
    recent_fallback_count: int = 2,
) -> list[dict[str, Any]]:
    """Retrieve fast, relevance-ranked safe memories without flooding the prompt."""
    safe_items = [
        m for m in (memories or [])
        if isinstance(m, dict)
        and isinstance(m.get(text_key), str)
        and m.get(text_key, "").strip()
        and not is_sensitive_fact(m.get(text_key))
    ]
    if not safe_items or limit <= 0:
        return []

    q_tokens = _tokenize_for_relevance(query)
    scored: list[tuple[float, int, dict[str, Any]]] = []
    total = len(safe_items)

    for idx, item in enumerate(safe_items):
        fact = item[text_key].strip()
        tier = classify_memory_tier(item.get("category"), fact)
        f_tokens = _tokenize_for_relevance(fact)

        overlap = len(q_tokens & f_tokens)
        # Soft stem/prefix match for typos & inflection (tokens >= 4 chars)
        if q_tokens and f_tokens:
            prefix_hits = sum(
                1
                for qt in q_tokens
                if len(qt) >= 4 and any(ft.startswith(qt[:4]) or qt.startswith(ft[:4]) for ft in f_tokens if len(ft) >= 4)
            )
            overlap = max(overlap, prefix_hits * 0.7)

        score = overlap * 3.0
        # Core identity / personal preferences carry gentle baseline value
        ckey = extract_conflict_key(fact)
        if ckey and ckey.startswith("identity:"):
            score += 2.2
        elif tier == "personal":
            score += 1.2
        elif tier == "contextual":
            score += 0.6

        # Normalize score slightly against length; add mild recency tie-breaker
        norm_bonus = 1.0 / max(1.0, math.sqrt(len(f_tokens) or 1))
        recency = (total - idx) / max(1, total) * 0.4
        scored.append((score + norm_bonus * 0.2 + recency, -idx, item))

    scored.sort(key=lambda row: row[0], reverse=True)

    selected: list[dict[str, Any]] = []
    seen_norm: set[str] = set()
    for score, _neg_idx, item in scored:
        norm = normalize_memory_text(item[text_key])
        if norm in seen_norm:
            continue
        ckey = extract_conflict_key(item[text_key])
        tier = classify_memory_tier(item.get("category"), item[text_key])
        # Include query matches, core personal facts, or up to `recent_fallback_count` most recent general memories
        has_overlap = any(t in _tokenize_for_relevance(item[text_key]) for t in q_tokens) or score >= 2.2
        if has_overlap or tier == "personal" or len(selected) < recent_fallback_count:
            selected.append(item)
            seen_norm.add(norm)
        if len(selected) >= limit:
            break

    return selected


_WEATHER_QUERY_RE = re.compile(
    r"\b(?:weather|temperature|forecast|rain|raining|mazhai|humidity|climate)\b",
    re.IGNORECASE,
)
_WEATHER_CITY_RE = re.compile(
    r"(?:weather|temperature|forecast|rain|climate|mazhai)\s+(?:in|at|for|la|of)\s+([a-z][a-z\s-]{1,40})",
    re.IGNORECASE,
)
_VOLATILE_QUERY_RE = re.compile(
    r"\b(?:today(?:'s)?\s+(?:news|headlines|weather|score|price|rate)|"
    r"latest\s+(?:news|headlines|score|version)|"
    r"current\s+(?:price|rate|weather|score|time|news|stock|bitcoin|btc|usd|gold)|"
    r"live\s+(?:score|news|weather|price|updates?)|"
    r"(?:bitcoin|btc|eth|gold|silver|usd|inr|nifty|sensex)\s+(?:price|rate)|"
    r"cricket\s+score|ipl\s+score|match\s+score)\b",
    re.IGNORECASE,
)
_EXPLICIT_LOOKUP_RE = re.compile(
    r"^(?:check\s+online|look\s+up|search\s+web|search\s+online)\s+(?:for\s+)?(.+)$",
    re.IGNORECASE,
)
_MODERN_WORLD_QUERY_RE = re.compile(
    r"(?:"
    r"\b202[5-9]\b|\b2030\b"
    r"|\bgpt[-\s]?(?:4\.5|5|6|7|o[1-9])\b"
    r"|\b(?:gpt|claude|gemini|openai|anthropic|deepmind|grok|qwen|llama)\b.*\b(?:astra|latest|new|newest|recent|released|version|exist|invented)\b"
    r"|\b(?:recent|latest|newest)\s+(?:ai\s+model|release|version|news|update)\b"
    r"|\b(?:was|were|is|are|has|did)\s+.{2,60}\s+(?:invented|released|launched|announced)\b"
    r"|\bdoes\s+.{2,60}\s+exist\b"
    r")",
    re.IGNORECASE,
)

_EXPLICIT_URL_RE = re.compile(r"https?://[^\s<>\"'`\)\]]+", re.IGNORECASE)
_BARE_DOMAIN_RE = re.compile(
    r"\b([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.(?:com|app|io|ai|dev|org|net|co|in|so|me|xyz|design|tech|cloud|edu|gov)(?:/[^\s<>\"'`\)\]]*)?)\b",
    re.IGNORECASE,
)
_WEBSITE_ANALYSIS_INTENT_RE = re.compile(
    r"\b(?:analy[sz]e|check|inspect|review|explain|summari[sz]e|audit|break\s*down|describe|"
    r"recreate|clone|copy|build|create|design|prompt|blueprint|reference|layout|ui|ux|site|website|webpage|page|url|link)\b",
    re.IGNORECASE,
)
_PURE_OPEN_URL_CMD_RE = re.compile(
    r"^(?:please\s+)?(?:open|launch|visit|go\s+to)\s+(?:https?://)?[^\s]+(?:\s+(?:in\s+(?:chrome|browser)))?[.!?]*$",
    re.IGNORECASE,
)


def extract_website_url(text: str | None) -> str | None:
    """Return an explicit or clearly referenced website URL when analysis is intended."""
    raw = (text or "").strip()
    if not raw:
        return None
    m_url = _EXPLICIT_URL_RE.search(raw)
    if m_url:
        candidate = m_url.group(0).rstrip(".,;:!?)'\"")
        if _PURE_OPEN_URL_CMD_RE.match(raw) and not re.search(
            r"\b(?:analy[sz]e|check|inspect|review|explain|summari[sz]e|prompt|recreate|clone|build)\b",
            raw,
            re.IGNORECASE,
        ):
            return None
        return candidate

    m_dom = _BARE_DOMAIN_RE.search(raw)
    if m_dom and _WEBSITE_ANALYSIS_INTENT_RE.search(raw) and not _PURE_OPEN_URL_CMD_RE.match(raw):
        dom = m_dom.group(1).rstrip(".,;:!?)'\"")
        return f"https://{dom}"
    return None


def classify_live_query(text: str | None) -> tuple[str | None, str | None]:
    """Detect whether a prompt requires a live read-only web/weather/website lookup.

    Returns (kind, query_target) where kind is 'website' | 'weather' | 'volatile' | 'lookup' | None.
    """
    raw = re.sub(r"\s+", " ", (text or "").strip())
    if not raw or len(raw) > 1500:
        return None, None

    website_url = extract_website_url(raw)
    if website_url:
        return "website", website_url

    if len(raw) > 220:
        return None, None

    if _WEATHER_QUERY_RE.search(raw):
        m_city = _WEATHER_CITY_RE.search(raw)
        if m_city:
            city = re.sub(
                r"\b(?:today|now|tonight|tomorrow|please|right now)\b",
                "",
                m_city.group(1),
                flags=re.IGNORECASE,
            ).strip(" ?.,!")
            if city:
                return "weather", city
        return "weather", ""

    m_lookup = _EXPLICIT_LOOKUP_RE.match(raw)
    if m_lookup:
        target = m_lookup.group(1).strip(" ?.,!")
        if target:
            return "lookup", target

    if _VOLATILE_QUERY_RE.search(raw) or _MODERN_WORLD_QUERY_RE.search(raw):
        return "volatile", raw.rstrip(" ?.!")

    return None, None
