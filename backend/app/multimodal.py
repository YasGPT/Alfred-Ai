"""Multimodal & document attachment helper for the Android backend.

Isolated from desktop modules; reuses Gemini/OpenAI keys from root `brain.py`
for vision (JPEG/PNG/WebP) and native PDF understanding.
"""
from __future__ import annotations

import json
import re
from typing import Any, Iterator

import requests

import brain
from app import config

ALLOWED_BINARY_MIMES = {
    "image/jpeg",
    "image/jpg",
    "image/png",
    "image/webp",
    "application/pdf",
}

MAX_ATTACHMENT_B64_CHARS = 6_000_000  # ~4.5 MB decoded ceiling
MAX_TEXT_DOC_CHARS = 45_000


def build_text_attachment_context(attachments: list[dict[str, Any]]) -> tuple[str, list[dict[str, str]]]:
    """Separate text-file excerpts from binary attachments (images/PDFs).

    Returns (text_prefix_for_prompt, normalized_binary_parts).
    """
    doc_sections: list[str] = []
    binary_parts: list[dict[str, str]] = []

    for att in (attachments or [])[:3]:
        name = str(att.get("name") or "attachment")[:80]
        mime = str(att.get("mime_type") or "").strip().lower()
        text_content = att.get("text_content")
        b64 = str(att.get("data_base64") or "").strip()

        if isinstance(text_content, str) and text_content.strip():
            clipped = text_content.strip()[:MAX_TEXT_DOC_CHARS]
            doc_sections.append(
                f"[Attached file: {name} ({mime or 'text/plain'})]\n"
                f"{clipped}\n"
                f"[/Attached file: {name}]"
            )
            continue

        if b64:
            if mime == "image/jpg":
                mime = "image/jpeg"
            if mime not in ALLOWED_BINARY_MIMES:
                raise ValueError(f"Unsupported attachment MIME type: {mime or 'unknown'}")
            if len(b64) > MAX_ATTACHMENT_B64_CHARS:
                raise ValueError(f"Attachment '{name}' exceeds maximum size (~4 MB).")
            # Strip optional data URI prefix if present
            if "," in b64[:80] and b64.startswith("data:"):
                b64 = b64.split(",", 1)[1].strip()
            binary_parts.append({"name": name, "mime_type": mime, "data": b64})

    prefix = "\n\n".join(doc_sections)
    return prefix, binary_parts


def _gemini_contents_with_parts(
    prompt: str,
    history: list[dict[str, str]] | None,
    binary_parts: list[dict[str, str]],
) -> list[dict[str, Any]]:
    contents: list[dict[str, Any]] = []
    for item in (history or [])[-12:]:
        role = "model" if item.get("role") == "assistant" else "user"
        text = str(item.get("content") or "").strip()
        if text:
            contents.append({"role": role, "parts": [{"text": text}]})

    user_parts: list[dict[str, Any]] = [{"text": prompt}]
    for part in binary_parts:
        user_parts.append({
            "inline_data": {
                "mime_type": part["mime_type"],
                "data": part["data"],
            }
        })
    contents.append({"role": "user", "parts": user_parts})
    return contents


def _candidate_gemini_models(models: list[str] | None) -> list[str]:
    base = list(models or config.MOBILE_GEMINI_MODELS or brain.gemini_models())
    for fallback in ("gemini-3-flash-preview", "gemini-2.5-flash"):
        if fallback not in base:
            base.append(fallback)
    return base


def _ask_openai_images(
    prompt: str,
    history: list[dict[str, str]] | None,
    system_prompt: str,
    binary_parts: list[dict[str, str]],
    *,
    max_tokens: int,
    temperature: float,
) -> str:
    if not brain.OPENAI_API_KEY:
        raise RuntimeError("OpenAI key not configured")
    if any(p["mime_type"] == "application/pdf" for p in binary_parts):
        raise RuntimeError("PDF analysis requires Gemini API key on backend.")

    messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
    for item in (history or [])[-10:]:
        messages.append({
            "role": "assistant" if item.get("role") == "assistant" else "user",
            "content": str(item.get("content") or ""),
        })
    user_content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
    for part in binary_parts:
        user_content.append({
            "type": "image_url",
            "image_url": {"url": f"data:{part['mime_type']};base64,{part['data']}"},
        })
    messages.append({"role": "user", "content": user_content})

    resp = requests.post(
        brain.OPENAI_URL,
        headers={
            "Authorization": f"Bearer {brain.OPENAI_API_KEY}",
            "Content-Type": "application/json",
        },
        json={
            "model": brain.OPENAI_MODEL,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
        },
        timeout=45,
    )
    resp.raise_for_status()
    data = resp.json()
    text = (
        (((data.get("choices") or [{}])[0]).get("message") or {}).get("content")
        or ""
    ).strip()
    if not text:
        raise RuntimeError("OpenAI vision returned empty output")
    brain.LAST_ANSWER.update(backend="openai", model=brain.OPENAI_MODEL, retries=0)
    return text


def ask_with_attachments(
    prompt: str,
    history: list[dict[str, str]] | None,
    system_prompt: str,
    binary_parts: list[dict[str, str]],
    *,
    max_tokens: int = 2048,
    temperature: float = 0.25,
    models: list[str] | None = None,
) -> str:
    """Answer synchronously over image/PDF attachments via Gemini or OpenAI fallback."""
    last_err = "Multimodal model unavailable"
    if brain.GEMINI_API_KEY:
        body = {
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": _gemini_contents_with_parts(prompt, history, binary_parts),
            "generationConfig": {
                "maxOutputTokens": max_tokens,
                "temperature": temperature,
            },
        }
        for model in _candidate_gemini_models(models):
            try:
                resp = requests.post(
                    f"{brain.GEMINI_URL}/{model}:generateContent",
                    headers=brain._gemini_headers(),
                    json=body,
                    timeout=45,
                )
                resp.raise_for_status()
                data = resp.json()
                parts = data["candidates"][0]["content"]["parts"]
                text = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
                if text:
                    brain.LAST_ANSWER.update(backend="gemini", model=model, retries=0)
                    return text
            except Exception as exc:
                last_err = brain._redact(f"{type(exc).__name__}: {exc}")
                continue

    if brain.OPENAI_API_KEY:
        try:
            return _ask_openai_images(
                prompt,
                history,
                system_prompt,
                binary_parts,
                max_tokens=max_tokens,
                temperature=temperature,
            )
        except Exception as exc:
            last_err = brain._redact(f"{type(exc).__name__}: {exc}")

    raise RuntimeError(f"Attachment vision/PDF failed: {last_err}")


def stream_with_attachments(
    prompt: str,
    history: list[dict[str, str]] | None,
    system_prompt: str,
    binary_parts: list[dict[str, str]],
    *,
    max_tokens: int = 2048,
    temperature: float = 0.25,
    models: list[str] | None = None,
) -> Iterator[str]:
    """Stream tokens over image/PDF attachments via Gemini SSE (with clean fallback)."""
    last_err = "Multimodal streaming unavailable"
    if brain.GEMINI_API_KEY:
        body = {
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": _gemini_contents_with_parts(prompt, history, binary_parts),
            "generationConfig": {
                "maxOutputTokens": max_tokens,
                "temperature": temperature,
            },
        }
        for model in _candidate_gemini_models(models):
            emitted = False
            try:
                resp = requests.post(
                    f"{brain.GEMINI_URL}/{model}:streamGenerateContent",
                    params={"alt": "sse"},
                    headers=brain._gemini_headers(),
                    json=body,
                    stream=True,
                    timeout=50,
                )
                resp.raise_for_status()
                for raw_line in resp.iter_lines(decode_unicode=True):
                    if not raw_line or not raw_line.startswith("data:"):
                        continue
                    payload_str = raw_line[5:].strip()
                    if not payload_str or payload_str == "[DONE]":
                        continue
                    try:
                        chunk = json.loads(payload_str)
                    except Exception:
                        continue
                    cands = chunk.get("candidates") or []
                    if not cands:
                        continue
                    parts = ((cands[0].get("content") or {}).get("parts")) or []
                    delta = "".join(p.get("text", "") for p in parts if not p.get("thought"))
                    if delta:
                        emitted = True
                        yield delta
                if emitted:
                    brain.LAST_ANSWER.update(backend="gemini", model=model, retries=0)
                    return
            except Exception as exc:
                last_err = brain._redact(f"{type(exc).__name__}: {exc}")
                if emitted:
                    raise RuntimeError(last_err) from exc
                continue

    # Fallback to synchronous OpenAI / last attempt and emit once
    full = ask_with_attachments(
        prompt,
        history,
        system_prompt,
        binary_parts,
        max_tokens=max_tokens,
        temperature=temperature,
        models=models,
    )
    if full:
        yield full


def extract_explicit_auto_memory(user_message: str) -> tuple[str, str] | None:
    """Conservatively capture explicit 'remember ...' or 'call me ...' facts cleanly."""
    clean = " ".join((user_message or "").split()).strip()
    if not clean or len(clean) > 220 or "?" in clean:
        return None
    patterns = (
        (r"^(?:hey\s+alfred[,\s]+)?(?:please\s+)?remember\s+(?:that\s+)?(.+)$", "personal"),
        (r"^(?:always\s+)?call\s+me\s+([A-Za-z][A-Za-z\s.'-]{1,40})$", "personal"),
        (r"^my\s+name\s+is\s+([A-Za-z][A-Za-z\s.'-]{1,40})$", "personal"),
        (r"^i\s+prefer\s+(.{4,140})$", "personal"),
    )
    for pat, cat in patterns:
        m = re.match(pat, clean, re.IGNORECASE)
        if m:
            fact = m.group(1).strip().rstrip(".")
            if len(fact) >= 3:
                if pat.startswith(r"^(?:always"):
                    fact = f"Call the user {fact}"
                elif pat.startswith(r"^my\s+name"):
                    fact = f"User's name is {fact}"
                elif pat.startswith(r"^i\s+prefer"):
                    fact = f"User prefers {fact}"
                return cat, fact
    return None

