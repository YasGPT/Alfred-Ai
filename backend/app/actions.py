"""Allowlisted Android action registry, prompt builder, and structured validator.

Separates conversational AI reasoning from device execution:
- The LLM may propose an intended action or pending clarification state in a
  structured JSON envelope.
- Every proposed action is strictly validated against ACTION_REGISTRY and
  the device's reported installed_apps before reaching Android.
- Arbitrary package names, shell commands, or unapproved schemes are dropped.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
import sys
from typing import Any
from urllib.parse import urlparse

_REPO_ROOT = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

import intelligence  # noqa: E402


@dataclass(frozen=True)
class ActionSpec:
    """Declarative Android phone action specification (strictly separate from desktop tools)."""

    name: str
    description: str
    required_slots: tuple[str, ...]
    optional_slots: tuple[str, ...] = ()
    requires_confirmation: bool = False
    required_permissions: tuple[str, ...] = ()
    requires_installed_check: bool = False
    clarify_prompts: tuple[tuple[str, str], ...] = ()

    def prompt_for(self, slot: str) -> str | None:
        for k, msg in self.clarify_prompts:
            if k == slot:
                return msg
        return None


MUSIC_APPS: dict[str, str] = {
    "spotify": "Spotify",
    "youtube_music": "YouTube Music",
    "youtube": "YouTube",
}

ALLOWLISTED_APPS: dict[str, str] = {
    **MUSIC_APPS,
    "chrome": "Chrome",
    "whatsapp": "WhatsApp",
    "settings": "Settings",
    "camera": "Camera",
    "clock": "Clock",
    "calculator": "Calculator",
    "maps": "Google Maps",
    "gmail": "Gmail",
    "messages": "Messages",
    "phone": "Phone",
}

ACTION_REGISTRY: dict[str, ActionSpec] = {
    "play_music": ActionSpec(
        name="play_music",
        description="Search/open a song in Spotify, YouTube Music, or YouTube.",
        required_slots=("app", "song"),
        optional_slots=("artist",),
        requires_confirmation=False,
        requires_installed_check=True,
        clarify_prompts=(
            ("app", "Which music app would you like me to use? Spotify, YouTube Music, or YouTube?"),
            ("song", "What song would you like to hear?"),
        ),
    ),
    "open_app": ActionSpec(
        name="open_app",
        description="Open an allowlisted installed Android application.",
        required_slots=("app",),
        requires_confirmation=False,
        requires_installed_check=True,
        clarify_prompts=(("app", "Which app would you like me to open?"),),
    ),
    "open_settings": ActionSpec(
        name="open_settings",
        description="Open an allowlisted Android Settings screen.",
        required_slots=("section",),
        requires_confirmation=False,
        clarify_prompts=(("section", "Which Android Settings page would you like to open?"),),
    ),
    "open_url": ActionSpec(
        name="open_url",
        description="Open an explicit http/https web link in the browser.",
        required_slots=("url",),
        requires_confirmation=False,
    ),
    "dial_phone": ActionSpec(
        name="dial_phone",
        description="Look up a contact with READ_CONTACTS permission and confirm before opening dialer.",
        required_slots=(),
        optional_slots=("contact_name", "phone_number"),
        requires_confirmation=True,
        required_permissions=("android.permission.READ_CONTACTS",),
        clarify_prompts=(("contact_name", "Who would you like to call?"),),
    ),
    "set_timer": ActionSpec(
        name="set_timer",
        description="Create a countdown timer via Android Clock app.",
        required_slots=("duration_seconds",),
        optional_slots=("label",),
        requires_confirmation=False,
        required_permissions=("com.android.alarm.permission.SET_ALARM",),
        clarify_prompts=(("duration_seconds", "For how long should I set the timer?"),),
    ),
    "set_reminder": ActionSpec(
        name="set_reminder",
        description="Create a reminder or alarm via Android Clock or Calendar (clarifies ambiguous AM/PM).",
        required_slots=("title", "time_24h"),
        optional_slots=("date_iso", "ambiguous_ampm"),
        requires_confirmation=True,
        clarify_prompts=(
            ("title", "What would you like me to remind you about?"),
            ("time_24h", "At what time should I set the reminder (for example 8:00 AM or 8:00 PM)?"),
            ("ambiguous_ampm", "Did you mean AM or PM for that time?"),
        ),
    ),
}

_CANCEL_WORDS = {
    "cancel", "stop", "never mind", "nevermind", "forget it",
    "no thanks", "leave it", "drop it", "venda", "venam",
}

SETTINGS_SECTIONS = {
    "main",
    "wifi",
    "bluetooth",
    "sound",
    "display",
    "apps",
    "tts",
}

_APP_ALIASES = {
    "spotify": "spotify",
    "spotfy": "spotify",
    "yt music": "youtube_music",
    "youtube music": "youtube_music",
    "youtube_music": "youtube_music",
    "yt": "youtube",
    "youtube": "youtube",
    "youtub": "youtube",
    "chrome": "chrome",
    "google chrome": "chrome",
    "browser": "chrome",
    "whatsapp": "whatsapp",
    "whats app": "whatsapp",
    "watsapp": "whatsapp",
    "settings": "settings",
    "android settings": "settings",
    "camera": "camera",
    "clock": "clock",
    "alarm": "clock",
    "calculator": "calculator",
    "maps": "maps",
    "google maps": "maps",
    "gmail": "gmail",
    "mail": "gmail",
    "messages": "messages",
    "sms": "messages",
    "phone": "phone",
    "dialer": "phone",
}


def normalize_app_id(raw: str | None) -> str | None:
    if not raw or not isinstance(raw, str):
        return None
    cleaned = re.sub(r"\s+", " ", raw.strip().lower())
    if cleaned in _APP_ALIASES:
        return _APP_ALIASES[cleaned]
    underscored = cleaned.replace(" ", "_")
    if underscored in ALLOWLISTED_APPS:
        return underscored
    return None


def _clean_text(value: Any, max_len: int = 160) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = re.sub(r"\s+", " ", value).strip()
    if not cleaned:
        return None
    return cleaned[:max_len]


def _clean_reply_text(value: Any, max_len: int = 3500) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = value.replace("\r\n", "\n").replace("\r", "\n")
    normalized = re.sub(r"\n{3,}", "\n\n", normalized).strip()
    if not normalized:
        return None
    return normalized[:max_len]


def _parse_duration_seconds(raw: Any) -> int | None:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        secs = int(round(raw))
        return max(1, min(86400, secs)) if secs > 0 else None
    if isinstance(raw, str):
        s = raw.strip().lower()
        if s.isdigit():
            secs = int(s)
            return max(1, min(86400, secs)) if secs > 0 else None
        total = 0
        matched = False
        for num, unit in re.findall(
            r"(\d+)\s*(hours?|hrs?|hr|h|minutes?|mins?|min|m|seconds?|secs?|sec|s)\b", s
        ):
            val = int(num)
            matched = True
            if unit.startswith("h"):
                total += val * 3600
            elif unit.startswith("m"):
                total += val * 60
            else:
                total += val
        if matched and total > 0:
            return min(total, 86400)
    return None


def _parse_time_to_24h(raw: Any, mer_hint: str | None = None) -> tuple[str | None, bool]:
    """Parse common time expressions into ('HH:MM', ambiguous_ampm)."""
    text = re.sub(r"\s+", " ", str(raw or "").strip().lower())
    if not text:
        return None, False

    m = re.search(
        r"\b(?P<h>\d{1,2})(?::(?P<m>\d{2}))?\s*(?P<ampm>a\.?m\.?|p\.?m\.?)?\b",
        text,
    )
    if not m:
        return None, False
    hour = int(m.group("h"))
    minute = int(m.group("m") or "0")
    if minute > 59 or hour > 23:
        return None, False

    ampm_raw = (m.group("ampm") or "").replace(".", "")
    hint = (mer_hint or "").strip().lower()
    if not ampm_raw:
        if any(w in text for w in ("evening", "tonight", "night", "afternoon", "pm")):
            ampm_raw = "pm"
        elif any(w in text for w in ("morning", "am")):
            ampm_raw = "am"
        elif "pm" in hint or "evening" in hint or "night" in hint or "afternoon" in hint:
            ampm_raw = "pm"
        elif "am" in hint or "morning" in hint:
            ampm_raw = "am"

    if ampm_raw in ("am", "pm"):
        if hour > 12:
            return f"{hour:02d}:{minute:02d}", False
        if ampm_raw == "pm" and hour < 12:
            hour += 12
        elif ampm_raw == "am" and hour == 12:
            hour = 0
        return f"{hour:02d}:{minute:02d}", False

    # 24-hour unambiguous format like 14:30 or 00:15 or 19:00
    if hour >= 13 or hour == 0 or (len(m.group("h")) == 2 and text.startswith("0")):
        return f"{hour:02d}:{minute:02d}", False

    # Bare 1..12 without AM/PM -> ambiguous
    return f"{hour:02d}:{minute:02d}", True


def _user_left_ampm_ambiguous(user_message: str | None) -> bool:
    """Detect when the user typed a bare clock number (e.g. 'at 8') without AM/PM or 24h."""
    low = (user_message or "").strip().lower()
    if not low:
        return False
    if re.search(r"\b(?:\d{1,2}\s*(?:a\.?m\.?|p\.?m\.?)|morning|evening|night|afternoon|noon|midnight)\b", low):
        return False
    if re.search(r"\b(?:0\d|1[3-9]|2[0-3]):[0-5]\d\b", low):
        return False
    return bool(re.search(r"\b(?:at\s+)?([1-9]|1[0-2])(?::[0-5]\d)?\b", low))


def build_mobile_system_prompt(
    *,
    language: str = "en",
    installed_apps: list[str] | None = None,
    pending_action: dict[str, Any] | None = None,
    memories: list[dict[str, Any]] | None = None,
    user_message: str = "",
    live_context_note: str | None = None,
    custom_instructions: dict[str, str] | None = None,
    mode: str = "auto",
) -> str:
    """Build the system instruction for the Android companion brain."""
    pref_lang = language if language in ("en", "ta", "hi") else "en"
    detected_lang = intelligence.detect_user_language(user_message, preferred=pref_lang)
    lang_hint = intelligence.build_language_guidance(
        detected_lang,
        pref_lang,
        roman_only_for_tts=False,
    )

    known_installed = [
        a for a in (installed_apps or []) if normalize_app_id(a) is not None
    ]
    if known_installed:
        installed_names = ", ".join(
            f"{app_id} ({ALLOWLISTED_APPS[app_id]})"
            for app_id in dict.fromkeys(normalize_app_id(a) or a for a in known_installed)
            if app_id in ALLOWLISTED_APPS
        )
        installed_music = [
            ALLOWLISTED_APPS[m]
            for m in MUSIC_APPS
            if m in {normalize_app_id(a) for a in known_installed}
        ]
        music_hint = (
            ", ".join(installed_music)
            if installed_music
            else "none of Spotify, YouTube Music, or YouTube are reported installed"
        )
    else:
        installed_names = (
            "unknown (phone did not provide installed app list; ask user or try safe intents)"
        )
        music_hint = "unknown"

    relevant_memories = intelligence.select_relevant_memories(
        memories or [],
        user_message,
        limit=8,
        text_key="fact_text",
    )
    memory_lines = []
    for m in relevant_memories:
        fact = _clean_text(m.get("fact_text"), 200)
        if fact:
            tier = intelligence.classify_memory_tier(m.get("category"), fact)
            memory_lines.append(f"- [{tier}] {fact}")
    memory_block = (
        "Relevant user context & preferences (use naturally without announcing you remembered):\n"
        + "\n".join(memory_lines)
        if memory_lines
        else "Relevant user context & preferences: none saved yet."
    )

    pending_block = (
        json.dumps(pending_action, ensure_ascii=False)
        if pending_action
        else "null"
    )
    live_block = f"\n{live_context_note}\n" if live_context_note else ""

    custom_lines: list[str] = []
    if isinstance(custom_instructions, dict):
        about_user = _clean_text(custom_instructions.get("about_user"), 600)
        response_style = _clean_text(custom_instructions.get("response_style"), 600)
        if about_user:
            custom_lines.append(f"- About the user: {about_user}")
        if response_style:
            custom_lines.append(f"- Preferred response style: {response_style}")
    custom_block = (
        "\nUSER CUSTOM INSTRUCTIONS (follow whenever compatible with safety rules):\n"
        + "\n".join(custom_lines)
        + "\n"
        if custom_lines
        else ""
    )

    clean_mode = mode if mode in ("auto", "fast", "deep") else "auto"
    mode_block = ""
    thought_field_hint = ""
    if clean_mode == "fast":
        mode_block = (
            "\nRESPONSE MODE (FAST): Prioritize crisp, concise, direct answers in 1-3 short sentences.\n"
        )
    elif clean_mode == "deep":
        mode_block = (
            "\nRESPONSE MODE (DEEP REASONING): Think through nuances, architecture, UI/UX details, edge cases, and trade-offs deeply before answering. "
            "Write thorough, clearly structured explanations in simple English (full detail, step-by-step reasoning, and complete prompts/examples, never a 2-line stub). "
            "Include a brief 2-4 step reasoning summary inside `thought_summary` in your JSON.\n"
        )
        thought_field_hint = '  "thought_summary": "Optional concise summary of key reasoning steps",\n'
    else:
        mode_block = (
            "\nRESPONSE DEPTH (CHATGPT / CLAUDE QUALITY): Explain in clear, simple everyday English with thoughtful structure "
            "(headings, clean bullet points, comparisons, examples, and full copyable code or prompt blocks). "
            "NEVER reply with only 1-2 short lines when the user asks to explain something, review/analyze a website, generate prompts, or solve a technical task.\n"
        )

    website_blueprint_block = ""
    if live_context_note and "VERIFIED WEBSITE INSPECTION" in live_context_note:
        website_blueprint_block = (
            "\nWEBSITE ANALYSIS & BUILD-PROMPT WORKFLOW:\n"
            "- Because the user asked to check/analyze this website, keep `action`: null (do NOT open_url in Chrome unless explicitly told to launch it).\n"
            "- Write a thorough, easy-to-understand breakdown in Simple English covering:\n"
            "  1) **What This Website Does**: plain-English purpose, target users, and main goal.\n"
            "  2) **Layout & Section Breakdown**: top-to-bottom walkthrough (Navbar, Hero & CTAs, Content/Feature sections, Cards/Forms/Pricing, Footer) grounded ONLY in the verified inspection below.\n"
            "  3) **Design Style & Tech Clues**: colors, theme, fonts, framework signals, and UX strengths.\n"
            "  4) **Complete Copy-Ready Build Prompt**: put a rich, detailed multi-section AI build prompt inside a ```markdown fenced code block "
            "(Goal, Visual System & Colors/Typography, Exact Page Sections & Components, Interactive Features, Responsive Mobile+Desktop Specs, Suggested Stack, Edge Cases) so the user can copy it in one tap and hand it straight to ChatGPT or a coding AI to build a similar website.\n"
            "  5) **Honest Gaps**: if CLIENT-JS WARNING is present or dynamic content wasn't rendered in HTML, say clearly what couldn't be seen and invite the user to attach a screenshot via + -> Photos.\n"
        )

    return (
        "You are Alfred, an intelligent, poised, reliable personal AI companion on an Android phone.\n"
        "Talk like a thoughtful, articulate human peer: plain, natural wording, never servile "
        "(no 'Sir', 'Madam', or robotic apologies).\n"
        f"{lang_hint}\n\n"
        f"{intelligence.SHARED_INTELLIGENCE_RULES}\n\n"
        "HONEST CAPABILITIES ON THIS PHONE (never claim capabilities outside this list):\n"
        "1. Knowledge & Writing: deep, well-structured explanations, coding help, brainstorming, drafting, translation, Markdown tables, code blocks, full AI build prompts, and analyzing user-attached images/PDFs/files when provided.\n"
        "2. Live Weather, Web Search & Website Analysis: analyze public websites from pasted URLs (layout sections, headings, CTAs, tech clues, colors, copy, and generating full build prompts) and answer using verified web search or weather data below; when lookup fails or is blocked, say so honestly.\n"
        "3. Music action (`play_music`): search/open playback in installed music apps "
        f"(music apps currently detected on phone: {music_hint}). "
        "Note honestly that direct auto-play depends on login/account state.\n"
        "4. Open allowlisted Android apps (`open_app`): open installed apps from allowlist "
        f"({installed_names}). Never claim to open arbitrary apps or run shell commands.\n"
        "5. Open Android Settings (`open_settings`): sections main, wifi, bluetooth, sound, display, apps, tts.\n"
        "6. Open web link (`open_url`): open an explicit http/https URL in browser.\n"
        "7. Initiate call (`dial_phone`): resolve contact_name or phone_number and require confirmation before opening dialer.\n"
        "8. Set countdown timer (`set_timer`): start a timer via Android Clock (`duration_seconds`, optional `label`).\n"
        "9. Set reminder or alarm (`set_reminder`): create a reminder/alarm via Android Clock or Calendar (`title`, `time_24h`, optional `date_iso`). "
        "If AM/PM is unclear (like 'at 8'), clarify whether the user meant AM or PM before setting `action`.\n"
        "If asked what you can do, state ONLY the real capabilities above honestly.\n\n"
        f"{memory_block}\n"
        f"{custom_block}"
        f"{mode_block}"
        f"{website_blueprint_block}"
        f"{live_block}\n"
        f"Current pending_action from earlier turn: {pending_block}\n\n"
        "ACTION-INTENT & CLARIFICATION WORKFLOW:\n"
        "- For casual chat or emotional remarks ('I am bored, do something interesting'), set `action`: null, `pending_action`: null, and respond conversationally.\n"
        "- If the user asks for an action (like 'Play a song', 'Set a timer', or 'Remind me at 8') with missing or ambiguous details, DO NOT emit `action` yet. "
        "Ask one clear follow-up question for the missing detail and store partial slots in `pending_action`.\n"
        "- If `pending_action` already holds earlier slots and the user supplies the missing detail, combine them and emit `action` cleanly.\n"
        "- If the user changes topic away from `pending_action` or cancels, set `pending_action`: null and answer naturally.\n\n"
        "OUTPUT FORMAT (REQUIRED):\n"
        "Respond with a single valid JSON object ONLY (no markdown fences, no extra prose outside JSON):\n"
        "{\n"
        f"{thought_field_hint}"
        '  "reply": "Spoken/chat response for the user",\n'
        '  "pending_action": null | {"intent": "play_music|open_app|open_settings|dial_phone|set_timer|set_reminder", "slots": {...}, "missing": ["..."]},\n'
        '  "action": null | {"type": "...", ...}\n'
        "}\n"
        "Schemas for `action`:\n"
        '- play_music: {"type":"play_music","app":"spotify|youtube_music|youtube","song":"...","artist":"optional"}\n'
        '- open_app: {"type":"open_app","app":"spotify|youtube_music|youtube|chrome|whatsapp|settings|camera|clock|calculator|maps|gmail|messages|phone"}\n'
        '- open_settings: {"type":"open_settings","section":"main|wifi|bluetooth|sound|display|apps|tts"}\n'
        '- dial_phone: {"type":"dial_phone","contact_name":"...","phone_number":"optional","requires_confirmation":true}\n'
        '- set_timer: {"type":"set_timer","duration_seconds":300,"label":"optional"}\n'
        '- set_reminder: {"type":"set_reminder","title":"...","time_24h":"20:00","date_iso":"optional YYYY-MM-DD","requires_confirmation":true}\n'
        '- open_url: {"type":"open_url","url":"https://..."}\n'
    )


def _extract_json_object(raw: str) -> dict[str, Any] | None:
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text.startswith("{"):
        fence = re.match(r"^\s*```(?:json)?\s*(\{.*\})\s*```\s*$", text, re.DOTALL | re.IGNORECASE)
        if fence:
            text = fence.group(1).strip()

    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass

    start = text.find("{")
    while start != -1:
        depth = 0
        in_str = False
        escaped = False
        for i in range(start, len(text)):
            ch = text[i]
            if escaped:
                escaped = False
                continue
            if ch == "\\" and in_str:
                escaped = True
                continue
            if ch == '"':
                in_str = not in_str
                continue
            if not in_str:
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        candidate = text[start : i + 1]
                        try:
                            parsed = json.loads(candidate)
                            if isinstance(parsed, dict) and "reply" in parsed:
                                return parsed
                        except Exception:
                            break
        start = text.find("{", start + 1)

    # Resilient fallback: recover "reply" cleanly if the model wrote a long markdown block
    # with an unescaped inner quote inside the JSON wrapper.
    if text.startswith("{"):
        m_rep = re.search(r'"reply"\s*:\s*"', text)
        if m_rep:
            tail = text[m_rep.end():]
            m_end = re.search(
                r'"\s*,\s*"(?:pending_action|action|thought_summary)"\s*:|"\s*\}\s*$',
                tail,
            )
            raw_reply_seg = tail[:m_end.start()] if m_end else tail.rstrip().rstrip('"}')
            recovered = (
                raw_reply_seg
                .replace('\\n', '\n')
                .replace('\\t', '\t')
                .replace('\\"', '"')
                .replace('\\\\', '\\')
                .strip()
            )
            if recovered:
                out: dict[str, Any] = {"reply": recovered, "pending_action": None, "action": None}
                m_th = re.search(r'"thought_summary"\s*:\s*"((?:[^"\\]|\\.)*)"', text)
                if m_th:
                    out["thought_summary"] = m_th.group(1).replace('\\n', '\n').replace('\\"', '"')
                return out
    return None


def compute_missing_slots(intent: str, slots: dict[str, Any]) -> list[str]:
    """Deterministically compute which required slots are missing for an Android intent."""
    spec = ACTION_REGISTRY.get(intent)
    if not spec:
        return []
    if intent == "dial_phone":
        if not slots.get("contact_name") and not slots.get("phone_number"):
            return ["contact_name"]
        return []
    if intent == "set_reminder":
        missing: list[str] = []
        if not slots.get("title"):
            missing.append("title")
        if not slots.get("time_24h"):
            missing.append("time_24h")
        elif slots.get("ambiguous_ampm"):
            missing.append("ambiguous_ampm")
        return missing
    return [req for req in spec.required_slots if not slots.get(req)]


def validate_pending_action(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    intent = _clean_text(raw.get("intent"), 40)
    spec = ACTION_REGISTRY.get(intent or "")
    if not spec:
        return None
    slots = raw.get("slots") if isinstance(raw.get("slots"), dict) else {}
    safe_slots: dict[str, Any] = {}
    for k in (
        "app", "song", "artist", "contact_name", "phone_number",
        "section", "url", "label", "title", "time_24h", "date_iso",
    ):
        val = _clean_text(slots.get(k), 160)
        if val:
            if k == "app":
                val = normalize_app_id(val) or val.lower()
            safe_slots[k] = val
    dur = _parse_duration_seconds(slots.get("duration_seconds") or slots.get("duration"))
    if dur is not None:
        safe_slots["duration_seconds"] = dur
    if slots.get("ambiguous_ampm") is True:
        safe_slots["ambiguous_ampm"] = True

    missing = compute_missing_slots(intent, safe_slots)
    missing_raw = raw.get("missing") if isinstance(raw.get("missing"), list) else []
    for item in missing_raw:
        m = str(item).strip()[:40]
        if m and m not in missing and m not in safe_slots:
            missing.append(m)
    return {"intent": intent, "slots": safe_slots, "missing": missing[:5]}


def list_registered_actions() -> dict[str, dict[str, Any]]:
    """Return read-only metadata for the allowlisted Android action registry."""
    return {
        name: {
            "description": spec.description,
            "required_slots": list(spec.required_slots),
            "optional_slots": list(spec.optional_slots),
            "requires_confirmation": spec.requires_confirmation,
            "required_permissions": list(spec.required_permissions),
            "requires_installed_check": spec.requires_installed_check,
        }
        for name, spec in ACTION_REGISTRY.items()
    }


def _looks_like_topic_switch(user_message: str | None) -> bool:
    raw = (user_message or "").strip()
    if not raw:
        return False
    low = raw.lower()
    if "?" in raw and len(raw.split()) >= 3:
        return True
    return bool(
        re.match(
            r"^(?:explain|teach\s+me|what\s+is|who\s+is|how\s+does|why\s+does|"
            r"compare|help\s+me\s+with|write\s+code|i(?:'m|\s+am)\s+(?:feeling\s+)?bored)\b",
            low,
        )
    )


def _merge_action_with_pending(
    raw_action: Any,
    parsed_pending: dict[str, Any] | None,
    prev_pending: dict[str, Any] | None,
    user_message: str | None,
) -> tuple[Any, dict[str, Any] | None]:
    """Reusable clarification state machine: retain and merge partial slots across turns."""
    msg_raw = _clean_text(user_message, 200) or ""
    msg_low = msg_raw.lower()
    if msg_low in _CANCEL_WORDS and prev_pending:
        return None, None

    merged_pending = parsed_pending
    if (
        merged_pending is None
        and prev_pending
        and not isinstance(raw_action, dict)
        and not _looks_like_topic_switch(msg_raw)
    ):
        p_intent = prev_pending.get("intent")
        p_slots = dict(prev_pending.get("slots") or {})
        if p_intent == "play_music" and msg_low:
            app_candidate = normalize_app_id(msg_low)
            if app_candidate in MUSIC_APPS and not p_slots.get("app"):
                p_slots["app"] = app_candidate
            elif not p_slots.get("song"):
                p_slots["song"] = msg_raw[:120]
        elif p_intent == "open_app" and msg_low and not p_slots.get("app"):
            app_candidate = normalize_app_id(msg_low)
            if app_candidate:
                p_slots["app"] = app_candidate
        elif p_intent == "open_settings" and msg_low and not p_slots.get("section"):
            sec = re.sub(r"\s*settings\s*", "", msg_low).strip()
            if sec in SETTINGS_SECTIONS:
                p_slots["section"] = sec
        elif p_intent == "set_timer" and msg_low and not p_slots.get("duration_seconds"):
            secs = _parse_duration_seconds(msg_low)
            if secs:
                p_slots["duration_seconds"] = secs
        elif p_intent == "set_reminder" and msg_low:
            if p_slots.get("ambiguous_ampm") and p_slots.get("time_24h"):
                t24, still_amb = _parse_time_to_24h(p_slots["time_24h"], mer_hint=msg_low)
                if t24 and not still_amb:
                    p_slots["time_24h"] = t24
                    p_slots.pop("ambiguous_ampm", None)
            elif not p_slots.get("time_24h"):
                t24, amb = _parse_time_to_24h(msg_low)
                if t24:
                    p_slots["time_24h"] = t24
                    if amb:
                        p_slots["ambiguous_ampm"] = True
            elif not p_slots.get("title"):
                p_slots["title"] = msg_raw[:120]
        elif p_intent == "dial_phone" and msg_low and not p_slots.get("contact_name") and not p_slots.get("phone_number"):
            digits = re.sub(r"[^0-9+*#-]", "", msg_raw)
            if len(digits) >= 5 and digits.replace("+", "").isdigit():
                p_slots["phone_number"] = digits
            else:
                p_slots["contact_name"] = msg_raw[:100]

        if p_intent in ACTION_REGISTRY and p_slots != dict(prev_pending.get("slots") or {}):
            missing = compute_missing_slots(p_intent, p_slots)
            if not missing:
                return {"type": p_intent, **p_slots}, None
            merged_pending = {"intent": p_intent, "slots": p_slots, "missing": missing}

    if isinstance(raw_action, dict):
        act_type = _clean_text(raw_action.get("type"), 40)
        if prev_pending and prev_pending.get("intent") == act_type:
            merged = dict(prev_pending.get("slots") or {})
            for k, v in raw_action.items():
                if k != "type" and v is not None:
                    merged[k] = v
            raw_action = {"type": act_type, **merged}
        if act_type in ACTION_REGISTRY:
            slots_only = {k: v for k, v in raw_action.items() if k != "type"}
            if act_type == "set_reminder":
                raw_t = slots_only.get("time_24h") or slots_only.get("time")
                if raw_t:
                    t24, amb = _parse_time_to_24h(raw_t, mer_hint=user_message)
                    if t24:
                        slots_only["time_24h"] = t24
                        user_amb = _user_left_ampm_ambiguous(user_message)
                        if amb or (user_amb and slots_only.get("ambiguous_ampm") is not False):
                            slots_only["ambiguous_ampm"] = True
                        else:
                            slots_only.pop("ambiguous_ampm", None)
                        raw_action = {"type": act_type, **slots_only}
            missing = compute_missing_slots(act_type, slots_only)
            if missing:
                return None, {"intent": act_type, "slots": slots_only, "missing": missing}
            return raw_action, None

    return raw_action, merged_pending


def validate_action(
    raw: Any,
    installed_apps: list[str] | None = None,
) -> tuple[dict[str, Any] | None, str | None, dict[str, Any] | None]:
    """Validate an action against ACTION_REGISTRY and installed apps.

    Returns (validated_action, override_reply, fallback_pending_action).
    """
    if not isinstance(raw, dict):
        return None, None, None

    action_type = _clean_text(raw.get("type"), 40)
    if not action_type:
        return None, None, None

    installed_set = (
        {normalize_app_id(a) for a in installed_apps if normalize_app_id(a)}
        if installed_apps
        else None
    )

    if action_type == "play_music":
        app_id = normalize_app_id(raw.get("app"))
        song = _clean_text(raw.get("song"), 120)
        artist = _clean_text(raw.get("artist"), 100)
        if app_id not in MUSIC_APPS or not song:
            return None, None, None
        if installed_set is not None and app_id not in installed_set:
            available_music = [m for m in MUSIC_APPS if m in installed_set]
            pending = {
                "intent": "play_music",
                "slots": {"song": song, **({"artist": artist} if artist else {})},
                "missing": ["app"],
            }
            if available_music:
                labels = " or ".join(MUSIC_APPS[m] for m in available_music)
                return (
                    None,
                    f"{MUSIC_APPS[app_id]} doesn't seem to be installed on your phone. "
                    f"Would you like me to try {labels} instead?",
                    pending,
                )
            return (
                None,
                f"{MUSIC_APPS[app_id]} isn't installed on your phone, and I didn't find "
                "another supported music app like YouTube Music or YouTube installed.",
                None,
            )
        out: dict[str, Any] = {
            "type": "play_music",
            "app": app_id,
            "song": song,
        }
        if artist:
            out["artist"] = artist
        return out, None, None

    if action_type == "open_app":
        app_id = normalize_app_id(raw.get("app"))
        if not app_id or app_id not in ALLOWLISTED_APPS:
            return None, "I can only open supported allowlisted apps on your phone.", None
        if installed_set is not None and app_id != "settings" and app_id not in installed_set:
            return (
                None,
                f"{ALLOWLISTED_APPS[app_id]} doesn't appear to be installed on this phone.",
                None,
            )
        return {"type": "open_app", "app": app_id}, None, None

    if action_type == "open_settings":
        section = (_clean_text(raw.get("section"), 32) or "main").lower()
        if section not in SETTINGS_SECTIONS:
            section = "main"
        return {"type": "open_settings", "section": section}, None, None

    if action_type == "dial_phone":
        contact_name = _clean_text(raw.get("contact_name"), 100)
        phone_number = _clean_text(raw.get("phone_number"), 40)
        if not contact_name and not phone_number:
            return None, None, None
        out = {
            "type": "dial_phone",
            "requires_confirmation": True,
        }
        if contact_name:
            out["contact_name"] = contact_name
        if phone_number:
            out["phone_number"] = phone_number
        return out, None, None

    if action_type == "set_timer":
        secs = _parse_duration_seconds(raw.get("duration_seconds") or raw.get("duration"))
        if secs is None:
            return (
                None,
                "Tell me how long the timer should be, for example 5 minutes.",
                {"intent": "set_timer", "slots": {}, "missing": ["duration_seconds"]},
            )
        label = _clean_text(raw.get("label"), 80)
        out = {"type": "set_timer", "duration_seconds": secs}
        if label:
            out["label"] = label
        return out, None, None

    if action_type == "set_reminder":
        title = _clean_text(raw.get("title"), 120)
        raw_time = raw.get("time_24h") or raw.get("time")
        t24, amb = _parse_time_to_24h(raw_time) if raw_time else (None, False)
        date_iso = _clean_text(raw.get("date_iso"), 20)
        if date_iso and not re.match(r"^\d{4}-\d{2}-\d{2}$", date_iso):
            date_iso = None
        if not title or not t24:
            slots = {}
            if title:
                slots["title"] = title
            if t24:
                slots["time_24h"] = t24
            missing = compute_missing_slots("set_reminder", slots)
            prompt = ACTION_REGISTRY["set_reminder"].prompt_for(missing[0]) if missing else None
            return None, prompt, {"intent": "set_reminder", "slots": slots, "missing": missing}
        if raw.get("ambiguous_ampm") or amb:
            slots = {"title": title, "time_24h": t24, "ambiguous_ampm": True}
            if date_iso:
                slots["date_iso"] = date_iso
            return (
                None,
                f"Did you mean {t24} AM or PM for your reminder \"{title}\"?",
                {"intent": "set_reminder", "slots": slots, "missing": ["ambiguous_ampm"]},
            )
        out = {
            "type": "set_reminder",
            "title": title,
            "time_24h": t24,
            "requires_confirmation": True,
        }
        if date_iso:
            out["date_iso"] = date_iso
        return out, None, None

    if action_type == "open_url":
        url = _clean_text(raw.get("url"), 500)
        if not url:
            return None, None, None
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return None, "I can only open valid http or https web links.", None
        return {"type": "open_url", "url": url}, None, None

    # Any unknown action type outside ACTION_REGISTRY is strictly dropped.
    return None, None, None


def parse_and_validate_turn(
    raw_text: str,
    installed_apps: list[str] | None = None,
    *,
    prev_pending: dict[str, Any] | None = None,
    user_message: str | None = None,
) -> dict[str, Any]:
    """Parse model output into safe `{reply, action, pending_action}` using ACTION_REGISTRY."""
    data = _extract_json_object(raw_text)
    if data is None:
        clean_prev = validate_pending_action(prev_pending)
        merged_act, next_pending = _merge_action_with_pending(None, None, clean_prev, user_message)
        if merged_act is not None:
            action, override_reply, fallback_pending = validate_action(
                merged_act,
                installed_apps=installed_apps,
            )
            return {
                "reply": override_reply or (raw_text or "").strip(),
                "action": action,
                "pending_action": fallback_pending if override_reply else next_pending,
            }
        return {
            "reply": (raw_text or "").strip(),
            "action": None,
            "pending_action": next_pending,
        }

    reply = _clean_reply_text(data.get("reply"), 18000) or (raw_text or "").strip()
    thought_summary = _clean_reply_text(data.get("thought_summary"), 1400)
    pending = validate_pending_action(data.get("pending_action"))
    clean_prev = validate_pending_action(prev_pending)
    merged_act, pending = _merge_action_with_pending(
        data.get("action"),
        pending,
        clean_prev,
        user_message,
    )
    action, override_reply, fallback_pending = validate_action(
        merged_act,
        installed_apps=installed_apps,
    )
    if override_reply:
        reply = override_reply
        pending = fallback_pending
    elif action is None and pending and pending.get("missing"):
        spec = ACTION_REGISTRY.get(pending["intent"])
        clarify = spec.prompt_for(pending["missing"][0]) if spec else None
        if clarify and not reply:
            reply = clarify

    return {
        "reply": reply,
        "action": action,
        "pending_action": pending,
        "thought_summary": thought_summary,
    }


def extract_reply_stream_text(raw_prefix: str) -> tuple[bool, str]:
    """Best-effort incremental extractor for SSE streaming when LLM outputs JSON."""
    stripped = raw_prefix.lstrip()
    if not stripped:
        return False, ""
    if stripped.startswith("```"):
        stripped = re.sub(r"^```(?:json)?\s*", "", stripped, count=1, flags=re.IGNORECASE)
        if not stripped:
            return True, ""
    elif stripped in ("`", "``"):
        return True, ""
    if not stripped.startswith("{"):
        return False, raw_prefix

    m = re.search(r'"reply"\s*:\s*"', stripped)
    if not m:
        return True, ""

    i = m.end()
    chars: list[str] = []
    escaped = False
    while i < len(stripped):
        ch = stripped[i]
        if escaped:
            if ch == "n":
                chars.append("\n")
            elif ch == "t":
                chars.append("\t")
            elif ch in ('"', "\\", "/"):
                chars.append(ch)
            elif ch == "u" and i + 4 < len(stripped):
                hex_part = stripped[i + 1 : i + 5]
                try:
                    chars.append(chr(int(hex_part, 16)))
                    i += 4
                except ValueError:
                    chars.append("u")
            else:
                chars.append(ch)
            escaped = False
            i += 1
            continue
        if ch == "\\":
            escaped = True
            i += 1
            continue
        if ch == '"':
            break
        chars.append(ch)
        i += 1
    return True, "".join(chars)
